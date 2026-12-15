import CoreGraphics
import Foundation
import Testing
@testable import SkywanClient
@testable import SkywanCore

/// Records what it was asked to say; never makes a sound.
final class FakeSpeech: SpeechEngine {
    let name = "fake"
    var spoken: [String] = []
    var stops = 0
    func speak(_ text: String) { spoken.append(text) }
    func stop() { stops += 1 }
}

/// Records streamed PCM chunks; never makes a sound.
final class FakeSink: PCMSink {
    private let lock = NSLock()
    private var _chunks: [Data] = []
    private var _flushes = 0
    var chunks: [Data] { lock.lock(); defer { lock.unlock() }; return _chunks }
    var flushes: Int { lock.lock(); defer { lock.unlock() }; return _flushes }
    func play(_ pcm: Data) { lock.lock(); _chunks.append(pcm); lock.unlock() }
    func flush() { lock.lock(); _flushes += 1; lock.unlock() }
}

/// Everything offline: no capture, no microphone, no sound, no posted events.
@Suite struct GuideTests {
    static let acting: [Command] = [
        .move(x: 5, y: 5), .click(x: 5, y: 5, button: .left, count: 1), .click(x: 5, y: 5, button: .right, count: 2),
        .double(x: 5, y: 5), .drag(x1: 1, y1: 1, x2: 9, y2: 9), .scroll(x: 5, y: 5, dx: 0, dy: 40), .type(text: "hello"),
        .press(keys: ["return"]), .press(keys: ["cmd", "a"]), .hold(key: "shift"), .release(key: "shift"), .release(key: "all"),
        .holdMouse(button: .left), .releaseMouse, .pressElement(n: 1), .typeElement(n: 1, text: "Jev"), .focusElement(n: 1),
        .open(target: "Safari"),
    ]
    let m = Mapping(shotW: 1000, shotH: 500, display: DisplayGeometry(id: 1, x: 100, y: 50, widthPt: 500, heightPt: 250, scale: 2))

    // MARK: Guide never acts

    @Test func everyActingCommandIsRefusedInGuideMode() {
        let poster = RecordingPoster()
        let ex = Executor(mode: .guide, targetApp: "FixtureApp", poster: poster)
        for c in Self.acting {
            let out = ex.execute(c, mapping: m)
            #expect(!out.ok && out.error == Executor.guideRefusal && out.planned.isEmpty, "\(c)")
        }
        // Element lines are refused before any target lookup or AX read.
        let snap = ElementSnapshot(role: "AXButton", name: "Send", frame: [0, 0, 10, 10], enabled: true, pid: 1)
        for c: Command in [.pressElement(n: 1), .typeElement(n: 1, text: "x"), .focusElement(n: 1)] {
            let out = ex.executeElement(c, node: AXNode.application(pid: 1), expected: snap, mapping: m)
            #expect(!out.ok && out.error == Executor.guideRefusal, "\(c)")
        }
        #expect(poster.log.isEmpty && ex.postedCount == 0 && ex.held.isEmpty)
        // A Guide executor without an injected poster never gets one that reaches the OS.
        #expect(Executor(mode: .guide).poster is RecordingPoster)
        #expect(Executor(mode: .guide).inputBackend == "none")
    }

    /// `open` posts no OS events but opens an app: Guide must refuse it
    /// before the executor's open path, so performOpen never runs.
    @Test func guideNeverOpensAnApp() {
        #expect(CommandParser.parse(#"open "Safari""#)?.command == .open(target: "Safari"))
        #expect(Command.open(target: "Safari").isGuideSafe == false)
        for target: String? in [nil, "Safari"] {  // with and without a target app
            let ex = Executor(mode: .guide, targetApp: target, poster: RecordingPoster())
            var resolved = 0, opened = 0
            ex.resolveOpen = { _ in resolved += 1; return .app(path: "/Applications/Safari.app") }
            ex.performOpen = { _, _ in opened += 1; return nil }
            let out = ex.execute(.open(target: "Safari"), mapping: m)
            #expect(!out.ok && out.error == Executor.guideRefusal && out.via == "none")
            #expect(ex.open("Safari").error == Executor.guideRefusal)  // the open path refuses on its own too
            #expect(opened == 0 && resolved == 0 && ex.postedCount == 0)
        }
        // The same executor in Background does reach performOpen (the stubs are live).
        let bg = Executor(mode: .background, poster: RecordingPoster())
        var opened = 0
        bg.resolveOpen = { _ in .app(path: "/Applications/Safari.app") }
        bg.performOpen = { _, _ in opened += 1; return nil }
        #expect(bg.execute(.open(target: "Safari"), mapping: m).ok && opened == 1)
    }

    @Test func showingCommandsRunInGuideAndPostNothing() {
        let poster = RecordingPoster()
        let ex = Executor(mode: .guide, poster: poster)
        let show: [Command] = [.say(text: "hi"), .pointAt(x: 500, y: 250, label: "Here"), .circle(x: 10, y: 10, r: 5, style: .plain),
                               .arrow(x1: 0, y1: 0, x2: 9, y2: 9), .highlight(x: 1, y: 1, w: 9, h: 9), .clearInk, .note(text: "x"),
                               .wait(ms: 0), .inspect(x: 0, y: 0, w: 10, h: 10),
                               .line(x1: 0, y1: 0, x2: 9, y2: 9, style: InkStyle(color: InkColor("red"), width: 4, id: "l")),
                               .arc(x: 5, y: 5, r: 3, start: 0, end: 90, style: .plain),
                               .polyline(points: [InkPoint(0, 0), InkPoint(9, 9)], style: .plain),
                               .rect(x1: 1, y1: 1, x2: 9, y2: 9, style: InkStyle(fill: InkColor(0xFF0000))),
                               .label(x: 5, y: 5, text: "[sf:star.fill]", style: InkStyle(color: InkColor("blue"), size: 20)),
                               .eraseInk(id: "l"), .eraseInk(id: nil)]
        for c in show { #expect(ex.execute(c, mapping: m).ok, "\(c)") }
        let p = ex.execute(.pointAt(x: 500, y: 250, label: "Here"), mapping: m)
        #expect(p.via == "overlay" && p.cursor == CGPoint(x: 350.3, y: 175.3))
        #expect(poster.log.isEmpty && ex.postedCount == 0)
    }

    @MainActor @Test func guideSessionRefusesAClickLineFromTheWire() async {
        var cfg = SessionConfig()
        cfg.mode = .guide
        let s = ClientSession(config: cfg)
        s.latest = m
        var done: [(String, ExecOutcome)] = []
        var marks: [GuideMark] = []
        s.events.commandDone = { c, out in done.append((c.line, out)) }
        s.events.guide = { marks.append($0) }
        s.queue = [WireCommand(cmdID: "c1", line: "click 500 250", mode: "guide"),
                   WireCommand(cmdID: "c2", line: #"point 500 250 "Search""#, mode: "guide")]
        s.pump()  // the click runs on the executor queue; its refusal comes back on main
        await waitUntil { done.count == 2 }  // then the point line runs
        #expect(done.count == 2 && done[0].0 == "click 500 250" && done[0].1.error == Executor.guideRefusal)
        #expect(done[1].1.ok && done[1].1.via == "overlay")
        #expect(marks == [GuideMark(kind: "point", point: CGPoint(x: 350.3, y: 175.3), rect: CGRect(x: 350.3, y: 175.3, width: 0, height: 0),
                                    label: "Search")])
        #expect(s.executor.postedCount == 0)
        // A line for another mode is not run by a Guide session.
        s.queue = [WireCommand(cmdID: "c3", line: "click 1 1", mode: "background")]
        s.pump()
        #expect(done.last?.1.error == "mode_unavailable")
        #expect(!cfg.interruptsOnInput)  // the user's own clicks never stop a Guide answer
    }

    // MARK: Overlay marks and the companion

    @Test func marksUseTheFrameMapping() {
        func near(_ a: CGRect?, _ b: CGRect) -> Bool {
            guard let a else { return false }
            return abs(a.minX - b.minX) < 0.01 && abs(a.minY - b.minY) < 0.01 && abs(a.width - b.width) < 0.01 && abs(a.height - b.height) < 0.01
        }
        let circle = ClientSession.mark(for: .circle(x: 500, y: 250, r: 100, style: .plain), mapping: m)
        #expect(near(circle?.rect, CGRect(x: 300.3, y: 125.3, width: 100, height: 100)))  // 100 px = 50 pt at 2 px/pt
        // A styled circle carries its options; the radius rule does not change.
        let styled = ClientSession.mark(for: .circle(x: 500, y: 250, r: 100, style: InkStyle(color: InkColor("red"), fill: InkColor(0x00000080), width: 8, id: "c")), mapping: m)
        #expect(near(styled?.rect, circle?.rect ?? .null) && styled?.style == InkStyle(color: InkColor("red"), fill: InkColor(0x00000080), width: 8, id: "c"))
        #expect(ClientSession.mark(for: .circle(x: 500, y: 250, r: 100, style: .plain), mapping: m)?.style == nil)
        // Skydive shapes: every point through the frame mapping, lengths at 2 px/pt.
        let line = ClientSession.mark(for: .line(x1: 0, y1: 0, x2: 999, y2: 499, style: .plain), mapping: m)
        #expect(line?.kind == "line" && line?.point == CGPoint(x: 599.8, y: 299.8) && line?.style == nil)
        #expect(near(line?.rect, CGRect(x: 100.3, y: 50.3, width: 499.5, height: 249.5)))
        let arc = ClientSession.mark(for: .arc(x: 500, y: 250, r: 100, start: -90, end: 0, style: InkStyle(width: 8)), mapping: m)
        #expect(near(arc?.rect, CGRect(x: 300.3, y: 125.3, width: 100, height: 100)) && arc?.start == -90 && arc?.endAngle == 0 && arc?.style?.width == 8)
        let poly = ClientSession.mark(for: .polyline(points: [InkPoint(0, 0), InkPoint(999, 499), InkPoint(500, 0)], style: .plain), mapping: m)
        #expect(poly?.points == [CGPoint(x: 100.3, y: 50.3), CGPoint(x: 599.8, y: 299.8), CGPoint(x: 350.3, y: 50.3)])
        #expect(near(poly?.rect, CGRect(x: 100.3, y: 50.3, width: 499.5, height: 249.5)))
        let rect = ClientSession.mark(for: .rect(x1: 0, y1: 0, x2: 999, y2: 499, style: InkStyle(fill: InkColor("pink"))), mapping: m)
        #expect(near(rect?.rect, CGRect(x: 100.3, y: 50.3, width: 499.5, height: 249.5)) && rect?.style?.fill == InkColor("pink"))
        let label = ClientSession.mark(for: .label(x: 500, y: 250, text: "[sf:star.fill]", style: InkStyle(size: 24)), mapping: m)
        #expect(label == GuideMark(kind: "label", point: CGPoint(x: 350.3, y: 175.3), rect: CGRect(x: 350.3, y: 175.3, width: 0, height: 0),
                                   label: "[sf:star.fill]", style: InkStyle(size: 24)))
        #expect(ClientSession.pxToPt(8, m) == 4 && ClientSession.pxToPt(24, m) == 12)  // width/size: pixels to points
        // `erase` with no id is a clear; with one it names the drawing.
        #expect(ClientSession.mark(for: .eraseInk(id: nil), mapping: nil) == GuideMark(kind: "clear"))
        #expect(ClientSession.mark(for: .eraseInk(id: "box_1"), mapping: nil) == GuideMark(kind: "erase", inkID: "box_1"))
        #expect(ClientSession.mark(for: .line(x1: 0, y1: 0, x2: 9, y2: 9, style: .plain), mapping: nil) == nil)
        let arrow = ClientSession.mark(for: .arrow(x1: 0, y1: 0, x2: 999, y2: 499), mapping: m)
        #expect(arrow?.point == CGPoint(x: 599.8, y: 299.8))
        let hl = ClientSession.mark(for: .highlight(x: 0, y: 0, w: 1000, h: 500), mapping: m)
        #expect(hl?.rect.map { abs($0.width - 499.5) < 0.2 && abs($0.height - 249.5) < 0.2 } == true)
        // `point #N` lands on the element's frame, read again on the client.
        let area = CGRect(x: 200, y: 100, width: 80, height: 20)
        let el = ClientSession.mark(for: .pointElement(n: 1, label: "Search"), mapping: m, area: area, at: CGPoint(x: 240, y: 110))
        #expect(el == GuideMark(kind: "point", point: CGPoint(x: 240, y: 110), rect: area, label: "Search"))
        #expect(ClientSession.mark(for: .clearInk, mapping: nil)?.kind == "clear")
        #expect(ClientSession.mark(for: .click(x: 1, y: 1, button: .left, count: 1), mapping: m) == nil)
        // A platter's rect is mapped like a rect's; its tint and radius ride in the style.
        let tray = ClientSession.mark(for: .platter(x1: 0, y1: 0, x2: 999, y2: 499, style: InkStyle(id: "tray", tint: InkColor("blue"), radius: 30)), mapping: m)
        #expect(tray?.kind == "platter" && near(tray?.rect, CGRect(x: 100.3, y: 50.3, width: 499.5, height: 249.5)))
        #expect(tray?.style == InkStyle(id: "tray", tint: InkColor("blue"), radius: 30))
        #expect(ClientSession.mark(for: .platter(x1: 0, y1: 0, x2: 999, y2: 499, style: .plain), mapping: m)?.style == nil)
        #expect(ClientSession.mark(for: .platter(x1: 0, y1: 0, x2: 9, y2: 9, style: .plain), mapping: nil) == nil)
        // The selection tools: the rectangle and `paste X Y` are placed; the rest need no mapping.
        let sel = ClientSession.mark(for: .selectionRect(x1: 0, y1: 0, x2: 999, y2: 499), mapping: m)
        #expect(sel?.kind == "selection" && near(sel?.rect, CGRect(x: 100.3, y: 50.3, width: 499.5, height: 249.5)))
        #expect(ClientSession.mark(for: .selectionRect(x1: 0, y1: 0, x2: 9, y2: 9), mapping: nil) == nil)
        #expect(ClientSession.mark(for: .selectionCopy, mapping: nil) == GuideMark(kind: "selection copy"))
        #expect(ClientSession.mark(for: .selectionCut, mapping: nil) == GuideMark(kind: "selection cut"))
        #expect(ClientSession.mark(for: .selectionClear, mapping: nil) == GuideMark(kind: "selection clear"))
        #expect(ClientSession.mark(for: .selectionPaste(x: 500, y: 250), mapping: m)
                == GuideMark(kind: "selection paste", point: CGPoint(x: 350.3, y: 175.3), rect: CGRect(x: 350.3, y: 175.3, width: 0, height: 0)))
        #expect(ClientSession.mark(for: .selectionPaste(x: nil, y: nil), mapping: nil) == GuideMark(kind: "selection paste"))
        #expect(ClientSession.mark(for: .selectionPaste(x: 500, y: 250), mapping: nil) == nil)
    }

    /// `platter`: drawn with its tint (faded for the fill, whole for the
    /// hairline), its radius in points, under every other drawing.
    @MainActor @Test func platterDrawsUnderTheShapesWithItsTint() {
        let model = BuddyModel()
        let s = ClientSession(config: SessionConfig(), overlay: OverlayController(model: model))
        let ok = ExecOutcome(ok: true, via: "overlay")
        var marks: [GuideMark] = []
        s.events.guide = { marks.append($0) }
        s.show(.platter(x1: 0, y1: 0, x2: 999, y2: 499, style: InkStyle(id: "tray", tint: InkColor("blue"), radius: 24)), mapping: m, outcome: ok)
        s.show(.circle(x: 500, y: 250, r: 100, style: .plain), mapping: m, outcome: ok)
        s.show(.platter(x1: 0, y1: 0, x2: 100, y2: 100, style: InkStyle(tint: InkColor(0x112233, alpha: 0.5))), mapping: m, outcome: ok)
        #expect(marks.map(\.kind) == ["platter", "circle", "platter"])
        #expect(model.ink.map(\.shape) == ["platter", "circle", "platter"])  // kept in line order
        // Both trays go under the circle, whatever order the lines came in.
        #expect(InkLayer.drawOrder(model.ink).map(\.shape) == ["platter", "platter", "circle"])
        #expect(InkLayer.drawOrder([model.ink[1], model.ink[2]]).map(\.shape) == ["platter", "circle"] && InkLayer.drawOrder([]).isEmpty)
        let tray = model.ink[0]
        let blue = InkColor("blue")!.color
        // The theme's colour stays in `color` (the platter does not use it); the tint goes whole for the hairline, faded for the fill.
        #expect(tray.tint == blue && tray.fill == blue.opacity(0.18) && tray.color == Theme.Palette.canopy && tray.width == nil)
        #expect(tray.radius == 12 && tray.inkID == "tray")  // radius 24 px = 12 pt at 2 px/pt
        #expect(tray.command == "platter 0 0 999 499 tint blue radius 24 id tray")
        // A #RRGGBBAA tint: the fill is its alpha times 0.6; the tint goes whole, for the hairline. No radius written: 24 px.
        let faded = model.ink[2]
        let half = InkColor(0x112233, alpha: 0.5)
        #expect(faded.fill == half.color.opacity(0.6) && faded.tint == half.color && faded.radius == 12 && faded.inkID == nil)
        #expect(faded.command == "platter 0 0 100 100 tint #11223380")
        #expect(model.ink[1].tint == nil && model.ink[1].radius == nil && model.ink[1].fill == nil && model.ink[1].command == "circle 500 250 100")
        // The ink still goes with `erase id NAME` and `clear`, like every drawing.
        s.show(.eraseInk(id: "tray"), mapping: m, outcome: ok)
        #expect(model.ink.map(\.shape) == ["circle", "platter"])
        s.show(.clearInk, mapping: m, outcome: ok)
        #expect(model.ink.isEmpty)
    }

    /// `selection X1 Y1 X2 Y2` takes every drawing whose anchor (first point,
    /// a circle's centre) lies inside and shows ants around their union;
    /// `copy` keeps their lines, `cut` also erases them, `paste [X Y]` re-draws
    /// them moved with fresh `-2`, `-3`... ids, `clear` drops the selection.
    @MainActor @Test func selectionFindsCopiesCutsAndPastesDrawings() {
        func near(_ a: CGRect?, _ b: CGRect) -> Bool {
            guard let a else { return false }
            return abs(a.minX - b.minX) < 0.01 && abs(a.minY - b.minY) < 0.01 && abs(a.width - b.width) < 0.01 && abs(a.height - b.height) < 0.01
        }
        let model = BuddyModel()
        let s = ClientSession(config: SessionConfig(), overlay: OverlayController(model: model))
        let ok = ExecOutcome(ok: true, via: "overlay")
        var marks: [GuideMark] = []
        s.events.guide = { marks.append($0) }
        // In screenshot pixels (2 px per pt): a circle, a line, a label, a platter, and a Guide point label (no line).
        s.show(.circle(x: 200, y: 100, r: 40, style: InkStyle(id: "c")), mapping: m, outcome: ok)
        s.show(.line(x1: 400, y1: 400, x2: 600, y2: 600, style: InkStyle(id: "l")), mapping: m, outcome: ok)
        s.show(.label(x: 800, y: 200, text: "Hi", style: .plain), mapping: m, outcome: ok)
        s.show(.platter(x1: 40, y1: 40, x2: 200, y2: 160, style: InkStyle(id: "t", tint: InkColor("yellow"))), mapping: m, outcome: ok)
        s.show(.pointAt(x: 10, y: 10, label: "Guide point"), mapping: m, outcome: ok)
        #expect(model.ink.count == 5)
        let circle = model.ink[0], line = model.ink[1], label = model.ink[2], platter = model.ink[3]
        // Anchors in global points: centre (200.3, 100.3); start (300.3, 250.3); point (500.3, 150.3); corner (120.3, 70.3).
        #expect(circle.anchor == CGPoint(x: 200.3, y: 100.3) && line.anchor == CGPoint(x: 300.3, y: 250.3)
                && label.anchor == CGPoint(x: 500.3, y: 150.3) && platter.anchor == CGPoint(x: 120.3, y: 70.3))
        #expect(near(line.bounds, CGRect(x: 300.3, y: 250.3, width: 100, height: 49.5)) && near(platter.bounds, platter.rect))
        // The rectangle 0 0 300 200 px (global 100.3,50.3 -> 250.3,150.3) holds the circle's centre and the
        // platter's corner; the line, the label and the Guide point label (no line) stay out.
        #expect(model.select(rect: CGRect(x: 100.3, y: 50.3, width: 150, height: 100)) == 2)
        #expect(model.selectedInkIDs == Set([circle.id, platter.id]) && model.selectedInk.map(\.inkID) == ["c", "t"])
        #expect(near(model.selectionBounds, CGRect(x: 120.3, y: 70.3, width: 100, height: 60)))  // the union of both
        // A circle is taken by its centre, a line by its start: edges and ends do not count.
        #expect(model.select(rect: CGRect(x: 180, y: 80, width: 15, height: 10)) == 0)  // the circle's rim only
        #expect(model.select(rect: CGRect(x: 390, y: 290, width: 20, height: 15)) == 0)  // the line's end only
        // Through the session: ants go around the union, exactly as long as the selected drawings stay (at most ten seconds).
        s.show(.selectionRect(x1: 0, y1: 0, x2: 300, y2: 200), mapping: m, outcome: ok)
        #expect(model.selectedInk.map(\.inkID) == ["c", "t"] && marks.last?.kind == "selection")
        let ants = model.ink.last
        #expect(ants?.shape == "ants" && near(ants?.rect, CGRect(x: 120.3, y: 70.3, width: 100, height: 60)))
        #expect(ants?.until == platter.until && (ants?.until ?? 0) > BuddyModel.now + 5 && (ants?.until ?? 0) <= BuddyModel.now + BuddyModel.selectionSeconds)
        #expect(ants?.command == nil)
        // Copy: their lines (in pixels) and places go to the clipboard; nothing moves or goes.
        s.show(.selectionCopy, mapping: m, outcome: ok)
        #expect(model.clipboard.map(\.command) == ["circle 200 100 40 id c", "platter 40 40 200 160 tint yellow id t"])
        #expect(near(model.clipboard[0].bounds, circle.bounds) && near(model.clipboard[1].bounds, platter.bounds))
        #expect(model.ink.count == 6 && model.selectedInk.count == 2)
        // Paste at 540 240: the union's top-left (40,40 px) lands there, so every drawing moves by 500,200
        // pixels and each id gets the first free -2 suffix.
        s.show(.selectionPaste(x: 540, y: 240), mapping: m, outcome: ok)
        #expect(model.ink.count == 8 && marks.suffix(2).map(\.kind) == ["circle", "platter"])
        #expect(model.ink[6].command == "circle 700 300 40 id c-2" && model.ink[6].inkID == "c-2")
        #expect(near(model.ink[6].rect, CGRect(x: 430.3, y: 180.3, width: 40, height: 40)))
        #expect(model.ink[7].command == "platter 540 240 700 360 tint yellow id t-2" && model.ink[7].inkID == "t-2")
        #expect(near(model.ink[7].rect, CGRect(x: 370.3, y: 170.3, width: 80, height: 60)))
        // Paste without a point: where they were, with the next free suffixes.
        s.show(.selectionPaste(x: nil, y: nil), mapping: m, outcome: ok)
        #expect(model.ink.count == 10)
        #expect(model.ink[8].command == "circle 200 100 40 id c-3" && model.ink[9].command == "platter 40 40 200 160 tint yellow id t-3")
        #expect(near(model.ink[8].rect, circle.rect))
        // Cut: the selected originals and the ants go; the copies stay, and so does the clipboard.
        s.show(.selectionCut, mapping: m, outcome: ok)
        #expect(model.selectedInk.isEmpty && model.selectedInkIDs.isEmpty && !model.ink.contains { $0.shape == "ants" })
        #expect(model.ink.map(\.inkID) == ["l", nil, nil, "c-2", "t-2", "c-3", "t-3"])
        #expect(model.clipboard.count == 2)
        // Clear: only the selection and its ants go (the whole display takes every drawing with a line: 6 here).
        _ = model.select(rect: CGRect(x: 100, y: 50, width: 500, height: 250))
        #expect(model.selectedInk.count == 6)  // the Guide point label has no line, so it is never taken
        s.show(.selectionClear, mapping: m, outcome: ok)
        #expect(model.selectedInk.isEmpty && model.clipboard.count == 2 && model.ink.count == 7)
        // Nothing on the clipboard: paste draws nothing.
        model.clearInk()
        #expect(model.ink.isEmpty && model.selectedInkIDs.isEmpty)
        let fresh = BuddyModel()
        let s2 = ClientSession(config: SessionConfig(), overlay: OverlayController(model: fresh))
        s2.show(.selectionPaste(x: 5, y: 5), mapping: m, outcome: ok)
        #expect(fresh.ink.isEmpty)
        // A selection over nothing selects nothing and shows no ants.
        s2.show(.selectionRect(x1: 0, y1: 0, x2: 900, y2: 400), mapping: m, outcome: ok)
        #expect(fresh.ink.isEmpty && fresh.selectedInkIDs.isEmpty)
    }

    /// Pasted ids stay within the grammar's 32 characters and clear of every
    /// drawing already on the overlay; drawings without an id get none.
    @MainActor @Test func pastedIDsStayUniqueAndShort() {
        let model = BuddyModel()
        let s = ClientSession(config: SessionConfig(), overlay: OverlayController(model: model))
        let ok = ExecOutcome(ok: true, via: "overlay")
        let long = String(repeating: "x", count: 32)
        s.show(.line(x1: 10, y1: 10, x2: 20, y2: 20, style: InkStyle(id: long)), mapping: m, outcome: ok)
        s.show(.rect(x1: 30, y1: 30, x2: 40, y2: 40, style: InkStyle(color: InkColor("red"), id: "box")), mapping: m, outcome: ok)
        s.show(.selectionRect(x1: 0, y1: 0, x2: 100, y2: 100), mapping: m, outcome: ok)
        s.show(.selectionCopy, mapping: m, outcome: ok)
        s.show(.selectionPaste(x: nil, y: nil), mapping: m, outcome: ok)
        // `box-2` is free, but `box-3` would be taken next time; the long id loses two characters for its suffix.
        #expect(model.ink.suffix(2).map(\.inkID) == [String(repeating: "x", count: 30) + "-2", "box-2"])
        s.show(.selectionPaste(x: nil, y: nil), mapping: m, outcome: ok)
        #expect(model.ink.suffix(2).map(\.inkID) == [String(repeating: "x", count: 30) + "-3", "box-3"])
        #expect(model.ink.compactMap(\.inkID).allSatisfy { $0.count <= 32 })
        #expect(Set(model.ink.compactMap(\.inkID)).count == 6)  // all distinct
    }

    @Test func companionLandsHoldsAndInkFades() {
        let b = BuddyModel()
        let target = CGPoint(x: 640, y: 300)
        b.point(to: target, hold: 3)
        let t0 = BuddyModel.now
        b.advance(pointer: .zero, now: t0 + 1.3)  // the flight is over
        #expect(abs(b.pose.tip.x - 640) < 0.5 && abs(b.pose.tip.y - 300) < 0.5)
        b.advance(pointer: .zero, now: t0 + 2.5)  // held: does not follow the pointer to 0,0
        #expect(abs(b.pose.tip.x - 640) < 0.5)
        b.draw(.init(shape: "label", rect: CGRect(origin: target, size: .zero), color: .blue, until: t0 + 6, text: "Search"))
        b.draw(.init(shape: "circle", rect: CGRect(x: 0, y: 0, width: 10, height: 10), color: .blue, until: t0 + 6,
                     clip: [CGRect(x: 0, y: 0, width: 5, height: 5)]))
        #expect(b.ink.count == 2 && b.ink[0].text == "Search")
        #expect(b.ink[0].opacity(at: t0 + 1) == 1 && b.ink[0].opacity(at: t0 + 5.6) < 1 && b.ink[0].opacity(at: t0 + 6) == 0)
        b.advance(pointer: .zero, now: t0 + 6.1)
        #expect(b.ink.isEmpty)  // faded out and gone
        b.draw(.init(shape: "circle", rect: .zero, color: .blue, until: t0 + 60))
        b.clearInk()
        #expect(b.ink.isEmpty && b.holdUntil == nil)
    }

    @Test func inkIdsEraseOneDrawing() {
        let b = BuddyModel()
        let t0 = BuddyModel.now
        b.draw(.init(shape: "line", rect: .zero, color: .red, until: t0 + 60, fill: .yellow, width: 4, size: nil,
                     points: nil, start: nil, endAngle: nil, inkID: "l1"))
        b.draw(.init(shape: "text", rect: .zero, color: .blue, until: t0 + 60, text: "Hi", size: 14, inkID: "t1"))
        b.draw(.init(shape: "polyline", rect: .zero, color: .green, until: t0 + 60, points: [.zero, CGPoint(x: 1, y: 1)]))
        b.draw(.init(shape: "arc", rect: .zero, color: .green, until: t0 + 60, start: 0, endAngle: 90, inkID: "t1"))
        #expect(b.ink.map(\.inkID) == ["l1", "t1", nil, "t1"])
        b.erase(inkID: "t1")  // every drawing with that id, nothing else
        #expect(b.ink.map(\.inkID) == ["l1", nil] && b.ink.map(\.shape) == ["line", "polyline"])
        b.erase(inkID: "nope")
        #expect(b.ink.count == 2)
        b.point(to: CGPoint(x: 10, y: 10), hold: 3)
        b.erase(inkID: "l1")  // unlike clear, a held Guide point stays
        #expect(b.ink.count == 1 && b.holdUntil != nil)
        b.clearInk()
        #expect(b.ink.isEmpty && b.holdUntil == nil)
        // The SF Symbol helper tints and sizes; an unknown name draws nothing.
        #expect(InkLayer.symbolImage("star.fill", size: 20, color: .red)?.size.height ?? 0 > 10)
        #expect(InkLayer.symbolImage("no.such.symbol", size: 20, color: .red) == nil)
    }

    @MainActor @Test func escapeClearsInkAndStopsSpeech() {
        let s = ClientSession(config: SessionConfig())
        let fake = FakeSpeech()
        s.speaker = fake
        s.escapePressed()
        #expect(fake.stops == 1)
        // One Esc from the user (not ours) reaches onEscape; our own does not.
        let tap = UserInputTap(clock: SessionClock())
        var escapes = 0
        tap.onEscape = { escapes += 1 }
        tap.handle(ObservedInput(kind: .keyDown, keyCode: 53, userData: 0, time: 1))
        tap.handle(ObservedInput(kind: .keyDown, keyCode: 53, userData: Skywan.eventTag, time: 3))
        tap.handle(ObservedInput(kind: .keyDown, keyCode: 0, userData: 0, time: 5))
        #expect(escapes == 1)
    }

    // MARK: Spoken replies

    func sayEnvelope(_ text: String) -> Envelope { Envelope(type: EventType.say, ts: 0, data: ["text": .string(text)]) }

    @MainActor @Test func sayLinesAreSpokenInDryRunAndBackgroundWithoutACloudKey() {
        for mode: InputMode in [.dryRun, .background, .guide] {
            var cfg = SessionConfig()
            cfg.mode = mode
            cfg.speech = SpeechSettings(engine: .openai)  // the cloud voice picked, but there is no key
            cfg.speechKey = { nil }
            let s = ClientSession(config: cfg)
            #expect(s.speaker is SystemSpeech, "no key: the on-device voice, mode \(mode)")
            let fake = FakeSpeech()
            s.speaker = fake
            s.handle(sayEnvelope("Search is the field at the top."))
            s.handle(sayEnvelope("Then press Search."))
            #expect(fake.spoken == ["Search is the field at the top.", "Then press Search."], "mode \(mode)")
            // The talk shortcut and Esc twice both silence it.
            s.stopSpeaking()
            s.userStop()
            #expect(fake.stops == 2)
            s.handle(sayEnvelope("after stop"))
            #expect(fake.spoken.count == 2)  // stopped sessions stay quiet until the next request
        }
        // Voice off: no engine at all. Default settings: the on-device voice.
        #expect(Speech.make(SpeechSettings(enabled: false), openAIKey: { "k" }) == nil)
        #expect(Speech.make(SpeechSettings(), openAIKey: { "k" }) is SystemSpeech)
        #expect(Speech.make(SpeechSettings(engine: .openai), openAIKey: { "  " }) is SystemSpeech)
        #expect(Speech.make(SpeechSettings(engine: .openai, voice: "nova"), openAIKey: { "k" }) is OpenAISpeech)
        // skywan-client and other configs without speech stay silent.
        #expect(ClientSession(config: SessionConfig()).speaker == nil)
    }

    @MainActor @Test func liveSessionsDoNotDoubleSpeak() throws {
        let s = ClientSession(config: SessionConfig())
        let fake = FakeSpeech()
        s.speaker = fake
        s.handle(Envelope(type: EventType.liveState, ts: 0, data: ["on": true, "provider": "fake:x"]))
        s.handle(sayEnvelope("live talks itself"))
        #expect(fake.spoken.isEmpty)
    }

    // MARK: Cloud voice, streamed

    /// A fetch that yields `chunks` one by one, waiting `gap` between them.
    static func slowFetch(_ chunks: [Data], gap: UInt64 = 40_000_000, requests: Box<[URLRequest]>) -> OpenAISpeech.Fetch {
        { req in
            requests.value.append(req)
            return AsyncThrowingStream { c in
                let t = Task {
                    for ch in chunks {
                        try? await Task.sleep(nanoseconds: gap)
                        if Task.isCancelled { break }
                        c.yield(ch)
                    }
                    c.finish()
                }
                c.onTermination = { _ in t.cancel() }
            }
        }
    }

    final class Box<T> { var value: T; init(_ v: T) { value = v } }

    func waitUntil(_ cond: () -> Bool, timeout: Double = 2) async {
        let end = Date().addingTimeInterval(timeout)
        while !cond() && Date() < end { try? await Task.sleep(nanoseconds: 10_000_000) }
    }

    @Test func cloudVoiceStreamsAndStartsOnTheFirstChunk() async throws {
        let sink = FakeSink()
        let reqs = Box<[URLRequest]>([])
        let chunk = Data(repeating: 1, count: 4_800)
        let tts = OpenAISpeech(key: "sk-test-123", voice: "nova", rate: 0.5, sink: sink,
                               fetch: Self.slowFetch([chunk, chunk, chunk, Data([1, 2, 3])], requests: reqs))
        tts.speak("Search is at the top.")
        await waitUntil { !sink.chunks.isEmpty }
        // Playing before the stream is done: only the first chunk so far.
        #expect(sink.chunks.count < 4)
        await waitUntil { sink.chunks.count == 4 }
        #expect(sink.chunks.map(\.count) == [4_800, 4_800, 4_800, 2])  // the odd tail byte is dropped
        let req = try #require(reqs.value.first)
        #expect(req.url == OpenAISpeech.endpoint && req.httpMethod == "POST")
        #expect(req.value(forHTTPHeaderField: "Authorization") == "Bearer sk-test-123")
        let body = try JSONSerialization.jsonObject(with: try #require(req.httpBody)) as? [String: Any]
        #expect(body?["model"] as? String == OpenAISpeech.model && body?["voice"] as? String == "nova")
        #expect(body?["response_format"] as? String == "pcm" && body?["input"] as? String == "Search is at the top.")
        #expect(body?["speed"] as? Double == 1.0)
    }

    @Test func stopCancelsCloudPlayback() async {
        let sink = FakeSink()
        let reqs = Box<[URLRequest]>([])
        let chunk = Data(repeating: 1, count: 4_800)
        let tts = OpenAISpeech(key: "k", sink: sink, fetch: Self.slowFetch(Array(repeating: chunk, count: 20), requests: reqs))
        tts.speak("one long line")
        tts.speak("a second line that must never play")
        await waitUntil { !sink.chunks.isEmpty }
        tts.stop()
        let played = sink.chunks.count
        try? await Task.sleep(nanoseconds: 300_000_000)
        #expect(sink.chunks.count == played && played < 20)  // nothing more after stop
        #expect(sink.flushes == 1)  // what was scheduled is dropped
        #expect(reqs.value.count == 1)  // the queued line was never fetched
        // It speaks again after a stop.
        tts.speak("again")
        await waitUntil { reqs.value.count == 2 }
        #expect(reqs.value.count == 2)
        tts.stop()
    }

    @Test func cloudErrorsFallBackAndNeverShowTheKey() async {
        let fallback = FakeSpeech()
        let errors = Box<[String]>([])
        let tts = OpenAISpeech(key: "sk-secret-999", sink: FakeSink(), fallback: fallback, fetch: { _ in
            AsyncThrowingStream { $0.finish(throwing: OpenAISpeech.FetchError.status(401)) }
        })
        tts.onError = { errors.value.append($0) }
        tts.speak("hello")
        await waitUntil { !fallback.spoken.isEmpty }
        #expect(fallback.spoken == ["hello"])
        #expect(errors.value.first?.contains("HTTP 401") == true)
        #expect(!errors.value.joined().contains("sk-secret"))
    }
}
