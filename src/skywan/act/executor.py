"""Executor: runs validated commands as OS input (live) or prints them (dry-run)."""
from __future__ import annotations

import asyncio
import inspect
from copy import deepcopy
from dataclasses import dataclass, field
from typing import Awaitable, Callable
from pathlib import Path

from ..clock import SessionClock
from ..commands import ELEMENT_VERBS, Command
from ..safety.killswitch import KillSwitch
from ..types import Frame
from .events import HeldState, OSEvent, plan_events, release_all
from .mapping import Mapping

INPUT_VERBS = {"move", "click", "double", "drag", "scroll", "type", "press", "hold", "release", "wait"}
POINTER_VERBS = {"move", "click", "double", "drag", "scroll"}  # carry a frame point
# Home folders `open "Downloads"` resolves without a lookup.
HOME_FOLDERS = ("Downloads", "Documents", "Desktop", "Pictures", "Music", "Movies", "Applications", "Public")


def _primary_point(cmd: Command) -> tuple[float, float] | None:
    """The frame point a pointer command acts on (a drag: where it starts)."""
    if "x1" in cmd.args:
        return cmd.args["x1"], cmd.args["y1"]
    if "x" in cmd.args:
        return cmd.args["x"], cmd.args["y"]
    return None


@dataclass
class ExecResult:
    command: Command
    events: list[OSEvent] = field(default_factory=list)
    posted_t: float | None = None  # session time the last OS event was posted
    injected: bool = False
    error: str | None = None
    peeked: int | None = None  # display id when the command peeked at a thumbnail (composite view)


class Executor:
    def __init__(self, backend, clock: SessionClock, killswitch: KillSwitch | None = None, live: bool = False):
        self.backend = backend
        self.clock = clock
        self.killswitch = killswitch or KillSwitch()
        self.live = live
        self.held = HeldState()
        # Composite view: a pointer command on a thumbnail of another display
        # is a peek, not input. The CLI wires this to `Capturer.peek`.
        self.on_peek: Callable[[int], Awaitable[None] | None] | None = None

    async def execute(self, cmd: Command, frame: Frame | None) -> ExecResult:
        res = ExecResult(cmd)
        if cmd.verb in ELEMENT_VERBS:
            # Only a client that sent the element table can act on its ids.
            res.error = "element commands need a client with an element table"
            return res
        if frame is not None and cmd.verb in POINTER_VERBS:
            point = _primary_point(cmd)
            if point is not None:
                target = Mapping.peek_target(frame, *point)
                if target is not None:
                    return await self._peek(res, frame, target)
                if Mapping.outside_main(frame, *point):
                    # The thumbnail strip of a composite view: nothing to click there.
                    res.error = "point is on the thumbnail strip, not on a display"
                    res.posted_t = self.clock.now()
                    return res
        if cmd.verb == "open" and self.live:
            # The Skywan app client opens it without taking focus (Background
            # mode); the CLI resolves apps and home folders with LaunchServices.
            res.error = await self._open(cmd.args["text"])
            res.injected = res.error is None
            res.posted_t = self.clock.now()
            return res
        if cmd.verb not in INPUT_VERBS:
            res.posted_t = self.clock.now()
            return res
        try:
            mapping = Mapping.for_frame(frame) if frame is not None else None
            res.events = plan_events(cmd, mapping, deepcopy(self.held))
        except Exception as exc:
            res.error = str(exc)
            return res
        try:
            await self._post_events(res)
        except BaseException:
            self.release_all()
            raise
        if res.error:
            self.release_all()
        res.posted_t = self.clock.now()
        res.injected = self.live and res.error is None
        return res

    async def _peek(self, res: ExecResult, frame: Frame, target: int) -> ExecResult:
        """A pointer command on a thumbnail peeks at that display: nothing is
        injected, the capturer shows it in the large view, and the command
        counts as run. `on_peek` may be a coroutine: the CLI awaits the fresh
        frame so the next planner turn works from the new view."""
        res.injected = False
        res.error = None
        res.peeked = target
        res.posted_t = self.clock.now()
        if f"display {target}" not in (frame.label or ""):
            frame.label = f"{frame.label} display {target}".strip()
        on_peek = getattr(self, "on_peek", None)
        if on_peek is not None:
            try:
                awaited = on_peek(target)
                if inspect.isawaitable(awaited):
                    await awaited
            except Exception as exc:
                res.error = f"peek failed: {exc}"
        return res

    async def _open(self, name: str) -> str | None:
        """`open "Name"`: a home folder, a path, or an app by name. None on success."""
        import sys

        if sys.platform == "win32":
            return "open needs the Skywan app client"
        name = name.strip()
        low = name.lower().removesuffix(" folder").removesuffix("文件夹").strip()
        argv = None
        if name.startswith(("~", "/")):
            argv = ["open", str(Path(name).expanduser())]
        else:
            for folder in HOME_FOLDERS:
                if low == folder.lower() and (Path.home() / folder).is_dir():
                    argv = ["open", str(Path.home() / folder)]
                    break
            if argv is None:
                argv = ["open", "-a", name]  # LaunchServices finds "Safari", "Safari.app", "微信"
        try:
            proc = await asyncio.create_subprocess_exec(*argv, stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.PIPE)
            _, err = await asyncio.wait_for(proc.communicate(), 10)
        except (OSError, asyncio.TimeoutError) as exc:
            return f"open failed: {exc}"
        if proc.returncode != 0:
            return "open_not_found" if b"Unable to find" in err or b"cannot find" in err.lower() else f"open failed: {err.decode(errors='replace')[:120]}"
        return None

    async def _post_events(self, res: ExecResult) -> None:
        prev: OSEvent | None = None
        for ev in res.events:
            if self.killswitch.stopped:
                res.error = "stopped by kill switch"
                break
            if ev.kind == "sleep":
                await asyncio.sleep(ev.ms / 1000.0)
                continue
            if self.live and prev is not None and prev.kind == "mouse_move" and ev.kind == "mouse_down":
                await asyncio.sleep(0.015)  # let the target see hover before the press
            if self.killswitch.stopped:
                res.error = "stopped by kill switch"
                break
            self.backend.post(ev)
            if ev.kind == "key_down" and ev.key not in self.held.keys:
                self.held.keys.append(ev.key)
            elif ev.kind == "key_up" and ev.key in self.held.keys:
                self.held.keys.remove(ev.key)
            elif ev.kind == "mouse_down":
                self.held.button = ev.button
            elif ev.kind == "mouse_up":
                self.held.button = None
            prev = ev

    def release_all(self) -> list[OSEvent]:
        evs = release_all(self.held)
        for ev in evs:
            try:
                self.backend.post(ev)
            except Exception:
                pass
        return evs
