"""Screenshot pixels <-> global display points. Pure math, unit tested.

The model sees a downscaled screenshot of one display (W x H pixels). CGEvent
wants Quartz global points: origin at the main display's top-left, Y down,
secondary displays offset by their bounds origin (which can be negative).
Retina is handled by mapping to points, never backing pixels. No Y flip is
needed because Quartz global space is already top-left based (AppKit's
NSScreen space is the bottom-left one).

A composite frame (multi-display view, capture/composite.py) carries the large
view at `meta["composite"]["main"]["rect"]` and thumbnails of the other
displays below it. The mapping covers the large view only (offsets), and a
pointer command whose point lands on a thumbnail is a peek at that display,
never an injected event (`peek_target`).
"""
from __future__ import annotations

from dataclasses import dataclass

from ..types import DisplayGeometry, Frame


def _layout(frame: Frame | None) -> dict | None:
    meta = getattr(frame, "meta", None)
    layout = meta.get("composite") if isinstance(meta, dict) else None
    return layout if isinstance(layout, dict) and layout.get("thumbs") is not None else None


def _inside(rect, x: float, y: float) -> bool:
    rx, ry, rw, rh = rect
    return rx <= x < rx + rw and ry <= y < ry + rh


@dataclass(frozen=True)
class Mapping:
    shot_w: int
    shot_h: int
    origin_x: float
    origin_y: float
    width_pt: float
    height_pt: float
    display_id: int = 0
    # where the mapped area sits in the frame (composite: the large view's rect)
    offset_x: int = 0
    offset_y: int = 0

    @classmethod
    def for_frame(cls, frame: Frame) -> "Mapping":
        d = frame.display or DisplayGeometry(0, 0.0, 0.0, float(frame.width), float(frame.height), 1.0)
        m = cls(frame.width, frame.height, d.x, d.y, d.width_pt, d.height_pt, d.display_id)
        layout = _layout(frame)
        if layout is None:
            return m
        rx, ry, rw, rh = layout["main"]["rect"]
        if rw > 0 and rh > 0:
            m = cls(rw, rh, d.x, d.y, d.width_pt, d.height_pt, d.display_id, rx, ry)
        return m

    @staticmethod
    def peek_target(frame: Frame | None, x: float, y: float) -> int | None:
        """Display id of the thumbnail holding frame point (x, y), else None."""
        layout = _layout(frame)
        if layout is None:
            return None
        for th in layout["thumbs"]:
            if _inside(th["rect"], x, y):
                return int(th["display_id"])
        return None

    @staticmethod
    def outside_main(frame: Frame | None, x: float, y: float) -> bool:
        """True when (x, y) is in the frame but on no display view (the strip
        between or around the thumbnails of a composite frame)."""
        layout = _layout(frame)
        return layout is not None and not _inside(layout["main"]["rect"], x, y)

    def to_global(self, x: float, y: float) -> tuple[float, float]:
        x = min(max(x - self.offset_x, 0), self.shot_w - 1)
        y = min(max(y - self.offset_y, 0), self.shot_h - 1)
        gx = self.origin_x + (x + 0.5) * self.width_pt / self.shot_w
        gy = self.origin_y + (y + 0.5) * self.height_pt / self.shot_h
        return round(gx, 1), round(gy, 1)

    def to_shot(self, gx: float, gy: float) -> tuple[int, int] | None:
        """Global point -> screenshot pixel, or None if not on this display."""
        lx, ly = gx - self.origin_x, gy - self.origin_y
        if not (0 <= lx < self.width_pt and 0 <= ly < self.height_pt):
            return None
        return (int(self.offset_x + lx * self.shot_w / self.width_pt),
                int(self.offset_y + ly * self.shot_h / self.height_pt))

    def scale_delta(self, dx: float, dy: float) -> tuple[float, float]:
        return dx * self.width_pt / self.shot_w, dy * self.height_pt / self.shot_h
