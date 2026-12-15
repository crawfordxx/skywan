"""Teach: record a task once (frames, typed instructions, optional audio), then
replay it as a lesson the planner sees on its first turn.

Skydive's "movie instructions": the user records a short clip of doing
something on screen and types what they are doing while doing it. Later,
`teach replay --run` sends the typed steps and the transcript as the task
text and attaches the key frames to the planner's first turn, so the agent
does the task on the current screen.

A lesson is a directory:

    lesson.json          the schema below
    frame_000.jpg ...    change-gated frames, in order
    audio.wav            optional microphone recording (16-bit mono PCM)

    {version, created, display, fps, max_edge, duration_s, stopped, warnings,
     frames: [{t, file, changed}], audio: file|null,
     transcript: [{t, text}]|null, instructions: [{t, text}]}

`t` is seconds from the start of the recording. `transcript` is null when no
audio was recorded. Nothing leaves the Mac at record time; replay sends the
frames to the model the user picks.
"""
from __future__ import annotations

import asyncio
import json
import sys
import threading
import time
from contextlib import aclosing
from dataclasses import asdict, dataclass, field, fields
from datetime import datetime, timezone
from io import BytesIO
from pathlib import Path
from typing import AsyncIterator, Callable, Sequence, TextIO

from PIL import Image

from .audio.sources import write_wav
from .brain import Brain
from .capture.backends import make_backend
from .capture.capturer import Capturer
from .capture.displays import pick_display
from .capture.gate import ChangeGate
from .capture.ring import FrameRing
from .clock import SessionClock
from .types import DisplayGeometry, Frame

LESSON_VERSION = 1
LESSON_FILE = "lesson.json"
AUDIO_FILE = "audio.wav"
MAX_FRAMES = 60
DEFAULT_FPS = 2.0
DEFAULT_MAX_SECONDS = 120.0
DEFAULT_MAX_EDGE = 1280
DEFAULT_REPLAY_FRAMES = 8
DEFAULT_STT = "whisper:small"
DEFAULT_CHANGE_THRESHOLD = 1.5

CONTEXT_HINT = (
    "The images after the first screenshot are frames from a recording the user made of the task, "
    "in order, with their instructions; do the task now on the current screen."
)
TASK_PREAMBLE = (
    "Do the task the user recorded earlier: they performed the steps below on their own screen while "
    "typing what they were doing. Perform the same steps now, in the same order, on the current screen. "
    "The recording is only a reference for what to do; do not describe the recording."
)

Progress = Callable[[str], None]


class LessonError(ValueError):
    """A lesson directory is missing or unreadable."""


# ------------------------------------------------------------------- paths
def default_root(data_dir: str | Path | None = None) -> Path:
    """Lessons live under <data_dir>/teach (default ~/.skywan/teach)."""
    if data_dir is None:
        from .config import Config

        data_dir = Config().data_dir
    return Path(data_dir).expanduser() / "teach"


def new_lesson_dir(root: Path) -> Path:
    """<root>/<timestamp>, with -2, -3... when that second is taken."""
    stamp = time.strftime("%Y%m%d-%H%M%S")
    candidate = root / stamp
    n = 1
    while candidate.exists():
        n += 1
        candidate = root / f"{stamp}-{n}"
    return candidate


def open_capture(display_index: int = 0, prefer: str = "auto", exclude_bundle_ids=None):
    """(display, capture backend) for a recording or a replay run. One seam so
    tests can swap the screen."""
    display = pick_display(display_index)
    backend = make_backend(prefer, exclude_bundle_ids)
    return display, backend


def mic_source(rate: int = 16000):
    """The live microphone (needs the voice extra). The import error surfaces
    on the first chunk, so recording can continue without audio."""
    from .audio.sources import mic_chunks

    return mic_chunks(rate)


# ------------------------------------------------------------------ lesson
@dataclass
class Lesson:
    dir: Path
    version: int = LESSON_VERSION
    created: str = ""  # ISO 8601 UTC
    display: dict | None = None  # DisplayGeometry as a dict
    fps: float = DEFAULT_FPS
    max_edge: int = DEFAULT_MAX_EDGE
    duration_s: float = 0.0
    stopped: str = ""  # max-seconds | max-frames | ctrl-c | stopped
    warnings: list[str] = field(default_factory=list)
    frames: list[dict] = field(default_factory=list)  # [{t, file, changed}]
    audio: str | None = None  # file name or None
    transcript: list[dict] | None = None  # [{t, text}] or None (no audio)
    instructions: list[dict] = field(default_factory=list)  # [{t, text}]

    @property
    def path(self) -> Path:
        return self.dir / LESSON_FILE

    def to_dict(self) -> dict:
        d = asdict(self)
        d.pop("dir")
        return d

    def save(self) -> Path:
        self.dir.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(self.to_dict(), ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
        return self.path

    @classmethod
    def load(cls, path: str | Path) -> "Lesson":
        given = Path(path).expanduser()
        p = given / LESSON_FILE if given.is_dir() else given
        if not p.is_file():
            raise LessonError(f"no lesson at {given}: {LESSON_FILE} not found")
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise LessonError(f"cannot read {p}: {exc}") from None
        if not isinstance(data, dict) or not isinstance(data.get("frames"), list):
            raise LessonError(f"{p}: not a lesson (expected an object with a frames list)")
        version = data.get("version", 0)
        try:
            version = int(version)
        except (TypeError, ValueError):
            version = 0
        if version != LESSON_VERSION:
            raise LessonError(f"{p}: lesson version {version} is not supported (this Skywan reads version {LESSON_VERSION})")
        names = {f.name for f in fields(cls)} - {"dir"}
        kwargs = {k: v for k, v in data.items() if k in names}
        kwargs["instructions"] = _entries(kwargs.get("instructions"))
        kwargs["transcript"] = None if kwargs.get("transcript") is None else _entries(kwargs.get("transcript"))
        kwargs["frames"] = [
            {"t": _num(f.get("t")), "file": str(f.get("file", "")), "changed": bool(f.get("changed", True))}
            for f in kwargs.get("frames") or []
            if isinstance(f, dict) and f.get("file")
        ]
        return cls(dir=p.parent, **kwargs)

    def frame_path(self, entry: dict) -> Path:
        return self.dir / str(entry["file"])

    def timeline(self) -> list[tuple[float, str, str]]:
        """(t, kind, text) with kind "typed" | "said", in chronological order
        (typed first when both share a time)."""
        items = [(_num(i.get("t")), 0, "typed", str(i.get("text", ""))) for i in self.instructions]
        items += [(_num(s.get("t")), 1, "said", str(s.get("text", ""))) for s in self.transcript or []]
        items.sort(key=lambda x: (x[0], x[1]))
        return [(t, kind, text) for t, _, kind, text in items]

    def title(self) -> str:
        for i in self.instructions:
            if str(i.get("text", "")).strip():
                return str(i["text"]).strip()
        for s in self.transcript or []:
            if str(s.get("text", "")).strip():
                return str(s["text"]).strip()
        return "untitled lesson"


def _num(v) -> float:
    try:
        return float(v)
    except (TypeError, ValueError):
        return 0.0


def _entries(items) -> list[dict]:
    out = []
    for it in items or []:
        if isinstance(it, dict) and str(it.get("text", "")).strip():
            out.append({"t": _num(it.get("t")), "text": str(it["text"]).strip()})
    return out


def list_lessons(root: str | Path) -> list[Lesson]:
    """Every readable lesson directory under root, newest first."""
    root = Path(root).expanduser()
    if not root.is_dir():
        return []
    out = []
    for d in sorted(root.iterdir()):
        if d.is_dir() and (d / LESSON_FILE).is_file():
            try:
                out.append(Lesson.load(d))
            except LessonError:
                continue
    out.sort(key=lambda l: (l.created, l.dir.name), reverse=True)
    return out


# --------------------------------------------------------------- selection
def key_frames(lesson: Lesson, max_frames: int) -> list[dict]:
    """The lesson frames replay attaches: all of them when there are at most
    `max_frames`; otherwise the frame at or before each typed instruction
    (what the screen looked like when the user described the step), filled
    up evenly spaced to the budget with the first and last frames included."""
    frames = list(lesson.frames)
    n = len(frames)
    budget = min(int(max_frames), n)
    if budget <= 0:
        return []
    if n <= budget:
        return frames

    def at_or_before(t: float) -> int:
        idx = 0
        for i, f in enumerate(frames):
            if _num(f.get("t")) <= t + 1e-6:
                idx = i
            else:
                break
        return idx

    anchors = sorted({at_or_before(_num(i.get("t"))) for i in lesson.instructions})
    if len(anchors) > budget:
        step = (len(anchors) - 1) / (budget - 1) if budget > 1 else 0.0
        anchors = sorted({anchors[round(k * step)] for k in range(budget)})
    chosen = set(anchors)
    if budget > 1:
        even = [round(i * (n - 1) / (budget - 1)) for i in range(budget)]
        for i in [0, n - 1, *even]:
            if len(chosen) >= budget:
                break
            chosen.add(i)
    elif not chosen:
        chosen = {0}
    return [frames[i] for i in sorted(chosen)]


def load_frames(lesson: Lesson, entries: Sequence[dict]) -> list[Frame]:
    """Lesson JPEGs as Frame objects (what `Brain.extra_images` takes)."""
    display = None
    if isinstance(lesson.display, dict):
        try:
            display = DisplayGeometry(**{k: v for k, v in lesson.display.items() if k in DisplayGeometry.__dataclass_fields__})
        except TypeError:
            display = None
    out = []
    for e in entries:
        jpeg = lesson.frame_path(e).read_bytes()
        w, h = Image.open(BytesIO(jpeg)).size
        t = _num(e.get("t"))
        out.append(
            Frame(jpeg=jpeg, width=w, height=h, t=t, display=display, label=f"{e['file']} t={t:.1f}s",
                  meta={"lesson": str(lesson.dir), "lesson_frame": e["file"], "lesson_t": t})
        )
    return out


def task_text(lesson: Lesson) -> str:
    """The task replay sends: typed instructions and transcript, in order."""
    events = lesson.timeline()
    lines = [TASK_PREAMBLE]
    if events:
        lines.append("Steps in order (t = seconds into the recording; plain = typed by the user, said = heard by the microphone):")
        for t, kind, text in events:
            lines.append(f"  t={t:.1f}  {text}" if kind == "typed" else f"  t={t:.1f}  said: {text}")
    else:
        lines.append("The user typed no steps: follow the recorded frames.")
    return "\n".join(lines)


def format_lesson(lesson: Lesson, max_frames: int | None = None, *, task: bool = True) -> str:
    """Plain summary for `teach show` / `teach replay` (without --run)."""
    d = lesson.display or {}
    when = lesson.created or "unknown time"
    disp = (f"display {d.get('display_id')} ({_num(d.get('width_pt')):.0f}x{_num(d.get('height_pt')):.0f} pt "
            f"@{_num(d.get('scale')):g}x)") if d else "display unknown"
    lines = [f"lesson {lesson.dir}",
             f"created {when} | {disp} | {lesson.duration_s:.1f} s at {lesson.fps:g} fps, <= {lesson.max_edge} px "
             f"| stopped by {lesson.stopped or 'unknown'}"]
    n = len(lesson.frames)
    shown = lesson.frames if max_frames is None else key_frames(lesson, max_frames)
    what = f"{n} kept (change-gated)" + ("" if max_frames is None else f", {len(shown)} of {max_frames} for replay")
    if n > len(shown):
        what += f", showing {len(shown)}"
    lines.append(f"frames: {what}")
    lines.extend(f"  {e['file']}  t={_num(e.get('t')):.1f}s" + ("" if e.get("changed", True) else " (unchanged)") for e in shown)
    lines.append("audio: " + (lesson.audio or "none"))
    if lesson.transcript is None:
        lines.append("transcript: none (no audio)")
    elif not lesson.transcript:
        lines.append("transcript: (no speech recognized)")
    else:
        lines.append("transcript:")
        lines.extend(f"  t={_num(s.get('t')):.1f}s  {s.get('text', '')}" for s in lesson.transcript)
    lines.append(f"instructions ({len(lesson.instructions)}):")
    lines.extend(f"  t={_num(i.get('t')):.1f}s  {i.get('text', '')}" for i in lesson.instructions)
    for w in lesson.warnings:
        lines.append(f"warning: {w}")
    if task:
        lines.append("task text:")
        lines.extend("  " + ln for ln in task_text(lesson).splitlines())
    return "\n".join(lines)


# ------------------------------------------------------------------ record
def _pump_stdin(stream, q: asyncio.Queue, loop) -> None:
    """Daemon thread: every line of `stream` becomes an instruction; None = EOF."""

    def put(item) -> None:
        try:
            loop.call_soon_threadsafe(q.put_nowait, item)
        except RuntimeError:
            pass  # the loop closed: the recording already ended

    while True:
        try:
            raw = stream.readline()
        except Exception:
            put(None)
            return
        if not raw:
            put(None)
            return
        text = (raw.decode("utf-8", errors="replace") if isinstance(raw, (bytes, bytearray)) else str(raw)).strip()
        if text:
            put(text)


class LessonRecorder:
    """Records one lesson: the existing Capturer on a background thread, kept
    frames written to disk as they arrive, stdin lines and the microphone read
    from the event loop while it runs."""

    def __init__(
        self,
        out_dir: str | Path,
        *,
        display: DisplayGeometry,
        backend,
        clock: SessionClock | None = None,
        fps: float = DEFAULT_FPS,
        max_edge: int = DEFAULT_MAX_EDGE,
        jpeg_quality: int = 70,
        change_threshold: float = DEFAULT_CHANGE_THRESHOLD,
        max_frames: int = MAX_FRAMES,
    ):
        self.out_dir = Path(out_dir)
        self.clock = clock or SessionClock()
        self.display = display
        self.max_frames = max(1, int(max_frames))
        self.lesson = Lesson(
            dir=self.out_dir, created=datetime.now(timezone.utc).isoformat(timespec="seconds"),
            display=asdict(display), fps=float(fps), max_edge=int(max_edge),
        )
        self.progress: Progress | None = None
        self._lock = threading.Lock()
        self._full = asyncio.Event()
        self._loop: asyncio.AbstractEventLoop | None = None
        self.capturer = Capturer(
            backend, display, self.clock, FrameRing(self.max_frames), fps=fps, max_edge=max_edge, jpeg_quality=jpeg_quality,
            # Only changed frames: no heartbeat, so a still screen costs one frame.
            gate=ChangeGate(change_threshold, heartbeat_s=float("inf")), on_frame=self._on_frame,
        )

    def _on_frame(self, frame: Frame) -> None:  # capture thread
        with self._lock:
            n = len(self.lesson.frames)
            if n >= self.max_frames:
                return
            name = f"frame_{n:03d}.jpg"
            (self.out_dir / name).write_bytes(frame.jpeg)
            self.lesson.frames.append({"t": round(frame.t, 3), "file": name, "changed": bool(frame.changed)})
        self._say(f"frame {n}: t={frame.t:.2f}s {frame.width}x{frame.height}, {len(frame.jpeg) // 1024} KB"
                  + ("" if frame.changed else " (unchanged)"))
        if n + 1 >= self.max_frames and self._loop is not None:
            try:
                self._loop.call_soon_threadsafe(self._full.set)
            except RuntimeError:
                pass

    def _say(self, msg: str) -> None:
        if self.progress:
            self.progress(msg)

    def add_instruction(self, text: str, t: float | None = None) -> dict:
        entry = {"t": round(self.clock.now() if t is None else t, 3), "text": text.strip()}
        self.lesson.instructions.append(entry)
        self._say(f"instruction t={entry['t']:.2f}s: {entry['text']}")
        return entry

    async def _read_lines(self, q: asyncio.Queue) -> None:
        while True:
            text = await q.get()
            if text is None:
                self._say("stdin closed: no more instructions can be typed")
                return
            if text.strip():
                self.add_instruction(text)

    async def _drain(self, source, pcm: bytearray, rate: list[int]) -> None:
        try:
            async with aclosing(source):
                async for chunk, r in source:
                    pcm += chunk
                    rate[0] = r
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # no voice extra, no device, no permission
            self.lesson.warnings.append(f"microphone unavailable: {type(exc).__name__}: {exc}")

    async def record(
        self,
        *,
        max_seconds: float = DEFAULT_MAX_SECONDS,
        instructions: Sequence[str] = (),
        stdin: TextIO | None = None,
        mic: AsyncIterator | None = None,
        stt=None,
        stop_event: asyncio.Event | None = None,
    ) -> Lesson:
        self.out_dir.mkdir(parents=True, exist_ok=True)
        for stale in self.out_dir.glob("frame_*.jpg"):
            stale.unlink()
        (self.out_dir / AUDIO_FILE).unlink(missing_ok=True)
        for text in instructions:
            if str(text).strip():
                self.add_instruction(str(text), t=0.0)
        loop = asyncio.get_running_loop()
        self._loop = loop
        self.capturer.start()
        pcm, rate = bytearray(), [16000]
        mic_task = asyncio.create_task(self._drain(mic, pcm, rate)) if mic is not None else None
        line_task = None
        if stdin is not None:
            q: asyncio.Queue = asyncio.Queue()
            threading.Thread(target=_pump_stdin, args=(stdin, q, loop), name="skywan-teach-stdin", daemon=True).start()
            line_task = asyncio.create_task(self._read_lines(q))
        deadline = None if max_seconds <= 0 else loop.time() + float(max_seconds)
        reason = "max-seconds"
        ended = None
        try:
            while True:
                waits = [asyncio.create_task(self._full.wait())]
                if stop_event is not None:
                    waits.append(asyncio.create_task(stop_event.wait()))
                timeout = None if deadline is None else max(0.0, deadline - loop.time())
                try:
                    await asyncio.wait(waits, timeout=timeout, return_when=asyncio.FIRST_COMPLETED)
                finally:
                    for w in waits:
                        w.cancel()
                    await asyncio.gather(*waits, return_exceptions=True)
                if self._full.is_set():
                    reason = "max-frames"
                    break
                if stop_event is not None and stop_event.is_set():
                    reason = "stopped"
                    break
                if deadline is not None and loop.time() >= deadline:
                    break
        except (asyncio.CancelledError, KeyboardInterrupt):
            reason = "ctrl-c"  # Ctrl-C: keep what was recorded
        finally:
            ended = self.clock.now()  # before closing the mic stream and joining the capturer
            for t in (line_task, mic_task):
                if t is not None:
                    t.cancel()
            await asyncio.gather(*(t for t in (line_task, mic_task) if t is not None), return_exceptions=True)
            self.capturer.stop()
        self.lesson.stopped = reason
        self.lesson.duration_s = round(ended if ended is not None else self.clock.now(), 3)
        if mic is not None and not any(w.startswith("microphone unavailable") for w in self.lesson.warnings):
            if pcm:
                write_wav(self.out_dir / AUDIO_FILE, bytes(pcm), rate[0])
                self.lesson.audio = AUDIO_FILE
                self.lesson.transcript = []
                if stt is not None:
                    try:
                        text = await stt.transcribe(bytes(pcm), rate[0])
                    except Exception as exc:
                        self.lesson.warnings.append(f"transcription failed: {type(exc).__name__}: {exc}")
                        text = ""
                    if text and text.strip():
                        self.lesson.transcript = [{"t": 0.0, "text": text.strip()}]
            else:
                self.lesson.warnings.append("the microphone produced no audio")
        if not self.lesson.frames:
            self.lesson.warnings.append(
                "no frames captured" + (f": {self.capturer.last_error}" if self.capturer.last_error else ""))
        self.lesson.save()
        return self.lesson


async def record_lesson(
    out_dir: str | Path,
    *,
    display: DisplayGeometry,
    backend,
    clock: SessionClock | None = None,
    fps: float = DEFAULT_FPS,
    max_edge: int = DEFAULT_MAX_EDGE,
    jpeg_quality: int = 70,
    change_threshold: float = DEFAULT_CHANGE_THRESHOLD,
    max_frames: int = MAX_FRAMES,
    max_seconds: float = DEFAULT_MAX_SECONDS,
    instructions: Sequence[str] = (),
    stdin: TextIO | None = None,
    mic: AsyncIterator | None = None,
    stt=None,
    stop_event: asyncio.Event | None = None,
    progress: Progress | None = None,
) -> Lesson:
    recorder = LessonRecorder(
        out_dir, display=display, backend=backend, clock=clock, fps=fps, max_edge=max_edge, jpeg_quality=jpeg_quality,
        change_threshold=change_threshold, max_frames=max_frames,
    )
    recorder.progress = progress
    return await recorder.record(
        max_seconds=max_seconds, instructions=instructions, stdin=stdin, mic=mic, stt=stt, stop_event=stop_event
    )


# ------------------------------------------------------------------ replay
class LessonBrain(Brain):
    """The planner with a lesson: the key frames are attached after the current
    screenshot on the first turn only, with one context hint (also first turn
    only) that says what they are. Everything else is a normal brain run."""

    def __init__(self, *args, lesson_images: Sequence[Frame] = (), hint: str = CONTEXT_HINT, **kwargs):
        super().__init__(*args, **kwargs)
        self.lesson_images = list(lesson_images)
        self.lesson_hint = hint
        self.lesson_shown = False

    async def _turn(self, turn: int):
        added_hint = False
        if not self.lesson_shown:
            self.lesson_shown = True
            if self.lesson_images:
                self.extra_images = list(self.lesson_images) + list(self.extra_images)
                if self.lesson_hint:
                    self.hints.append(self.lesson_hint)
                    added_hint = True
        try:
            return await super()._turn(turn)
        finally:
            if added_hint:
                try:
                    self.hints.remove(self.lesson_hint)
                except ValueError:
                    pass


async def run_lesson(
    args, cfg, lesson: Lesson, *, max_frames: int = DEFAULT_REPLAY_FRAMES, printer=None
) -> int:
    """A normal brain run (`cli._run_async`, the same gates and monitor) on
    the lesson's task text with its key frames on the first planner turn."""
    from . import __version__
    from .act.backend import make_input_backend
    from .act.executor import Executor
    from .brain import BrainConfig, Printer, timing_table
    from .capture.displays import cursor_position
    from .capture.gate import ChangeGate
    from .capture.ring import FrameRing
    from .cli import _vendor_has_key
    from .clock import SessionClock
    from .decide import get_decider
    from .memory import Memory
    from .providers import get_provider
    from .providers._http import aclose_all
    from .safety import KillSwitch, SafetyGate, terminal_confirm
    from .tasks import TaskStore
    from .telemetry import Telemetry

    live = not cfg.dry_run
    clock = SessionClock()
    out = printer or Printer(clock)
    tele = Telemetry(cfg.runs_dir, clock)
    out(f"skywan {__version__} teach replay | mode={'LIVE' if live else 'dry-run (nothing is injected)'} | session {tele.session_id}")

    entries = key_frames(lesson, max_frames)
    images = load_frames(lesson, entries)
    task = task_text(lesson)
    out(f"lesson {lesson.dir}: {len(lesson.frames)} frames, {len(images)} attached after the first screenshot "
        f"({', '.join(e['file'] for e in entries) or 'none'}); {len(lesson.instructions)} typed, "
        f"transcript {'yes' if lesson.transcript else 'no'}")
    for n, line in enumerate(task.splitlines()):
        out(("task: " if n == 0 else "      ") + line)

    provider = get_provider(cfg.provider, cfg)
    decider_spec = cfg.decider
    if not _vendor_has_key(cfg, decider_spec):
        out(f"decider {decider_spec}: key missing, using offline 'local' decider")
        decider_spec = "local"
    decider = get_decider(decider_spec, cfg)
    out(f"provider={provider.name} decider={getattr(decider, 'name', decider_spec)}")
    tele.event("session", version=__version__, live=live, provider=provider.name, decider=decider_spec,
               teach=str(lesson.dir), lesson_frames=len(images),
               config={k: v for k, v in cfg.public_dict().items() if k not in {"key_envs", "base_urls"}})

    try:
        display, backend = open_capture(cfg.display, args.capture_backend, cfg.exclude_bundle_ids)
    except Exception as exc:
        out(f"capture unavailable: {exc}")
        tele.close()
        return 2
    ring = FrameRing(cfg.ring_size)
    capturer = Capturer(
        backend, display, clock, ring, fps=cfg.fps, max_edge=cfg.max_edge, jpeg_quality=cfg.jpeg_quality,
        gate=ChangeGate(cfg.change_threshold, cfg.heartbeat_s),
    )
    unit = "px" if sys.platform == "win32" else "pt"
    out(f"capture: {backend.name} display {display.display_id} {display.width_pt:.0f}x{display.height_pt:.0f} {unit} "
        f"@{display.scale:g}x, <= {cfg.max_edge} px, {cfg.fps:g} fps max, change-gated")
    capturer.start()

    killswitch = KillSwitch()
    exec_backend = make_input_backend(live)
    executor = Executor(exec_backend, clock, killswitch, live=live)
    gate = SafetyGate(decider, threshold=cfg.risk_threshold, timeout_s=cfg.risk_timeout_s, mode=cfg.risk_check,
                      confirm=terminal_confirm, live=live,
                      confirmations=cfg.confirmations and not getattr(args, "no_confirm", False))
    # The lesson gets its own task list: a task another session left active in
    # the shared store would otherwise be shown to the planner every turn and
    # could take over the run.
    tasks = TaskStore(":memory:", session=tele.session_id)
    from .act.ax import element_chain

    brain = LessonBrain(
        provider=provider, decider=decider, ring=ring, executor=executor, gate=gate, clock=clock,
        telemetry=tele, tasks=tasks, killswitch=killswitch, printer=out, cursor=cursor_position,
        ax_chain=None if sys.platform == "win32" else element_chain,
        config=BrainConfig(max_turns=cfg.max_turns, max_seconds=cfg.max_seconds, max_tokens=cfg.max_tokens,
                           frames_per_turn=cfg.frames_per_turn, app_response_timeout_s=cfg.app_response_timeout_s,
                           coordinate_space=cfg.coordinate_space,
                           dry_run=not live, show_events=not getattr(args, "quiet", False)),
        memory=Memory(cfg.data_dir, account=cfg.memory_account, max_words=cfg.memory_words) if cfg.memory_enabled else None,
        lesson_images=images,
    )

    monitor = None
    if not getattr(args, "no_tap", False):
        from .act.interrupt import UserInputMonitor

        loop = asyncio.get_running_loop()
        monitor = UserInputMonitor(
            killswitch,
            on_user_input=(lambda kind: loop.call_soon_threadsafe(brain.interrupt, f"user {kind}")) if live else None,
            on_kill=lambda: loop.call_soon_threadsafe(out, "KILL SWITCH: Esc x2, stopping"),
        ).start()
        brain.user_idle = monitor.idle_for
        if monitor.error:
            out(f"warning: {monitor.error}; Esc x2 and user-input interruption are OFF")
            if live:
                out("refusing --live without the input monitor")
                monitor.stop()
                tasks.close()
                tele.close()
                await aclose_all()
                capturer.stop()
                return 2
        else:
            out("input tap on: Esc twice within 1 s stops everything" + ("; your input pauses the agent" if live else ""))

    try:
        # Shown in the context's task list as a short title, not the whole multi-line task text.
        steps = " / ".join(text for _, _, text in lesson.timeline()) or "follow the recorded frames"
        tasks.add(f"Replay the recorded task: {steps[:120]}", activate=True)
        result = await brain.run(task)
    except KeyboardInterrupt:
        killswitch.trigger("Ctrl+C")
        raise
    finally:
        executor.release_all()
        capturer.stop()
        if monitor:
            monitor.stop()
        await aclose_all()

    if result.status == "unverified":
        out(f"result: unverified after {result.turns} turn(s), {result.commands} command(s); "
            f"model claimed: {result.summary}")
        out(f"  why: {result.error}")
    else:
        out(f"result: {result.status} after {result.turns} turn(s), {result.commands} command(s)"
            + (f": {result.summary}" if result.summary else "") + (f" [{result.error}]" if result.error else ""))
    print("\nPer-action clocks (ms): obs=observation net=transport inf=inference line=writing the line "
          "disp=dispatch app=app response fb=feedback")
    print(timing_table(result.timings))
    cs = capturer.stats
    print(f"\ncapture: {cs['grabs']} grabs, {cs['kept']} kept by change gate, last grab {cs['grab_ms']} ms, "
          f"encode {cs['encode_ms']} ms" + (f", errors {cs['errors']} ({capturer.last_error})" if cs["errors"] else ""))
    print(f"log: {tele.path}")
    tele.close()
    tasks.close()
    ok = {"done", "max_turns"} | ({"unverified"} if not live else set())  # dry-run cannot verify
    return 0 if result.status in ok else 1
