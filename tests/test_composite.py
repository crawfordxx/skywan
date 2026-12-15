"""Multi-display composite view: layout math, frame meta, Mapping.peek_target,
the executor's peek hook and the per-turn note the planner gets."""
import asyncio

import pytest
from PIL import Image

from skywan.act.executor import Executor
from skywan.act.mapping import Mapping
from skywan.act.quartz import DryRunBackend
from skywan.brain import Brain, BrainConfig
from skywan.brain.prompt import build_context, view_note
from skywan.capture import composite as composite_module
from skywan.capture.composite import (
    BORDER_RGB, BORDER, GAP, PAD, PEEK_S, PLACEHOLDER, STRIP_BG, THUMB_H, CompositeCapture, ThumbnailRefresher,
    compute_layout, dim_thumb, render,
)
from skywan.capture.capturer import Capturer
from skywan.capture.gate import ChangeGate
from skywan.capture.ring import FrameRing
from skywan.clock import SessionClock
from skywan.commands import parse_line
from skywan.decide.fake import FakeDecider
from skywan.providers.fake import FakeProvider
from skywan.safety.gate import SafetyGate
from skywan.safety.killswitch import KillSwitch
from skywan.types import DisplayGeometry, Frame

# This Mac: the main display at the origin, one to the left, one to the right.
MAIN = DisplayGeometry(1, 0.0, 0.0, 1728.0, 1117.0, 2.0, True)
LEFT = DisplayGeometry(5, -2048.0, 0.0, 2048.0, 1152.0, 2.0, False)
RIGHT = DisplayGeometry(4, 1728.0, 37.0, 1920.0, 1080.0, 2.0, False)
STRIP_H = 2 * PAD + THUMB_H + 2 * BORDER


def composite_frame(width=1280, height=828, main=MAIN, others=(LEFT, RIGHT)):
    size, meta = compute_layout(width, height, list(others), main.display_id)
    return Frame(b"", size[0], size[1], 0.0, display=main, meta={"composite": meta})


# ------------------------------------------------------------------ layout
def test_layout_with_one_display_is_the_plain_frame():
    size, meta = compute_layout(1280, 828, [], 1)
    assert size == (1280, 828)
    assert meta == {"main": {"display_id": 1, "rect": (0, 0, 1280, 828)}, "thumbs": []}


def test_layout_with_two_displays_puts_one_bordered_thumb_bottom_right():
    size, meta = compute_layout(1280, 828, [RIGHT], 1)
    assert size == (1280, 828 + STRIP_H)
    assert meta["main"] == {"display_id": 1, "rect": (0, 0, 1280, 828)}
    (th,) = meta["thumbs"]
    x, y, w, h = th["rect"]
    assert th["display_id"] == 4
    assert (w, h) == (round(THUMB_H * 1920 / 1080) + 2 * BORDER, THUMB_H + 2 * BORDER)
    assert (y, x + w) == (828 + PAD, 1280 - PAD)  # in the strip, flush right


def test_layout_with_three_displays_gaps_the_thumbs_and_stays_right_aligned():
    size, meta = compute_layout(1280, 828, [LEFT, RIGHT], 1)
    a, b = meta["thumbs"]
    assert [a["display_id"], b["display_id"]] == [5, 4]
    ax, ay, aw, ah = a["rect"]
    bx, by, bw, bh = b["rect"]
    assert bx - (ax + aw) == GAP
    assert (ay, ah) == (by, bh)
    assert ay == 828 + PAD and ay + ah == 828 + PAD + THUMB_H + 2 * BORDER
    assert bx + bw == 1280 - PAD
    assert size == (1280, 828 + STRIP_H)
    assert aw == round(THUMB_H * 2048 / 1152) + 2 * BORDER


def test_layout_shrinks_thumbs_rather_than_overflow_the_frame():
    many = [DisplayGeometry(10 + i, 0.0, 0.0, 1920.0, 1080.0, 2.0, False) for i in range(12)]
    (w, h), meta = compute_layout(1280, 828, many, 1)
    thumbs = meta["thumbs"]
    assert len(thumbs) == 12
    widths = [t["rect"][2] for t in thumbs]
    assert sum(widths) + GAP * 11 <= 1280 - 2 * PAD
    assert all(t["rect"][3] < THUMB_H + 2 * BORDER for t in thumbs)
    assert thumbs[-1]["rect"][0] + thumbs[-1]["rect"][2] == 1280 - PAD
    assert (w, h) == (1280, 828 + 2 * PAD + thumbs[0]["rect"][3])


def test_render_pastes_the_large_view_bordered_thumbs_and_placeholders():
    size, meta = compute_layout(400, 300, [LEFT, RIGHT], 1)
    large = Image.new("RGB", (400, 300), (200, 30, 30))
    white = dim_thumb(Image.new("RGB", (50, 20), (255, 255, 255)))  # what the refresher hands over
    img = render(large, size, meta, lambda did: white if did == 4 else None)
    assert img.size == size and img.getpixel((10, 10)) == (200, 30, 30)
    assert img.getpixel((5, 300 + PAD)) == STRIP_BG  # the strip, left of the thumbs
    x, y, w, h = meta["thumbs"][0]["rect"]  # display 5: no image yet -> gray placeholder
    assert img.getpixel((x, y)) == BORDER_RGB and img.getpixel((x + 1, y + 1)) == PLACEHOLDER
    x, y, w, h = meta["thumbs"][1]["rect"]  # display 4: the dimmed white thumbnail inside its border
    assert img.getpixel((x, y)) == BORDER_RGB
    r, g, b = img.getpixel((x + 1, y + 1))
    assert r == g == b and 170 < r <= 180  # 255 * 0.7
    assert img.getpixel((x + w - 2, y + h - 2)) == img.getpixel((x + 1, y + 1))


def test_dim_thumb_is_grayscale_dimmed_and_aspect_kept():
    th = dim_thumb(Image.new("RGB", (400, 200), (255, 255, 255)), height=60)
    assert th.mode == "L" and th.size == (120, 60)
    assert th.getpixel((5, 5)) == round(255 * 0.7)


# ---------------------------------------------------------- thumbnail refresh
def test_refresher_grabs_missing_thumbs_then_one_stale_per_tick():
    now, grabs = [0.0], []
    ref = ThumbnailRefresher(lambda did: (grabs.append(did) or Image.new("RGB", (640, 360), (1, 2, 3))),
                             refresh_s=2.0, mono=lambda: now[0])
    ref.want([4, 5], [1, 4, 5])
    assert ref.get(4) is None
    assert ref.tick() == 2 and sorted(grabs) == [4, 5]  # missing: filled at once
    assert ref.tick() == 0 and len(grabs) == 2  # fresh: no grab
    assert ref.get(4).size == (round(120 * 640 / 360), 120)
    now[0] = 2.1
    assert ref.tick() == 1 and ref.tick() == 1 and ref.tick() == 0  # stale: one per tick
    assert len(grabs) == 4
    ref.want([], [1, 4, 5])
    assert ref.get(4) is not None  # still an active display: kept, so switching back is instant
    ref.want([], [1])
    assert ref.get(4) is None and ref.get(5) is None  # display gone: dropped


def test_refresher_keeps_the_previous_image_when_a_grab_fails():
    now, fail = [0.0], [False]
    ref = ThumbnailRefresher(lambda did: (_ for _ in ()).throw(RuntimeError("asleep")) if fail[0] else Image.new("RGB", (64, 36)),
                             refresh_s=1.0, mono=lambda: now[0])
    ref.want([5])
    assert ref.tick() == 1 and ref.get(5) is not None
    now[0] = 1.1
    fail[0] = True
    assert ref.tick() == 1
    assert ref.get(5) is not None and ref.errors == 1 and "asleep" in ref.last_error


def test_refresher_fill_missing_grabs_each_display_once_and_leaves_failures_to_the_thread():
    now, grabs, fail = [0.0], [], {5}

    def grab(did):
        grabs.append(did)
        if did in fail:
            raise RuntimeError("asleep")
        return Image.new("RGB", (64, 36))

    ref = ThumbnailRefresher(grab, refresh_s=1.0, mono=lambda: now[0])
    ref.want([1, 5], [1, 5])
    assert ref.fill_missing([1, 5]) == 2 and ref.get(1) is not None and ref.get(5) is None
    assert ref.fill_missing([1, 5]) == 0 and len(grabs) == 2  # never twice
    now[0] = 1.1
    fail.clear()
    assert ref.tick() == 2 and ref.get(5) is not None  # the background thread retries the failure


# -------------------------------------------------------- follow / peek logic
def make_capture(cursor, displays=(MAIN, LEFT, RIGHT), now=None):
    now = now if now is not None else [0.0]
    refresher = ThumbnailRefresher(lambda did: Image.new("RGB", (640, 360), (9, 9, 9)), mono=lambda: now[0])
    cap = CompositeCapture(cursor=lambda: cursor[0], displays=lambda: list(displays), refresher=refresher, mono=lambda: now[0])
    return cap, now


def test_large_view_follows_the_cursor_and_lists_the_other_displays_as_thumbs():
    cap, _ = make_capture([(1900.0, 500.0)])  # on RIGHT
    main = cap.current_display()
    assert main.display_id == 4 and cap.peeking is None and cap.label(main) == "display 4"
    img, meta = cap.compose(Image.new("RGB", (1280, 720), (0, 0, 0)), main)
    assert img.size == (1280, 720 + STRIP_H)
    assert meta["main"] == {"display_id": 4, "rect": (0, 0, 1280, 720)}
    assert [t["display_id"] for t in meta["thumbs"]] == [1, 5]
    cap.refresher.tick()
    assert [cap.refresher.get(d).size[1] for d in (1, 5)] == [THUMB_H, THUMB_H]


def test_peek_pins_the_large_view_until_the_mouse_moves_or_time_passes():
    cursor = [(1900.0, 500.0)]
    cap, now = make_capture(cursor)
    cap.peek(1)
    assert cap.current_display().display_id == 1 and cap.peeking == 1
    assert cap.label(cap.current_display()) == "display 1 (peeked)"
    cursor[0] = (-100.0, 100.0)  # the mouse moves to another display: follow it again
    assert cap.current_display().display_id == 5 and cap.peeking is None
    cursor[0] = (1900.0, 500.0)
    cap.peek(1)
    assert cap.current_display().display_id == 1
    now[0] += PEEK_S + 0.1  # or the peek expires
    assert cap.current_display().display_id == 4 and cap.peeking is None
    cap.peek(99)  # a display that is not there any more: ignored
    assert cap.current_display().display_id == 4


def test_compose_with_a_single_display_returns_the_large_view_unchanged():
    cap, _ = make_capture([(10.0, 10.0)], displays=(MAIN,))
    large = Image.new("RGB", (640, 360), (1, 1, 1))
    img, meta = cap.compose(large, cap.current_display())
    assert img is large and meta is None


# ---------------------------------------------------------------- the capturer
class FakeBackend:
    name = "fake"

    def __init__(self):
        self.grabs = []

    def grab(self, display, max_edge):
        self.grabs.append(display.display_id)
        return Image.new("RGB", (640, 360), (display.display_id, display.display_id, display.display_id))


def test_capturer_composite_frames_carry_the_layout_and_follow_a_peek(monkeypatch):
    cursor = [(1900.0, 500.0)]
    monkeypatch.setattr(composite_module, "cursor_position", lambda: cursor[0])
    monkeypatch.setattr(composite_module, "list_displays", lambda: [MAIN, LEFT, RIGHT])
    monkeypatch.setattr(composite_module, "quartz_grab", lambda did: Image.new("RGB", (640, 360), (9, 9, 9)))
    backend = FakeBackend()
    cap = Capturer(backend, MAIN, SessionClock(), FrameRing(), gate=ChangeGate(0.0, 0.0), displays="composite")
    f = cap.capture_once()
    assert f.display.display_id == 4 and f.label == "display 4" and backend.grabs == [4]
    assert (f.width, f.height) == (640, 360 + STRIP_H)
    assert f.meta["composite"]["main"] == {"display_id": 4, "rect": (0, 0, 640, 360)}
    assert [t["display_id"] for t in f.meta["composite"]["thumbs"]] == [1, 5]
    assert "compose_ms" in f.meta and {"grab_ms", "backend", "encode_ms"} <= set(f.meta)
    assert cap._composite.refresher.get(1) is not None and cap._composite.refresher.get(5) is not None  # real thumbs on the first frame
    assert cap._composite.refresher.get(1).size == (round(THUMB_H * 640 / 360), THUMB_H)
    cap.peek(1)  # the executor's callback
    f = cap.capture_once()
    assert f.display.display_id == 1 and f.label == "display 1 (peeked)" and backend.grabs[-1] == 1
    assert [t["display_id"] for t in f.meta["composite"]["thumbs"]] == [5, 4]
    assert cap._composite.refresher.get(4) is not None  # the display we left: grabbed at once, no gray gap
    cursor[0] = (-100.0, 100.0)  # the mouse moves: back to follow-the-cursor
    f = cap.capture_once()
    assert f.display.display_id == 5 and f.label == "display 5"
    assert [t["display_id"] for t in f.meta["composite"]["thumbs"]] == [1, 4]
    with pytest.raises(ValueError):
        Capturer(backend, MAIN, SessionClock(), FrameRing(), displays="wide")


def test_single_display_mode_is_unchanged():
    cap = Capturer(FakeBackend(), MAIN, SessionClock(), FrameRing(), gate=ChangeGate(0.0, 0.0))
    f = cap.capture_once()
    assert (f.width, f.height) == (640, 360) and f.label == "" and f.display is MAIN
    assert "composite" not in f.meta and {"grab_ms", "backend", "encode_ms"} == set(f.meta)
    cap.peek(5)  # no-op in single mode
    assert cap.capture_once().display is MAIN


# ------------------------------------------------------------------- mapping
def test_mapping_covers_the_large_view_only():
    f = composite_frame()
    m = Mapping.for_frame(f)
    assert (m.shot_w, m.shot_h, m.offset_x, m.offset_y, m.display_id) == (1280, 828, 0, 0, 1)
    assert m.to_global(1279, 827) == m.to_global(5000, 5000)  # clamped to the main view, never the strip
    assert m.to_global(1279, 827) == (1727.3, 1116.3)
    assert m.to_shot(1727.9, 1116.9) == (1279, 827) and m.to_shot(0, 0) == (0, 0)
    assert m.to_shot(100.0, 1200.0) is None  # below the display: the strip is not on it
    assert Mapping.for_frame(Frame(b"", 1280, 828, 0.0, display=MAIN)).offset_y == 0


def test_peek_target_hits_only_thumbnails():
    f = composite_frame()
    a, b = f.meta["composite"]["thumbs"]
    x, y, w, h = a["rect"]
    assert Mapping.peek_target(f, x, y) == 5
    assert Mapping.peek_target(f, x + w - 1, y + h - 1) == 5
    assert Mapping.peek_target(f, b["rect"][0] + 3, b["rect"][1] + 3) == 4
    assert Mapping.peek_target(f, x + w, y) is None  # the gap between thumbs
    assert Mapping.peek_target(f, 100, 100) is None  # the large view
    assert Mapping.peek_target(f, 5, 828 + PAD) is None  # the strip, left of the thumbs
    assert Mapping.outside_main(f, 5, 828 + PAD) and Mapping.outside_main(f, x + w, y)
    assert not Mapping.outside_main(f, 100, 100)
    single = Frame(b"", 1280, 828, 0.0, display=MAIN)
    assert Mapping.peek_target(single, 5, 5) is None and not Mapping.outside_main(single, 5, 5)
    assert Mapping.peek_target(None, 5, 5) is None


# ------------------------------------------------------------------ executor
def test_executor_consumes_a_thumbnail_click_as_a_peek():
    f = composite_frame()
    thumb = f.meta["composite"]["thumbs"][0]
    x, y, w, h = thumb["rect"]
    backend = DryRunBackend()
    executor = Executor(backend, SessionClock(), live=True)
    peeks = []
    executor.on_peek = peeks.append
    lines = [f"click {x + 5} {y + 5}", f"move {x} {y}", f"drag {x} {y} 10 10", f"scroll {x} {y} 0 3"]
    for line in lines:
        res = asyncio.run(executor.execute(parse_line(line, width=f.width, height=f.height), f))
        assert res.peeked == 5 and res.injected is False and res.error is None
        assert res.events == [] and res.posted_t is not None
    assert peeks == [5, 5, 5, 5] and backend.posted == []
    assert "display 5" in f.label
    # A click in the large view is injected as before, on the large view's display.
    res = asyncio.run(executor.execute(parse_line("click 640 414", width=f.width, height=f.height), f))
    assert res.peeked is None and res.injected is True and len(backend.posted) == 3
    assert backend.posted[0].x < 1728  # MAIN's space, not the strip
    assert peeks == [5, 5, 5, 5]
    # The strip between the thumbnails is no display: refused, nothing posted.
    gap_x = x + w + GAP // 2
    res = asyncio.run(executor.execute(parse_line(f"click {gap_x} {y + 5}", width=f.width, height=f.height), f))
    assert res.injected is False and "strip" in res.error and len(backend.posted) == 3


def test_executor_peek_without_a_callback_still_consumes_the_command():
    f = composite_frame()
    x, y, w, h = f.meta["composite"]["thumbs"][1]["rect"]
    backend = DryRunBackend()
    res = asyncio.run(Executor(backend, SessionClock(), live=True).execute(
        parse_line(f"click {x} {y}", width=f.width, height=f.height), f))
    assert res.peeked == 4 and res.error is None and backend.posted == []


def test_executor_awaits_an_async_peek_callback():
    f = composite_frame()
    x, y, w, h = f.meta["composite"]["thumbs"][0]["rect"]
    seen = []

    async def on_peek(did):  # the CLI's callback waits for the switched frame
        await asyncio.sleep(0)
        seen.append(did)

    executor = Executor(DryRunBackend(), SessionClock(), live=True)
    executor.on_peek = on_peek
    res = asyncio.run(executor.execute(parse_line(f"click {x} {y}", width=f.width, height=f.height), f))
    assert res.peeked == 5 and res.error is None and seen == [5]


# ---------------------------------------------------------------------- note
def test_view_note_is_appended_once_per_turn_only_for_composite_frames():
    f = composite_frame()
    note = view_note(f)
    assert note == ("Large view: display 1. Thumbnails at the bottom are the other displays (may be stale or gray); "
                    "click a thumbnail to peek, wait for a fresh picture before acting there.")
    f.label = "display 1 (peeked)"
    assert view_note(f).startswith("Large view: display 1 (peeked). Thumbnails")
    ctx = build_context(task="t", frame=f, turn=1, max_turns=3, held="none", confirmed=[], feedback=[], multi_display_note=view_note(f))
    assert ctx.count("Large view: display") == 1 and "Large view: display 1 (peeked)" in ctx
    assert ctx.index("Screenshot:") < ctx.index("Large view:") < ctx.index("Turn 1 of 3")
    single = Frame(b"", 1280, 828, 0.0, display=MAIN)
    plain = build_context(task="t", frame=single, turn=1, max_turns=3, held="none", confirmed=[], feedback=[])
    assert "Large view" not in plain and view_note(single) == "" and view_note(None) == ""


def test_brain_passes_the_note_and_a_thumbnail_click_becomes_a_peek():
    f = composite_frame()
    x, y, w, h = f.meta["composite"]["thumbs"][1]["rect"]
    clock = SessionClock()
    ring = FrameRing()
    ring.push(Frame(f.jpeg, f.width, f.height, clock.now(), display=f.display, meta=dict(f.meta, composite=f.meta["composite"])))
    backend = DryRunBackend()
    ks = KillSwitch()
    peeks = []
    executor = Executor(backend, clock, ks)
    executor.on_peek = peeks.append
    provider = FakeProvider(script=[f"click {x + 5} {y + 5}\n", 'done "ok"\n'])
    decider = FakeDecider({"risk": 0, "step_done": 0.9})
    brain = Brain(provider=provider, decider=decider, ring=ring, executor=executor, gate=SafetyGate(decider),
                  clock=clock, killswitch=ks, config=BrainConfig(max_turns=3), printer=lambda msg: None)
    result = asyncio.run(brain.run("what is on the other displays?"))
    first_ctx = provider.calls[0]["messages"][1].content
    assert first_ctx.count("Large view: display 1. Thumbnails at the bottom") == 1
    assert result.status == "done" and backend.posted == [] and peeks == [4]
    second_ctx = provider.calls[1]["messages"][1].content
    assert f"click {x + 5} {y + 5} (ok)" in second_ctx and not any("failed" in line for line in second_ctx.splitlines())
