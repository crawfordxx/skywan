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
}
