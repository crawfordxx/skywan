"""The Skydive ink grammar: line, circle options, arc, polyline, rect, label, erase, platter, selection."""
import pytest

from skywan.commands import (
    GUIDE_VERBS, INK_COORD_VERBS, INK_VERBS, MAX_INK_LABEL_CHARS, MAX_INK_POINTS, MAX_INK_RADIUS, NORM1000, SHOW_VERBS,
    Command, LineParser, Rejected, format_command, parse_all, parse_line,
)

W, H = 1280, 800


def cmd(line, w=W, h=H):
    return parse_line(line, width=w, height=h)


def rejected(line, w=W, h=H):
    r = parse_line(line, width=w, height=h)
    assert isinstance(r, Rejected), (line, r)
    return r.reason


def bad(line, why):
    assert why in rejected(line), (line, rejected(line))


# ------------------------------------------------------------------ valid lines
def test_line():
    assert cmd("line 10 20 300 400").args == {"x1": 10, "y1": 20, "x2": 300, "y2": 400}
    assert cmd("line 10 20 300 400 red").args == {"x1": 10, "y1": 20, "x2": 300, "y2": 400, "color": "red"}
    assert cmd("line 10 20 300 400 #FF8800 width 6 id a-1").args == {
        "x1": 10, "y1": 20, "x2": 300, "y2": 400, "color": "#ff8800", "width": 6, "id": "a-1",
    }
    # Options in any order, commas and bullets tolerated, `stroke` is the bare colour.
    c = cmd("- line 10, 20, 300, 400 id underlined width 2 stroke blue")
    assert c.args == {"x1": 10, "y1": 20, "x2": 300, "y2": 400, "color": "blue", "width": 2, "id": "underlined"}
    assert c.verb == "line" and c.raw == "line 10, 20, 300, 400 id underlined width 2 stroke blue"


def test_circle_keeps_working_and_takes_options():
    # Exactly as before.
    assert cmd("circle 40 18 12").args == {"x": 40, "y": 18, "r": 12}
    assert cmd("ink circle 40 18 12").args == {"x": 40, "y": 18, "r": 12}
    assert cmd("Circle the total in red") is None
    # With options.
    assert cmd("circle 40 18 12 yellow").args == {"x": 40, "y": 18, "r": 12, "color": "yellow"}
    assert cmd("circle 40 18 12 #00FF00AA fill #ff0000 stroke white width 8 id c1").args == {
        "x": 40, "y": 18, "r": 12, "color": "white", "fill": "#ff0000", "width": 8, "id": "c1",
    }
    assert cmd("circle 40 18 12 fill pink").args == {"x": 40, "y": 18, "r": 12, "fill": "pink"}


def test_arc():
    assert cmd("arc 100 100 50 0 90").args == {"x": 100, "y": 100, "r": 50, "start": 0, "end": 90}
    assert cmd("arc 100 100 50 -90 180 green stroke #123456 width 4 id arc1").args == {
        "x": 100, "y": 100, "r": 50, "start": -90, "end": 180, "color": "#123456", "width": 4, "id": "arc1",
    }
    assert cmd("arc 100 100 50 270 630").verb == "arc"  # a full circle, written past 360


def test_polyline():
    assert cmd("polyline 10 10 50 80 90 10").args == {"points": [(10, 10), (50, 80), (90, 10)], "x": 10, "y": 10}
    c = cmd("polyline 10 10 50 80 90 10 purple width 2 id zig")
    assert c.args["points"] == [(10, 10), (50, 80), (90, 10)]
    assert (c.args["color"], c.args["width"], c.args["id"]) == ("purple", 2, "zig")
    # 16 points is the maximum.
    pts = " ".join(f"{i} {i + 1}" for i in range(16))
    assert len(cmd(f"polyline {pts}").args["points"]) == MAX_INK_POINTS


def test_rect():
    assert cmd("rect 10 20 300 400").args == {"x1": 10, "y1": 20, "x2": 300, "y2": 400}
    # Corners in either order: stored top-left then bottom-right.
    assert cmd("rect 300 400 10 20").args == {"x1": 10, "y1": 20, "x2": 300, "y2": 400}
    assert cmd("rect 10 20 300 400 orange fill #00000080 stroke black width 3 id box_1").args == {
        "x1": 10, "y1": 20, "x2": 300, "y2": 400, "color": "black", "fill": "#00000080", "width": 3, "id": "box_1",
    }


def test_label():
    assert cmd('label 100 200 "Click here"').args == {"x": 100, "y": 200, "text": "Click here"}
    assert cmd('label 100 200 "Click here" red size 24 id t1').args == {
        "x": 100, "y": 200, "text": "Click here", "color": "red", "size": 24, "id": "t1",
    }
    assert cmd("label 100 200 'single quoted'").args["text"] == "single quoted"
    # Escaped quotes, smart quotes and a colon before the text.
    assert cmd(r'label 100 200 "say \"hi\""').args["text"] == 'say "hi"'
    assert cmd('label 100 200: “café”').args["text"] == "café"
    # The whole text as an SF Symbol.
    assert cmd('label 100 200 "[sf:star.fill]"').args["text"] == "[sf:star.fill]"
    # 80 characters is the limit.
    assert cmd(f'label 100 200 "{"x" * MAX_INK_LABEL_CHARS}"')


def test_erase():
    assert cmd("erase").args == {} and cmd("erase").verb == "erase"
    assert cmd("ink erase").verb == "erase"
    assert cmd("erase id box_1").args == {"id": "box_1"}
    assert cmd("erase id a-b_C9").args == {"id": "a-b_C9"}


def test_ink_prefix_and_prose():
    for line in ("ink line 1 2 3 4", "ink arc 1 1 5 0 90", "ink polyline 1 1 2 2", "ink rect 1 1 2 2",
                 'ink label 1 1 "x"', "ink erase id a", "ink clear", "ink platter 1 1 9 9",
                 "ink selection 1 1 9 9", "ink selection copy", "ink selection paste 5 5"):
        assert cmd(line).verb == line.split()[1], line
    for prose in ("Line them up", "Arc the ball", "Polyline the route", "Rect the window", "Label the button",
                      "Erase the drawings", "Arc the ball over the fence", "Platter of sandwiches", "Selection of the finest"):
        assert cmd(prose) is None, prose
    bad("ink wiggle 1 2", "ink needs")


# ------------------------------------------------------------------ platter
def test_platter():
    # Corners in either order: stored top-left then bottom-right; nothing else unless written.
    assert cmd("platter 10 20 300 400").args == {"x1": 10, "y1": 20, "x2": 300, "y2": 400}
    assert cmd("platter 300 400 10 20").args == {"x1": 10, "y1": 20, "x2": 300, "y2": 400}
    assert cmd("- platter 300, 400, 10, 20 tint blue id tray radius 12").args == {
        "x1": 10, "y1": 20, "x2": 300, "y2": 400, "tint": "blue", "radius": 12, "id": "tray",
    }
    # The tint keeps the alpha of a #RRGGBBAA colour (the overlay fades it); names and #RRGGBB are opaque.
    assert cmd("platter 10 20 300 400 tint #FF880080").args["tint"] == "#ff880080"
    assert cmd("platter 10 20 300 400 tint white").args["tint"] == "white"
    # Radius 0-200 pixels; 0 is a written radius (square corners), not "absent".
    assert cmd("platter 10 20 300 400 radius 0").args["radius"] == 0
    assert cmd("platter 10 20 300 400 radius 200").args["radius"] == MAX_INK_RADIUS
    assert "radius" not in cmd("platter 10 20 300 400").args
    assert cmd("ink platter 10 20 300 400").verb == "platter"


def test_platter_rules():
    bad("platter 10 20 300 400 width 3", "platter takes no width")
    bad("platter 10 20 300 400 size 12", "platter takes no size")
    bad("platter 10 20 300 400 fill red", "platter takes no fill")
    bad("platter 10 20 300 400 stroke red", "platter takes no stroke")
    bad("platter 10 20 300 400 red", "platter takes its colour as tint COLOR")
    bad("platter 10 20 300 400 radius 201", "radius must be 0-200 pixels")
    bad("platter 10 20 300 400 radius -1", "radius must be 0-200 pixels")
    bad("platter 10 20 300 400 radius", "platter: radius needs a value")
    bad("platter 10 20 300 400 tint", "platter: tint needs a value")
    bad("platter 10 20 300 400 tint nope", "unknown color 'nope'")
    bad("platter 10 20 300 400 sideways", "unknown platter option 'sideways': options: tint COLOR, radius N, id NAME")
    bad("platter 10 20 300 400 id box.1", "id must match")
    bad("platter 10 20 300", "platter needs X1 Y1 X2 Y2")
    bad("platter 10 20 10 400", "platter needs two different corners")
    bad("platter 10 20 300 20", "platter needs two different corners")
    bad("platter 10 20 300 800", "platter corner outside screenshot")
    assert cmd("platter abc 20 300 400") is None  # no coordinates: prose, like the other ink verbs


# ----------------------------------------------------------------- selection
def test_selection():
    # The rectangle: corners in either order, stored top-left then bottom-right.
    assert cmd("selection 10 20 300 400").args == {"x1": 10, "y1": 20, "x2": 300, "y2": 400}
    assert cmd("selection 300 400 10 20").args == {"x1": 10, "y1": 20, "x2": 300, "y2": 400}
    for op in ("copy", "cut", "clear"):
        assert cmd(f"selection {op}").args == {"op": op}
    assert cmd("selection paste").args == {"op": "paste"}
    assert cmd("selection paste 100 200").args == {"op": "paste", "x": 100, "y": 200}
    assert cmd("ink selection cut").args == {"op": "cut"}
    # Only the rectangle and `paste X Y` are coordinate lines (stale checks, grid conversion).
    assert "selection" not in INK_COORD_VERBS


def test_selection_rules():
    bad("selection copy 5", "selection copy takes no coordinates")
    bad("selection cut 1 2", "selection cut takes no coordinates")
    bad("selection clear 1 2 3 4", "selection clear takes no coordinates")
    bad("selection paste 5", "selection paste takes X Y, or nothing")
    bad("selection paste 5 6 7", "selection paste takes X Y, or nothing")
    bad("selection paste a b", "selection paste takes X Y, or nothing")
    bad("selection paste 5000 1", "selection paste point 5000,1 outside screenshot")
    bad("selection 1 2 3", "selection needs X1 Y1 X2 Y2")
    bad("selection 1 2 3 4 5", "selection needs X1 Y1 X2 Y2")
    bad("selection 1 2 3 foo", "selection needs X1 Y1 X2 Y2")
    bad("selection 1 2 1 4", "selection needs two different corners")
    bad("selection 1 2 3000 4", "selection corner outside screenshot")
    usage = "selection needs X1 Y1 X2 Y2, or selection copy | cut | paste [X Y] | clear"
    bad("selection wiggle", usage)
    bad("selection", usage)


# --------------------------------------------------------------- rejections
def test_out_of_frame_points_are_rejected():
    bad("line 10 20 1300 400", "outside screenshot")
    bad("arc 1280 100 50 0 90", "outside screenshot")
    bad("polyline 10 10 50 80 1279 799 5 801", "polyline point 5,801 outside screenshot")
    bad("rect 10 20 300 800", "outside screenshot")
    bad('label 100 800 "here"', "outside screenshot")
    assert not isinstance(cmd("circle 40 18 12 #ff0000"), Rejected)


def test_bad_colours_and_options():
    bad("line 10 20 300 400 crimson", "unknown line option 'crimson': a colour is")
    bad("circle 40 18 12 fill", "fill needs a value")
    bad("circle 40 18 12 #FF00", "unknown circle option '#FF00'")
    bad("circle 40 18 12 fill nope", "unknown color 'nope'")
    bad("line 10 20 300 400 fill red", "line takes no fill")
    bad("polyline 10 10 50 80 fill red", "polyline takes no fill")
    bad("arc 100 100 50 0 90 size 12", "arc takes no size")
    bad("line 10 20 300 400 width 0", "width must be 1-40")
    bad("line 10 20 300 400 width 41", "width must be 1-40")
    bad("line 10 20 300 400 sideways", "unknown line option 'sideways': a colour is black, blue, gray")
    assert cmd("line 10 20 300 400 width 40").args["width"] == 40


def test_bad_ids():
    bad("line 10 20 300 400 id", "id needs a value")
    bad("line 10 20 300 400 id box.1", "id must match [a-zA-Z0-9_-]{1,32}")
    bad("line 10 20 300 400 id " + "a" * 33, "id must match")
    bad("erase id " + "b" * 33, "id must match")
    bad("erase box_1", "erase takes an optional id")
    assert cmd("line 10 20 300 400 id " + "a" * 32).args["id"] == "a" * 32


def test_arc_rules():
    bad("arc 100 100 50 90 90", "arc needs END after START")
    bad("arc 100 100 50 180 90", "arc needs END after START")
    bad("arc 100 100 50 0 361", "arc spans at most 360 degrees")
    bad("arc 100 100 0 0 90", "arc needs a positive R")
    bad("arc 100 100 50 0", "arc needs X Y R START END")
    assert cmd("arc 100 100 50 0 360")


def test_polyline_rules():
    bad("polyline 10 10", "polyline needs at least 2 points")
    bad("polyline 10 10 50 80 5", "points come in X Y pairs")
    bad("polyline 10 10 10 10", "at least 2 different points")
    bad("polyline 10 10 10 10 10 10", "at least 2 different points")
    seventeen = " ".join(f"{i} {i + 1}" for i in range(MAX_INK_POINTS + 1))
    bad(f"polyline {seventeen}", "polyline takes at most 16 points")
    assert cmd("polyline 10 10 10 10 50 50")


def test_rect_rules():
    bad("rect 10 20 10 400", "rect needs two different corners")
    bad("rect 10 20 300 20", "rect needs two different corners")
    bad("rect 10 20 300", "rect needs X1 Y1 X2 Y2")


def test_label_rules():
    bad('label 100 200 Click here', 'label needs quoted text')
    bad('label 100 200 "', "unterminated quoted string")
    bad('label 100 200 ""', "label needs text")
    bad('label 100 200 "' + "x" * (MAX_INK_LABEL_CHARS + 1) + '"', f"label text longer than {MAX_INK_LABEL_CHARS} chars")
    bad('label 100 200 "[sf:star fill]"', "SF Symbol")
    bad('label 100 200 "hi" width 3', "label takes no width")
    bad('label 100 200 "hi" size 200', "size must be 6-96")
    bad('label 100 200 "hi" crimson', "unknown label option 'crimson'")
    bad("label 100 200", 'label needs quoted text')
    assert cmd('label abc 200 "x"') is None  # no coordinates: prose, like the other ink verbs


def test_line_rules():
    bad("line 10 20 10 20", "line needs two different points")
    bad("line 10 20 300", "line needs X1 Y1 X2 Y2")


# ------------------------------------------------------------- grammar wiring
def test_new_verbs_are_guide_safe_show_verbs():
    assert {"line", "arc", "polyline", "rect", "label", "erase", "platter", "selection"} <= INK_VERBS <= GUIDE_VERBS
    assert INK_VERBS <= SHOW_VERBS
    for line in ("line 1 1 9 9", "arc 5 5 4 0 90", "polyline 1 1 9 9", "rect 1 1 9 9", 'label 5 5 "x"', "erase", "erase id a",
                 "platter 1 1 9 9", "selection 1 1 9 9", "selection copy", "selection cut", "selection paste", "selection paste 5 5",
                 "selection clear"):
        c = cmd(line)
        assert isinstance(c, Command) and c.verb in GUIDE_VERBS, line


@pytest.mark.parametrize("line", [
    "line 10 20 300 400 #FF8800 width 6 id a-1", "circle 40 18 12 fill pink width 3", "arc 100 100 50 -90 180 green width 4",
    "polyline 10 10 50 80 90 10 purple width 2 id zig", "rect 300 400 10 20 orange fill #00000080 id box",
    'label 100 200 "Click \\"here\\" now" red size 24', "erase", "erase id box_1", "circle 40 18 12",
    "platter 10 20 300 400", "platter 300 400 10 20 tint #FF880080 radius 0 id tray", "platter 10 20 300 400 radius 200 tint blue",
    "selection 10 20 300 400", "selection copy", "selection cut", "selection paste", "selection paste 100 200", "selection clear",
])
def test_format_command_round_trips(line):
    c = cmd(line)
    assert isinstance(c, Command), c
    again = cmd(format_command(c))
    assert isinstance(again, Command) and again.args == c.args and format_command(again) == format_command(c)
    assert again.raw == format_command(c) and again.as_written == format_command(c)


def test_grid_space_converts_the_new_shapes():
    # A 1000 x 500 frame on the 0-1000 grid: x scales by 1, y by 0.5, lengths by the mean side (750).
    p = LineParser(width=1000, height=500, space=NORM1000)
    out = p.feed("line 0 0 999 999\narc 500 500 100 0 90 width 8\npolyline 0 0 1000 1000 500 0\nrect 0 0 200 200\n"
                 'label 100 200 "Hi" size 20\ncircle 500 500 100 width 4\n')
    line, arc, poly, rect, label, circle = out
    assert line.args == {"x1": 0, "y1": 0, "x2": 999, "y2": 499}
    assert arc.args == {"x": 500, "y": 250, "r": 75, "start": 0, "end": 90, "width": 6}
    assert poly.args["points"] == [(0, 0), (999, 499), (500, 0)] and (poly.args["x"], poly.args["y"]) == (0, 0)
    assert rect.args == {"x1": 0, "y1": 0, "x2": 200, "y2": 100}
    assert label.args == {"x": 100, "y": 100, "text": "Hi", "size": 15}
    assert circle.args == {"x": 500, "y": 250, "r": 75, "width": 3}
    assert poly.raw == "polyline 0 0 999 499 500 0" and poly.as_written == "polyline 0 0 1000 1000 500 0"
    assert label.raw == 'label 100 100 "Hi" size 15'


def test_grid_space_converts_platter_and_selection():
    # Same 1000 x 500 frame: x by 1, y by 0.5, lengths by the mean side (750); a bare `selection copy` is left alone.
    p = LineParser(width=1000, height=500, space=NORM1000)
    platter, rect, paste, copy_ = p.feed("platter 0 0 200 200 radius 100\nselection 0 0 200 200\nselection paste 500 500\nselection copy\n")
    assert platter.args == {"x1": 0, "y1": 0, "x2": 200, "y2": 100, "radius": 75}
    assert platter.raw == "platter 0 0 200 100 radius 75" and platter.as_written == "platter 0 0 200 200 radius 100"
    assert rect.args == {"x1": 0, "y1": 0, "x2": 200, "y2": 100} and rect.raw == "selection 0 0 200 100"
    assert paste.args == {"op": "paste", "x": 500, "y": 250} and paste.as_written == "selection paste 500 500"
    assert copy_.args == {"op": "copy"} and copy_.raw == "selection copy"


def test_streamed_commands_and_prose():
    out = parse_all('Line it up\nline 1 2 3 4 red\nlabel 5 5 "oops\nerase id nope!\n', width=W, height=H)
    verbs = [o.verb if isinstance(o, Command) else f"!{o.reason}" for o in out]
    assert verbs == ["line", "!unterminated quoted string", "!id must match [a-zA-Z0-9_-]{1,32}"]
