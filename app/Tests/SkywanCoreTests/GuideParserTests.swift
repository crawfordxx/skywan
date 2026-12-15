import Testing
@testable import SkywanCore

/// Guide lines (point, ink): the mirror of tests/test_guide.py's grammar tests.
@Suite struct GuideParserTests {
    func cmd(_ s: String, w: Int? = 128, h: Int? = 96) -> Command? { CommandParser.parse(s, width: w, height: h)?.command }
    func rejected(_ s: String, w: Int? = 128, h: Int? = 96) -> String? {
        if case .rejected(let r)? = CommandParser.parse(s, width: w, height: h)?.result { return r }
        return nil
    }

    @Test func pointLines() {
        #expect(cmd(#"point 40 18 "Search box""#) == .pointAt(x: 40, y: 18, label: "Search box"))
        #expect(cmd("point 40 18") == .pointAt(x: 40, y: 18, label: ""))
        #expect(cmd("point(40, 18)") == .pointAt(x: 40, y: 18, label: ""))
        #expect(cmd("- point 40, 18: 'Here'") == .pointAt(x: 40, y: 18, label: "Here"))
        #expect(cmd(#"point #3 "Type here""#) == .pointElement(n: 3, label: "Type here"))
        #expect(cmd("point #3") == .pointElement(n: 3, label: ""))
        #expect(cmd("point #3")?.element == 3)
        #expect(rejected(#"point 500 18 "x""#)?.contains("outside screenshot") == true)
        #expect(rejected("point 40 18 Search box")?.contains("optional quoted label") == true)
        #expect(rejected("point 40 18 \"" + String(repeating: "x", count: 121) + "\"") != nil)
        #expect(rejected("point #3 Type here") != nil)
        // The brain's pointer lane never reaches the client: refused, not run.
        #expect(rejected(#"point "Click Apply""#) != nil)
        #expect(cmd("Point at the box on the left") == nil)  // prose
    }

    @Test func inkLines() {
        #expect(cmd("circle 40 18 12") == .circle(x: 40, y: 18, r: 12, style: .plain))
        #expect(cmd("arrow 10 80 40 18") == .arrow(x1: 10, y1: 80, x2: 40, y2: 18))
        #expect(cmd("highlight 4 10 80 16") == .highlight(x: 4, y: 10, w: 80, h: 16))
        #expect(cmd("clear") == .clearInk)
        #expect(cmd("ink circle 40 18 12") == .circle(x: 40, y: 18, r: 12, style: .plain))
        #expect(cmd("ink clear") == .clearInk)
        #expect(cmd("ink arrow 10 80 40 18") == .arrow(x1: 10, y1: 80, x2: 40, y2: 18))
        // Skydive shapes, with and without the `ink` prefix.
        #expect(cmd("line 10 80 40 18") == .line(x1: 10, y1: 80, x2: 40, y2: 18, style: .plain))
        #expect(cmd("ink line 10 80 40 18 red width 2 id l1") == .line(x1: 10, y1: 80, x2: 40, y2: 18, style: InkStyle(color: InkColor("red"), width: 2, id: "l1")))
        #expect(cmd("circle 40 18 12 fill #ff0000 stroke white") == .circle(x: 40, y: 18, r: 12, style: InkStyle(color: InkColor(0xFFFFFF), fill: InkColor(0xFF0000))))
        #expect(cmd("arc 40 18 12 -90 0 green") == .arc(x: 40, y: 18, r: 12, start: -90, end: 0, style: InkStyle(color: InkColor("green"))))
        #expect(cmd("polyline 10 80 40 18 4 4") == .polyline(points: [InkPoint(10, 80), InkPoint(40, 18), InkPoint(4, 4)], style: .plain))
        #expect(cmd("rect 40 18 4 10") == .rect(x1: 4, y1: 10, x2: 40, y2: 18, style: .plain))
        #expect(cmd(#"label 40 18 "Click here" red size 24 id t1"#) == .label(x: 40, y: 18, text: "Click here", style: InkStyle(color: InkColor("red"), size: 24, id: "t1")))
        #expect(cmd(#"label 40 18 "[sf:star.fill]""#) == .label(x: 40, y: 18, text: "[sf:star.fill]", style: .plain))
        #expect(cmd("erase") == .eraseInk(id: nil) && cmd("ink erase") == .eraseInk(id: nil))
        #expect(cmd("erase id t1") == .eraseInk(id: "t1"))
        // A platter under them, and the selection tools over them, with and without the `ink` prefix.
        #expect(cmd("platter 4 10 80 18 tint blue radius 12 id tray") == .platter(x1: 4, y1: 10, x2: 80, y2: 18, style: InkStyle(id: "tray", tint: InkColor("blue"), radius: 12)))
        #expect(cmd("ink platter 80 18 4 10") == .platter(x1: 4, y1: 10, x2: 80, y2: 18, style: .plain))
        #expect(cmd("selection 4 10 80 18") == .selectionRect(x1: 4, y1: 10, x2: 80, y2: 18))
        #expect(cmd("ink selection copy") == .selectionCopy && cmd("selection cut") == .selectionCut && cmd("selection clear") == .selectionClear)
        #expect(cmd("selection paste") == .selectionPaste(x: nil, y: nil) && cmd("selection paste 40 18") == .selectionPaste(x: 40, y: 18))
        for prose in ["Circle the total in red", "clear the field first", "Highlight what matters", "Arrow keys move it",
                      "Line them up", "Rect the window", "Label the button", "Erase the drawings", "Platter of sandwiches",
                      "Selection of the finest"] {
            #expect(CommandParser.parse(prose, width: 128, height: 96) == nil, "\(prose)")
        }
        #expect(rejected("circle 400 18 12")?.contains("outside screenshot") == true)
        #expect(rejected("circle 40 18 0")?.contains("positive R") == true)
        #expect(rejected("circle 40 18") == "circle needs X Y R")
        #expect(rejected("arrow 10 10 10 10")?.contains("two different points") == true)
        #expect(rejected("highlight 4 10 0 16")?.contains("positive W H") == true)
        #expect(rejected("ink wiggle 1 2")?.contains("ink needs") == true)
        #expect(rejected("platter 4 10 80 18 width 2") == "platter takes no width")
        #expect(rejected("platter 4 10 80 18 red") == "platter takes its colour as tint COLOR")
        #expect(rejected("selection copy 3") == "selection copy takes no coordinates")
        #expect(rejected("selection 4 10 80") == "selection needs X1 Y1 X2 Y2")
    }

    @Test func inkGrammarRejections() {
        // Out of frame, bad colour, arc END <= START, polyline point count, bad id, label text.
        #expect(rejected("line 10 10 400 18")?.contains("outside screenshot") == true)
        #expect(rejected("line 10 10 10 10")?.contains("two different points") == true)
        #expect(rejected("line 10 10 40 18 crimson")?.contains("unknown line option 'crimson'") == true)
        #expect(rejected("circle 40 18 12 fill nope")?.contains("unknown color 'nope'") == true)
        #expect(rejected("circle 40 18 12 fill")?.contains("fill needs a value") == true)
        #expect(rejected("line 10 10 40 18 fill red") == "line takes no fill")
        #expect(rejected("line 10 10 40 18 width 0") == "width must be 1-40 pixels")
        #expect(rejected("arc 40 18 12 90 90")?.contains("arc needs END after START") == true)
        #expect(rejected("arc 40 18 12 0 361") == "arc spans at most 360 degrees")
        #expect(rejected("arc 40 18 0 0 90") == "arc needs a positive R")
        #expect(rejected("arc 40 18 12 0 90 size 3") == "arc takes no size")
        #expect(rejected("polyline 10 10 40 18 5")?.contains("points come in X Y pairs") == true)
        #expect(rejected("polyline 10 10 10 10")?.contains("at least 2 different points") == true)
        let seventeen = (0..<17).map { "\($0) \($0 + 1)" }.joined(separator: " ")
        #expect(rejected("polyline \(seventeen)") == "polyline takes at most 16 points")
        #expect(rejected("polyline 10 10 40 18 400 18")?.contains("polyline point 400,18 outside screenshot") == true)
        #expect(rejected("rect 10 18 10 40") == "rect needs two different corners")
        #expect(rejected("line 10 10 40 18 id box.1") == "id must match [a-zA-Z0-9_-]{1,32}")
        #expect(rejected("line 10 10 40 18 id")?.contains("id needs a value") == true)
        #expect(rejected("erase box.1") == "erase takes an optional id: erase id NAME")
        #expect(rejected(#"label 40 18 Click here"#) == "label needs quoted text: label X Y \"text\"")
        #expect(rejected("label 40 18 \"") == "unterminated quoted string")
        #expect(rejected("label 40 18 \"\"") == "label needs text")
        #expect(rejected("label 40 18 \"" + String(repeating: "x", count: 81) + "\"") == "label text longer than 80 chars")
        #expect(rejected("label 40 18 \"[sf:star fill]\"")?.contains("SF Symbol") == true)
        #expect(rejected(#"label 40 18 "hi" width 3"#) == "label takes no width")
        #expect(rejected(#"label 40 18 "hi" size 200"#) == "size must be 6-96 pixels")
        #expect(rejected("label 400 18 \"here\"")?.contains("outside screenshot") == true)
    }

    @Test func inkColours() {
        #expect(InkColor("RED") == InkColor(0xFF3B30, name: "red") && InkColor("red")?.css == "red")
        #expect(InkColor("#FF8800") == InkColor(0xFF8800) && InkColor("#ff8800")?.css == "#ff8800")
        #expect(InkColor("#00000080") == InkColor(0x000000, alpha: 128.0 / 255) && InkColor("#00000080")?.css == "#00000080")
        for bad in ["crimson", "#FF00", "#FF0000AAA", "ff0000", "#GGGGGG", ""] { #expect(InkColor(bad) == nil, "\(bad)") }
        #expect(InkColor.names.count == 10)
    }

    @Test func onlyShowingLinesAreGuideSafe() {
        let acting = [#"open "Safari""#, "move 5 5", "click 5 5", "double 5 5", "drag 1 1 9 9", "scroll 5 5 0 40", #"type "hi""#, "press return",
                      "hold shift", "release shift", "release all", "hold mouse", "release mouse", "press #1", #"type #1 "Jev""#, "focus #1"]
        let showing = [#"say "hi""#, #"point 40 18 "Search""#, "point #2", "circle 40 18 10", "arrow 10 80 40 18",
                       "highlight 4 10 80 16", "clear", "wait 10", #"note "x""#, "inspect 0 0 10 10", #"done "ok""#, #"task add "x""#,
                       "line 10 80 40 18", "circle 40 18 10 fill red", "arc 40 18 10 0 90", "polyline 10 80 40 18 4 4",
                       "rect 4 10 80 16 fill blue", #"label 40 18 "Here""#, "erase", "erase id t1",
                       "platter 4 10 80 18 tint blue", "selection 4 10 80 18", "selection copy", "selection cut", "selection paste",
                       "selection paste 40 18", "selection clear"]
        for line in acting {
            let c = cmd(line)
            #expect(c != nil && c?.isGuideSafe == false, "\(line)")
        }
        for line in showing {
            let c = cmd(line)
            #expect(c != nil && c?.isGuideSafe == true, "\(line)")
            #expect(c?.isMutating == false, "\(line)")
        }
        #expect(cmd("point 1 1")?.isShow == true && cmd(#"say "x""#)?.isShow == false)
    }

    @Test func showLinesPlanNoEvents() throws {
        var held = HeldState()
        let m = Mapping(shotW: 128, shotH: 96, display: DisplayGeometry(id: 1, x: 0, y: 0, widthPt: 128, heightPt: 96, scale: 1))
        for c: Command in [.pointAt(x: 1, y: 1, label: ""), .pointElement(n: 1, label: ""), .circle(x: 5, y: 5, r: 3, style: .plain),
                           .arrow(x1: 1, y1: 1, x2: 9, y2: 9), .highlight(x: 1, y: 1, w: 5, h: 5), .clearInk,
                           .line(x1: 1, y1: 1, x2: 9, y2: 9, style: .plain), .arc(x: 5, y: 5, r: 3, start: 0, end: 90, style: .plain),
                            .polyline(points: [InkPoint(1, 1), InkPoint(9, 9)], style: .plain), .rect(x1: 1, y1: 1, x2: 9, y2: 9, style: .plain),
                            .label(x: 5, y: 5, text: "x", style: .plain), .eraseInk(id: nil), .eraseInk(id: "a"),
                            .platter(x1: 1, y1: 1, x2: 9, y2: 9, style: InkStyle(tint: InkColor("blue"), radius: 4)),
                            .selectionRect(x1: 1, y1: 1, x2: 9, y2: 9), .selectionCopy, .selectionCut, .selectionPaste(x: 5, y: 5),
                            .selectionPaste(x: nil, y: nil), .selectionClear] {
            #expect(try EventPlanner.plan(c, mapping: m, held: &held).isEmpty)
        }
    }

    @Test func scriptedProviderMayGuide() {
        #expect(BrainLaunch.effectiveMode(requested: .guide, provider: "Demo", driveConsent: false) == .guide)
        #expect(BrainLaunch.effectiveMode(requested: .drive, provider: "Demo", driveConsent: true) == .dryRun)
        #expect(SessionCreate(displays: [], mode: .guide, inputBackend: "none").modes == ["dry-run", "guide"])
    }
}
