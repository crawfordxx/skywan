"""Line-command grammar, incremental parser and validation.

One command per line; a line is executed as soon as its newline arrives.

    move X Y            click X Y [left|right|middle] [xN]     double X Y
    drag X1 Y1 X2 Y2    scroll X Y DX DY                        type "text"
    press KEY[+KEY]     hold KEY | release KEY                  wait MS
    hold mouse [left|right|middle] | release mouse
    inspect X Y W H     say "short spoken reply"                done "summary"
    task add "..." | task activate ID | task done ID | note "..."
    point "Click the Apply button"   (hand one mouse step to the pointer lane)
    open "Safari" | open "Downloads"  (open or bring forward an app, or open a
                                       folder; the client resolves the name)
    press #N | click #N  type #N "text"  focus #N   (act on element N of the
                                                     accessibility table)
    point X Y ["label"] | point #N ["label"]        (Guide: show, never act)
    circle X Y R [COLOR] [fill COLOR] [stroke COLOR] [width N] [id NAME]
    arrow X1 Y1 X2 Y2    highlight X Y W H    clear
    line X1 Y1 X2 Y2 [COLOR] [width N] [id NAME]
    arc X Y R START END [COLOR] [stroke COLOR] [width N] [id NAME]
    polyline X1 Y1 X2 Y2 X3 Y3 ... [COLOR] [stroke COLOR] [width N] [id NAME]
    rect X1 Y1 X2 Y2 [COLOR] [fill COLOR] [stroke COLOR] [width N] [id NAME]
    label X Y "text" [COLOR] [size N] [id NAME]    ("[sf:star.fill]" draws a symbol)
    erase [id NAME]                                (one drawing by id, else all)
    platter X1 Y1 X2 Y2 [tint COLOR] [radius N] [id NAME]   (a soft tray behind the drawings)
    selection X1 Y1 X2 Y2 | selection copy | selection cut | selection paste [X Y] | selection clear
                                                     (edit your own drawings; ink on the
                                                      overlay; an `ink ` prefix is accepted)
    COLOR: red orange yellow green blue purple pink white black gray, or
    #RRGGBB / #RRGGBBAA.

Coordinates are screenshot pixels. Element lines are valid only when the
parser has the element table the model was shown (`elements=`); the id must
be in it. They carry no coordinates: the client acts on the element itself. The parser is lenient with what models
actually write: bullets, numbering, backticks, code fences, commas between
numbers, `click(10, 20)` and smart quotes are accepted. Prose lines that do
not start with a verb are ignored (kept in `LineParser.prose`).
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Union

from .act.keys import MODIFIERS, normalize_key, parse_combo

INK_VERBS = {"circle", "arrow", "highlight", "clear", "line", "arc", "polyline", "rect", "label", "erase", "platter", "selection"}
VERBS = {
    "move", "click", "double", "drag", "scroll", "type", "press", "hold", "release",
    "wait", "inspect", "say", "done", "task", "note", "point", "focus", "open", "ink",
    "remember", "forget",  # permanent memory (skywan.memory)
} | INK_VERBS
VERB_ALIASES = {
    "doubleclick": "double", "double_click": "double", "dblclick": "double",
    "rightclick": "click", "right_click": "click", "mouse_move": "move", "hover": "move",
    "key": "press", "hotkey": "press", "keypress": "press", "sleep": "wait",
    "finish": "done", "write": "type",
}
# Commands that change the outside world (used by safety and timing).
# Element commands (internal verbs; the wire line is `press #N`, `type #N "..."`,
# `focus #N`). They act on an accessibility element by its id in the table.
ELEMENT_VERBS = {"el_press", "el_type", "el_focus"}
MUTATING = {"click", "double", "drag", "type", "press", "hold", "scroll", "open"} | ELEMENT_VERBS
POINTER = {"move", "click", "double", "drag", "scroll", "inspect"}
# Guide mode shows, it never acts: `point X Y` (point_at), `point #N`
# (el_point) and ink only draw on the client's overlay.
SHOW_VERBS = {"point_at", "el_point"} | INK_VERBS
# Element-id lines the client resolves in its table (acting or not).
ELEMENT_REF_VERBS = ELEMENT_VERBS | {"el_point"}
# Lines with screenshot coordinates (grid conversion, stale checks).
# `selection` carries coordinates only as `selection X1 Y1 X2 Y2` and
# `selection paste X Y` (see grid_to_frame); its other forms have no place on
# the screenshot, so the verb stays out of the coordinate checks.
INK_COORD_VERBS = INK_VERBS - {"clear", "erase", "selection"}
COORD_VERBS = POINTER | {"point_at"} | INK_COORD_VERBS
# Everything Guide mode lets through. Anything else (including `open`) is
# refused in code (brain and client), so a verb added later is refused until
# it is listed here.
GUIDE_VERBS = {"say", "done", "note", "task", "wait", "inspect", "remember", "forget"} | SHOW_VERBS
STRING_VERBS = {"type", "say", "done", "note", "point", "open", "remember", "forget"}
MAX_WAIT_MS = 10_000
MAX_TYPE_CHARS = 2_000
MAX_POINT_CHARS = 200
MAX_OPEN_CHARS = 200
MAX_MEMORY_CHARS = 240  # one memory fact per line (skywan.memory.MAX_CHARS)
MAX_LABEL_CHARS = 120
MAX_INK_POINTS = 16  # polyline: 2..16 points
MAX_INK_LABEL_CHARS = 80
MAX_INK_ID = 32  # `id NAME`: [a-zA-Z0-9_-]{1,32}
MIN_INK_WIDTH, MAX_INK_WIDTH = 1, 40  # stroke width, screenshot pixels
MIN_INK_SIZE, MAX_INK_SIZE = 6, 96  # label font size, screenshot pixels
MIN_INK_RADIUS, MAX_INK_RADIUS = 0, 200  # platter corner radius, screenshot pixels
INK_COLOR_NAMES = {"red", "orange", "yellow", "green", "blue", "purple", "pink", "white", "black", "gray"}
INK_COLORS = ", ".join(sorted(INK_COLOR_NAMES)) + " or #RRGGBB / #RRGGBBAA"
MAX_ELEMENT_ID = 100_000
_ELEMENT = re.compile(r"#(\d{1,6})\b(.*)$", re.S)
_INK_ID = re.compile(rf"[a-zA-Z0-9_-]{{1,{MAX_INK_ID}}}")
_INK_ID_FORM = f"[a-zA-Z0-9_-]{{1,{MAX_INK_ID}}}"
_INK_HEX = re.compile(r"#(?:[0-9a-fA-F]{6}|[0-9a-fA-F]{8})")
_SF_SYMBOL = re.compile(r"\[sf:[A-Za-z0-9_.-]{1,64}\]")
_QUOTED = re.compile(r"""^(["'])((?:\\.|[^\\])*?)\1(.*)$""", re.S)
_INK_N = {"circle": 3, "arrow": 4, "highlight": 4, "line": 4, "arc": 5, "rect": 4, "platter": 4}
_INK_OPTIONS = {"color", "stroke", "width", "id"}  # every shape; circle and rect add `fill`
_INK_USAGE = {
    "circle": "circle needs X Y R", "arrow": "arrow needs X1 Y1 X2 Y2",
    "highlight": "highlight needs X Y W H", "line": "line needs X1 Y1 X2 Y2",
    "arc": "arc needs X Y R START END (degrees, END after START)", "rect": "rect needs X1 Y1 X2 Y2",
    "platter": "platter needs X1 Y1 X2 Y2",
}
SELECTION_OPS = {"copy", "cut", "paste", "clear"}
SELECTION_USAGE = "selection needs X1 Y1 X2 Y2, or selection copy | cut | paste [X Y] | clear"


def quote(text: str) -> str:
    """Double-quoted, with the escapes `_unquote` (and the Swift parser) read."""
    s = text.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n").replace("\t", "\\t")
    return f'"{s}"'


def element_name(el: dict) -> str:
    """The element's visible name: title, label, placeholder, then id."""
    for k in ("title", "label", "placeholder", "id"):
        v = el.get(k)
        if isinstance(v, str) and v.strip():
            return v.strip()
    return ""


def element_role(el: dict) -> str:
    """AXButton -> button, AXTextField -> textfield."""
    r = str(el.get("role") or "")
    return (r[2:] if r.startswith("AX") else r).lower() or "element"


def element_text(cmd: "Command") -> str:
    """What an element id stands for: `button "Send"` (name capped at 80
    characters), or "" for other commands. Role and name come from the
    target app, so callers treat this as untrusted app text."""
    el = cmd.args.get("element") if cmd.verb in ELEMENT_REF_VERBS else None
    if not el:
        return ""
    name = element_name(el)
    return f"{element_role(el)}{' ' + quote(name[:80]) if name else ''}"


def describe_command(cmd: "Command") -> str:
    """The line plus what an element id stands for, for the confirmation pill
    and logs: `press #12 (button "Send")`."""
    what = element_text(cmd)
    return f"{cmd.raw} ({what})" if what else cmd.raw


@dataclass
class Command:
    verb: str
    args: dict[str, Any]
    raw: str
    index: int = 0
    # The line as the model wrote it, when `raw` was rewritten (coordinates
    # converted from the model's grid). Shown back to that model.
    source: str | None = None

    def summary(self) -> str:
        return self.raw

    @property
    def as_written(self) -> str:
        return self.source or self.raw


@dataclass
class Rejected:
    raw: str
    reason: str
    index: int = 0


Parsed = Union[Command, Rejected]

_PREFIX = re.compile(r"^\s*(?:[-*•>]+\s*|\d+[.)]\s+|`+)?")
_NUM = r"-?\d+(?:\.\d+)?"
_SMART = str.maketrans({"“": '"', "”": '"', "„": '"', "‘": "'", "’": "'"})


def _unquote(text: str) -> str:
    s = text.strip()
    if len(s) >= 2 and s[0] == s[-1] and s[0] in "\"'":
        s = s[1:-1]
        out, i = [], 0
        while i < len(s):
            ch = s[i]
            if ch == "\\" and i + 1 < len(s):
                nxt = s[i + 1]
                out.append({"n": "\n", "t": "\t", '"': '"', "'": "'", "\\": "\\"}.get(nxt, "\\" + nxt))
                i += 2
                continue
            out.append(ch)
            i += 1
        return "".join(out)
    return s


def _unterminated_quote(text: str) -> bool:
    """True when `text` opens a quote that never closes (a cut-off line)."""
    s = text.strip()
    if not s or s[0] not in "\"'":
        return False
    i = 1
    while i < len(s):
        if s[i] == "\\":
            i += 2
            continue
        if s[i] == s[0]:
            return False
        i += 1
    return True


def _clean(line: str) -> str:
    s = line.translate(_SMART).strip()
    s = _PREFIX.sub("", s, count=1)
    s = s.rstrip("`").strip()
    # click(10, 20) / click 10,20 -> click 10 20
    s = re.sub(r"^([A-Za-z_]+)\((.*)\)\s*;?$", r"\1 \2", s)
    return s


def _nums(tokens: list[str], n: int) -> list[int] | None:
    if len(tokens) < n:
        return None
    out = []
    for t in tokens[:n]:
        if not re.fullmatch(_NUM, t):
            return None
        value = float(t)
        if not -(2**31) <= value <= 2**31 - 1:
            return None
        out.append(round(value))
    return out


def _label(tail: str) -> str | None:
    """An optional quoted label after a point: "" when absent, None when the
    tail is not one short quoted string."""
    tail = tail.strip()
    if tail.startswith(":"):
        tail = tail[1:].strip()
    if not tail:
        return ""
    if not (len(tail) >= 2 and tail[0] in "\"'" and tail[-1] == tail[0]):
        return None
    text = " ".join(_unquote(tail).split())
    if len(text) > MAX_LABEL_CHARS or not text.isprintable():
        return None
    return text


def _element_line(verb: str, verb_raw: str, verb_word: str, rest: str, raw: str, index: int, elements) -> Parsed | None:
    """`press #N`, `click #N`, `type #N "text"`, `focus #N`, `point #N "label"`."""

    def bad(reason: str) -> Rejected:
        return Rejected(raw=raw, reason=reason, index=index)

    m = _ELEMENT.match(rest)
    if not m:
        return None if verb_word[0].isupper() else bad(f"{verb} needs #N (an element id from the table)")
    n, tail = int(m.group(1)), m.group(2).strip()
    if not 1 <= n <= MAX_ELEMENT_ID:
        return bad(f"no element #{n} in the table")
    text = None
    label = None
    if verb == "point":
        label = _label(tail)
        if label is None:
            return bad('point #N takes an optional quoted label: point #N "label"')
        kind = "el_point"
    elif verb in {"press", "click"}:
        if verb_raw in {"rightclick", "right_click"} or tail:
            return bad("press #N takes no options; use coordinates for right or multiple clicks")
        kind = "el_press"
    elif verb == "focus":
        if tail:
            return bad("focus #N takes no options")
        kind = "el_focus"
    else:
        if tail.startswith(":"):
            tail = tail[1:].strip()
        if not (len(tail) >= 2 and tail[0] in "\"'" and tail[-1] == tail[0]):
            return bad('type #N needs quoted text: type #N "text"')
        text = _unquote(tail)
        if not text:
            return bad("type needs text")
        if len(text) > MAX_TYPE_CHARS:
            return bad(f"type text longer than {MAX_TYPE_CHARS} chars")
        kind = "el_type"
    if elements is None:
        return bad("no element table this turn; use coordinates")
    el = elements.get(n)
    if not isinstance(el, dict):
        return bad(f"no element #{n} in the table")
    if kind not in {"el_focus", "el_point"} and el.get("enabled") is False:
        return bad(f"element #{n} is disabled")
    args: dict[str, Any] = {"el": n, "element": el, "table": getattr(elements, "table", None)}
    if kind == "el_point":
        args["label"] = label or element_name(el)[:MAX_LABEL_CHARS]
        line = f"point #{n}" + (f" {quote(label)}" if label else "")
    elif text is None:
        line = f"{'focus' if kind == 'el_focus' else 'press'} #{n}"
    else:
        args["text"] = text
        line = f"type #{n} {quote(text)}"
    return Command(kind, args, line, index, source=raw if raw != line else None)


def _ink_color(token: str) -> str | None:
    """A colour name or #RRGGBB / #RRGGBBAA, normalised to lowercase."""
    s = token.lower()
    return s if s in INK_COLOR_NAMES or _INK_HEX.fullmatch(s) else None


def _int_in(token: str, lo: int, hi: int) -> int | None:
    if not re.fullmatch(_NUM, token):
        return None
    n = round(float(token))
    return n if lo <= n <= hi else None


def _ink_options(verb: str, tokens: list[str], allowed: set[str], bare: bool = True) -> tuple[dict[str, Any], str | None]:
    """Trailing `[COLOR] [fill COLOR] [stroke COLOR] [width N] [size N] [id NAME]`
    in any order (a platter takes `tint COLOR` and `radius N` instead). A bare
    colour and `stroke COLOR` both set the stroke (or text) colour; the last
    one wins, unless `bare` is off (the platter wants `tint COLOR`). Returns
    ({}, reason) on a bad token."""
    opts: dict[str, Any] = {}
    i = 0
    while i < len(tokens):
        t = tokens[i]
        key = t.lower()
        if key in _INK_OPTIONS | {"fill", "size", "tint", "radius"}:
            if key not in allowed:
                return {}, f"{verb} takes no {key}"
            if i + 1 >= len(tokens):
                return {}, f"{verb}: {key} needs a value"
            v = tokens[i + 1]
            i += 2
            if key in {"fill", "stroke", "tint"}:
                c = _ink_color(v)
                if c is None:
                    return {}, f"unknown color {v!r}: use {INK_COLORS}"
                opts["color" if key == "stroke" else key] = c
            elif key == "width":
                n = _int_in(v, MIN_INK_WIDTH, MAX_INK_WIDTH)
                if n is None:
                    return {}, f"width must be {MIN_INK_WIDTH}-{MAX_INK_WIDTH} pixels"
                opts["width"] = n
            elif key == "size":
                n = _int_in(v, MIN_INK_SIZE, MAX_INK_SIZE)
                if n is None:
                    return {}, f"size must be {MIN_INK_SIZE}-{MAX_INK_SIZE} pixels"
                opts["size"] = n
            elif key == "radius":
                n = _int_in(v, MIN_INK_RADIUS, MAX_INK_RADIUS)
                if n is None:
                    return {}, f"radius must be {MIN_INK_RADIUS}-{MAX_INK_RADIUS} pixels"
                opts["radius"] = n
            else:
                if not _INK_ID.fullmatch(v):
                    return {}, f"id must match {_INK_ID_FORM}"
                opts["id"] = v
            continue
        if not bare and _ink_color(t) is not None:
            return {}, f"{verb} takes its colour as tint COLOR"
        c = _ink_color(t)
        if c is None:
            forms = {"stroke": "stroke COLOR", "fill": "fill COLOR", "width": "width N", "size": "size N",
                     "tint": "tint COLOR", "radius": "radius N", "id": "id NAME"}
            options = ", ".join(forms[k] for k in ("stroke", "fill", "width", "size", "tint", "radius", "id") if k in allowed)
            if not bare:
                return {}, f"unknown {verb} option {t!r}: options: {options}"
            return {}, f"unknown {verb} option {t!r}: a colour is {INK_COLORS}; options: {options}"
        opts["color"] = c
        i += 1
    return opts, None


def _ink_line(verb: str, verb_word: str, rest: str, raw: str, index: int, in_bounds) -> Parsed | None:
    """Overlay ink: `circle`, `arrow`, `highlight`, `clear`, and the Skydive
    shapes `line`, `arc`, `polyline`, `rect`, `label`, `erase`, `platter`,
    plus the `selection` tools. A line that does not start with a number
    ("Circle the total") is prose."""

    def bad(reason: str) -> Rejected:
        return Rejected(raw=raw, reason=reason, index=index)

    if verb == "clear":
        return Command("clear", {}, raw, index) if not rest else None

    if verb == "erase":
        # `erase` removes every drawing; `erase id NAME` one drawing.
        if not rest:
            return Command("erase", {}, raw, index)
        m = re.fullmatch(r"id\s+(\S+)", rest, re.S)
        if not m:
            return None if verb_word[0].isupper() else bad("erase takes an optional id: erase id NAME")
        if not _INK_ID.fullmatch(m.group(1)):
            return bad(f"id must match {_INK_ID_FORM}")
        return Command("erase", {"id": m.group(1)}, raw, index)

    if verb == "selection":
        # `selection X1 Y1 X2 Y2` selects drawings (by their anchor point);
        # copy, cut, paste and clear work on that selection.
        tokens = [t for t in re.split(r"[\s,]+", rest) if t]
        if not tokens:
            return bad(SELECTION_USAGE)
        if re.match(_NUM, tokens[0]):
            v = _nums(tokens, 4)
            if v is None or len(tokens) != 4:
                return bad("selection needs X1 Y1 X2 Y2")
            if not (in_bounds(v[0], v[1]) and in_bounds(v[2], v[3])):
                return bad("selection corner outside screenshot")
            if v[0] == v[2] or v[1] == v[3]:
                return bad("selection needs two different corners")
            return Command("selection", {"x1": min(v[0], v[2]), "y1": min(v[1], v[3]), "x2": max(v[0], v[2]), "y2": max(v[1], v[3])},
                           raw, index)
        op = tokens[0].lower()
        if op not in SELECTION_OPS:
            return None if verb_word[0].isupper() else bad(SELECTION_USAGE)
        if op == "paste":
            if len(tokens) == 1:
                return Command("selection", {"op": "paste"}, raw, index)
            xy = _nums(tokens[1:], 2)
            if xy is None or len(tokens) != 3:
                return bad("selection paste takes X Y, or nothing")
            if not in_bounds(*xy):
                return bad(f"selection paste point {xy[0]},{xy[1]} outside screenshot")
            return Command("selection", {"op": "paste", "x": xy[0], "y": xy[1]}, raw, index)
        if len(tokens) != 1:
            return bad(f"selection {op} takes no coordinates")
        return Command("selection", {"op": op}, raw, index)

    if verb == "label":
        # `label X Y "text" [COLOR] [size N] [id NAME]`; the whole text may
        # be `[sf:symbol]` to draw an SF Symbol instead.
        pm = re.match(rf"({_NUM})[\s,]+({_NUM})(.*)$", rest, re.S)
        if not pm:
            return None
        xy = _nums([pm.group(1), pm.group(2)], 2)
        if xy is None:
            return bad('label needs X Y "text"')
        if not in_bounds(*xy):
            return bad(f"label point {xy[0]},{xy[1]} outside screenshot")
        tail = pm.group(3).strip()
        if tail.startswith(":"):
            tail = tail[1:].strip()
        q = _QUOTED.match(tail)
        if not q:
            if _unterminated_quote(tail):
                return bad("unterminated quoted string")
            return bad('label needs quoted text: label X Y "text"')
        text = " ".join(_unquote(q.group(1) + q.group(2) + q.group(1)).split())
        if not text:
            return bad("label needs text")
        if len(text) > MAX_INK_LABEL_CHARS:
            return bad(f"label text longer than {MAX_INK_LABEL_CHARS} chars")
        if not text.isprintable():
            return bad("label text must be printable")
        if text.startswith("[sf:") and not _SF_SYMBOL.fullmatch(text):
            return bad('an SF Symbol label is the whole text: "[sf:name]", e.g. [sf:star.fill]')
        opts, err = _ink_options("label", q.group(3).split(), {"color", "size", "id"})
        if err:
            return bad(err)
        return Command("label", {"x": xy[0], "y": xy[1], "text": text, **opts}, raw, index)

    tokens = [t for t in re.split(r"[\s,]+", rest) if t]
    if not tokens or not re.match(_NUM, tokens[0]):
        return None

    if verb == "polyline":
        # Every leading number is a coordinate; what follows are options.
        k = 0
        while k < len(tokens) and re.fullmatch(_NUM, tokens[k]):
            k += 1
        if k < 4:
            return bad("polyline needs at least 2 points: polyline X1 Y1 X2 Y2 ...")
        if k % 2:
            return bad("polyline points come in X Y pairs: polyline X1 Y1 X2 Y2 ...")
        if k > 2 * MAX_INK_POINTS:
            return bad(f"polyline takes at most {MAX_INK_POINTS} points")
        v = _nums(tokens, k)
        if v is None:
            return bad("polyline needs X Y pairs: polyline X1 Y1 X2 Y2 ...")
        points = [(v[i], v[i + 1]) for i in range(0, k, 2)]
        for x, y in points:
            if not in_bounds(x, y):
                return bad(f"polyline point {x},{y} outside screenshot")
        if len(set(points)) < 2:
            return bad("polyline needs at least 2 different points")
        opts, err = _ink_options("polyline", tokens[k:], _INK_OPTIONS)
        if err:
            return bad(err)
        # x/y: the first point, so stale checks and the grid conversion have
        # a place like every other coordinate line.
        return Command("polyline", {"points": points, "x": points[0][0], "y": points[0][1], **opts}, raw, index)

    n = _INK_N[verb]
    v = _nums(tokens, n)
    if v is None or len(tokens) < n or (verb in {"arrow", "highlight"} and len(tokens) != n):
        return bad(_INK_USAGE[verb])
    if verb == "arrow":
        if not (in_bounds(v[0], v[1]) and in_bounds(v[2], v[3])):
            return bad("arrow point outside screenshot")
        if (v[0], v[1]) == (v[2], v[3]):
            return bad("arrow needs two different points")
        return Command("arrow", {"x1": v[0], "y1": v[1], "x2": v[2], "y2": v[3]}, raw, index)
    if verb == "highlight":
        if not in_bounds(v[0], v[1]):
            return bad(f"highlight corner {v[0]},{v[1]} outside screenshot")
        if v[2] <= 0 or v[3] <= 0:
            return bad("highlight needs positive W H")
        return Command("highlight", {"x": v[0], "y": v[1], "w": v[2], "h": v[3]}, raw, index)
    # A platter takes `tint COLOR` (never a bare colour), `radius N` and `id NAME`.
    allowed = {"tint", "radius", "id"} if verb == "platter" else _INK_OPTIONS | ({"fill"} if verb in {"circle", "rect"} else set())
    opts, err = _ink_options(verb, tokens[n:], allowed, bare=verb != "platter")
    if err:
        return bad(err)
    if verb == "platter":
        # Two corners, either order; stored top-left then bottom-right. The
        # overlay fills it with the tint at low alpha under the other ink.
        if not (in_bounds(v[0], v[1]) and in_bounds(v[2], v[3])):
            return bad("platter corner outside screenshot")
        if v[0] == v[2] or v[1] == v[3]:
            return bad("platter needs two different corners")
        x1, x2 = sorted((v[0], v[2]))
        y1, y2 = sorted((v[1], v[3]))
        return Command("platter", {"x1": x1, "y1": y1, "x2": x2, "y2": y2, **opts}, raw, index)
    if verb == "circle":
        if not in_bounds(v[0], v[1]):
            return bad(f"circle centre {v[0]},{v[1]} outside screenshot")
        if v[2] <= 0:
            return bad("circle needs a positive R")
        return Command("circle", {"x": v[0], "y": v[1], "r": v[2], **opts}, raw, index)
    if verb == "line":
        if not (in_bounds(v[0], v[1]) and in_bounds(v[2], v[3])):
            return bad("line point outside screenshot")
        if (v[0], v[1]) == (v[2], v[3]):
            return bad("line needs two different points")
        return Command("line", {"x1": v[0], "y1": v[1], "x2": v[2], "y2": v[3], **opts}, raw, index)
    if verb == "rect":
        # Two corners, either order; stored top-left then bottom-right.
        if not (in_bounds(v[0], v[1]) and in_bounds(v[2], v[3])):
            return bad("rect corner outside screenshot")
        if v[0] == v[2] or v[1] == v[3]:
            return bad("rect needs two different corners")
        x1, x2 = sorted((v[0], v[2]))
        y1, y2 = sorted((v[1], v[3]))
        return Command("rect", {"x1": x1, "y1": y1, "x2": x2, "y2": y2, **opts}, raw, index)
    # arc
    if not in_bounds(v[0], v[1]):
        return bad(f"arc centre {v[0]},{v[1]} outside screenshot")
    if v[2] <= 0:
        return bad("arc needs a positive R")
    if v[4] <= v[3]:
        return bad("arc needs END after START (degrees, clockwise from 3 o'clock)")
    if v[4] - v[3] > 360:
        return bad("arc spans at most 360 degrees")
    return Command("arc", {"x": v[0], "y": v[1], "r": v[2], "start": v[3], "end": v[4], **opts}, raw, index)


def parse_line(line: str, *, width: int | None = None, height: int | None = None, index: int = 0,
               elements=None) -> Parsed | None:
    """Parse one line. Returns None for blank lines and prose.

    `elements`: the element table the model was shown this turn (anything
    with `.get(n) -> dict`, optionally `.table` for its id). Without it,
    element lines are rejected so the model falls back to coordinates.
    """
    s = _clean(line)
    if not s or s.startswith("#") or s.startswith("//"):
        return None
    m = re.match(r"([A-Za-z_]+)\b(.*)$", s)
    if not m:
        return None
    verb = m.group(1).lower()
    rest = m.group(2).strip()
    verb_raw = verb
    verb = VERB_ALIASES.get(verb, verb)
    if verb not in VERBS:
        return None
    # A capitalised prose sentence like "Move the mouse to..." has no numbers;
    # treat verb lines that clearly aren't commands as prose, not errors.
    raw = s

    def bad(reason: str) -> Rejected:
        return Rejected(raw=raw, reason=reason, index=index)

    def in_bounds(x: int, y: int) -> bool:
        if width is None or height is None:
            return x >= 0 and y >= 0
        return 0 <= x < width and 0 <= y < height

    if verb == "ink":
        sub = re.match(r"([A-Za-z_]+)\b(.*)$", rest)
        if not sub or sub.group(1).lower() not in INK_VERBS:
            return None if m.group(1)[0].isupper() else bad(
                "ink needs a shape: line, circle, arc, polyline, rect, label, platter, arrow, highlight, selection, erase or clear")
        verb, rest = sub.group(1).lower(), sub.group(2).strip()

    if verb == "focus" or (verb in {"press", "click", "type", "point"} and rest.startswith("#")):
        return _element_line(verb, verb_raw, m.group(1), rest, raw, index, elements)

    if verb == "point" and re.match(_NUM, rest):
        # Guide mode: show a place (the pointer overlay flies there with a label).
        pm = re.match(rf"({_NUM})[\s,]+({_NUM})(.*)$", rest, re.S)
        xy = _nums([pm.group(1), pm.group(2)], 2) if pm else None
        if xy is None:
            return bad('point needs X Y: point X Y "label"')
        if not in_bounds(*xy):
            return bad(f"point {xy[0]},{xy[1]} outside screenshot")
        label = _label(pm.group(3))
        if label is None:
            return bad('point X Y takes an optional quoted label: point X Y "label"')
        return Command("point_at", {"x": xy[0], "y": xy[1], "label": label}, raw, index)

    if verb in INK_VERBS:
        return _ink_line(verb, m.group(1), rest, raw, index, in_bounds)

    if verb in STRING_VERBS:
        quoted = len(rest) >= 2 and rest[0] in "\"'" and rest[-1] == rest[0]
        if not quoted and m.group(1)[0].isupper():
            return None  # "Type the query into..." is prose, not a command
        if rest.startswith(":"):
            rest = rest[1:].strip()
        if _unterminated_quote(rest):
            return bad("unterminated quoted string")
        text = _unquote(rest)
        if verb in {"type"} and not text:
            return bad("type needs text")
        if verb == "type" and len(text) > MAX_TYPE_CHARS:
            return bad(f"type text longer than {MAX_TYPE_CHARS} chars")
        if verb == "point" and not (text.strip() and len(text) <= MAX_POINT_CHARS and text.isprintable()):
            return bad(f"point needs one short instruction (1-{MAX_POINT_CHARS} printable chars)")
        if verb == "open" and not (text.strip() and len(text) <= MAX_OPEN_CHARS and text.isprintable()):
            return bad(f"open needs an app or folder name (1-{MAX_OPEN_CHARS} printable chars)")
        if verb in {"remember", "forget"} and not (text.strip() and len(text) <= MAX_MEMORY_CHARS and text.isprintable()):
            return bad(f"{verb} needs one short fact (1-{MAX_MEMORY_CHARS} printable chars)")
        return Command(verb, {"text": text}, raw, index)

    tokens = [t for t in re.split(r"[\s,]+", rest) if t]

    if verb in {"move", "double"}:
        xy = _nums(tokens, 2)
        if xy is None:
            return bad(f"{verb} needs X Y") if tokens and re.match(_NUM, tokens[0]) else None
        if not in_bounds(*xy):
            return bad(f"point {xy[0]},{xy[1]} outside screenshot")
        return Command(verb, {"x": xy[0], "y": xy[1]}, raw, index)

    if verb == "click":
        xy = _nums(tokens, 2)
        if xy is None:
            return bad("click needs X Y") if tokens and re.match(_NUM, tokens[0]) else None
        if not in_bounds(*xy):
            return bad(f"point {xy[0]},{xy[1]} outside screenshot")
        button = "right" if verb_raw in {"rightclick", "right_click"} else "left"
        count = 1
        for t in tokens[2:]:
            tl = t.lower()
            if tl in {"left", "right", "middle"}:
                button = tl
            elif re.fullmatch(r"x[1-3]", tl):
                count = int(tl[1:])
            else:
                return bad(f"unknown click option {t!r}")
        if not 1 <= count <= 3:
            return bad("click count must be 1-3")
        return Command("click", {"x": xy[0], "y": xy[1], "button": button, "count": count}, raw, index)

    if verb == "drag":
        v = _nums(tokens, 4)
        if v is None:
            return bad("drag needs X1 Y1 X2 Y2")
        if not (in_bounds(v[0], v[1]) and in_bounds(v[2], v[3])):
            return bad("drag point outside screenshot")
        return Command("drag", {"x1": v[0], "y1": v[1], "x2": v[2], "y2": v[3]}, raw, index)

    if verb == "scroll":
        v = _nums(tokens, 4)
        if v is None:
            return bad("scroll needs X Y DX DY")
        if not in_bounds(v[0], v[1]):
            return bad("scroll point outside screenshot")
        return Command("scroll", {"x": v[0], "y": v[1], "dx": v[2], "dy": v[3]}, raw, index)

    if verb == "inspect":
        v = _nums(tokens, 4)
        if v is None:
            return bad("inspect needs X Y W H")
        if v[2] <= 0 or v[3] <= 0:
            return bad("inspect needs positive W H")
        return Command("inspect", {"x": v[0], "y": v[1], "w": v[2], "h": v[3]}, raw, index)

    if verb == "press":
        if not tokens:
            return bad("press needs KEY[+KEY]")
        combo = parse_combo(rest.replace(" ", "")) if "+" in rest else parse_combo(tokens[0])
        if combo is None:
            return bad(f"unknown key in {rest!r}")
        return Command("press", {"keys": combo}, raw, index)

    if verb in {"hold", "release"}:
        if not tokens:
            return bad(f"{verb} needs KEY")
        if tokens[0].lower() == "mouse":
            # hold mouse [left|right|middle] / release mouse: press or release a
            # button at the current pointer (pair with move for drags).
            button = tokens[1].lower() if len(tokens) > 1 else "left"
            if button not in {"left", "right", "middle"}:
                return bad(f"unknown mouse button {tokens[1]!r}")
            return Command(verb, {"key": "mouse", "button": button, "modifier": False}, raw, index)
        key = normalize_key(tokens[0])
        if key is None:
            if verb == "release" and tokens[0].lower() == "all":
                return Command("release", {"key": "all"}, raw, index)
            return bad(f"unknown key {tokens[0]!r}")
        return Command(verb, {"key": key, "modifier": key in MODIFIERS}, raw, index)

    if verb == "wait":
        v = _nums(tokens, 1)
        if v is None:
            return bad("wait needs MS")
        if not 0 <= v[0] <= MAX_WAIT_MS:
            return bad(f"wait must be 0-{MAX_WAIT_MS} ms")
        return Command("wait", {"ms": v[0]}, raw, index)

    if verb == "task":
        sub, _, tail = rest.partition(" ")
        sub = sub.lower()
        if sub == "add":
            if _unterminated_quote(tail):
                return bad("unterminated quoted string")
            text = _unquote(tail)
            if not text:
                return bad("task add needs text")
            return Command("task", {"op": "add", "text": text}, raw, index)
        if sub in {"activate", "done"}:
            tid = tail.strip().strip('"')
            if not re.fullmatch(r"[0-9]{1,18}", tid):
                return bad(f"task {sub} needs a numeric ID")
            return Command("task", {"op": sub, "id": int(tid)}, raw, index)
        return bad("task needs add|activate|done")

    return None


# --------------------------------------------------------------- coordinates
# How a model writes X and Y. "pixels": screenshot pixels (the grammar's
# native space). "norm1000": a 0-1000 grid over the screenshot, x then y,
# which Gemini models use whatever the prompt says. Lines in "norm1000" are
# validated on the grid, then converted to the frame's pixels (the whole
# display or the app crop, whichever the frame is) and rewritten, so the
# safety gate, the logs and the client only ever see pixels.
PIXELS, NORM1000 = "pixels", "norm1000"
COORDINATE_SPACES = (PIXELS, NORM1000)
GRID = 1000


def grid_to_px(value: int, size: int) -> int:
    """0-1000 grid -> [0, size - 1] pixels (same rule as Gemini computer use)."""
    v = max(0, min(GRID - 1, value))
    return max(0, min(size - 1, int(v / GRID * size)))


def grid_len_to_px(value: int, size: int) -> int:
    """A width or height on the grid -> pixels, at least 1."""
    return max(1, round(max(0, min(GRID, value)) / GRID * size))


def format_command(cmd: Command) -> str:
    """Canonical line for a pointer command (used after a coordinate change)."""
    a = cmd.args

    def tail() -> str:
        s = ""
        if a.get("color"):
            s += f" {a['color']}"
        if a.get("fill"):
            s += f" fill {a['fill']}"
        if a.get("tint"):
            s += f" tint {a['tint']}"
        if a.get("width"):
            s += f" width {a['width']}"
        if a.get("size"):
            s += f" size {a['size']}"
        if a.get("radius") is not None:  # 0 is a written radius (square corners)
            s += f" radius {a['radius']}"
        if a.get("id"):
            s += f" id {a['id']}"
        return s

    if cmd.verb in {"move", "double"}:
        return f"{cmd.verb} {a['x']} {a['y']}"
    if cmd.verb == "click":
        tail = f" {a['button']}" + (f" x{a['count']}" if a["count"] > 1 else "")
        return f"click {a['x']} {a['y']}{tail}"
    if cmd.verb == "drag":
        return f"drag {a['x1']} {a['y1']} {a['x2']} {a['y2']}"
    if cmd.verb == "scroll":
        return f"scroll {a['x']} {a['y']} {a['dx']} {a['dy']}"
    if cmd.verb in {"inspect", "highlight"}:
        return f"{cmd.verb} {a['x']} {a['y']} {a['w']} {a['h']}"
    if cmd.verb == "point_at":
        return f"point {a['x']} {a['y']}" + (f" {quote(a['label'])}" if a.get("label") else "")
    if cmd.verb == "circle":
        return f"circle {a['x']} {a['y']} {a['r']}" + tail()
    if cmd.verb == "arrow":
        return f"arrow {a['x1']} {a['y1']} {a['x2']} {a['y2']}"
    if cmd.verb in {"line", "rect"}:
        return f"{cmd.verb} {a['x1']} {a['y1']} {a['x2']} {a['y2']}" + tail()
    if cmd.verb == "arc":
        return f"arc {a['x']} {a['y']} {a['r']} {a['start']} {a['end']}" + tail()
    if cmd.verb == "polyline":
        return "polyline " + " ".join(f"{x} {y}" for x, y in a["points"]) + tail()
    if cmd.verb == "label":
        return f"label {a['x']} {a['y']} {quote(a['text'])}" + tail()
    if cmd.verb == "platter":
        return f"platter {a['x1']} {a['y1']} {a['x2']} {a['y2']}" + tail()
    if cmd.verb == "selection":
        if "x1" in a:
            return f"selection {a['x1']} {a['y1']} {a['x2']} {a['y2']}"
        if a["op"] == "paste" and "x" in a:
            return f"selection paste {a['x']} {a['y']}"
        return f"selection {a['op']}"
    if cmd.verb == "erase":
        return f"erase id {a['id']}" if a.get("id") else "erase"
    return cmd.raw


def grid_to_frame(cmd: Command, width: int, height: int) -> Command:
    """Convert a command written on the 0-1000 grid to frame pixels.

    Points, inspect and highlight sizes are scaled; a circle's radius is
    scaled by the mean of the frame's width and height (the grid stretches
    the two axes differently), as are an arc's radius, a stroke `width` and a
    label `size` and a platter's `radius`. Scroll amounts (DX DY) stay as
    they are, since the grammar defines them as an amount to scroll, not a
    place. A `selection` line converts only when it names a rectangle or a
    paste point.
    """
    if cmd.verb not in COORD_VERBS and not (cmd.verb == "selection" and ("x1" in cmd.args or "x" in cmd.args)):
        return cmd
    a = dict(cmd.args)
    for kx, ky in (("x", "y"), ("x1", "y1"), ("x2", "y2")):
        if kx in a:
            a[kx], a[ky] = grid_to_px(a[kx], width), grid_to_px(a[ky], height)
    if cmd.verb in {"inspect", "highlight"}:
        a["w"], a["h"] = grid_len_to_px(a["w"], width), grid_len_to_px(a["h"], height)
    if cmd.verb == "polyline":
        a["points"] = [(grid_to_px(x, width), grid_to_px(y, height)) for x, y in a["points"]]
        a["x"], a["y"] = a["points"][0]
    mean = round((width + height) / 2)
    if cmd.verb in {"circle", "arc"}:
        a["r"] = grid_len_to_px(a["r"], mean)
    for k in ("width", "size", "radius"):
        if k in a:
            a[k] = grid_len_to_px(a[k], mean)
    out = Command(cmd.verb, a, cmd.raw, cmd.index, source=cmd.raw)
    out.raw = format_command(out)
    return out


@dataclass
class LineParser:
    """Feed streamed text; get complete, validated commands back immediately.

    `width`/`height` are the frame's pixel size. With `space="norm1000"` the
    model's numbers are read on a 0-1000 grid and converted to that size.
    """

    width: int | None = None
    height: int | None = None
    buffer: str = ""
    count: int = 0
    in_fence: bool = False
    prose: list[str] = field(default_factory=list)
    space: str = PIXELS
    elements: Any = None  # the element table shown to the model this turn

    def __post_init__(self) -> None:
        if self.space not in COORDINATE_SPACES:
            raise ValueError(f"unknown coordinate space {self.space!r}; use one of {COORDINATE_SPACES}")
        if self.space == NORM1000 and not (self.width and self.height and self.width > 0 and self.height > 0):
            # Without the frame size, grid points cannot be converted and
            # would reach the client as if they were pixels.
            raise ValueError(f"{NORM1000} needs the frame width and height, got {self.width}x{self.height}")

    def feed(self, chunk: str) -> list[Parsed]:
        self.buffer += chunk
        out: list[Parsed] = []
        while "\n" in self.buffer:
            line, self.buffer = self.buffer.split("\n", 1)
            out.extend(self._line(line))
        return out

    def flush(self) -> list[Parsed]:
        line, self.buffer = self.buffer, ""
        return self._line(line) if line.strip() else []

    def _line(self, line: str) -> list[Parsed]:
        stripped = line.strip()
        if stripped.startswith("```"):
            self.in_fence = not self.in_fence
            rest = stripped.lstrip("`").strip()
            # ```text  -> language tag, ignore; ```click 1 2``` -> command
            if not rest or re.fullmatch(r"[A-Za-z0-9_-]+", rest) and rest.lower() not in VERBS:
                return []
            line = rest
        if self.space == NORM1000:
            # Validate on the grid (0..1000 inclusive), then convert.
            p = parse_line(line, width=GRID + 1, height=GRID + 1, index=self.count, elements=self.elements)
            if isinstance(p, Command):
                p = grid_to_frame(p, self.width, self.height)
        else:
            p = parse_line(line, width=self.width, height=self.height, index=self.count, elements=self.elements)
        if p is None:
            if stripped:
                self.prose.append(stripped)
            return []
        self.count += 1
        return [p]


def parse_all(text: str, *, width: int | None = None, height: int | None = None, space: str = PIXELS,
              elements=None) -> list[Parsed]:
    p = LineParser(width=width, height=height, space=space, elements=elements)
    return p.feed(text) + p.flush()


def coordinate_space(provider, override: str | None = None) -> str:
    """The space a planner writes coordinates in: `override` (config) when it
    names a space, else the provider's own `coordinate_space`, else pixels."""
    if override and override != "auto":
        if override not in COORDINATE_SPACES:
            raise ValueError(f"unknown coordinate space {override!r}; use auto or one of {COORDINATE_SPACES}")
        return override
    space = getattr(provider, "coordinate_space", PIXELS)
    return space if space in COORDINATE_SPACES else PIXELS


def model_space(model: str) -> str:
    """Convention by model id, for adapters that serve many vendors' models."""
    return NORM1000 if "gemini" in model.lower() else PIXELS
