"""Continuous change-gated capture loop on a background thread."""
from __future__ import annotations

import threading
import time
from typing import Callable

from PIL import Image

from ..clock import SessionClock
from ..types import DisplayGeometry, Frame
from .gate import ChangeGate, encode_jpeg
from .ring import FrameRing

DISPLAY_MODES = ("single", "composite")


class Capturer:
    """Grabs the chosen display at up to `fps`, keeps changed (or heartbeat)
    frames, encodes them to JPEG and pushes them into a FrameRing.

    displays="composite": the frame is the display under the cursor (the
    large view) plus a thumbnail strip of the other displays (see composite.py);
    `frame.display` is the large view's display and `peek(display_id)` pins the
    large view to another display for a while."""

    def __init__(
        self,
        backend,
        display: DisplayGeometry,
        clock: SessionClock,
        ring: FrameRing | None = None,
        *,
        fps: float = 4.0,
        max_edge: int = 1280,
        jpeg_quality: int = 70,
        gate: ChangeGate | None = None,
        on_frame: Callable[[Frame], None] | None = None,
        displays: str = "single",
    ):
        if displays not in DISPLAY_MODES:
            raise ValueError(f"displays must be one of {DISPLAY_MODES}, got {displays!r}")
        self.backend = backend
        self.display = display
        self.clock = clock
        self.ring = ring or FrameRing()
        self.fps = fps
        self.max_edge = max_edge
        self.jpeg_quality = jpeg_quality
        self.gate = gate or ChangeGate()
        self.on_frame = on_frame
        self.displays = displays
        self._composite = None
        if displays == "composite":
            from .composite import CompositeCapture

            self._composite = CompositeCapture()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self.stats = {"grabs": 0, "kept": 0, "errors": 0, "grab_ms": 0.0, "encode_ms": 0.0}
        self.last_error: str | None = None

    def capture_once(self) -> Frame | None:
        t = self.clock.now()
        t0 = time.monotonic()
        if self._composite is not None:
            self.display = self._composite.current_display()
        img: Image.Image = self.backend.grab(self.display, self.max_edge)
        t1 = time.monotonic()
        self.stats["grabs"] += 1
        self.stats["grab_ms"] = round((t1 - t0) * 1000, 1)
        meta = {"grab_ms": self.stats["grab_ms"], "backend": self.backend.name}
        label = ""
        if self._composite is not None:
            img, layout = self._composite.compose(img, self.display)
            self.stats["compose_ms"] = round((time.monotonic() - t1) * 1000, 1)
            if layout is not None:
                meta["composite"] = layout
                meta["compose_ms"] = self.stats["compose_ms"]
                label = self._composite.label(self.display)
        keep, changed, score = self.gate.check(img, t)
        if not keep:
            # The screen still matches the newest kept frame: record that so the
            # observation clock measures real staleness, not gate hold time.
            newest = self.ring.newest()
            if newest is not None:
                newest.meta["verified_t"] = t
            return None
        jpeg = encode_jpeg(img, self.jpeg_quality)
        self.stats["encode_ms"] = round((time.monotonic() - t1) * 1000, 1)
        meta["encode_ms"] = self.stats["encode_ms"]
        self.stats["kept"] += 1
        frame = Frame(
            jpeg=jpeg,
            width=img.width,
            height=img.height,
            t=t,
            display=self.display,
            changed=changed,
            diff=round(score, 2),
            label=label,
            meta=meta,
        )
        self.ring.push(frame)
        if self.on_frame:
            self.on_frame(frame)
        return frame

    def peek(self, display_id: int) -> None:
        """Composite mode: show `display_id` in the large view for the next
        frames (10 s, or until the mouse moves to another display)."""
        if self._composite is not None:
            self._composite.peek(display_id)

    def _run(self) -> None:
        period = 1.0 / max(self.fps, 0.1)
        while not self._stop.is_set():
            start = time.monotonic()
            try:
                self.capture_once()
            except Exception as exc:  # keep capturing; surface the last error
                self.stats["errors"] += 1
                self.last_error = str(exc)
            elapsed = time.monotonic() - start
            self._stop.wait(max(0.0, period - elapsed))

    def start(self) -> "Capturer":
        if self._thread is None:
            if self._composite is not None:
                self._composite.start()
            self._thread = threading.Thread(target=self._run, name="skywan-capture", daemon=True)
            self._thread.start()
        return self

    def stop(self) -> None:
        self._stop.set()
        if self._composite is not None:
            self._composite.stop()
        if self._thread:
            self._thread.join(timeout=2.0)
            self._thread = None
