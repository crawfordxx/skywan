import Foundation

/// Line-command grammar, mirror of `skywan/commands.py`.
///
///     move X Y            click X Y [left|right|middle] [xN]     double X Y
///     drag X1 Y1 X2 Y2    scroll X Y DX DY                        type "text"
///     press KEY[+KEY]     hold KEY | release KEY                  wait MS
///     hold mouse [left|right|middle] | release mouse
///     inspect X Y W H     say "short spoken reply"                done "summary"
///     task add "..." | task activate ID | task done ID | note "..."
///     press #N | click #N    type #N "text"    focus #N   (element N of the
///                                                         ax.elements table)
///     open "Safari" | open "Downloads"   (open an app or a folder, see OpenTarget)
///     point X Y ["label"] | point #N ["label"]           (show, never act)
///     circle X Y R    arrow X1 Y1 X2 Y2    highlight X Y W H    clear
///     line X1 Y1 X2 Y2 [COLOR] [width N] [id NAME]
///     circle X Y R [COLOR] [fill COLOR] [stroke COLOR] [width N] [id NAME]
///     arc X Y R START END [COLOR] [stroke COLOR] [width N] [id NAME]
///     polyline X1 Y1 X2 Y2 X3 Y3 ... [COLOR] [stroke COLOR] [width N] [id NAME]
///     rect X1 Y1 X2 Y2 [COLOR] [fill COLOR] [stroke COLOR] [width N] [id NAME]
///     label X Y "text" [COLOR] [size N] [id NAME]    ("[sf:star.fill]" draws a symbol)
///     erase [id NAME]                                (one drawing by id, else all)
///     platter X1 Y1 X2 Y2 [tint COLOR] [radius N] [id NAME]   (a soft tray behind the drawings)
///     selection X1 Y1 X2 Y2 | selection copy | selection cut | selection paste [X Y] | selection clear
///                                                         (edit your own drawings; overlay
///                                                          ink; `ink ` prefix accepted)
///     COLOR: red orange yellow green blue purple pink white black gray, or
///     #RRGGBB / #RRGGBBAA
///
/// Lenient like the Python parser: bullets, numbering, backticks, commas,
/// `click(10, 20)` and smart quotes are accepted; prose returns nil.
public enum MouseButton: String, Codable, Sendable { case left, right, middle }

/// A colour of the ink grammar: a name or `#RRGGBB` / `#RRGGBBAA`, as sRGB
/// 0...1 components the overlay can draw (mirror of `_ink_color`).
public struct InkColor: Equatable, Sendable {
    public var name: String?  // nil when written as hex
    public var r: Double
    public var g: Double
    public var b: Double
    public var a: Double

    public static let names: [String: UInt32] = [
        "red": 0xFF3B30, "orange": 0xFF9500, "yellow": 0xFFCC00, "green": 0x34C759, "blue": 0x007AFF,
        "purple": 0xAF52DE, "pink": 0xFF2D55, "white": 0xFFFFFF, "black": 0x000000, "gray": 0x8E8E93,
    ]

    public init(_ hex: UInt32, alpha: Double = 1, name: String? = nil) {
        self.name = name
        r = Double((hex >> 16) & 0xFF) / 255
        g = Double((hex >> 8) & 0xFF) / 255
        b = Double(hex & 0xFF) / 255
        a = alpha
    }

    /// `red`, `#RRGGBB` or `#RRGGBBAA` in any case; nil for anything else.
    public init?(_ token: String) {
        let t = token.lowercased()
        if let hex = Self.names[t] {
            self.init(hex, name: t)
            return
        }
        guard t.hasPrefix("#"), t.count == 7 || t.count == 9, let v = UInt64(t.dropFirst(), radix: 16) else { return nil }
        if t.count == 7 { self.init(UInt32(v)) } else { self.init(UInt32(v >> 8), alpha: Double(v & 0xFF) / 255) }
    }

    /// `#rrggbb`, or `#rrggbbaa` when partly transparent.
    public var hex: String {
        func h(_ c: Double) -> String { String(format: "%02x", Int((c * 255).rounded())) }
        return "#" + h(r) + h(g) + h(b) + (a < 1 ? h(a) : "")
    }

    /// The canonical grammar spelling (what the Python side stores).
    public var css: String { name ?? hex }

    /// By components: `white` and `#ffffff` are the same colour.
    public static func == (l: InkColor, r: InkColor) -> Bool { l.r == r.r && l.g == r.g && l.b == r.b && l.a == r.a }
}

/// One point of a polyline, in screenshot pixels.
public struct InkPoint: Hashable, Sendable {
    public var x: Int
    public var y: Int
    public init(_ x: Int, _ y: Int) { self.x = x; self.y = y }
}

/// The options every Skydive shape shares: `[COLOR] [fill COLOR] [stroke
/// COLOR] [width N] [size N] [id NAME]`. Width and size are screenshot
/// pixels, nil when not written (the overlay then uses its own default).
public struct InkStyle: Equatable, Sendable {
    public var color: InkColor?  // the stroke; a label's text colour
    public var fill: InkColor?  // circle and rect
    public var width: Int?
    public var size: Int?  // label font size
    public var id: String?  // `erase id NAME` removes it
    public var tint: InkColor?  // platter: its fill and hairline colour
    public var radius: Int?  // platter: corner radius, screenshot pixels (nil = 24)
    public init(color: InkColor? = nil, fill: InkColor? = nil, width: Int? = nil, size: Int? = nil, id: String? = nil,
                tint: InkColor? = nil, radius: Int? = nil) {
        self.color = color
        self.fill = fill
        self.width = width
        self.size = size
        self.id = id
        self.tint = tint
        self.radius = radius
    }
    public static let plain = InkStyle()
}

public enum Command: Equatable, Sendable {
    case move(x: Int, y: Int)
    case click(x: Int, y: Int, button: MouseButton, count: Int)
    case double(x: Int, y: Int)
    case drag(x1: Int, y1: Int, x2: Int, y2: Int)
    case scroll(x: Int, y: Int, dx: Int, dy: Int)
    case type(text: String)
    case press(keys: [String])
    case hold(key: String)
    case release(key: String)  // "all" releases everything
    case holdMouse(button: MouseButton)
    case releaseMouse
    case wait(ms: Int)
    case inspect(x: Int, y: Int, w: Int, h: Int)
    case say(text: String)
    case done(text: String)
    case note(text: String)
    case remember(text: String)  // permanent memory: written by the brain, a no-op here
    case forget(text: String)
    case taskAdd(text: String)
    case taskActivate(id: Int)
    case taskDone(id: Int)
    /// Act on element `n` of the table named in the wire command (no coordinates).
    case pressElement(n: Int)
    case typeElement(n: Int, text: String)
    case focusElement(n: Int)
    /// Open (or bring forward) an app, or open a folder, by name. No OS events,
    /// but it acts: refused in Guide.
    case open(target: String)
    /// Guide: fly the pointer overlay to a place and show a label. Never acts.
    case pointAt(x: Int, y: Int, label: String)
    case pointElement(n: Int, label: String)
    /// Overlay ink. Never acts.
    case circle(x: Int, y: Int, r: Int, style: InkStyle)
    case arrow(x1: Int, y1: Int, x2: Int, y2: Int)
    case highlight(x: Int, y: Int, w: Int, h: Int)
    case clearInk
    /// Skydive ink (drawn on the overlay in every mode). Never acts.
    case line(x1: Int, y1: Int, x2: Int, y2: Int, style: InkStyle)
    case arc(x: Int, y: Int, r: Int, start: Int, end: Int, style: InkStyle)  // degrees, clockwise, 0 = 3 o'clock
    case polyline(points: [InkPoint], style: InkStyle)
    case rect(x1: Int, y1: Int, x2: Int, y2: Int, style: InkStyle)  // top-left, bottom-right
    case label(x: Int, y: Int, text: String, style: InkStyle)  // "[sf:name]" draws an SF Symbol
    case eraseInk(id: String?)  // one drawing by id, or every drawing
    /// A soft rounded tray filled with `style.tint` under every other drawing (mirror of Python `platter`).
    case platter(x1: Int, y1: Int, x2: Int, y2: Int, style: InkStyle)  // top-left, bottom-right; tint, radius, id in the style
    /// `selection` tools over the overlay's own drawings. Never acts.
    case selectionRect(x1: Int, y1: Int, x2: Int, y2: Int)  // select every drawing anchored inside; marching ants around them
    case selectionCopy  // the selected drawings' lines go to the clipboard
    case selectionCut  // copy, then erase them
    case selectionPaste(x: Int?, y: Int?)  // re-draw the clipboard, its top-left at the point (else where it was)
    case selectionClear  // drop the selection (the ants); the clipboard stays

    /// The element id for element commands.
    public var element: Int? {
        switch self {
        case .pressElement(let n), .typeElement(let n, _), .focusElement(let n), .pointElement(let n, _): return n
        default: return nil
        }
    }

    /// What Guide mode lets through: speech, notes, waits, a look, points and
    /// ink. Everything else would post input or change the app and is refused
    /// there. A case added later is refused until it is listed here.
    public var isGuideSafe: Bool {
        switch self {
        case .say, .done, .note, .taskAdd, .taskActivate, .taskDone, .wait, .inspect,
             .remember, .forget,
             .pointAt, .pointElement, .circle, .arrow, .highlight, .clearInk,
             .line, .arc, .polyline, .rect, .label, .eraseInk, .platter,
             .selectionRect, .selectionCopy, .selectionCut, .selectionPaste, .selectionClear:
            return true
        default:
            return false
        }
    }

    /// Point and ink lines: drawn on the overlay, nothing else.
    public var isShow: Bool {
        switch self {
        case .pointAt, .pointElement, .circle, .arrow, .highlight, .clearInk,
             .line, .arc, .polyline, .rect, .label, .eraseInk, .platter,
             .selectionRect, .selectionCopy, .selectionCut, .selectionPaste, .selectionClear:
            return true
        default: return false
        }
    }

    public var verb: String {
        switch self {
        case .move: return "move"
        case .click: return "click"
        case .double: return "double"
        case .drag: return "drag"
        case .scroll: return "scroll"
        case .type: return "type"
        case .press: return "press"
        case .hold, .holdMouse: return "hold"
        case .release, .releaseMouse: return "release"
        case .wait: return "wait"
        case .inspect: return "inspect"
        case .say: return "say"
        case .done: return "done"
        case .note: return "note"
        case .remember: return "remember"
        case .forget: return "forget"
        case .taskAdd, .taskActivate, .taskDone: return "task"
        case .pressElement: return "press"
        case .typeElement: return "type"
        case .focusElement: return "focus"
        case .open: return "open"
        case .pointAt, .pointElement: return "point"
        case .circle: return "circle"
        case .arrow: return "arrow"
        case .highlight: return "highlight"
        case .clearInk: return "clear"
        case .line: return "line"
        case .arc: return "arc"
        case .polyline: return "polyline"
        case .rect: return "rect"
        case .label: return "label"
        case .eraseInk: return "erase"
        case .platter: return "platter"
        case .selectionRect, .selectionCopy, .selectionCut, .selectionPaste, .selectionClear: return "selection"
        }
    }

    /// Commands that change the outside world.
    public var isMutating: Bool { ["click", "double", "drag", "type", "press", "hold", "scroll", "focus", "open"].contains(verb) }

    /// Skydive ink: the canonical grammar line in screenshot pixels, what
    /// Python's `format_command` writes and both parsers read back (a
    /// platter's tint and radius included). `selection copy` puts it on the
    /// clipboard and `selection paste` moves it. nil for every other command.
    public var inkLine: String? {
        func tail(_ s: InkStyle) -> String {
            var t = ""
            if let c = s.color { t += " \(c.css)" }
            if let f = s.fill { t += " fill \(f.css)" }
            if let c = s.tint { t += " tint \(c.css)" }
            if let w = s.width { t += " width \(w)" }
            if let z = s.size { t += " size \(z)" }
            if let r = s.radius { t += " radius \(r)" }
            if let i = s.id { t += " id \(i)" }
            return t
        }
        func quote(_ text: String) -> String {
            let s = text.replacingOccurrences(of: "\\", with: "\\\\").replacingOccurrences(of: "\"", with: "\\\"")
                .replacingOccurrences(of: "\n", with: "\\n").replacingOccurrences(of: "\t", with: "\\t")
            return "\"\(s)\""
        }
        switch self {
        case .circle(let x, let y, let r, let s): return "circle \(x) \(y) \(r)" + tail(s)
        case .arrow(let x1, let y1, let x2, let y2): return "arrow \(x1) \(y1) \(x2) \(y2)"
        case .highlight(let x, let y, let w, let h): return "highlight \(x) \(y) \(w) \(h)"
        case .clearInk: return "clear"
        case .line(let x1, let y1, let x2, let y2, let s): return "line \(x1) \(y1) \(x2) \(y2)" + tail(s)
        case .arc(let x, let y, let r, let a, let b, let s): return "arc \(x) \(y) \(r) \(a) \(b)" + tail(s)
        case .polyline(let pts, let s): return "polyline " + pts.map { "\($0.x) \($0.y)" }.joined(separator: " ") + tail(s)
        case .rect(let x1, let y1, let x2, let y2, let s): return "rect \(x1) \(y1) \(x2) \(y2)" + tail(s)
        case .label(let x, let y, let text, let s): return "label \(x) \(y) \(quote(text))" + tail(s)
        case .eraseInk(let id): return id.map { "erase id \($0)" } ?? "erase"
        case .platter(let x1, let y1, let x2, let y2, let s): return "platter \(x1) \(y1) \(x2) \(y2)" + tail(s)
        case .selectionRect(let x1, let y1, let x2, let y2): return "selection \(x1) \(y1) \(x2) \(y2)"
        case .selectionCopy: return "selection copy"
        case .selectionCut: return "selection cut"
        case .selectionPaste(let x, let y): return x != nil && y != nil ? "selection paste \(x!) \(y!)" : "selection paste"
        case .selectionClear: return "selection clear"
        default: return nil
        }
    }

    /// The drawing moved by whole screenshot pixels with its `id NAME`
    /// renamed (`selection paste` re-draws the clipboard this way); nil for
    /// anything that is not a shape with coordinates.
    public func pasted(dx: Int, dy: Int, id rename: (String) -> String) -> Command? {
        func moved(_ s: InkStyle) -> InkStyle { var t = s; if let i = t.id { t.id = rename(i) }; return t }
        switch self {
        case .circle(let x, let y, let r, let s): return .circle(x: x + dx, y: y + dy, r: r, style: moved(s))
        case .arrow(let x1, let y1, let x2, let y2): return .arrow(x1: x1 + dx, y1: y1 + dy, x2: x2 + dx, y2: y2 + dy)
        case .highlight(let x, let y, let w, let h): return .highlight(x: x + dx, y: y + dy, w: w, h: h)
        case .line(let x1, let y1, let x2, let y2, let s): return .line(x1: x1 + dx, y1: y1 + dy, x2: x2 + dx, y2: y2 + dy, style: moved(s))
        case .arc(let x, let y, let r, let a, let b, let s): return .arc(x: x + dx, y: y + dy, r: r, start: a, end: b, style: moved(s))
        case .polyline(let pts, let s): return .polyline(points: pts.map { InkPoint($0.x + dx, $0.y + dy) }, style: moved(s))
        case .rect(let x1, let y1, let x2, let y2, let s): return .rect(x1: x1 + dx, y1: y1 + dy, x2: x2 + dx, y2: y2 + dy, style: moved(s))
        case .label(let x, let y, let text, let s): return .label(x: x + dx, y: y + dy, text: text, style: moved(s))
        case .platter(let x1, let y1, let x2, let y2, let s): return .platter(x1: x1 + dx, y1: y1 + dy, x2: x2 + dx, y2: y2 + dy, style: moved(s))
        default: return nil
        }
    }

    /// The screenshot point a pointer command acts on (first point for drag).
    public var point: (x: Int, y: Int)? {
        switch self {
        case .move(let x, let y), .click(let x, let y, _, _), .double(let x, let y), .scroll(let x, let y, _, _):
            return (x, y)
        case .drag(let x1, let y1, _, _): return (x1, y1)
        case .inspect(let x, let y, let w, let h): return (x + w / 2, y + h / 2)
        case .pointAt(let x, let y, _): return (x, y)
        default: return nil
        }
    }
}

public struct ParsedLine: Equatable, Sendable {
    public var raw: String
    public var index: Int
    public var result: Result
    public enum Result: Equatable, Sendable {
        case command(Command)
        case rejected(String)
    }
    public var command: Command? { if case .command(let c) = result { return c }; return nil }
}

public enum CommandParser {
    public static let maxWaitMs = 10_000
    public static let maxTypeChars = 2_000
    static let inkVerbs: Set<String> = ["circle", "arrow", "highlight", "clear", "line", "arc", "polyline", "rect", "label", "erase", "platter", "selection"]
    static let verbs: Set<String> = Set([
        "move", "click", "double", "drag", "scroll", "type", "press", "hold", "release",
        "wait", "inspect", "say", "done", "task", "note", "focus", "open", "point", "ink",
        "remember", "forget",
    ]).union(inkVerbs)
    public static let maxElementID = 100_000
    public static let maxOpenChars = 200
    public static let maxLabelChars = 120
    // Skydive ink (mirror of the Python `MAX_INK_*`).
    public static let maxInkPoints = 16  // polyline: 2...16 points
    public static let maxInkLabelChars = 80
    public static let inkWidthRange = 1...40  // stroke width, screenshot pixels
    public static let inkSizeRange = 6...96  // label font size, screenshot pixels
    public static let inkRadiusRange = 0...200  // platter corner radius, screenshot pixels
    static let inkColors = "black, blue, gray, green, orange, pink, purple, red, white, yellow or #RRGGBB / #RRGGBBAA"
    static let inkIDPattern = #"^[a-zA-Z0-9_-]{1,32}$"#
    static let sfSymbolPattern = #"^\[sf:[A-Za-z0-9_.-]{1,64}\]$"#
    // The quoted text of a `label` line, escapes included; what follows are options.
    static let quotedPattern = #"(?s)^(["'])((?:\\.|[^\\])*?)\1"#
    static let inkN = ["circle": 3, "arrow": 4, "highlight": 4, "line": 4, "arc": 5, "rect": 4, "platter": 4]
    static let inkUsage = [
        "circle": "circle needs X Y R", "arrow": "arrow needs X1 Y1 X2 Y2", "highlight": "highlight needs X Y W H",
        "line": "line needs X1 Y1 X2 Y2", "arc": "arc needs X Y R START END (degrees, END after START)", "rect": "rect needs X1 Y1 X2 Y2",
        "platter": "platter needs X1 Y1 X2 Y2",
    ]
    static let selectionOps: Set<String> = ["copy", "cut", "paste", "clear"]
    static let selectionUsage = "selection needs X1 Y1 X2 Y2, or selection copy | cut | paste [X Y] | clear"
    static let verbAliases: [String: String] = [
        "doubleclick": "double", "double_click": "double", "dblclick": "double",
        "rightclick": "click", "right_click": "click", "mouse_move": "move", "hover": "move",
        "key": "press", "hotkey": "press", "keypress": "press", "sleep": "wait",
        "finish": "done", "write": "type",
    ]
    static let stringVerbs: Set<String> = ["type", "say", "done", "note", "open", "remember", "forget"]

    static func unquote(_ text: String) -> String {
        let s = text.trimmingCharacters(in: .whitespaces)
        guard s.count >= 2, let f = s.first, f == s.last, f == "\"" || f == "'" else { return s }
        let inner = Array(s.dropFirst().dropLast())
        var out = ""
        var i = 0
        while i < inner.count {
            let ch = inner[i]
            if ch == "\\", i + 1 < inner.count {
                let n = inner[i + 1]
                switch n {
                case "n": out.append("\n")
                case "t": out.append("\t")
                case "\"", "'", "\\": out.append(n)
                default: out.append("\\"); out.append(n)
                }
                i += 2
                continue
            }
            out.append(ch)
            i += 1
        }
        return out
    }

    static func clean(_ line: String) -> String {
        var s = line
        for (a, b) in [("“", "\""), ("”", "\""), ("„", "\""), ("‘", "'"), ("’", "'")] {
            s = s.replacingOccurrences(of: a, with: b)
        }
        s = s.trimmingCharacters(in: .whitespaces)
        // strip one prefix: bullets, "1." / "1)", or backticks
        if let r = s.range(of: #"^(?:[-*•>]+\s*|\d+[.)]\s+|`+)"#, options: .regularExpression) {
            s.removeSubrange(r)
        }
        while s.hasSuffix("`") { s.removeLast() }
        s = s.trimmingCharacters(in: .whitespaces)
        // click(10, 20) -> click 10, 20
        if let r = s.range(of: #"^([A-Za-z_]+)\((.*)\)\s*;?$"#, options: .regularExpression), r == s.startIndex..<s.endIndex,
            let open = s.firstIndex(of: "("), let close = s.lastIndex(of: ")")
        {
            s = String(s[..<open]) + " " + String(s[s.index(after: open)..<close])
        }
        return s
    }

    static func isNumber(_ t: String) -> Bool {
        t.range(of: #"^-?\d+(?:\.\d+)?$"#, options: .regularExpression) != nil
    }

    static func nums(_ tokens: [String], _ n: Int) -> [Int]? {
        guard tokens.count >= n else { return nil }
        var out: [Int] = []
        for t in tokens.prefix(n) {
            guard isNumber(t), let d = Double(t),
                  d >= Double(Int32.min), d <= Double(Int32.max) else { return nil }
            out.append(Int(d.rounded(.toNearestOrEven)))
        }
        return out
    }

    /// Parse one line. nil for blank lines, comments and prose.
    public static func parse(_ line: String, width: Int? = nil, height: Int? = nil, index: Int = 0) -> ParsedLine? {
        let s = clean(line)
        if s.isEmpty || s.hasPrefix("#") || s.hasPrefix("//") { return nil }
        guard let vr = s.range(of: #"^[A-Za-z_]+"#, options: .regularExpression) else { return nil }
        let verbWord = String(s[vr])
        var rest = String(s[vr.upperBound...]).trimmingCharacters(in: .whitespaces)
        // \b after verb: next char must not be a word char
        if let next = s[vr.upperBound...].first, next.isNumber { return nil }
        let verbRaw = verbWord.lowercased()
        var verb = verbAliases[verbRaw] ?? verbRaw
        guard verbs.contains(verb) else { return nil }

        func ok(_ c: Command) -> ParsedLine { ParsedLine(raw: s, index: index, result: .command(c)) }
        func bad(_ r: String) -> ParsedLine { ParsedLine(raw: s, index: index, result: .rejected(r)) }
        func inBounds(_ x: Int, _ y: Int) -> Bool {
            guard let w = width, let h = height else { return x >= 0 && y >= 0 }
            return x >= 0 && x < w && y >= 0 && y < h
        }

        if verb == "ink" {
            guard let sr = rest.range(of: #"^[A-Za-z_]+"#, options: .regularExpression),
                  inkVerbs.contains(rest[sr].lowercased()),
                  rest[sr.upperBound...].first.map({ !$0.isNumber && !$0.isLetter }) ?? true
            else {
                return verbWord.first?.isUppercase == true ? nil : bad(
                    "ink needs a shape: line, circle, arc, polyline, rect, label, platter, arrow, highlight, selection, erase or clear")
            }
            verb = rest[sr].lowercased()
            rest = String(rest[sr.upperBound...]).trimmingCharacters(in: .whitespaces)
        }

        if verb == "focus" || (["press", "click", "type", "point"].contains(verb) && rest.hasPrefix("#")) {
            return element(verb: verb, verbRaw: verbRaw, verbWord: verbWord, rest: rest, ok: ok, bad: bad)
        }

        if verb == "point" {
            // `point X Y "label"`. The brain's pointer lane (`point "..."`)
            // never reaches the client.
            guard let m = rest.range(of: #"^-?\d+(?:\.\d+)?[\s,]+-?\d+(?:\.\d+)?"#, options: .regularExpression) else {
                return verbWord.first?.isUppercase == true ? nil : bad("point needs X Y or #N")
            }
            let parts = rest[m].split(whereSeparator: { $0 == " " || $0 == "," || $0 == "\t" }).map(String.init)
            guard let xy = nums(parts, 2) else { return bad("point needs X Y") }
            if !inBounds(xy[0], xy[1]) { return bad("point \(xy[0]),\(xy[1]) outside screenshot") }
            guard let label = label(String(rest[m.upperBound...])) else {
                return bad("point X Y takes an optional quoted label: point X Y \"label\"")
            }
            return ok(.pointAt(x: xy[0], y: xy[1], label: label))
        }

        if inkVerbs.contains(verb) {
            return ink(verb: verb, verbWord: verbWord, rest: rest, inBounds: inBounds, ok: ok, bad: bad)
        }

        if stringVerbs.contains(verb) {
            var r = rest
            let quoted = r.count >= 2 && (r.first == "\"" || r.first == "'") && r.last == r.first
            if !quoted, verbWord.first?.isUppercase == true { return nil }
            if r.hasPrefix(":") { r = String(r.dropFirst()).trimmingCharacters(in: .whitespaces) }
            let text = unquote(r)
            switch verb {
            case "type":
                if text.isEmpty { return bad("type needs text") }
                if text.count > maxTypeChars { return bad("type text longer than \(maxTypeChars) chars") }
                return ok(.type(text: text))
            case "open":
                let printable = !text.unicodeScalars.contains { CharacterSet.controlCharacters.contains($0) }
                guard !text.trimmingCharacters(in: .whitespaces).isEmpty, text.count <= maxOpenChars, printable else {
                    return bad("open needs an app or folder name (1-\(maxOpenChars) printable chars)")
                }
                return ok(.open(target: text))
            case "say": return ok(.say(text: text))
            case "done": return ok(.done(text: text))
            case "remember": return ok(.remember(text: text))
            case "forget": return ok(.forget(text: text))
            default: return ok(.note(text: text))
            }
        }

        let tokens = rest.split(whereSeparator: { $0 == " " || $0 == "," || $0 == "\t" }).map(String.init)
        let firstIsNum = tokens.first.map { $0.range(of: #"^-?\d"#, options: .regularExpression) != nil } ?? false

        switch verb {
        case "move", "double":
            guard let xy = nums(tokens, 2) else { return firstIsNum ? bad("\(verb) needs X Y") : nil }
            if !inBounds(xy[0], xy[1]) { return bad("point \(xy[0]),\(xy[1]) outside screenshot") }
            return ok(verb == "move" ? .move(x: xy[0], y: xy[1]) : .double(x: xy[0], y: xy[1]))
        case "click":
            guard let xy = nums(tokens, 2) else { return firstIsNum ? bad("click needs X Y") : nil }
            if !inBounds(xy[0], xy[1]) { return bad("point \(xy[0]),\(xy[1]) outside screenshot") }
            var button: MouseButton = (verbRaw == "rightclick" || verbRaw == "right_click") ? .right : .left
            var count = 1
            for t in tokens.dropFirst(2) {
                let tl = t.lowercased()
                if let b = MouseButton(rawValue: tl) {
                    button = b
                } else if tl.range(of: #"^x\d+$"#, options: .regularExpression) != nil, let n = Int(tl.dropFirst()) {
                    count = n
                } else {
                    return bad("unknown click option '\(t)'")
                }
            }
            if !(1...3).contains(count) { return bad("click count must be 1-3") }
            return ok(.click(x: xy[0], y: xy[1], button: button, count: count))
        case "drag":
            guard let v = nums(tokens, 4) else { return bad("drag needs X1 Y1 X2 Y2") }
            if !(inBounds(v[0], v[1]) && inBounds(v[2], v[3])) { return bad("drag point outside screenshot") }
            return ok(.drag(x1: v[0], y1: v[1], x2: v[2], y2: v[3]))
        case "scroll":
            guard let v = nums(tokens, 4) else { return bad("scroll needs X Y DX DY") }
            if !inBounds(v[0], v[1]) { return bad("scroll point outside screenshot") }
            return ok(.scroll(x: v[0], y: v[1], dx: v[2], dy: v[3]))
        case "inspect":
            guard let v = nums(tokens, 4) else { return bad("inspect needs X Y W H") }
            if v[2] <= 0 || v[3] <= 0 { return bad("inspect needs positive W H") }
            return ok(.inspect(x: v[0], y: v[1], w: v[2], h: v[3]))
        case "press":
            guard let first = tokens.first else { return bad("press needs KEY[+KEY]") }
            let combo = rest.contains("+") ? Keys.parseCombo(rest.replacingOccurrences(of: " ", with: "")) : Keys.parseCombo(first)
            guard let keys = combo else { return bad("unknown key in '\(rest)'") }
            return ok(.press(keys: keys))
        case "hold", "release":
            guard let first = tokens.first else { return bad("\(verb) needs KEY") }
            if first.lowercased() == "mouse" {
                if verb == "release" { return ok(.releaseMouse) }
                let b = tokens.count > 1 ? tokens[1].lowercased() : "left"
                guard let button = MouseButton(rawValue: b) else { return bad("unknown mouse button '\(tokens[1])'") }
                return ok(.holdMouse(button: button))
            }
            if verb == "release", first.lowercased() == "all" { return ok(.release(key: "all")) }
            guard let key = Keys.normalize(first) else { return bad("unknown key '\(first)'") }
            return ok(verb == "hold" ? .hold(key: key) : .release(key: key))
        case "wait":
            guard let v = nums(tokens, 1) else { return bad("wait needs MS") }
            if !(0...maxWaitMs).contains(v[0]) { return bad("wait must be 0-\(maxWaitMs) ms") }
            return ok(.wait(ms: v[0]))
        case "task":
            let parts = rest.split(separator: " ", maxSplits: 1).map(String.init)
            let sub = parts.first?.lowercased() ?? ""
            let tail = parts.count > 1 ? parts[1] : ""
            switch sub {
            case "add":
                let text = unquote(tail)
                if text.isEmpty { return bad("task add needs text") }
                return ok(.taskAdd(text: text))
            case "activate", "done":
                let tid = tail.trimmingCharacters(in: .whitespaces).trimmingCharacters(in: CharacterSet(charactersIn: "\""))
                guard let id = Int(tid), id >= 0 else { return bad("task \(sub) needs a numeric ID") }
                return ok(sub == "activate" ? .taskActivate(id: id) : .taskDone(id: id))
            default:
                return bad("task needs add|activate|done")
            }
        default:
            return nil
        }
    }
}

extension CommandParser {
    /// An optional quoted label after a point (mirror of `_label`): "" when
    /// absent, nil when the tail is not one short quoted string.
    static func label(_ raw: String) -> String? {
        var tail = raw.trimmingCharacters(in: .whitespaces)
        if tail.hasPrefix(":") { tail = String(tail.dropFirst()).trimmingCharacters(in: .whitespaces) }
        if tail.isEmpty { return "" }
        guard tail.count >= 2, let f = tail.first, f == "\"" || f == "'", tail.last == f else { return nil }
        let text = unquote(tail).split(whereSeparator: { $0.isWhitespace }).joined(separator: " ")
        guard text.count <= maxLabelChars, !text.unicodeScalars.contains(where: { CharacterSet.controlCharacters.contains($0) })
        else { return nil }
        return text
    }

    /// A whole number inside `range` (`width N`, `size N`), else nil.
    static func intIn(_ t: String, _ range: ClosedRange<Int>) -> Int? {
        guard isNumber(t), let d = Double(t), d.isFinite, d >= Double(Int32.min), d <= Double(Int32.max) else { return nil }
        let n = Int(d.rounded(.toNearestOrEven))
        return range.contains(n) ? n : nil
    }

    /// True when `text` opens a quote that never closes (a cut-off line).
    static func unterminatedQuote(_ text: String) -> Bool {
        let s = Array(text)
        guard let f = s.first, f == "\"" || f == "'" else { return false }
        var i = 1
        while i < s.count {
            if s[i] == "\\" { i += 2; continue }
            if s[i] == f { return false }
            i += 1
        }
        return true
    }

    /// Trailing `[COLOR] [fill COLOR] [stroke COLOR] [width N] [size N] [id NAME]`
    /// in any order (mirror of `_ink_options`). A bare colour and `stroke COLOR`
    /// both set the stroke (or text) colour; the last one wins, unless `bare`
    /// is off (a platter takes `tint COLOR` and `radius N` instead). `allowed`
    /// lists the keywords the shape takes besides a colour.
    static func inkOptions(_ verb: String, _ tokens: [String], allowed: Set<String>, bare: Bool = true) -> (style: InkStyle?, reason: String?) {
        var s = InkStyle()
        var i = 0
        while i < tokens.count {
            let t = tokens[i]
            let key = t.lowercased()
            if ["fill", "stroke", "width", "size", "tint", "radius", "id"].contains(key) {
                guard allowed.contains(key) else { return (nil, "\(verb) takes no \(key)") }
                guard i + 1 < tokens.count else { return (nil, "\(verb): \(key) needs a value") }
                let v = tokens[i + 1]
                i += 2
                switch key {
                case "fill", "stroke", "tint":
                    guard let c = InkColor(v) else { return (nil, "unknown color '\(v)': use \(inkColors)") }
                    if key == "stroke" { s.color = c } else if key == "fill" { s.fill = c } else { s.tint = c }
                case "width":
                    guard let n = intIn(v, inkWidthRange) else { return (nil, "width must be 1-40 pixels") }
                    s.width = n
                case "size":
                    guard let n = intIn(v, inkSizeRange) else { return (nil, "size must be 6-96 pixels") }
                    s.size = n
                case "radius":
                    guard let n = intIn(v, inkRadiusRange) else { return (nil, "radius must be 0-200 pixels") }
                    s.radius = n
                default:
                    guard v.range(of: inkIDPattern, options: .regularExpression) != nil else { return (nil, "id must match [a-zA-Z0-9_-]{1,32}") }
                    s.id = v
                }
                continue
            }
            if !bare, InkColor(t) != nil { return (nil, "\(verb) takes its colour as tint COLOR") }
            guard let c = InkColor(t) else {
                let forms = [("stroke", "stroke COLOR"), ("fill", "fill COLOR"), ("width", "width N"), ("size", "size N"),
                             ("tint", "tint COLOR"), ("radius", "radius N"), ("id", "id NAME")]
                let options = forms.filter { allowed.contains($0.0) }.map(\.1).joined(separator: ", ")
                if !bare { return (nil, "unknown \(verb) option '\(t)': options: \(options)") }
                return (nil, "unknown \(verb) option '\(t)': a colour is \(inkColors); options: \(options)")
            }
            s.color = c
            i += 1
        }
        return (s, nil)
    }

    /// Overlay ink (mirror of `_ink_line`): `circle X Y R`, `arrow X1 Y1 X2 Y2`,
    /// `highlight X Y W H`, `clear`, and the Skydive shapes `line`, `arc`,
    /// `polyline`, `rect`, `label`, `erase`, `platter`, plus the `selection`
    /// tools. A line that does not start with a number is prose.
    static func ink(verb: String, verbWord: String, rest: String, inBounds: (Int, Int) -> Bool,
                    ok: (Command) -> ParsedLine, bad: (String) -> ParsedLine) -> ParsedLine? {
        let tokens = rest.split(whereSeparator: { $0 == " " || $0 == "," || $0 == "\t" }).map(String.init)
        func startsWithNumber() -> Bool {
            tokens.first.map { $0.range(of: #"^-?\d"#, options: .regularExpression) != nil } ?? false
        }
        if verb == "clear" { return rest.isEmpty ? ok(.clearInk) : nil }

        if verb == "erase" {
            // `erase` removes every drawing; `erase id NAME` one drawing.
            if rest.isEmpty { return ok(.eraseInk(id: nil)) }
            guard let m = rest.range(of: #"^id\s+(\S+)\z"#, options: .regularExpression) else {
                return verbWord.first?.isUppercase == true ? nil : bad("erase takes an optional id: erase id NAME")
            }
            let name = rest[m].split(whereSeparator: \.isWhitespace).last.map(String.init) ?? ""
            guard name.range(of: inkIDPattern, options: .regularExpression) != nil else { return bad("id must match [a-zA-Z0-9_-]{1,32}") }
            return ok(.eraseInk(id: name))
        }

        if verb == "selection" {
            // `selection X1 Y1 X2 Y2` selects drawings (by their anchor point);
            // copy, cut, paste and clear work on that selection.
            guard let first = tokens.first else { return bad(selectionUsage) }
            if isNumber(first) {
                guard let v = nums(tokens, 4), tokens.count == 4 else { return bad("selection needs X1 Y1 X2 Y2") }
                if !(inBounds(v[0], v[1]) && inBounds(v[2], v[3])) { return bad("selection corner outside screenshot") }
                if v[0] == v[2] || v[1] == v[3] { return bad("selection needs two different corners") }
                return ok(.selectionRect(x1: min(v[0], v[2]), y1: min(v[1], v[3]), x2: max(v[0], v[2]), y2: max(v[1], v[3])))
            }
            let op = first.lowercased()
            guard selectionOps.contains(op) else {
                return verbWord.first?.isUppercase == true ? nil : bad(selectionUsage)
            }
            if op == "paste" {
                if tokens.count == 1 { return ok(.selectionPaste(x: nil, y: nil)) }
                guard let xy = nums(Array(tokens.dropFirst()), 2), tokens.count == 3 else { return bad("selection paste takes X Y, or nothing") }
                if !inBounds(xy[0], xy[1]) { return bad("selection paste point \(xy[0]),\(xy[1]) outside screenshot") }
                return ok(.selectionPaste(x: xy[0], y: xy[1]))
            }
            guard tokens.count == 1 else { return bad("selection \(op) takes no coordinates") }
            return ok(op == "copy" ? .selectionCopy : op == "cut" ? .selectionCut : .selectionClear)
        }

        if verb == "label" {
            // `label X Y "text" [COLOR] [size N] [id NAME]`; the whole text may
            // be `[sf:symbol]` to draw an SF Symbol instead.
            guard let m = rest.range(of: #"^-?\d+(?:\.\d+)?[\s,]+-?\d+(?:\.\d+)?"#, options: .regularExpression) else { return nil }
            let parts = rest[m].split(whereSeparator: { $0 == " " || $0 == "," || $0 == "\t" }).map(String.init)
            guard let xy = nums(parts, 2) else { return bad("label needs X Y \"text\"") }
            if !inBounds(xy[0], xy[1]) { return bad("label point \(xy[0]),\(xy[1]) outside screenshot") }
            var tail = String(rest[m.upperBound...]).trimmingCharacters(in: .whitespaces)
            if tail.hasPrefix(":") { tail = String(tail.dropFirst()).trimmingCharacters(in: .whitespaces) }
            guard let q = tail.range(of: quotedPattern, options: .regularExpression) else {
                if unterminatedQuote(tail) { return bad("unterminated quoted string") }
                return bad("label needs quoted text: label X Y \"text\"")
            }
            let text = unquote(String(tail[..<q.upperBound])).split(whereSeparator: \.isWhitespace).joined(separator: " ")
            if text.isEmpty { return bad("label needs text") }
            if text.count > maxInkLabelChars { return bad("label text longer than \(maxInkLabelChars) chars") }
            if text.unicodeScalars.contains(where: { CharacterSet.controlCharacters.contains($0) }) { return bad("label text must be printable") }
            if text.hasPrefix("[sf:"), text.range(of: sfSymbolPattern, options: .regularExpression) == nil {
                return bad("an SF Symbol label is the whole text: \"[sf:name]\", e.g. [sf:star.fill]")
            }
            let options = tail[q.upperBound...].split(whereSeparator: \.isWhitespace).map(String.init)
            let (labelStyle, why) = inkOptions("label", options, allowed: ["size", "id"])
            if let why { return bad(why) }
            return ok(.label(x: xy[0], y: xy[1], text: text, style: labelStyle ?? .plain))
        }

        guard startsWithNumber() else { return nil }

        if verb == "polyline" {
            // Every leading number is a coordinate; what follows are options.
            var k = 0
            while k < tokens.count, isNumber(tokens[k]) { k += 1 }
            guard k >= 4 else { return bad("polyline needs at least 2 points: polyline X1 Y1 X2 Y2 ...") }
            guard k % 2 == 0 else { return bad("polyline points come in X Y pairs: polyline X1 Y1 X2 Y2 ...") }
            guard k <= 2 * maxInkPoints else { return bad("polyline takes at most \(maxInkPoints) points") }
            guard let v = nums(Array(tokens.prefix(k)), k) else { return bad("polyline needs X Y pairs: polyline X1 Y1 X2 Y2 ...") }
            var points: [InkPoint] = []
            for i in stride(from: 0, to: k, by: 2) { points.append(InkPoint(v[i], v[i + 1])) }
            for p in points where !inBounds(p.x, p.y) { return bad("polyline point \(p.x),\(p.y) outside screenshot") }
            guard Set(points).count >= 2 else { return bad("polyline needs at least 2 different points") }
            let (polyStyle, why) = inkOptions("polyline", Array(tokens[k...]), allowed: ["stroke", "width", "id"])
            if let why { return bad(why) }
            return ok(.polyline(points: points, style: polyStyle ?? .plain))
        }

        let n = inkN[verb]!
        guard let v = nums(tokens, n), tokens.count >= n, !(["arrow", "highlight"].contains(verb) && tokens.count != n) else {
            return bad(inkUsage[verb]!)
        }
        if verb == "arrow" {
            if !(inBounds(v[0], v[1]) && inBounds(v[2], v[3])) { return bad("arrow point outside screenshot") }
            if v[0] == v[2] && v[1] == v[3] { return bad("arrow needs two different points") }
            return ok(.arrow(x1: v[0], y1: v[1], x2: v[2], y2: v[3]))
        }
        if verb == "highlight" {
            if !inBounds(v[0], v[1]) { return bad("highlight corner \(v[0]),\(v[1]) outside screenshot") }
            if v[2] <= 0 || v[3] <= 0 { return bad("highlight needs positive W H") }
            return ok(.highlight(x: v[0], y: v[1], w: v[2], h: v[3]))
        }
        if verb == "platter" {
            // Two corners, either order; stored top-left then bottom-right. The
            // overlay fills it with the tint at low alpha under the other ink.
            if !(inBounds(v[0], v[1]) && inBounds(v[2], v[3])) { return bad("platter corner outside screenshot") }
            if v[0] == v[2] || v[1] == v[3] { return bad("platter needs two different corners") }
            let (tray, why) = inkOptions("platter", Array(tokens.dropFirst(n)), allowed: ["tint", "radius", "id"], bare: false)
            if let why { return bad(why) }
            let t = tray ?? .plain
            return ok(.platter(x1: min(v[0], v[2]), y1: min(v[1], v[3]), x2: max(v[0], v[2]), y2: max(v[1], v[3]), style: t))
        }
        var allowed: Set<String> = ["stroke", "width", "id"]
        if verb == "circle" || verb == "rect" { allowed.insert("fill") }
        let style: InkStyle
        let (parsed, why) = inkOptions(verb, Array(tokens.dropFirst(n)), allowed: allowed)
        if let why { return bad(why) }
        style = parsed ?? .plain
        switch verb {
        case "circle":
            if !inBounds(v[0], v[1]) { return bad("circle centre \(v[0]),\(v[1]) outside screenshot") }
            if v[2] <= 0 { return bad("circle needs a positive R") }
            return ok(.circle(x: v[0], y: v[1], r: v[2], style: style))
        case "line":
            if !(inBounds(v[0], v[1]) && inBounds(v[2], v[3])) { return bad("line point outside screenshot") }
            if v[0] == v[2] && v[1] == v[3] { return bad("line needs two different points") }
            return ok(.line(x1: v[0], y1: v[1], x2: v[2], y2: v[3], style: style))
        case "rect":
            // Two corners, either order; stored top-left then bottom-right.
            if !(inBounds(v[0], v[1]) && inBounds(v[2], v[3])) { return bad("rect corner outside screenshot") }
            if v[0] == v[2] || v[1] == v[3] { return bad("rect needs two different corners") }
            return ok(.rect(x1: min(v[0], v[2]), y1: min(v[1], v[3]), x2: max(v[0], v[2]), y2: max(v[1], v[3]), style: style))
        default:  // arc: degrees, clockwise, 0 = 3 o'clock
            if !inBounds(v[0], v[1]) { return bad("arc centre \(v[0]),\(v[1]) outside screenshot") }
            if v[2] <= 0 { return bad("arc needs a positive R") }
            if v[4] <= v[3] { return bad("arc needs END after START (degrees, clockwise from 3 o'clock)") }
            if v[4] - v[3] > 360 { return bad("arc spans at most 360 degrees") }
            return ok(.arc(x: v[0], y: v[1], r: v[2], start: v[3], end: v[4], style: style))
        }
    }

    /// `press #N`, `click #N`, `type #N "text"`, `focus #N`, `point #N` (mirror of `_element_line`).
    static func element(verb: String, verbRaw: String, verbWord: String, rest: String,
                        ok: (Command) -> ParsedLine, bad: (String) -> ParsedLine) -> ParsedLine? {
        guard let m = rest.range(of: #"^#(\d{1,6})\b"#, options: .regularExpression),
              let n = Int(rest[rest.index(after: m.lowerBound)..<m.upperBound])
        else {
            return verbWord.first?.isUppercase == true ? nil : bad("\(verb) needs #N (an element id from the table)")
        }
        guard (1...maxElementID).contains(n) else { return bad("no element #\(n) in the table") }
        var tail = String(rest[m.upperBound...]).trimmingCharacters(in: .whitespaces)
        switch verb {
        case "point":
            guard let l = label(tail) else { return bad("point #N takes an optional quoted label: point #N \"label\"") }
            return ok(.pointElement(n: n, label: l))
        case "press", "click":
            if verbRaw == "rightclick" || verbRaw == "right_click" || !tail.isEmpty {
                return bad("press #N takes no options; use coordinates for right or multiple clicks")
            }
            return ok(.pressElement(n: n))
        case "focus":
            return tail.isEmpty ? ok(.focusElement(n: n)) : bad("focus #N takes no options")
        default:
            if tail.hasPrefix(":") { tail = String(tail.dropFirst()).trimmingCharacters(in: .whitespaces) }
            let quoted = tail.count >= 2 && (tail.first == "\"" || tail.first == "'") && tail.last == tail.first
            guard quoted else { return bad("type #N needs quoted text: type #N \"text\"") }
            let text = unquote(tail)
            if text.isEmpty { return bad("type needs text") }
            if text.count > maxTypeChars { return bad("type text longer than \(maxTypeChars) chars") }
            return ok(.typeElement(n: n, text: text))
        }
    }
}

/// Feed streamed text; get complete, validated lines back immediately.
public struct LineParser {
    public var width: Int?
    public var height: Int?
    public private(set) var buffer = ""
    public private(set) var count = 0
    public private(set) var prose: [String] = []
    var inFence = false

    public init(width: Int? = nil, height: Int? = nil) {
        self.width = width
        self.height = height
    }

    public mutating func feed(_ chunk: String) -> [ParsedLine] {
        buffer += chunk
        var out: [ParsedLine] = []
        while let nl = buffer.firstIndex(of: "\n") {
            let line = String(buffer[..<nl])
            buffer = String(buffer[buffer.index(after: nl)...])
            out += handle(line)
        }
        return out
    }

    public mutating func flush() -> [ParsedLine] {
        let line = buffer
        buffer = ""
        return line.trimmingCharacters(in: .whitespaces).isEmpty ? [] : handle(line)
    }

    mutating func handle(_ rawLine: String) -> [ParsedLine] {
        var line = rawLine
        let stripped = line.trimmingCharacters(in: .whitespaces)
        if stripped.hasPrefix("```") {
            inFence.toggle()
            let rest = String(stripped.drop(while: { $0 == "`" })).trimmingCharacters(in: .whitespaces)
            let isTag = rest.range(of: #"^[A-Za-z0-9_-]+$"#, options: .regularExpression) != nil
            if rest.isEmpty || (isTag && !CommandParser.verbs.contains(rest.lowercased())) { return [] }
            line = rest
        }
        guard let p = CommandParser.parse(line, width: width, height: height, index: count) else {
            if !stripped.isEmpty { prose.append(stripped) }
            return []
        }
        count += 1
        return [p]
    }
}
