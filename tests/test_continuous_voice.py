"""Hands-free continuous voice (audio/continuous.py) without a microphone:
frames are labelled "speech" or "silence" by their first byte and the VAD reads
that label through its injected energy callable, so segmentation and timing are
deterministic (sample time, no wall clock)."""
import asyncio
import array
import math
import sys
import time
import types

import pytest

from skywan import audio, cli
from skywan.audio import EnergyVAD, TTSSpeaker, classify, split_wake, stop_word
from skywan.audio.continuous import ContinuousSession, ContinuousVoice, cancel_orphan_turns
from skywan.brain.loop import RunResult
from skywan.config import Config
from skywan.safety.killswitch import KillSwitch

RATE = 16000
FRAME_MS = 30
FRAME = RATE * FRAME_MS // 1000 * 2  # bytes in one 30 ms frame


def frame(kind: str) -> bytes:
    return (b"\x01" + bytes(FRAME - 1)) if kind == "s" else bytes(FRAME)


def labeled_energy(pcm: bytes) -> float:
    return -20.0 if pcm[:1] == b"\x01" else -80.0


def vad() -> EnergyVAD:
    return EnergyVAD(rate=RATE, energy=labeled_energy, hangover_ms=800)


async def frames(spec: str):
    """'.' = silence frame, 's' = speech frame; a short pause per frame lets the
    session's tasks run like they would with a live microphone."""
    for ch in spec:
        yield frame(ch), RATE
        await asyncio.sleep(0.001)


def tone(seconds, amp=8000, freq=220):
    n = int(RATE * seconds)
    return array.array("h", (int(amp * math.sin(2 * math.pi * freq * i / RATE)) for i in range(n))).tobytes()


def silence(seconds):
    return b"\x00\x00" * int(RATE * seconds)


class ScriptedSTT:
    """Each final transcript is the next scripted text."""

    def __init__(self, *texts):
        self.texts = list(texts)
        self.calls = 0
        self.name = "scripted"

    async def transcribe(self, pcm, rate):
        self.calls += 1
        return self.texts.pop(0) if self.texts else ""


class FakeBrain:
    """What ContinuousSession needs: run/run_instant block on `gate` until the
    test releases them (or the kill switch stops them); interrupt() is the
    brain's soft interrupt."""

    def __init__(self):
        self.interrupted = asyncio.Event()
        self.killswitch = KillSwitch()
        self.said = []
        self.transcript = []
        self.task_from_partial = False
        self.user_idle = None
        self.gate = asyncio.Event()
        self.log = []
        self.started = []
        self.cancelled = []

    def interrupt(self, reason="user input"):
        self.log.append(("interrupt", reason))
        self.interrupted.set()

    def add_utterance(self, text):
        self.transcript.append(text)

    async def run(self, text):
        self.started.append(text)
        self.log.append(("start", text))
        try:
            while not self.gate.is_set() and not self.killswitch.stopped:
                await asyncio.sleep(0.005)
        except asyncio.CancelledError:
            self.cancelled.append(text)
            self.log.append(("cancel", text))
            raise
        return RunResult("stopped" if self.killswitch.stopped else "done", summary=f"did {text}")

    async def run_instant(self, text, intent, pointer=None):
        self.log.append(("instant", intent.kind))
        return await self.run(text)


class FakeTTS:
    """speak() blocks until stop() cuts it; `cut` lists the replies that were
    interrupted."""

    def __init__(self):
        self.playing = False
        self.stops = 0
        self.spoken = []
        self.cut = []
        self._wait = None

    async def speak(self, text):
        self.spoken.append(text)
        self._wait = asyncio.get_running_loop().create_future()
        self.playing = True
        try:
            await self._wait
        finally:
            self.playing = False

    def stop(self):
        if self._wait is not None and not self._wait.done():
            self.stops += 1
            self.cut.append(self.spoken[-1])
            self._wait.set_result(None)


async def until(pred, timeout=5.0):
    deadline = time.monotonic() + timeout
    while not pred():
        assert time.monotonic() < deadline, "condition not reached in time"
        await asyncio.sleep(0.005)


async def collect(spec, stt, **kw):
    voice = ContinuousVoice(frames(spec), stt, vad=vad(), **kw)
    return [utt async for utt in voice.events()], voice


# ------------------------------------------------------------------ VAD
def test_vad_takes_an_injected_energy_callable_and_times_the_end_of_speech():
    v = vad()
    events = []
    for ch in "." * 5 + "s" * 10 + "." * 40:
        events += v.feed(frame(ch))
    start, end = events[0], events[-1]
    assert (start.kind, end.kind) == ("start", "end")
    assert start.t == pytest.approx(8 * FRAME_MS / 1000)  # 90 ms of speech: frames 5, 6, 7
    last_speech_t = 15 * FRAME_MS / 1000
    assert end.t - last_speech_t == pytest.approx(0.8, abs=FRAME_MS / 1000)  # the hangover


def test_end_of_speech_silence_splits_utterances():
    asyncio.run(_utterances("." * 20, 1))  # 0.6 s of silence: same utterance
    asyncio.run(_utterances("." * 40, 2))  # 1.2 s of silence: two


async def _utterances(gap, expected):
    utts, voice = await collect("s" * 10 + gap + "s" * 10 + "." * 40, ScriptedSTT("first one", "second one"))
    assert len(utts) == expected
    assert [u.text for u in utts][:2] == ["first one", "second one"][:expected]
    assert voice.counts["utterances"] == expected
    assert all(u.addressed and u.is_command is None for u in utts)


def test_partials_are_reported_while_the_user_speaks():
    class GrowingSTT:
        name = "growing"

        async def transcribe(self, pcm, rate):
            return f"{len(pcm) // 2 / rate:.2f} seconds"

    seen = []
    asyncio.run(_partials(seen, GrowingSTT()))


async def _partials(seen, stt):
    voice = ContinuousVoice(frames("s" * 20 + "." * 40), stt, vad=vad(), partial_every_s=0.1, on_partial=seen.append)
    utts = [u async for u in voice.events()]
    assert len(utts) == 1 and utts[0].text.endswith("seconds")
    assert len(seen) >= 2 and seen == sorted(seen, key=lambda s: float(s.split()[0]))  # one partial per 100 ms


# --------------------------------------------------------------- classify
@pytest.mark.parametrize(
    "text, wake, rest, addressed",
    [
        ("skywan open Safari", "skywan", "open Safari", True),
        ("Hey, Skywan, open Safari please", "skywan", "open Safari please", True),
        ("open Safari", "skywan", "open Safari", False),
        ("skywander open Safari", "skywan", "skywander open Safari", False),
        ("skywan", "skywan", "", True),
        ("open Safari skywan", "skywan", "open Safari", True),
        ("小旺，打开 Safari", "小旺", "打开 Safari", True),
        ("打开 Safari", "小旺", "打开 Safari", False),
        ("open Safari", None, "open Safari", True),
    ],
)
def test_wake_word_decides_what_is_addressed(text, wake, rest, addressed):
    assert split_wake(text, wake) == (rest, addressed)
    utt = classify(text, wake=wake)
    assert utt.addressed is addressed and utt.text == rest
    assert utt.is_command is None or addressed  # never a command when it is not for us


@pytest.mark.parametrize(
    "text, kind", [("向下滚动", "scroll"), ("scroll down", "scroll"), ("open Safari", "open"), ("按回车", "press")]
)
def test_instant_commands_are_detected_without_the_model(text, kind):
    utt = classify(text, wake=None)
    assert (utt.addressed, utt.is_command, utt.intent.kind) == (True, kind, kind)
    assert classify("open the settings and turn on dark mode", wake=None).is_command is None


@pytest.mark.parametrize("text", ["停", "stop", "wait", "等一下", "Hold on, please.", "停止。", "never mind"])
def test_stop_words(text):
    assert stop_word(text)
    utt = classify(text, wake=None)
    assert (utt.addressed, utt.is_command) == (True, "stop")


@pytest.mark.parametrize(
    "text", ["wait for the download to finish", "stop at the post office", "waiter open", "停下来之前先保存一下"]
)
def test_phrases_that_only_start_like_a_stop_word_are_tasks(text):
    assert not stop_word(text)
    assert classify(text, wake=None).is_command is None


# --------------------------------------------------------------- session
def test_barge_in_interrupts_then_cancels_the_task_and_queues_the_next():
    asyncio.run(_barge_in())


async def _barge_in():
    brain = FakeBrain()
    stt = ScriptedSTT("first task", "second task")
    lines = []
    session = ContinuousSession(
        ContinuousVoice(frames("s" * 10 + "." * 40 + "s" * 10 + "." * 40), stt, vad=vad()),
        brain, printer=lines.append, idle_exit_s=30,
    )
    run = asyncio.create_task(session.run())
    try:
        await until(lambda: brain.started == ["first task", "second task"])
    finally:
        brain.gate.set()
    assert await asyncio.wait_for(run, 5) == 0
    assert brain.cancelled == ["first task"]
    kinds = [k for k, _ in brain.log]
    assert kinds.index("interrupt") < kinds.index("cancel")  # soft interrupt before the cancel
    assert ("interrupt", "voice: the user started speaking") in brain.log
    assert session.barge_ins == 1
    assert any("barge-in" in line for line in lines) and any("cancelled the running task" in line for line in lines)
    assert brain.transcript == ["first task", "second task"]
    assert [r.summary for r in session.results] == ["did second task"]


def test_stop_word_cancels_the_task_and_queues_nothing():
    asyncio.run(_stop_word())


async def _stop_word():
    brain = FakeBrain()
    stt = ScriptedSTT("keep scrolling", "停")
    session = ContinuousSession(
        ContinuousVoice(frames("s" * 10 + "." * 40 + "s" * 10 + "." * 40), stt, vad=vad()),
        brain, printer=lambda _l: None, idle_exit_s=30,
    )
    assert await asyncio.wait_for(session.run(), 5) == 0
    assert brain.started == ["keep scrolling"] and brain.cancelled == ["keep scrolling"]
    assert brain.transcript == ["keep scrolling", "停"]
    assert session.results == []


def test_speech_that_is_not_for_us_resumes_the_task():
    asyncio.run(_not_for_us())


async def _not_for_us():
    brain = FakeBrain()
    stt = ScriptedSTT("skywan do the thing", "so I told him, whatever")
    session = ContinuousSession(
        ContinuousVoice(frames("s" * 10 + "." * 40 + "s" * 10 + "." * 40), stt, vad=vad(), wake="skywan"),
        brain, printer=lambda _l: None, idle_exit_s=30,
    )
    run = asyncio.create_task(session.run())
    try:
        # Speech paused the task (soft interrupt); once the transcript shows it
        # was background talk the task resumes and the transcript is not user context.
        await until(lambda: ("interrupt", "voice: the user started speaking") in brain.log
                    and not brain.interrupted.is_set())
    finally:
        brain.gate.set()
    assert await asyncio.wait_for(run, 5) == 0
    assert brain.started == ["do the thing"] and brain.cancelled == []
    assert brain.transcript == ["do the thing"]


def test_instant_commands_run_without_the_model():
    asyncio.run(_instant())


async def _instant():
    brain = FakeBrain()
    brain.gate.set()
    stt = ScriptedSTT("向下滚动", "open Safari", "写一封邮件给 Anna")
    session = ContinuousSession(ContinuousVoice(frames(("s" * 10 + "." * 40) * 3), stt, vad=vad()),
                                brain, printer=lambda _l: None, idle_exit_s=30)
    assert await asyncio.wait_for(session.run(), 5) == 0
    assert [k for k, _ in brain.log] == ["instant", "start", "instant", "start", "start"]
    assert brain.started == ["向下滚动", "open Safari", "写一封邮件给 Anna"]


def test_idle_exit_ends_the_session_when_nothing_is_said():
    asyncio.run(_idle_exit())


async def _idle_exit():
    async def room_noise():
        while True:
            yield bytes(FRAME), RATE
            await asyncio.sleep(0.01)

    brain = FakeBrain()
    session = ContinuousSession(ContinuousVoice(room_noise(), ScriptedSTT()), brain, printer=lambda _l: None,
                                idle_exit_s=0.2, poll_s=0.05)
    t0 = time.monotonic()
    assert await asyncio.wait_for(session.run(), 5) == 0
    assert time.monotonic() - t0 >= 0.2
    assert session.exit_reason.startswith("idle") and brain.started == []


def test_speech_during_playback_stops_the_tts_and_echo_is_not_mistaken_for_the_user():
    asyncio.run(_tts_barge_in(echo=False))
    asyncio.run(_tts_barge_in(echo=True))


async def _tts_barge_in(echo):
    class TalkativeBrain(FakeBrain):
        async def run(self, text):
            self.started.append(text)
            self.said.append(f"done {text}")
            return RunResult("done", summary=text)

    brain = TalkativeBrain()
    stt = ScriptedSTT("first task", "next please")
    tts = FakeTTS()
    blip = "s" * 3 if echo else "s" * 12  # 90 ms (our own echo) vs 360 ms (a person)
    session = ContinuousSession(ContinuousVoice(frames("s" * 10 + "." * 40 + blip + "." * 40), stt, vad=vad()),
                                brain, printer=lambda _l: None, tts=tts, idle_exit_s=30, quiet_s=0)
    assert await asyncio.wait_for(session.run(), 5) == 0
    assert tts.spoken[0] == "done first task" and tts.cut[:1] == ["done first task"]  # playback was cut
    if echo:
        assert brain.started == ["first task"] and session.voice.counts["dropped_echo"] == 1
    else:
        assert brain.started == ["first task", "next please"] and session.voice.counts["dropped_echo"] == 0


def test_kill_switch_ends_the_session_and_cancels_the_task():
    asyncio.run(_kill_switch())


async def _kill_switch():
    brain = FakeBrain()
    session = ContinuousSession(ContinuousVoice(frames("s" * 10 + "." * 200), ScriptedSTT("long task"), vad=vad()),
                                brain, printer=lambda _l: None, idle_exit_s=30, poll_s=0.05)
    run = asyncio.create_task(session.run())
    await until(lambda: brain.started == ["long task"])
    brain.killswitch.trigger("Esc pressed twice")
    assert await asyncio.wait_for(run, 5) == 1
    assert brain.started == ["long task"]
    assert session.exit_reason.startswith("kill switch")


def test_cancel_orphan_turns_only_touches_that_brain():
    asyncio.run(_orphans())


async def _orphans():
    class BrainLike:
        def __init__(self):
            self.cancelled = asyncio.Event()

        async def _turn(self, n):
            try:
                await asyncio.Event().wait()
            except asyncio.CancelledError:
                self.cancelled.set()
                raise

    brain, other = BrainLike(), BrainLike()
    mine = asyncio.create_task(brain._turn(1))
    theirs = asyncio.create_task(other._turn(1))
    await asyncio.sleep(0.01)  # both turns are suspended at their await, like a live planner turn
    await cancel_orphan_turns(brain)
    assert brain.cancelled.is_set() and not other.cancelled.is_set()
    assert mine.cancelled() and not theirs.done()
    theirs.cancel()


def test_ttsspeaker_stop_kills_the_playback_process():
    asyncio.run(_tts_process())


async def _tts_process():
    speaker = TTSSpeaker([sys.executable, "-c", "import sys, time; sys.stdin.buffer.read(); time.sleep(30)"])
    task = asyncio.create_task(speaker.speak("hello"))
    await until(lambda: speaker.playing)
    await asyncio.sleep(0.1)
    speaker.stop()
    await asyncio.wait_for(task, 5)
    assert speaker.stopped == 1 and not speaker.playing and speaker.played == 1


# ------------------------------------------------------------------ CLI
def test_cli_parser_continuous_flags():
    args = cli.build_parser().parse_args(["run", "--voice", "--continuous", "--idle-exit", "30", "--wake", "skywan"])
    assert (args.continuous, args.idle_exit, args.wake, args.end_of_speech) == (True, 30.0, "skywan", 0.8)
    assert args.barge_ack == "" and args.no_tts is False and args.live is False
    plain = cli.build_parser().parse_args(["run", "--text", "x"])
    assert plain.continuous is False and plain.idle_exit == 120.0


def test_continuous_run_drives_the_brain_from_a_wav(tmp_path):
    audio.write_wav(tmp_path / "mic.wav", silence(0.3) + tone(1.0) + silence(1.0), RATE)
    brain = FakeBrain()
    brain.gate.set()
    cfg = Config()
    cfg.stt = "fake:open mail"
    cfg.partial_every_s = 10
    args = types.SimpleNamespace(voice_file=str(tmp_path / "mic.wav"), wake=None, end_of_speech=0.8, no_tts=True,
                                 barge_ack="", idle_exit=5)
    lines = []
    code = asyncio.run(asyncio.wait_for(cli._continuous_run(args, cfg, brain, lines.append), 10))
    assert code == 0 and brain.started == ["open mail"]
    assert [k for k, _ in brain.log] == ["instant", "start"]
    assert 0 <= brain.user_idle() < 60  # the voice-aware idle wrapper replaced None
    assert any("file " in line and "every utterance goes to the agent" in line for line in lines)
