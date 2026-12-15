"""Multi-display composite view.

The frame the model sees is the display under the cursor at the normal size
(the large view) plus a strip of grayscale thumbnails of every other display
along the bottom edge, right-aligned. The layout is recorded in
`Frame.meta["composite"] = {"main": {"display_id", "rect"}, "thumbs":
[{"display_id", "rect"}...]}` (rect = x, y, w, h in frame pixels) so
`act.mapping.Mapping` can map the large view and turn a click on a thumbnail
into a peek instead of an injected event.

The large view follows the cursor. `CompositeCapture.peek(display_id)` pins it
to another display for `PEEK_S` or until the mouse moves to another display.
Thumbnails come from Quartz `CGDisplayCreateImage` (downscaled, dimmed) and are
refreshed at most every `REFRESH_S` on their own thread, so the capture loop
never waits on them. A thumbnail is grabbed synchronously only the first time
a display joins the strip (startup, or the first frame after the large view
switched), so the model never starts from gray placeholders; a display that
failed to capture is drawn gray until the background retry succeeds.
"""
from __future__ import annotations

import threading
import time
from dataclasses import dataclass
from typing import Callable, Iterable

from PIL import Image, ImageDraw

from ..types import DisplayGeometry, Frame
from .displays import cursor_position, display_at, list_displays

THUMB_H = 120  # thumbnail height in frame px (width follows the display's aspect)
MIN_THUMB_H = 40  # when the strip is too wide for the frame, thumbnails shrink no further
GAP = 8  # px between thumbnails
BORDER = 1  # px around each thumbnail
PAD = 6  # strip padding: top, bottom and right of the strip
REFRESH_S = 2.0  # a thumbnail is re-grabbed at most this often
PEEK_S = 10.0  # a peek pins the large view this long
STRIP_BG = (24, 24, 27)
BORDER_RGB = (96, 96, 104)
PLACEHOLDER = (64, 64, 70)
DIM = 0.7  # thumbnails are grayscale and dimmed to look secondary
_DIM_LUT = [int(v * DIM) for v in range(256)]


# ---------------------------------------------------------------- layout math
def compute_layout(frame_w: int, frame_h: int, others: list[DisplayGeometry], main_display_id: int) -> tuple[tuple[int, int], dict]:
    """Where the large view and the thumbnails sit.

    Returns ((composite_w, composite_h), meta). With no other display the
    composite is the frame itself and the meta has no thumbnails.
    """
    thumbs: list[dict] = []
    strip_h = 0
    if others:
        th, widths = _fit(frame_w, others)
        strip_h = 2 * PAD + th + 2 * BORDER
        # right-aligned: the last cell ends PAD px before the right edge
        x = frame_w - PAD - (sum(w + 2 * BORDER for w in widths) + GAP * (len(widths) - 1))
        y = frame_h + PAD
        for d, w in zip(others, widths):
            thumbs.append({"display_id": int(d.display_id), "rect": (x, y, w + 2 * BORDER, th + 2 * BORDER)})
            x += w + 2 * BORDER + GAP
    meta = {
        "main": {"display_id": int(main_display_id), "rect": (0, 0, int(frame_w), int(frame_h))},
        "thumbs": thumbs,
    }
    return (int(frame_w), int(frame_h) + strip_h), meta


def _fit(frame_w: int, others: list[DisplayGeometry]) -> tuple[int, list[int]]:
    """Thumbnail height and widths for `others`, shrunk only if the strip would not fit."""
    available = max(1, frame_w - 2 * PAD - len(others) * 2 * BORDER - (len(others) - 1) * GAP)
    widths = [max(1, round(THUMB_H * d.width_pt / d.height_pt)) for d in others]
    th = THUMB_H
    if sum(widths) > available:
        th = max(MIN_THUMB_H, round(THUMB_H * available / sum(widths)))
        widths = [max(1, round(th * d.width_pt / d.height_pt)) for d in others]
    return th, widths


def contains(rect: tuple[int, int, int, int], x: float, y: float) -> bool:
    rx, ry, rw, rh = rect
    return rx <= x < rx + rw and ry <= y < ry + rh


def layout_of(frame: Frame | None) -> dict | None:
    """The composite meta of a frame, or None for a single-display frame."""
    meta = getattr(frame, "meta", None)
    layout = meta.get("composite") if isinstance(meta, dict) else None
    return layout if isinstance(layout, dict) and layout.get("thumbs") is not None else None


# ------------------------------------------------------------------- rendering
def dim_thumb(img: Image.Image, height: int = THUMB_H) -> Image.Image:
    """Grayscale, dimmed, `height` px tall (aspect kept): the secondary look."""
    gray = img.convert("L").point(_DIM_LUT)
    w = max(1, round(height * gray.width / gray.height))
    return gray.resize((w, height), Image.Resampling.BILINEAR)


def render(large: Image.Image, size: tuple[int, int], meta: dict, thumb_for: Callable[[int], Image.Image | None]) -> Image.Image:
    """Paste the large view and the bordered thumbnails onto the composite."""
    canvas = Image.new("RGB", size, STRIP_BG)
    canvas.paste(large if large.mode == "RGB" else large.convert("RGB"), (0, 0))
    draw = ImageDraw.Draw(canvas)
    for th in meta["thumbs"]:
        x, y, w, h = th["rect"]
        img = thumb_for(th["display_id"])
        if img is None:
            draw.rectangle((x, y, x + w - 1, y + h - 1), fill=PLACEHOLDER, outline=BORDER_RGB, width=BORDER)
            continue
        inner = (w - 2 * BORDER, h - 2 * BORDER)
        if img.size != inner:
            img = img.resize(inner, Image.Resampling.BILINEAR)
        if img.mode != "RGB":
            img = img.convert("RGB")
        canvas.paste(img, (x + BORDER, y + BORDER))
        draw.rectangle((x, y, x + w - 1, y + h - 1), outline=BORDER_RGB, width=BORDER)
    return canvas


def quartz_grab(display_id: int) -> Image.Image:
    """Full-resolution PIL image of one display via CGDisplayCreateImage."""
    import Quartz as Q

    cg = Q.CGDisplayCreateImage(int(display_id))
    if cg is None:
        raise RuntimeError(f"display {display_id}: no image (asleep, locked or not capturable)")
    from .backends import _cgimage_to_pil

    return _cgimage_to_pil(cg)


# ------------------------------------------------------------- thumbnail cache
@dataclass
class _Thumb:
    image: Image.Image | None
    t: float
    error: str | None = None


class ThumbnailRefresher:
    """One dimmed thumbnail per wanted display, re-grabbed at most every
    `refresh_s` on a background thread. `get()` never grabs."""

    def __init__(self, grab: Callable[[int], Image.Image] | None = None, refresh_s: float = REFRESH_S,
                 mono: Callable[[], float] = time.monotonic, poll_s: float = 0.2):
        self._grab = grab or quartz_grab
        self.refresh_s = refresh_s
        self._mono = mono
        self._poll_s = poll_s
        self._lock = threading.Lock()
        self._thumbs: dict[int, _Thumb] = {}
        self._wanted: set[int] = set()
        self._attempted: set[int] = set()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self.grabs = 0
        self.errors = 0
        self.last_error: str | None = None

    def want(self, wanted: Iterable[int], keep: Iterable[int] = ()) -> None:
        """Refresh only `wanted`; cached images of displays in `keep` (every
        active display) stay, so switching the large view is instant."""
        with self._lock:
            self._wanted = {int(d) for d in wanted}
            keep_ids = {int(d) for d in keep} | self._wanted
            for did in [d for d in self._thumbs if d not in keep_ids]:
                del self._thumbs[did]
            self._attempted &= keep_ids

    def get(self, display_id: int) -> Image.Image | None:
        with self._lock:
            th = self._thumbs.get(int(display_id))
        return th.image if th is not None else None

    def fill_missing(self, display_ids: Iterable[int]) -> int:
        """Grab the displays never grabbed before, synchronously: the first
        frame (and the first frame after the large view switched) shows real
        thumbnails instead of gray placeholders. A display that failed is left
        to the background retry. Returns the number of grabs."""
        grabs = 0
        for did in display_ids:
            with self._lock:
                fresh = int(did) not in self._attempted
            if fresh:
                self._refresh(did)
                grabs += 1
        return grabs

    def tick(self) -> int:
        """Grab every missing thumbnail at once, then at most one stale one per
        call. Returns the number of grabs."""
        now = self._mono()
        with self._lock:
            plan = []
            for did in sorted(self._wanted):
                th = self._thumbs.get(did)
                if th is None or th.image is None:
                    plan.append((did, True))  # never grabbed, or the last grab failed
                elif now - th.t >= self.refresh_s:
                    plan.append((did, False))
        grabs = 0
        for did, missing in plan:
            if grabs and not missing:
                break
            self._refresh(did)
            grabs += 1
        return grabs

    def _refresh(self, did: int) -> None:
        with self._lock:
            self._attempted.add(int(did))
        try:
            image = dim_thumb(self._grab(did))
            with self._lock:
                self._thumbs[did] = _Thumb(image, self._mono())
            self.grabs += 1
        except Exception as exc:  # keep the previous image, retry after refresh_s
            with self._lock:
                old = self._thumbs.get(did)
                self._thumbs[did] = _Thumb(old.image if old else None, self._mono(), str(exc))
            self.errors += 1
            self.last_error = str(exc)

    def _run(self) -> None:
        while not self._stop.wait(self._poll_s):
            self.tick()

    def start(self) -> "ThumbnailRefresher":
        if self._thread is None:
            self._thread = threading.Thread(target=self._run, name="skywan-thumbs", daemon=True)
            self._thread.start()
        return self

    def stop(self) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=2.0)
            self._thread = None


# ----------------------------------------------------------- composite capture
@dataclass(frozen=True)
class _Peek:
    display_id: int
    until: float
    cursor_id: int  # display under the cursor when the peek started


class CompositeCapture:
    """Decides which display the large view shows and composes the frame."""

    def __init__(self, *, cursor: Callable[[], tuple[float, float]] | None = None,
                 displays: Callable[[], list[DisplayGeometry]] | None = None,
                 refresher: ThumbnailRefresher | None = None, peek_s: float = PEEK_S,
                 mono: Callable[[], float] = time.monotonic, list_cache_s: float = 1.0):
        self._cursor = cursor or cursor_position
        self._displays = displays or list_displays
        self.refresher = refresher or ThumbnailRefresher()
        self.peek_s = peek_s
        self._mono = mono
        self._list_cache_s = list_cache_s
        self._cache: list[DisplayGeometry] = []
        self._cache_t = float("-inf")
        self._lock = threading.Lock()
        self._peek: _Peek | None = None

    def displays(self) -> list[DisplayGeometry]:
        now = self._mono()
        if now - self._cache_t >= self._list_cache_s or not self._cache:
            self._cache = list(self._displays())
            self._cache_t = now
        if not self._cache:
            raise RuntimeError("no active display: the screen is asleep or locked, wake it and retry")
        return self._cache

    def _cursor_display(self, displays: list[DisplayGeometry]) -> DisplayGeometry:
        try:
            x, y = self._cursor()
        except Exception:
            return displays[0]
        return display_at(x, y, displays) or displays[0]

    def current_display(self) -> DisplayGeometry:
        """The large view's display: the peeked one while the peek lasts and
        the mouse stays where it was, else the display under the cursor."""
        displays = self.displays()
        cur = self._cursor_display(displays)
        main = cur
        with self._lock:
            peek = self._peek
        if peek is not None:
            pinned = next((d for d in displays if d.display_id == peek.display_id), None)
            if self._mono() < peek.until and cur.display_id == peek.cursor_id and pinned is not None:
                main = pinned
            else:  # timed out, the mouse moved to another display, or the display is gone
                with self._lock:
                    self._peek = None
        self.refresher.want((d.display_id for d in displays if d.display_id != main.display_id),
                            (d.display_id for d in displays))
        return main

    def peek(self, display_id: int) -> None:
        """Pin the large view to `display_id` for `peek_s`, or until the mouse
        moves to another display."""
        cur = self._cursor_display(self.displays())
        with self._lock:
            self._peek = _Peek(int(display_id), self._mono() + self.peek_s, cur.display_id)

    @property
    def peeking(self) -> int | None:
        """Display id of the active peek, else None."""
        with self._lock:
            peek = self._peek
        if peek is None or self._mono() >= peek.until:
            return None
        return peek.display_id

    def compose(self, large: Image.Image, main: DisplayGeometry) -> tuple[Image.Image, dict | None]:
        """The composite image and its layout meta (None when there is only
        one display: the frame is the large view unchanged)."""
        others = [d for d in self.displays() if d.display_id != main.display_id]
        if not others:
            return large, None
        self.refresher.fill_missing(d.display_id for d in others if self.refresher.get(d.display_id) is None)
        size, meta = compute_layout(large.width, large.height, others, main.display_id)
        return render(large, size, meta, self.refresher.get), meta

    def label(self, main: DisplayGeometry) -> str:
        return f"display {main.display_id}" + (" (peeked)" if self.peeking == main.display_id else "")

    def start(self) -> "CompositeCapture":
        self.refresher.start()
        return self

    def stop(self) -> None:
        self.refresher.stop()
