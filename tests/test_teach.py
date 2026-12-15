"""`skywan teach`: record a lesson with no screen, mic or model; replay it
into the planner's first turn; the CLI; list and show."""
from __future__ import annotations

import array
import asyncio
import io
import json
import math
import sys

from PIL import Image, ImageDraw

from skywan import teach
from skywan.act.executor import Executor
from skywan.act.quartz import DryRunBackend
from skywan.audio import FakeSTT, read_wav
from skywan.brain import BrainConfig
from skywan.capture.ring import FrameRing
from skywan.cli import build_parser, main
from skywan.cli_ext import teach as teach_cli
from skywan.clock import SessionClock
from skywan.decide.fake import FakeDecider
from skywan.providers.fake import FakeProvider
from skywan.safety.gate import SafetyGate
from skywan.safety.killswitch import KillSwitch
from skywan.types import DisplayGeometry, Frame

DISPLAY = DisplayGeometry(1, 0, 0, 1512, 982, 2.0)
RATE = 16000


class FakeScreen:
    """Capture backend whose screen changes on every grab (or never)."""

    def __init__(self, w: int = 320, h: int = 200, still: bool = False):
        self.name = "fake-screen"
        self.size = (w, h)
        self.still = still
        self.grabs = 0

    def grab(self, display, max_edge):
        self.grabs += 1
        img = Image.new("RGB", self.size, (20, 30, 40))
        if not self.still:
            x = (self.grabs * 37) % (self.size[0] - 40)
            ImageDraw.Draw(img).rectangle([x, 10, x + 40, 60], fill=(230, 120, 40))
        return img


def tone(seconds, amp=8000, freq=220):
    n = int(RATE * seconds)
    return array.array("h", (int(amp * math.sin(2 * math.pi * freq * i / RATE)) for i in range(n))).tobytes()


async def fake_mic(seconds=0.3):
    """Chunks like mic_chunks(): (pcm, rate), 30 ms each."""
    pcm = tone(seconds)
    step = RATE * 30 // 1000 * 2
    for i in range(0, len(pcm), step):
        await asyncio.sleep(0.03)
        yield pcm[i : i + step], RATE


async def broken_mic():
    raise RuntimeError("live mic needs the voice extra")
    yield  # pragma: no cover


def write_lesson(root, n_frames=10, instructions=(), transcript=None, audio=False, created="2026-12-15T13:00:00+00:00") -> teach.Lesson:
    """A lesson directory made by hand, like a recording leaves behind."""
    d = root / "lesson"
    d.mkdir(parents=True, exist_ok=True)
    img = Image.new("RGB", (64, 48), (90, 120, 150))
    lesson = teach.Lesson(
        dir=d, created=created, display={"display_id": 1, "x": 0, "y": 0, "width_pt": 1512, "height_pt": 982, "scale": 2.0, "is_main": True},
        duration_s=n_frames * 0.5, stopped="max-seconds",
        instructions=[{"t": t, "text": text} for t, text in instructions],
        transcript=None if transcript is None else [{"t": t, "text": text} for t, text in transcript],
        audio=teach.AUDIO_FILE if audio else None,
    )
    for i in range(n_frames):
        name = f"frame_{i:03d}.jpg"
        img.save(d / name, "JPEG", quality=80)
        lesson.frames.append({"t": i * 0.5, "file": name, "changed": True})
    if audio:
        (d / teach.AUDIO_FILE).write_bytes(b"RIFF")
    lesson.save()
    return lesson


# ------------------------------------------------------------------ record
def test_record_writes_lesson_json_frames_and_stdin_instructions(tmp_path):
    screen = FakeScreen()
    out = tmp_path / "lesson"
    lines = io.StringIO("打开 Safari\n\n   \n按 cmd+t\n")
    progress = []
    lesson = asyncio.run(teach.record_lesson(
        out, display=DISPLAY, backend=screen, fps=40, max_seconds=0.3, instructions=["打开 Safari"],
        stdin=lines, progress=progress.append,
    ))
    data = json.loads((out / "lesson.json").read_text(encoding="utf-8"))
    assert data["version"] == teach.LESSON_VERSION and data["created"].endswith("+00:00")
    assert data["display"]["display_id"] == 1 and data["fps"] == 40 and data["max_edge"] == teach.DEFAULT_MAX_EDGE
    assert 2 <= len(data["frames"]) <= teach.MAX_FRAMES and 0.25 <= data["duration_s"] < 2
    assert data["stopped"] == "max-seconds" and data["audio"] is None and data["transcript"] is None
    assert data["warnings"] == []
    assert [f["file"] for f in data["frames"]] == [f"frame_{i:03d}.jpg" for i in range(len(data["frames"]))]
    ts = [f["t"] for f in data["frames"]]
    assert ts == sorted(ts) and all(f["changed"] for f in data["frames"])
    for f in data["frames"]:
        with Image.open(out / f["file"]) as img:
            assert img.format == "JPEG" and img.size == (320, 200)
    typed = data["instructions"]
    # --instructions is stamped t=0; stdin lines carry the time they were typed; blank lines are dropped.
    assert [i["text"] for i in typed] == ["打开 Safari", "打开 Safari", "按 cmd+t"]
    assert typed[0]["t"] == 0.0 and 0 <= typed[1]["t"] <= typed[2]["t"] <= 0.3
    assert any(p.startswith("frame 0:") for p in progress) and "instruction" in progress[0]
    # Lesson.load reads back the same thing.
    loaded = teach.Lesson.load(out)
    assert loaded == lesson


def test_record_keeps_only_changed_frames_and_stops_at_the_budget(tmp_path):
    still = asyncio.run(teach.record_lesson(tmp_path / "still", display=DISPLAY, backend=FakeScreen(still=True), fps=40, max_seconds=0.25))
    assert len(still.frames) == 1 and still.frames[0]["changed"] and still.stopped == "max-seconds"
    moving = asyncio.run(teach.record_lesson(tmp_path / "moving", display=DISPLAY, backend=FakeScreen(), fps=60, max_seconds=5, max_frames=3))
    assert moving.stopped == "max-frames" and len(moving.frames) == 3
    assert [f["file"] for f in moving.frames] == ["frame_000.jpg", "frame_001.jpg", "frame_002.jpg"]
    assert len(list((tmp_path / "moving").glob("frame_*.jpg"))) == 3 and moving.duration_s < 2


def test_record_microphone_transcript_and_a_missing_mic(tmp_path):
    out = tmp_path / "mic"
    lesson = asyncio.run(teach.record_lesson(
        out, display=DISPLAY, backend=FakeScreen(), fps=40, max_seconds=0.25, mic=fake_mic(), stt=FakeSTT("打开下载文件夹"),
    ))
    assert lesson.audio == teach.AUDIO_FILE and lesson.transcript == [{"t": 0.0, "text": "打开下载文件夹"}]
    pcm, rate = read_wav(out / teach.AUDIO_FILE)
    assert rate == RATE and len(pcm) > 0
    data = json.loads((out / "lesson.json").read_text(encoding="utf-8"))
    assert data["audio"] == "audio.wav" and data["transcript"] == [{"t": 0.0, "text": "打开下载文件夹"}]

    silent = asyncio.run(teach.record_lesson(tmp_path / "none", display=DISPLAY, backend=FakeScreen(), max_seconds=0.1, mic=broken_mic()))
    assert silent.audio is None and silent.transcript is None
    assert silent.warnings and "microphone unavailable" in silent.warnings[0] and "RuntimeError" in silent.warnings[0]


def test_record_stopped_by_an_event_or_ctrl_c_keeps_the_lesson(tmp_path):
    async def go():
        stop = asyncio.Event()
        task = asyncio.create_task(teach.record_lesson(tmp_path / "a", display=DISPLAY, backend=FakeScreen(), fps=40, stop_event=stop))
        await asyncio.sleep(0.15)
        stop.set()
        return await task

    lesson = asyncio.run(go())
    assert lesson.stopped == "stopped" and lesson.frames and lesson.duration_s < 1

    async def interrupted():
        task = asyncio.create_task(teach.record_lesson(tmp_path / "b", display=DISPLAY, backend=FakeScreen(), fps=40, max_seconds=30))
        await asyncio.sleep(0.15)
        task.cancel()
        return await task  # the recorder finishes the lesson instead of dropping it

    lesson = asyncio.run(interrupted())
    assert lesson.stopped == "ctrl-c" and lesson.frames and (tmp_path / "b" / "lesson.json").is_file()


# ------------------------------------------------------- selection / text
def test_key_frames_stay_within_budget_and_sit_on_instruction_times(tmp_path):
    lesson = write_lesson(tmp_path, n_frames=20, instructions=[(3.0, "打开 Safari"), (7.0, "按 cmd+t"), (99.0, "after the end")])
    files = [f["file"] for f in lesson.frames]
    assert teach.key_frames(lesson, 50) == lesson.frames  # everything fits
    assert teach.key_frames(lesson, 0) == []
    chosen = teach.key_frames(lesson, 5)
    assert len(chosen) == 5 and chosen == sorted(chosen, key=lambda f: f["t"])
    picks = [f["file"] for f in chosen]
    # The screen as it was when each step was typed, the first and the last frame, then evenly spaced.
    assert picks[0] == files[0] and picks[-1] == files[-1]
    assert files[6] in picks and files[14] in picks and files[19] in picks  # t=3.0 -> frame 6, t=7.0 -> frame 14, t=99 -> last
    # A budget smaller than the number of instructions thins them evenly.
    tiny = teach.key_frames(lesson, 2)
    assert len(tiny) == 2
    frames = teach.load_frames(lesson, chosen)
    assert [(f.width, f.height) for f in frames] == [(64, 48)] * 5 and all(f.jpeg[:2] == b"\xff\xd8" for f in frames)
    assert frames[1].meta["lesson_frame"] == picks[1] and "t=" in frames[1].label


def test_task_text_merges_instructions_and_transcript_in_order(tmp_path):
    lesson = write_lesson(tmp_path, n_frames=3, instructions=[(0.0, "打开 Safari"), (2.5, "按 cmd+t")], transcript=[(0.0, "打开下载文件夹")], audio=True)
    text = teach.task_text(lesson)
    lines = text.splitlines()
    assert lines[0] == teach.TASK_PREAMBLE and "Steps in order" in lines[1]
    assert lines[2:] == ["  t=0.0  打开 Safari", "  t=0.0  said: 打开下载文件夹", "  t=2.5  按 cmd+t"]
    assert teach.task_text(write_lesson(tmp_path / "b", n_frames=1)).splitlines()[-1] == "The user typed no steps: follow the recorded frames."
    summary = teach.format_lesson(lesson, 2)
    assert "2 of 2 for replay" in summary and "frame_000.jpg  t=0.0s" in summary and "按 cmd+t" in summary
    assert "audio: audio.wav" in summary and "stopped by max-seconds" in summary


def test_lesson_load_rejects_missing_or_foreign_lessons(tmp_path):
    (tmp_path / "empty").mkdir()
    (tmp_path / "v9").mkdir()
    (tmp_path / "v9" / "lesson.json").write_text(json.dumps({"version": 9, "frames": []}), encoding="utf-8")
    (tmp_path / "junk").mkdir()
    (tmp_path / "junk" / "lesson.json").write_text("[1, 2]", encoding="utf-8")
    good = write_lesson(tmp_path)
    assert [l.dir.name for l in teach.list_lessons(tmp_path)] == ["lesson"]
    for bad in (tmp_path / "empty", tmp_path / "v9", tmp_path / "junk", tmp_path / "nowhere"):
        try:
            teach.Lesson.load(bad)
        except teach.LessonError as exc:
            assert bad.name in str(exc)
        else:
            raise AssertionError(f"{bad} loaded")
    assert teach.Lesson.load(good.path).dir == good.dir


# ----------------------------------------------------------------- replay
def make_brain(provider, images, **cfg):
    clock = SessionClock()
    ring = FrameRing()
    ring.push(Frame(b"\xff\xd8jpeg", 1280, 831, clock.now(), display=DISPLAY))
    ks = KillSwitch()
    decider = FakeDecider({"risk": 0, "step_done": 0.9})
    brain = teach.LessonBrain(
        provider=provider, decider=decider, ring=ring, executor=Executor(DryRunBackend(), clock, ks),
        gate=SafetyGate(decider), clock=clock, killswitch=ks, config=BrainConfig(**{"max_turns": 3, **cfg}),
        printer=lambda msg: None, lesson_images=images,
    )
    return brain, provider, decider


def test_replay_attaches_key_frames_to_the_first_planner_turn_only(tmp_path):
    lesson = write_lesson(tmp_path, n_frames=12, instructions=[(0.5, "打开 Safari"), (2.5, "按 cmd+t")])
    entries = teach.key_frames(lesson, 4)
    images = teach.load_frames(lesson, entries)
    provider = FakeProvider(script=["click 10 10\n", 'done "opened Safari"\n'], chunk=5)
    brain, provider, _ = make_brain(provider, images)
    result = asyncio.run(brain.run(teach.task_text(lesson)))
    assert result.status == "done" and result.turns == 2
    # Turn 1: the current screenshot, then the lesson frames after it (that is what Brain.extra_images does).
    assert provider.calls[0]["images"] == 1 + len(images) == 5
    ctx1 = provider.calls[0]["messages"][1].content
    assert teach.CONTEXT_HINT in ctx1 and "打开 Safari" in ctx1 and "按 cmd+t" in ctx1 and teach.TASK_PREAMBLE in ctx1
    assert brain.extra_images == []  # consumed by the first turn
    # Turn 2: a normal turn, no lesson images and no hint.
    assert provider.calls[1]["images"] == 1
    assert teach.CONTEXT_HINT not in provider.calls[1]["messages"][1].content
    assert teach.CONTEXT_HINT not in brain.hints


# -------------------------------------------------------------------- CLI
def test_cli_parser():
    p = build_parser()
    a = p.parse_args(["teach", "record", "--instructions", "打开 Safari", "--instructions", "按 cmd+t", "--mic", "--no-stdin"])
    assert a.func is teach_cli.cmd_record and a.instructions == ["打开 Safari", "按 cmd+t"] and a.mic and a.no_stdin
    assert a.fps == 2 and a.max_seconds == 120 and a.max_frames == 60 and a.stt is None and a.out is None
    assert a.capture_backend == "auto" and a.display is None
    a = p.parse_args(["teach", "record", "--stt", "whisper:small"])
    assert a.stt == "whisper:small" and not a.mic
    a = p.parse_args(["teach", "replay", "L", "--run", "--provider", "glm:glm-5.4", "--decider", "structured:glm:glm-5.4",
                      "--max-frames", "3", "--display", "2"])
    assert a.func is teach_cli.cmd_replay and a.run and a.dry_run and not a.live and a.max_frames == 3 and a.dir == "L"
    assert a.provider == "glm:glm-5.4" and a.decider == "structured:glm:glm-5.4" and a.display == 2
    a = p.parse_args(["teach", "replay", "L", "--live"])
    assert a.live and not a.run  # like `skywan run`: --live is what turns dry-run off
    assert p.parse_args(["teach", "list", "--out", "/x"]).func is teach_cli.cmd_list
    assert p.parse_args(["teach", "show", "/x"]).func is teach_cli.cmd_show
    assert p.parse_args(["teach", "list"]).out is None


def test_cli_record_list_show_and_replay_run_without_a_screen(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(teach, "open_capture", lambda display=0, prefer="auto", exclude=None: (DISPLAY, FakeScreen()))
    monkeypatch.setattr(teach, "mic_source", lambda rate=16000: fake_mic())
    monkeypatch.setattr(sys, "stdin", io.StringIO("按 cmd+t\n"))  # typed while recording
    lesson_dir = tmp_path / "lessons" / "one"

    def stt(spec, cfg):
        assert spec == teach.DEFAULT_STT
        return FakeSTT("打开下载文件夹")

    from skywan.audio import stt as stt_mod

    monkeypatch.setattr(stt_mod, "make_stt", stt)
    code = main(["teach", "record", "--out", str(lesson_dir), "--instructions", "打开 Safari", "--mic", "--fps", "40",
                 "--max-seconds", "0.3"])
    out = capsys.readouterr().out
    assert code == 0 and "recording display 1" in out and "instruction t=0.00s: 打开 Safari" in out
    assert "stopped by max-seconds" in out and "打开下载文件夹" in out and "task text:" in out
    lesson = teach.Lesson.load(lesson_dir)
    assert [i["text"] for i in lesson.instructions] == ["打开 Safari", "按 cmd+t"] and lesson.transcript

    assert main(["teach", "list", "--out", str(tmp_path / "lessons")]) == 0
    listed = capsys.readouterr().out
    assert "one" in listed and "打开 Safari" in listed and "audio" in listed
    assert main(["teach", "show", str(lesson_dir)]) == 0
    assert "按 cmd+t" in capsys.readouterr().out
    assert main(["teach", "list", "--out", str(tmp_path / "nothing")]) == 0
    assert "no lessons in" in capsys.readouterr().out

    # replay without --run prints the summary; with --run the fake model plans from the lesson frames, dry-run.
    assert main(["teach", "replay", str(lesson_dir), "--max-frames", "2"]) == 0
    preview = capsys.readouterr().out
    assert "2 of 2 for replay" in preview and "Steps in order" in preview
    code = main(["teach", "replay", str(lesson_dir), "--run", "--provider", "fake:lesson", "--decider", "local", "--no-tap",
                 "--runs-dir", str(tmp_path / "runs"), "--max-frames", "2", "--max-turns", "2"])
    out = capsys.readouterr().out
    assert code == 0 and "teach replay | mode=dry-run" in out and "2 attached after the first screenshot" in out
    assert "result:" in out and "opened Safari (scripted)" in out and "log: " in out
    assert list((tmp_path / "runs").glob("*.jsonl"))


def test_cli_record_refuses_stt_without_mic_and_reports_a_missing_lesson(tmp_path, capsys):
    try:
        main(["teach", "record", "--stt", "whisper:small"])
    except SystemExit as exc:
        assert "--mic" in str(exc.code)
    else:
        raise AssertionError("--stt without --mic was accepted")
    assert main(["teach", "show", str(tmp_path / "nowhere")]) == 2
    assert "no lesson at" in capsys.readouterr().err
    assert main(["teach", "replay", str(tmp_path / "nowhere"), "--run"]) == 2
