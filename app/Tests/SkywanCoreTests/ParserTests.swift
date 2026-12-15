import Testing
@testable import SkywanCore

@Suite struct ParserTests {
    func cmd(_ s: String, w: Int? = nil, h: Int? = nil) -> Command? { CommandParser.parse(s, width: w, height: h)?.command }
    func rejected(_ s: String, w: Int? = nil, h: Int? = nil) -> String? {
        if case .rejected(let r)? = CommandParser.parse(s, width: w, height: h)?.result { return r }
        return nil
    }

    @Test func numericBounds() {
        #expect(rejected("wait " + String(repeating: "9", count: 500)) != nil)
        #expect(rejected("scroll 0 0 0 2147483648") != nil)
        #expect(cmd("move 2.5 3.5") == .move(x: 2, y: 4))
    }

    @Test func basicVerbs() {
        #expect(cmd("move 10 20") == .move(x: 10, y: 20))
        #expect(cmd("click 10 20") == .click(x: 10, y: 20, button: .left, count: 1))
        #expect(cmd("click 10 20 right x2") == .click(x: 10, y: 20, button: .right, count: 2))
        #expect(cmd("double 5 6") == .double(x: 5, y: 6))
        #expect(cmd("drag 1 2 3 4") == .drag(x1: 1, y1: 2, x2: 3, y2: 4))
        #expect(cmd("scroll 100 200 0 -120") == .scroll(x: 100, y: 200, dx: 0, dy: -120))
        #expect(cmd(#"type "Jev""#) == .type(text: "Jev"))
        #expect(cmd("press cmd+shift+t") == .press(keys: ["cmd", "shift", "t"]))
        #expect(cmd("press Enter") == .press(keys: ["return"]))
        // Menu routes the planner prompt teaches: Help-menu search, settings.
        #expect(cmd("press cmd+shift+/") == .press(keys: ["cmd", "shift", "/"]))
        #expect(cmd("press cmd+,") == .press(keys: ["cmd", ","]))
        #expect(cmd("hold shift") == .hold(key: "shift"))
        #expect(cmd("release all") == .release(key: "all"))
        #expect(cmd("hold mouse right") == .holdMouse(button: .right))
        #expect(cmd("release mouse") == .releaseMouse)
        #expect(cmd("wait 250") == .wait(ms: 250))
        #expect(cmd("inspect 1 2 30 40") == .inspect(x: 1, y: 2, w: 30, h: 40))
        #expect(cmd(#"say "on it""#) == .say(text: "on it"))
        #expect(cmd(#"done "searched""#) == .done(text: "searched"))
        #expect(cmd(#"task add "buy milk""#) == .taskAdd(text: "buy milk"))
        #expect(cmd("task activate 3") == .taskActivate(id: 3))
        #expect(cmd("task done 2") == .taskDone(id: 2))
        #expect(cmd(#"note "remember this""#) == .note(text: "remember this"))
    }

    @Test func lenientForms() {
        #expect(cmd("- click 10, 20") == .click(x: 10, y: 20, button: .left, count: 1))
        #expect(cmd("1. click 10 20") == .click(x: 10, y: 20, button: .left, count: 1))
        #expect(cmd("`click 10 20`") == .click(x: 10, y: 20, button: .left, count: 1))
        #expect(cmd("click(10, 20)") == .click(x: 10, y: 20, button: .left, count: 1))
        #expect(cmd("type “smart quotes”") == .type(text: "smart quotes"))
        #expect(cmd("doubleclick 3 4") == .double(x: 3, y: 4))
        #expect(cmd("rightclick 3 4") == .click(x: 3, y: 4, button: .right, count: 1))
        #expect(cmd("hotkey cmd+c") == .press(keys: ["cmd", "c"]))
        #expect(cmd("click 10.6 20.4") == .click(x: 11, y: 20, button: .left, count: 1))
        #expect(cmd(#"type "a\nb""#) == .type(text: "a\nb"))
        #expect(cmd("press cmd++") == .press(keys: ["cmd", "+"]))
    }

    @Test func proseIsIgnored() {
        #expect(CommandParser.parse("I will click the search field now") == nil)
        #expect(CommandParser.parse("Type the query into the box") == nil)
        #expect(CommandParser.parse("Move the mouse to the button") == nil)
        #expect(CommandParser.parse("# comment") == nil)
        #expect(CommandParser.parse("   ") == nil)
        #expect(CommandParser.parse("click1 2") == nil)
    }

    @Test func rejections() {
        #expect(rejected("click 2000 10", w: 1280, h: 800) == "point 2000,10 outside screenshot")
        #expect(rejected("click 10 20 x5") == "click count must be 1-3")
        #expect(rejected("click 10 20 sideways") == "unknown click option 'sideways'")
        #expect(rejected("wait 99999") == "wait must be 0-10000 ms")
        #expect(rejected("press cmd+banana") != nil)
        #expect(rejected("drag 1 2 3") == "drag needs X1 Y1 X2 Y2")
        #expect(rejected("inspect 1 2 0 5") == "inspect needs positive W H")
        #expect(rejected("task activate x") == "task activate needs a numeric ID")
        #expect(rejected(#"type """#) == "type needs text")
    }

    @Test func streamingLineParser() {
        var p = LineParser(width: 1280, height: 800)
        var got: [Command] = []
        for chunk in ["Sure.\n```\ncli", "ck 10 20\ntype \"J", "ev\"\n``", "`\npress ret", "urn"] {
            got += p.feed(chunk).compactMap(\.command)
        }
        #expect(got == [.click(x: 10, y: 20, button: .left, count: 1), .type(text: "Jev")])
        got += p.flush().compactMap(\.command)
        #expect(got.last == .press(keys: ["return"]))
        #expect(p.prose == ["Sure."])
        #expect(p.count == 3)
    }

    @Test func keys() {
        #expect(Keys.normalize("Ctrl") == "control")
        #expect(Keys.normalize("⌘") == "cmd")
        #expect(Keys.normalize("nope") == nil)
        #expect(Keys.parseCombo("+") == nil)
        #expect(Keys.parseCombo("plus") == ["+"])
        #expect(Keys.parseCombo("cmd++") == ["cmd", "+"])
        #expect(Keys.parseCombo("cmd+plus") == ["cmd", "+"])
        #expect(Keys.flags(for: ["cmd", "shift"]) == 0x0012_0000)
        #expect(Keys.codes["return"] == 36)
    }

    /// The Skydive ink grammar (mirror of tests/test_ink_grammar.py).
    @Test func inkGrammar() {
        let w = 128, h = 96
        // Options in any order; commas, bullets, `stroke` as the bare colour; the last colour wins.
        #expect(cmd("- line 10, 20, 30, 40 id underlined width 2 stroke blue", w: w, h: h)
                == .line(x1: 10, y1: 20, x2: 30, y2: 40, style: InkStyle(color: InkColor("blue"), width: 2, id: "underlined")))
        #expect(cmd("line 10 20 30 40 red #FF8800", w: w, h: h) == .line(x1: 10, y1: 20, x2: 30, y2: 40, style: InkStyle(color: InkColor(0xFF8800))))
        #expect(cmd("circle 40 18 12 #00FF00AA fill #ff0000 stroke white width 8 id c1", w: w, h: h)
                == .circle(x: 40, y: 18, r: 12, style: InkStyle(color: InkColor(0xFFFFFF), fill: InkColor(0xFF0000), width: 8, id: "c1")))
        #expect(cmd("arc 100 50 20 270 630 purple", w: w, h: h) == .arc(x: 100, y: 50, r: 20, start: 270, end: 630, style: InkStyle(color: InkColor("purple"))))
        #expect(cmd("polyline 10 10 50 80 90 10 width 3", w: w, h: h)
                == .polyline(points: [InkPoint(10, 10), InkPoint(50, 80), InkPoint(90, 10)], style: InkStyle(width: 3)))
        #expect(cmd("rect 80 16 4 4 orange fill #00000080 id box_1", w: w, h: h)
                == .rect(x1: 4, y1: 4, x2: 80, y2: 16, style: InkStyle(color: InkColor("orange"), fill: InkColor(0x000000, alpha: 128.0 / 255), id: "box_1")))
        #expect(cmd(#"label 100 50: “café”"#, w: w, h: h) == .label(x: 100, y: 50, text: "café", style: .plain))
        #expect(cmd("label 100 50 'single quoted' black size 9", w: w, h: h) == .label(x: 100, y: 50, text: "single quoted", style: InkStyle(color: InkColor("black"), size: 9)))
        #expect(cmd(#"label 100 50 "say \"hi\"""#, w: w, h: h) == .label(x: 100, y: 50, text: "say \"hi\"", style: .plain))
        #expect(cmd("erase", w: w, h: h) == .eraseInk(id: nil) && cmd("ink erase id a-b_C9", w: w, h: h) == .eraseInk(id: "a-b_C9"))
        // Verb, show flag and guide safety follow the grammar.
        for line in ["line 1 1 9 9", "arc 5 5 4 0 90", "polyline 1 1 9 9", "rect 1 1 9 9", "label 5 5 \"x\"", "erase", "erase id a"] {
            let c = cmd(line, w: w, h: h)
            #expect(c?.isShow == true && c?.isGuideSafe == true && c?.isMutating == false, "\(line)")
        }
        #expect(cmd("erase id a")?.verb == "erase" && cmd("polyline 1 1 9 9")?.verb == "polyline")
        // Streamed: a cut-off label is rejected, never parsed as prose.
        var p = LineParser(width: w, height: h)
        let out = p.feed("Line it up\nline 1 2 3 4 red\nlabel 5 5 \"oops\nerase id nope!\n")
        #expect(out.compactMap(\.command) == [.line(x1: 1, y1: 2, x2: 3, y2: 4, style: InkStyle(color: InkColor("red")))])
        #expect(out.compactMap { if case .rejected(let r) = $0.result { return r } else { return nil } }
               == ["unterminated quoted string", "id must match [a-zA-Z0-9_-]{1,32}"])
        #expect(p.prose == ["Line it up"])
    }

    /// `platter` and the `selection` tools (mirror of tests/test_ink_grammar.py).
    @Test func platterAndSelectionGrammar() {
        let w = 128, h = 96
        // A platter: corners in either order, `tint COLOR` (alpha kept), `radius N` 0...200, `id NAME`.
        #expect(cmd("platter 80 16 4 4", w: w, h: h) == .platter(x1: 4, y1: 4, x2: 80, y2: 16, style: .plain))
        #expect(cmd("platter 4 4 80 16 tint blue radius 0 id tray", w: w, h: h)
                == .platter(x1: 4, y1: 4, x2: 80, y2: 16, style: InkStyle(id: "tray", tint: InkColor("blue"), radius: 0)))
        #expect(cmd("- platter 80, 16, 4, 4 tint #FF880080 radius 200", w: w, h: h)
                == .platter(x1: 4, y1: 4, x2: 80, y2: 16, style: InkStyle(tint: InkColor(0xFF8800, alpha: 128.0 / 255), radius: 200)))
        #expect(cmd("ink platter 4 4 80 16", w: w, h: h) == .platter(x1: 4, y1: 4, x2: 80, y2: 16, style: .plain))
        // No width, size, fill, stroke or bare colour; radius 0...200; a value for every option.
        #expect(rejected("platter 4 4 80 16 width 3", w: w, h: h) == "platter takes no width")
        #expect(rejected("platter 4 4 80 16 size 12", w: w, h: h) == "platter takes no size")
        #expect(rejected("platter 4 4 80 16 fill red", w: w, h: h) == "platter takes no fill")
        #expect(rejected("platter 4 4 80 16 stroke red", w: w, h: h) == "platter takes no stroke")
        #expect(rejected("platter 4 4 80 16 red", w: w, h: h) == "platter takes its colour as tint COLOR")
        #expect(rejected("platter 4 4 80 16 radius 201", w: w, h: h) == "radius must be 0-200 pixels")
        #expect(rejected("platter 4 4 80 16 radius -1", w: w, h: h) == "radius must be 0-200 pixels")
        #expect(rejected("platter 4 4 80 16 radius", w: w, h: h) == "platter: radius needs a value")
        #expect(rejected("platter 4 4 80 16 tint", w: w, h: h) == "platter: tint needs a value")
        #expect(rejected("platter 4 4 80 16 tint nope", w: w, h: h) == "unknown color 'nope': use \(CommandParser.inkColors)")
        #expect(rejected("platter 4 4 80 16 sideways", w: w, h: h) == "unknown platter option 'sideways': options: tint COLOR, radius N, id NAME")
        #expect(rejected("platter 4 4 80 16 id box.1", w: w, h: h) == "id must match [a-zA-Z0-9_-]{1,32}")
        #expect(rejected("platter 4 4 80", w: w, h: h) == "platter needs X1 Y1 X2 Y2")
        #expect(rejected("platter 4 4 4 16", w: w, h: h) == "platter needs two different corners")
        #expect(rejected("platter 4 4 400 16", w: w, h: h) == "platter corner outside screenshot")
        #expect(CommandParser.parse("Platter of sandwiches") == nil)  // prose

        // `selection`: the rectangle (corners in either order), then the tools with no numbers.
        #expect(cmd("selection 80 16 4 4", w: w, h: h) == .selectionRect(x1: 4, y1: 4, x2: 80, y2: 16))
        #expect(cmd("selection 4 4 80 16", w: w, h: h) == .selectionRect(x1: 4, y1: 4, x2: 80, y2: 16))
        #expect(cmd("selection copy") == .selectionCopy && cmd("ink selection cut") == .selectionCut && cmd("selection clear") == .selectionClear)
        #expect(cmd("selection paste") == .selectionPaste(x: nil, y: nil) && cmd("selection paste 10 20", w: w, h: h) == .selectionPaste(x: 10, y: 20))
        #expect(rejected("selection copy 5") == "selection copy takes no coordinates")
        #expect(rejected("selection cut 1 2") == "selection cut takes no coordinates")
        #expect(rejected("selection clear 1 2 3 4") == "selection clear takes no coordinates")
        #expect(rejected("selection paste 5", w: w, h: h) == "selection paste takes X Y, or nothing")
        #expect(rejected("selection paste 5 6 7", w: w, h: h) == "selection paste takes X Y, or nothing")
        #expect(rejected("selection paste a b", w: w, h: h) == "selection paste takes X Y, or nothing")
        #expect(rejected("selection paste 500 10", w: w, h: h) == "selection paste point 500,10 outside screenshot")
        // Odd point counts are rejected, as are equal corners and a point off the screenshot.
        #expect(rejected("selection 1 2 3", w: w, h: h) == "selection needs X1 Y1 X2 Y2")
        #expect(rejected("selection 1 2 3 4 5", w: w, h: h) == "selection needs X1 Y1 X2 Y2")
        #expect(rejected("selection 1 2 3 foo", w: w, h: h) == "selection needs X1 Y1 X2 Y2")
        #expect(rejected("selection 1 2 1 4", w: w, h: h) == "selection needs two different corners")
        #expect(rejected("selection 1 2 400 4", w: w, h: h) == "selection corner outside screenshot")
        #expect(rejected("selection wiggle") == CommandParser.selectionUsage && rejected("selection") == CommandParser.selectionUsage)
        #expect(CommandParser.parse("Selection of the finest") == nil)  // prose

        // Verb, show flag and guide safety follow the grammar; the lines are what the clipboard keeps.
        for line in ["platter 1 1 9 9", "selection 1 1 9 9", "selection copy", "selection cut", "selection paste", "selection clear"] {
            let c = cmd(line, w: w, h: h)
            #expect(c?.isShow == true && c?.isGuideSafe == true && c?.isMutating == false, "\(line)")
        }
        #expect(cmd("platter 1 1 9 9")?.verb == "platter" && cmd("selection copy")?.verb == "selection" && cmd("selection paste 1 1")?.verb == "selection")
    }

    /// The canonical line of an ink drawing (what `selection copy` keeps and
    /// `selection paste` moves), read back by the parser unchanged.
    @Test func inkLinesRoundTripAndMove() {
        let w = 128, h = 96
        let lines = [
            "line 10 20 30 40 #ff8800 width 6 id a-1", "circle 40 18 12 fill pink width 3", "arc 100 50 20 -90 180 green width 4",
            "polyline 10 10 50 80 90 10 purple width 2 id zig", "rect 4 4 80 16 orange fill #00000080 id box",
            "label 100 50 \"say \\\"hi\\\"\" red size 24", "label 100 50 \"[sf:star.fill]\"",
            "platter 4 4 80 16 tint #ff880080 radius 0 id tray", "platter 4 4 80 16",
            "selection 4 4 80 16", "selection copy", "selection cut", "selection paste", "selection paste 10 20", "selection clear",
        ]
        for line in lines {
            let c = cmd(line, w: w, h: h)
            #expect(c?.inkLine == line, "\(line)")
            #expect(CommandParser.parse(c?.inkLine ?? "", width: w, height: h)?.command == c, "\(line)")
        }
        #expect(cmd(#"say "hi""#)?.inkLine == nil && cmd("erase id a")?.inkLine == "erase id a")
        // Moved by whole pixels; every coordinate shifts, options stay, the id is renamed.
        let moved = cmd("line 10 20 30 40 blue width 2 id a-1", w: w, h: h)?.pasted(dx: 100, dy: -10) { "\($0)-2" }
        #expect(moved == .line(x1: 110, y1: 10, x2: 130, y2: 30, style: InkStyle(color: InkColor("blue"), width: 2, id: "a-1-2")))
        #expect(moved?.inkLine == "line 110 10 130 30 blue width 2 id a-1-2")
        #expect(cmd("polyline 10 10 50 80 90 10", w: w, h: h)?.pasted(dx: 1, dy: 2) { $0 }
                == .polyline(points: [InkPoint(11, 12), InkPoint(51, 82), InkPoint(91, 12)], style: .plain))
        #expect(cmd(#"label 10 20 "Hi" size 9"#, w: w, h: h)?.pasted(dx: 5, dy: 5) { $0 } == .label(x: 15, y: 25, text: "Hi", style: InkStyle(size: 9)))
        #expect(cmd("platter 4 4 80 16 tint blue radius 3 id t", w: w, h: h)?.pasted(dx: 1, dy: 1) { $0 }
                == .platter(x1: 5, y1: 5, x2: 81, y2: 17, style: InkStyle(id: "t", tint: InkColor("blue"), radius: 3)))
        #expect(cmd("circle 40 18 12", w: w, h: h)?.pasted(dx: 1, dy: 1) { $0 } == .circle(x: 41, y: 19, r: 12, style: .plain))
        #expect(cmd("selection copy")?.pasted(dx: 1, dy: 1) { $0 } == nil)
    }
}
