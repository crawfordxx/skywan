"""Hands-free continuous voice: the microphone stays open, every utterance is
transcribed and classified, and speech during a task is barge-in.

Works with any chat model: nothing here needs a realtime API, only the ordinary
planner loop (`brain.run`) fed with final transcripts.

    source -> EnergyVAD -> partial STT (display) -> final STT -> classify
                                                                     | wake word: addressed?
                                                                     | stop word: is_command="stop"
                                                                     | instant command: is_command=<kind>
                                                                     v
                                                    Utterance events -> ContinuousSession

`ContinuousSession` runs one task at a time. A new addressed utterance while a
task runs is barge-in: the brain gets its soft interrupt (`Brain.interrupt`, the
same one typed input triggers, never the kill switch) the moment speech starts,
and when the utterance ends the running task is cancelled and the new one is
queued. A stop word cancels with nothing queued. Spoken replies (`say` lines)
play through `TTSSpeaker` and stop as soon as the user speaks again; a blip
that dies out right after playback stopped is the speaker's own echo and is
dropped rather than transcribed into a task.
"""
from __future__ import annotations

import asyncio
import re
import shutil
import sys
import time
from collections import deque
from contextlib import aclosing
from dataclasses import dataclass
from typing import AsyncIterator, Callable, Sequence

from .. import instant
from .stt import STT
from .vad import EnergyVAD

STOP = "stop"
STOP_WORDS = frozenset(
    {
        "stop", "stop it", "stop that", "wait", "hold on", "pause", "cancel", "never mind", "forget it",
        "停", "停下", "停一下", "停止", "停停", "别动", "别动了", "先停下", "等一下", "等等", "等一等", "稍等",
        "暂停", "取消", "算了", "不用了", "先别动",
    }
)
_SEPARATORS = " \t\r\n,，。.!！?？:：;；、\"'“”‘’()（）[]【】"
_PLEASE = re.compile(r"^(?:please|请|麻烦|劳驾)[\s,，]+", re.I)
_PLEASE_END = re.compile(r"[\s,，]+(?:please|请)$", re.I)
_LATIN_WORD = re.compile(r"[a-z0-9' -]+")
_END_OF_SPEECH_S = 0.8
_IDLE_EXIT_S = 120.0
_ECHO_GUARD_S = 0.15


@dataclass
class Utterance:
    """One finished utterance.

    text:       the transcript with the wake word stripped
    addressed:  for the agent (the wake word was present, or none is configured)
    is_command: "stop" for a stop word, an instant kind (scroll, open, ...) for
                an instant command, None for a task the model has to plan
    t:          when it ended, seconds since the audio stream started
    intent:     the instant.Intent when is_command is an instant kind
    """

    text: str
    addressed: bool
    is_command: str | None = None
    t: float = 0.0
    intent: object = None


def stop_word(text: str) -> bool:
    """True when the whole utterance is a stop word ("停", "stop", "wait",
    "等一下 please", ...). "wait for the download" is a task, not a stop."""
    s = text.strip().strip(_SEPARATORS)
    s = _PLEASE.sub("", s)
    s = _PLEASE_END.sub("", s).strip().strip(_SEPARATORS)
    return s.casefold() in STOP_WORDS


def _find_wake(low: str, wake: str) -> tuple[int, int] | None:
    """Span of `wake` in the casefolded text. A Latin word only matches whole
    words (not "skywander"); a CJK wake word matches anywhere."""
    if _LATIN_WORD.fullmatch(wake):
        m = re.search(r"(?<!\w)" + re.escape(wake) + r"(?!\w)", low)
        return m.span() if m else None
    i = low.find(wake)
    return (i, i + len(wake)) if i >= 0 else None


def split_wake(text: str, wake: str | None) -> tuple[str, bool]:
    """Strip the wake word from `text`: (rest, addressed). What follows the wake
    word is the request; a bare wake word returns what preceded it (often "")."""
    text = text.strip()
    if not wake:
        return text, bool(text)
    low, best = text.casefold(), None
    for w in wake.split(","):
        w = w.strip().casefold()
        if not w:
            continue
        span = _find_wake(low, w)
        if span is not None and (best is None or span[0] < best[0]):
            best = span
    if best is None:
        return text, False
    after = text[best[1]:].strip(_SEPARATORS)
    if after:
        return after, True
    return text[: best[0]].strip(_SEPARATORS), True


def classify(text: str, *, wake: str | None, now: float | None = None) -> Utterance:
    """The utterance a final transcript makes: for us or not, a stop word, an
    instant command, or a task for the model."""
    stripped, addressed = split_wake(text, wake)
    if not addressed:
        return Utterance(stripped, False, None)
    if stop_word(stripped):
        return Utterance(stripped, True, STOP)
    intent = instant.match(stripped, now=now)
    if intent is not None:
        return Utterance(stripped, True, intent.kind, intent=intent)
    return Utterance(stripped, True, None)


class ContinuousVoice:
    """Audio source -> VAD -> STT -> `Utterance` events.

    `busy` (a task is running) and `tts_active` (the speaker is playing) are
    set by the session. Speech that starts while either is true is barge-in:
    `on_speech_start` fires for every utterance (the session stops playback),
    `on_barge_in` only while busy (the session interrupts the task).
    `on_partial(text)` gets the live transcript every `partial_every_s`.
    """

    def __init__(
        self,
        source: AsyncIterator[tuple[bytes, int]],
        stt: STT,
        *,
        wake: str | None = None,
        end_of_speech_s: float = _END_OF_SPEECH_S,
        partial_every_s: float = 1.0,
        max_utterance_s: float = 20.0,
        vad: EnergyVAD | None = None,
        echo_guard_s: float = _ECHO_GUARD_S,
        now: Callable[[], float] = time.monotonic,
        on_speech_start: Callable[[], None] | None = None,
        on_barge_in: Callable[[], None] | None = None,
        on_partial: Callable[[str], None] | None = None,
    ):
        self.source = source
        self.stt = stt
        self.wake = wake
        self.end_of_speech_s = end_of_speech_s
        self.partial_every_s = partial_every_s
        self.max_utterance_s = max_utterance_s
        self.vad = vad
        self.echo_guard_s = echo_guard_s
        self.now = now
        self.on_speech_start = on_speech_start
        self.on_barge_in = on_barge_in
        self.on_partial = on_partial
        self.busy = False
        self.transcribing = False  # a final transcription is running (not idle)
        self.tts_active = False
        self.last_speech_at: float | None = None
        self.last_voiced_at: float | None = None
        self.counts = {"utterances": 0, "dropped_echo": 0, "empty": 0}
        self._stopping = False
        self._fired: set[asyncio.Task] = set()

    def stop(self) -> None:
        """End `events()` after the current chunk."""
        self._stopping = True

    def since_speech(self) -> float:
        """Seconds since the last voiced frame (inf when nothing was heard yet).
        0 while an utterance is still being transcribed: the session must not
        count that as idle time and exit before the words are handled."""
        if self.transcribing:
            return 0.0
        last = self.last_voiced_at if self.last_voiced_at is not None else self.last_speech_at
        return float("inf") if last is None else max(0.0, self.now() - last)

    def _fire(self, cb, *args) -> None:
        if cb is None:
            return
        r = cb(*args)
        if asyncio.iscoroutine(r):
            t = asyncio.ensure_future(r)
            self._fired.add(t)
            t.add_done_callback(self._fired.discard)

    async def events(self) -> AsyncIterator[Utterance]:
        vad = self.vad
        rate = 16000
        pending: asyncio.Task | None = None
        echo_since: float | None = None  # start time of speech that began during playback
        last_voiced = 0.0
        last_partial = 0.0

        async def partial(pcm: bytes, rate: int) -> None:
            try:
                text = await self.stt.transcribe(pcm, rate)
            except Exception:
                return
            if text and not self._stopping:
                self._fire(self.on_partial, text)

        async def finish(pcm: bytes, rate: int) -> Utterance | None:
            nonlocal pending
            if pending is not None and not pending.done():
                pending.cancel()
                await asyncio.gather(pending, return_exceptions=True)
            pending = None
            self.transcribing = True
            try:
                text = await self.stt.transcribe(pcm, rate)
            except Exception as exc:
                self._fire(self.on_partial, f"stt failed: {exc}")
                return None
            finally:
                self.transcribing = False
            if not text.strip():
                self.counts["empty"] += 1
                return None
            return classify(text, wake=self.wake)

        try:
            async for pcm, rate in self.source:
                if self._stopping:
                    break
                if vad is None:
                    vad = EnergyVAD(
                        rate=rate, hangover_ms=int(self.end_of_speech_s * 1000), max_utterance_s=self.max_utterance_s
                    )
                    self.vad = vad
                for ev in vad.feed(pcm):
                    if ev.kind == "start":
                        self.last_speech_at = self.now()
                        self.last_voiced_at = self.last_speech_at
                        echo_since = ev.t if self.tts_active else None
                        self._fire(self.on_speech_start)
                        if self.busy:
                            self._fire(self.on_barge_in)
                    elif ev.kind == "speech":
                        if ev.voiced:
                            last_voiced = ev.t
                            self.last_voiced_at = self.now()
                        if (
                            self.on_partial is not None
                            and getattr(self.stt, "supports_partials", True)
                            and (pending is None or pending.done())
                            and ev.t - last_partial >= self.partial_every_s
                        ):
                            last_partial = ev.t
                            pending = asyncio.create_task(partial(ev.pcm, rate))
                    elif ev.kind == "end":
                        utt = await finish(ev.pcm, rate)
                        if utt is not None and echo_since is not None and last_voiced - echo_since < self.echo_guard_s:
                            self.counts["dropped_echo"] += 1  # our own playback tail, not the user
                            utt = None
                        echo_since = None
                        if utt is not None:
                            utt.t = ev.t
                            self.counts["utterances"] += 1
                            yield utt
            if vad is not None:
                for ev in vad.flush():
                    utt = await finish(ev.pcm, rate)
                    if utt is not None:
                        utt.t = ev.t
                        self.counts["utterances"] += 1
                        yield utt
        finally:
            if pending is not None:
                pending.cancel()
                await asyncio.gather(pending, return_exceptions=True)
            for t in list(self._fired):
                t.cancel()
            if self._fired:
                await asyncio.gather(*self._fired, return_exceptions=True)


async def cancel_orphan_turns(brain) -> None:
    """A `Brain.run` cancelled while it awaits a planner turn leaves that turn's
    task running until its stream ends, and it would still dispatch lines for
    the old task. Cancel any such turn that belongs to `brain`."""
    orphans = []
    for task in asyncio.all_tasks():
        if task.done() or task is asyncio.current_task():
            continue
        coro = task.get_coro()
        frame = getattr(coro, "cr_frame", None) or getattr(coro, "gi_frame", None)
        if frame is None or not getattr(coro, "__qualname__", "").endswith("._turn"):
            continue
        if frame.f_locals.get("self") is brain:
            orphans.append(task)
    for task in orphans:
        task.cancel()
    if orphans:
        await asyncio.gather(*orphans, return_exceptions=True)


def default_tts_command() -> list[str] | None:
    """The local TTS command: `say` on macOS, System.Speech on Windows,
    espeak elsewhere. `{text}` is replaced by the text; without it the text is
    piped to stdin. None when nothing is installed."""
    if sys.platform == "darwin":
        say = shutil.which("say")
        return [say, "{text}"] if say else None
    if sys.platform == "win32":
        ps = shutil.which("powershell")
        if not ps:
            return None
        return [ps, "-NoProfile", "-Command",
                "Add-Type -AssemblyName System.Speech; "
                "(New-Object System.Speech.Synthesis.SpeechSynthesizer).Speak([Console]::In.ReadToEnd())"]
    espeak = shutil.which("espeak-ng") or shutil.which("espeak")
    return [espeak, "{text}"] if espeak else None


class TTSSpeaker:
    """Plays text through a local command; `stop()` kills it at once, so speech
    can cut a reply short (barge-in on audio)."""

    def __init__(self, command: Sequence[str] | None):
        self.command = list(command) if command else []
        self.played = 0
        self.stopped = 0
        self._proc: asyncio.subprocess.Process | None = None

    @property
    def available(self) -> bool:
        return bool(self.command)

    @property
    def playing(self) -> bool:
        p = self._proc
        return p is not None and p.returncode is None

    async def speak(self, text: str) -> None:
        if not self.command or not text or not text.strip():
            return
        self.stop()
        uses_stdin = "{text}" not in " ".join(self.command)
        argv = [a.replace("{text}", text) for a in self.command]
        try:
            proc = await asyncio.create_subprocess_exec(
                *argv,
                stdin=asyncio.subprocess.PIPE if uses_stdin else asyncio.subprocess.DEVNULL,
                stdout=asyncio.subprocess.DEVNULL,
                stderr=asyncio.subprocess.DEVNULL,
            )
        except (OSError, ValueError):
            return
        self._proc = proc
        self.played += 1
        try:
            if uses_stdin:
                try:
                    await proc.communicate(text.encode("utf-8"))
                except OSError:
                    pass
            else:
                await proc.wait()
        except asyncio.CancelledError:
            self.stop()
            await asyncio.gather(proc.wait(), return_exceptions=True)
            raise
        finally:
            if self._proc is proc:
                self._proc = None

    def stop(self) -> None:
        """Kill playback now. Safe from callbacks and other threads."""
        proc = self._proc
        if proc is not None and proc.returncode is None:
            self.stopped += 1
            try:
                proc.kill()
            except ProcessLookupError:
                pass


class ContinuousSession:
    """Drives the brain with utterances from a `ContinuousVoice`.

    One task at a time. An addressed utterance while a task runs cancels it
    (soft interrupt first) and queues the new one; a stop word cancels with
    nothing queued; a not-addressed utterance lets the task resume. Replies the
    model wrote as `say` lines are spoken after the task, beside the loop, so
    speech, the kill switch and the end of the audio still get through. The
    session ends on `idle_exit_s` seconds without speech (0 = never), when the
    audio source ends, or on the kill switch.
    """

    def __init__(
        self,
        voice: ContinuousVoice,
        brain,
        *,
        printer: Callable[[str], None] = print,
        tts: TTSSpeaker | None = None,
        ack: str = "",
        stop_ack: str = "",
        idle_exit_s: float = _IDLE_EXIT_S,
        poll_s: float = 0.5,
        quiet_s: float = 1.5,
        now: Callable[[], float] = time.monotonic,
    ):
        self.voice = voice
        self.brain = brain
        self.print = printer
        self.tts = tts
        self.ack = ack
        self.stop_ack = stop_ack
        self.idle_exit_s = idle_exit_s
        self.poll_s = poll_s
        self.quiet_s = quiet_s  # a queued reply waits for this much silence
        self.now = now
        self.results: list = []
        self.barge_ins = 0
        self.exit_reason = ""
        self.holding = False  # speech is interrupting a task and we are still deciding what it means
        self._running: asyncio.Task | None = None
        self._pending: deque[tuple[str, object]] = deque()
        self._to_say: deque[str] = deque()
        self._speaking: asyncio.Task | None = None
        self._voice_interrupt = False
        self._said_mark = 0
        self._started_at = 0.0
        voice.on_speech_start = self._speech_started
        voice.on_barge_in = self._barged_in

    # ------------------------------------------------------------- callbacks
    def _speech_started(self) -> None:
        """Any speech cuts playback short (barge-in on audio)."""
        if self.tts is not None and self.tts.playing:
            self.voice.tts_active = False
            self.tts.stop()

    def _barged_in(self) -> None:
        self.barge_ins += 1
        self._to_say.clear()  # the rest of the old task's reply is stale
        if self._running is None:
            return
        # The soft interrupt: lines in flight are skipped and held input is
        # released, exactly as when the user types; the task itself is only
        # cancelled once we know what was said.
        self._voice_interrupt = True
        self.holding = True
        self.brain.interrupt("voice: the user started speaking")
        self.print("barge-in: the user is speaking, pausing the running task")

    def _resume(self) -> None:
        self.holding = False
        if self._voice_interrupt:
            self._voice_interrupt = False
            self.brain.interrupted.clear()

    # ---------------------------------------------------------------- speech
    def _say(self, text: str) -> None:
        if text and self.tts is not None:
            self._to_say.append(text)
            self._pump_speech()

    def _pump_speech(self) -> None:
        """Start the next queued reply once the user has been quiet a moment."""
        if self._speaking is not None or not self._to_say or self.tts is None:
            return
        if self.voice.since_speech() < self.quiet_s:
            return
        self.voice.tts_active = True
        self._speaking = asyncio.ensure_future(self.tts.speak(self._to_say.popleft()))
        self._speaking.add_done_callback(self._spoken)

    def _spoken(self, task) -> None:
        if task is self._speaking:
            self._speaking = None
            self.voice.tts_active = False
        if not task.cancelled() and task.exception() is not None:
            self.print(f"tts failed: {type(task.exception()).__name__}: {str(task.exception())[:200]}")
        self._pump_speech()

    async def _stop_speech(self) -> None:
        self._to_say.clear()
        if self.tts is not None:
            self.tts.stop()
        task, self._speaking = self._speaking, None
        if task is not None:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        self.voice.tts_active = False

    # ---------------------------------------------------------------- tasks
    def _start(self, text: str, intent) -> None:
        self.holding = False
        self.brain.interrupted.clear()
        self._voice_interrupt = False
        self._said_mark = len(self.brain.said)
        self.voice.busy = True
        self.print(f"task: {text}" + (f"  [instant: {intent.kind}]" if intent is not None else ""))
        coro = self.brain.run_instant(text, intent) if intent is not None else self.brain.run(text)
        self._running = asyncio.create_task(coro)

    async def _finish(self) -> None:
        task, self._running = self._running, None
        self.voice.busy = False
        result = None
        try:
            result = task.result()
        except asyncio.CancelledError:
            pass
        except Exception as exc:
            self.print(f"task failed: {type(exc).__name__}: {str(exc)[:300]}")
        if result is not None:
            self.results.append(result)
            line = f"result: {result.status} after {result.turns} turn(s), {result.commands} command(s)"
            if getattr(result, "summary", ""):
                line += f": {result.summary}"
            if getattr(result, "error", None):
                line += f" [{result.error}]"
            self.print(line)
        said = self.brain.said[self._said_mark:]
        self._said_mark = len(self.brain.said)
        for line in said:
            self._say(line)

    async def _cancel(self, reason: str) -> None:
        task = self._running
        if task is None:
            return
        if not self.brain.interrupted.is_set():
            self.brain.interrupt(reason)
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        await cancel_orphan_turns(self.brain)
        self._running = None
        self.holding = False
        self.voice.busy = False
        self._voice_interrupt = False
        self.print(f"cancelled the running task ({reason})")

    async def _handle(self, utt: Utterance | None) -> bool:
        """Act on one utterance. False ends the session."""
        if utt is None:  # the audio source ended
            self.exit_reason = self.exit_reason or "audio ended"
            if self._running is not None:
                self.print("audio ended: waiting for the running task")
                await asyncio.gather(self._running, return_exceptions=True)
                await self._finish()
            return False
        self.print(f"voice: {utt.text!r}" + ("" if utt.addressed else "  (not for me)"))
        if not utt.addressed:
            self._resume()
            return True
        self.brain.add_utterance(utt.text)
        if utt.is_command == STOP:
            self._pending.clear()
            if self._running is not None:
                await self._cancel("voice: stop")
                self._say(self.stop_ack)
            else:
                self.print("voice: stop (nothing was running)")
            return True
        if not utt.text:
            self.print("voice: just the wake word")
            self._say(self.ack)
            return True
        if self._running is not None:
            await self._cancel("voice: barge-in")
            self._say(self.ack)
        self._pending.append((utt.text, utt.intent))
        return True

    # ----------------------------------------------------------------- loop
    def _idle_expired(self, queue: asyncio.Queue) -> bool:
        if self.idle_exit_s <= 0 or not queue.empty():
            return False
        if self.voice.transcribing:
            return False  # words were said and are still being transcribed: not idle
        last = self.voice.last_voiced_at if self.voice.last_voiced_at is not None else self.voice.last_speech_at
        last = last if last is not None else self._started_at
        return self.now() - last >= self.idle_exit_s

    async def _read(self, queue: asyncio.Queue) -> None:
        try:
            async with aclosing(self.voice.events()) as events:
                async for utt in events:
                    queue.put_nowait(utt)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            self.exit_reason = f"audio input stopped: {type(exc).__name__}: {str(exc)[:200]}"
            self.print(self.exit_reason)
        queue.put_nowait(None)

    async def run(self) -> int:
        self._started_at = self.now()
        queue: asyncio.Queue = asyncio.Queue()
        reader = asyncio.create_task(self._read(queue))
        getter: asyncio.Task | None = None
        try:
            while True:
                if self.brain.killswitch.stopped:
                    self.exit_reason = self.exit_reason or f"kill switch ({self.brain.killswitch.reason or 'stopped'})"
                    break
                if self._running is None and self._pending:
                    text, intent = self._pending.popleft()
                    self._start(text, intent)
                self._pump_speech()
                if getter is None:
                    getter = asyncio.create_task(queue.get())
                live = {t for t in (self._running, self._speaking) if t is not None}
                waiters = {getter, reader} | live
                timeout = self.poll_s  # also while a task runs: notice the kill switch even if a task ignores it
                done, _ = await asyncio.wait(waiters, timeout=timeout, return_when=asyncio.FIRST_COMPLETED)
                if self._running is not None and self._running in done:
                    await self._finish()
                if getter in done:
                    utt, getter = getter.result(), None
                    if not await self._handle(utt):
                        break
                    continue
                if self._running is None and self._idle_expired(queue):
                    self.exit_reason = self.exit_reason or f"idle for {self.idle_exit_s:g} s without speech"
                    break
        finally:
            for t in (getter, reader):
                if t is not None:
                    t.cancel()
            await asyncio.gather(*(t for t in (getter, reader) if t is not None), return_exceptions=True)
            if self._running is not None:
                self._running.cancel()
                await asyncio.gather(self._running, return_exceptions=True)
                self._running = None
            await cancel_orphan_turns(self.brain)
            await self._stop_speech()
            self.voice.busy = self.voice.tts_active = False
            self.holding = False
            self.voice.stop()
        self.print(f"continuous session ended: {self.exit_reason}; {len(self.results)} task(s) run")
        if self.exit_reason.startswith(("idle", "audio ended")):
            return 0
        if self.exit_reason.startswith("audio input stopped"):
            return 2
        return 1
