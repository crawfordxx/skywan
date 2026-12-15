"""`skywan teach record | replay | list | show`: movie instructions.

    skywan teach record [--out DIR] [--instructions TEXT]... [--fps 2] [--max-seconds 120]
                         [--max-frames 60] [--mic] [--stt whisper:small]
        Records the display under the cursor at low fps, keeping only changed
        frames (at most 60). Every line typed on stdin while recording (plus
        each --instructions TEXT, stamped t=0) becomes an instruction with the
        current time. --mic also records the microphone and transcribes it
        afterwards with local Whisper (no key). Ctrl-C or --max-seconds stops.
        Writes DIR/lesson.json and frame_000.jpg...
    skywan teach replay DIR [--run] [--provider ...] [--decider ...] [--dry-run|--live] [--max-frames 8]
        Prints the lesson (frames, instructions, transcript, the task text).
        With --run, a normal brain run on that task text with the key frames
        attached to the planner's first turn; dry-run unless --live (which
        asks for confirmation like `skywan run`).
    skywan teach list       lessons under ~/.skywan/teach/
    skywan teach show DIR   the summary
"""
from __future__ import annotations

import argparse
import asyncio
import sys
from pathlib import Path

from .. import teach
from ..config import Config, load_config, split_spec


def _config(args) -> Config:
    overrides = {k: getattr(args, k, None) for k in ("provider", "decider", "max_turns", "fps", "display", "stt", "runs_dir")}
    cfg = load_config(getattr(args, "config", None), overrides)
    if getattr(args, "exclude_app", None):
        cfg.exclude_bundle_ids = list(cfg.exclude_bundle_ids) + list(args.exclude_app)
    from ..cli import _apply_key_envs

    _apply_key_envs(cfg, getattr(args, "key_env", None))
    return cfg


def _lesson_dir(args, cfg: Config) -> Path:
    if getattr(args, "out", None):
        return Path(args.out).expanduser()
    return teach.new_lesson_dir(teach.default_root(cfg.data_dir))


def _print(lesson: teach.Lesson, max_frames: int | None = None, *, task: bool = True) -> None:
    print(teach.format_lesson(lesson, max_frames, task=task))


def cmd_record(args: argparse.Namespace) -> int:
    cfg = _config(args)
    if getattr(args, "stt", None) and not args.mic:
        raise SystemExit("--stt transcribes --mic audio; pass --mic too")
    stt = None
    if args.mic:
        from ..audio.stt import make_stt

        stt = make_stt(args.stt or teach.DEFAULT_STT, cfg)
    try:
        display, backend = teach.open_capture(cfg.display, args.capture_backend, cfg.exclude_bundle_ids)
    except Exception as exc:
        print(f"capture unavailable: {exc}", file=sys.stderr)
        return 2
    out_dir = _lesson_dir(args, cfg)
    unit = "px" if sys.platform == "win32" else "pt"
    print(f"recording display {display.display_id} ({display.width_pt:.0f}x{display.height_pt:.0f} {unit}) "
          f"with {backend.name} at {args.fps:g} fps, change-gated, <= {args.max_frames} frames"
          + (f", up to {args.max_seconds:g} s" if args.max_seconds > 0 else "")
          + (f" + microphone -> {stt.name}" if stt is not None else "")
          + f"\nlesson dir: {out_dir}")
    if not args.no_stdin:
        print("type what you are doing and press Enter: each line becomes an instruction. Ctrl-C stops.")
    stdin = None if args.no_stdin else sys.stdin
    holder: dict = {}

    async def go() -> None:
        holder["lesson"] = await teach.record_lesson(
            out_dir, display=display, backend=backend, fps=cfg.fps, max_edge=cfg.max_edge, jpeg_quality=cfg.jpeg_quality,
            change_threshold=cfg.change_threshold, max_frames=args.max_frames, max_seconds=args.max_seconds,
            instructions=args.instructions, stdin=stdin, mic=teach.mic_source() if args.mic else None, stt=stt,
            progress=lambda m: print(f"  {m}", flush=True),
        )

    try:
        asyncio.run(go())
    except KeyboardInterrupt:
        print("\nstopped (Ctrl+C)")
    lesson = holder.get("lesson")
    if lesson is None:
        print("no lesson written", file=sys.stderr)
        return 130
    print()
    _print(lesson)
    for w in lesson.warnings:
        print(f"warning: {w}", file=sys.stderr)
    return 0 if lesson.frames else 2


def cmd_replay(args: argparse.Namespace) -> int:
    cfg = _config(args)
    try:
        lesson = teach.Lesson.load(args.dir)
    except teach.LessonError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    _print(lesson, args.max_frames)
    if not args.run:
        return 0
    if not lesson.frames:
        print("error: the lesson has no frames to show the planner", file=sys.stderr)
        return 2
    if args.live:
        if split_spec(cfg.provider)[0] == "fake":
            print(f"refusing --live: {cfg.provider} is a scripted model that does not look at the screen, "
                  "so it runs in dry-run only. Pick a real model for --live.")
            return 2
        if sys.platform == "win32" and args.no_tap:
            print("Windows live input requires the Esc and user-input hooks. Remove --no-tap.")
            return 2
        cfg.dry_run = False
        if not args.yes_live:
            print("LIVE mode moves your mouse and types on this computer. Esc twice stops it.")
            try:
                answer = input("Type 'live' to continue: ")
            except EOFError:
                print("aborted: no terminal to type the confirmation in; use --yes-live to skip it")
                return 2
            if answer.strip() != "live":
                print("aborted")
                return 2
    print()
    try:
        return asyncio.run(teach.run_lesson(args, cfg, lesson, max_frames=args.max_frames))
    except KeyboardInterrupt:
        print("\nstopped (Ctrl+C); held keys released")
        return 130


def cmd_list(args: argparse.Namespace) -> int:
    root = Path(args.out).expanduser() if args.out else teach.default_root(_config(args).data_dir)
    lessons = teach.list_lessons(root)
    if not lessons:
        print(f"no lessons in {root}" + ("" if args.out else " (skywan teach record writes here)"))
        return 0
    print(f"Lessons in {root}:")
    for lesson in lessons:
        flags = f"{len(lesson.frames)} frames, {len(lesson.instructions)} instructions" + (", audio" if lesson.audio else "")
        print(f"  {lesson.created}  {lesson.dir.name:<22} {lesson.title()[:40]:<40} {lesson.duration_s:.1f} s, {flags}")
    return 0


def cmd_show(args: argparse.Namespace) -> int:
    try:
        lesson = teach.Lesson.load(args.dir)
    except teach.LessonError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    _print(lesson)
    return 0


def register(subparsers, common) -> None:
    t = subparsers.add_parser(
        "teach", help="record yourself doing a task (frames + typed instructions + optional audio), then replay it as a lesson",
    )
    sub = t.add_subparsers(dest="teach_cmd", required=True)

    r = sub.add_parser("record", help="record the display under the cursor; type instructions while recording; Ctrl-C stops")
    common(r)
    r.add_argument("--out", metavar="DIR", help="lesson directory (default ~/.skywan/teach/<timestamp>/)")
    r.add_argument("--instructions", action="append", default=[], metavar="TEXT",
                   help="what you are about to do (repeatable); stamped at t=0. More can be typed on stdin while recording")
    r.add_argument("--fps", type=float, default=teach.DEFAULT_FPS, help="grabs per second (default 2)")
    r.add_argument("--max-seconds", type=float, default=teach.DEFAULT_MAX_SECONDS,
                   help="stop after this long (default 120, 0 = until Ctrl-C or the frame budget)")
    r.add_argument("--max-frames", type=int, default=teach.MAX_FRAMES, help="keep at most this many changed frames (default 60)")
    r.add_argument("--mic", action="store_true", help="also record the microphone (needs the voice extra)")
    r.add_argument("--stt", help=f"speech-to-text spec for --mic (default {teach.DEFAULT_STT}, local, no key)")
    r.add_argument("--no-stdin", action="store_true", help="do not read instructions from stdin")
    r.set_defaults(func=cmd_record)

    p = sub.add_parser("replay", help="print the lesson; with --run, do the task from the key frames on the current screen")
    common(p)
    p.add_argument("dir", help="lesson directory")
    p.add_argument("--run", action="store_true", help="start a brain run on the lesson (dry-run unless --live)")
    p.add_argument("--provider", help="vendor:model, e.g. glm:glm-5.4")
    p.add_argument("--decider", help="local | openai:gpt-6-luna | structured:<provider> | jev")
    p.add_argument("--max-frames", type=int, default=teach.DEFAULT_REPLAY_FRAMES,
                   help="lesson frames attached to the planner's first turn (default 8)")
    mode = p.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true", default=True, help="print commands, inject nothing (default)")
    mode.add_argument("--live", action="store_true", help="inject real input (asks for confirmation)")
    p.add_argument("--yes-live", action="store_true", help="skip the interactive live-mode confirmation")
    p.add_argument("--max-turns", type=int)
    p.add_argument("--runs-dir")
    p.add_argument("--no-tap", action="store_true", help="disable the input monitor (dry-run only on Windows)")
    p.add_argument("--no-confirm", action="store_true", help="never ask before sending, deleting, paying or entering credentials")
    p.add_argument("--quiet", action="store_true", help="hide mapped OS events")
    p.set_defaults(func=cmd_replay)

    lst = sub.add_parser("list", help="list lessons under ~/.skywan/teach/")
    lst.add_argument("--out", metavar="DIR", help="lessons root (default ~/.skywan/teach/)")
    lst.set_defaults(func=cmd_list)

    s = sub.add_parser("show", help="print a lesson's frames, instructions, transcript and task text")
    s.add_argument("dir", help="lesson directory")
    s.set_defaults(func=cmd_show)
