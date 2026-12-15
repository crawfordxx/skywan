import AppKit
import SkywanCore
import SwiftUI

/// Transparent panel covering one screen at screen-saver level. Click-through
/// everywhere except over a pill (stop, cancel, now): `OverlayController`
/// turns mouse events on only while the pointer is over one. Never activates
/// Skywan. `sharingType = .none` keeps it out of ScreenCaptureKit unless the
/// user lets the model see Skywan.
final class OverlayPanel: NSPanel {
    let displayID: CGDirectDisplayID

    init(screen: NSScreen, displayID: CGDirectDisplayID) {
        self.displayID = displayID
        super.init(contentRect: screen.frame, styleMask: [.borderless, .nonactivatingPanel], backing: .buffered, defer: false)
        level = .screenSaver
        isOpaque = false
        backgroundColor = .clear
        hasShadow = false
        ignoresMouseEvents = true
        isReleasedWhenClosed = false
        hidesOnDeactivate = false
        becomesKeyOnlyIfNeeded = true
        collectionBehavior = [.canJoinAllSpaces, .stationary, .fullScreenAuxiliary, .ignoresCycle]
        sharingType = .none
        setFrame(screen.frame, display: false)
    }
    /// Drive mode lets clicks through this window only while it ignores mouse events.
    override var ignoresMouseEvents: Bool {
        didSet { OwnWindows.set(windowNumber, ignoresMouseEvents: ignoresMouseEvents) }
    }
    override var canBecomeKey: Bool { true }  // Return / Esc on the confirmation pill
    override var canBecomeMain: Bool { false }
}

struct PillFrameKey: PreferenceKey {
    static var defaultValue: CGRect = .null
    static func reduce(value: inout CGRect, nextValue: () -> CGRect) {
        let n = nextValue()
        if !n.isNull { value = n }
    }
}

/// Everything drawn on one screen: ink, trail, ripple, buddy, bubble, pill.
struct OverlayRootView: View {
    @ObservedObject var model: BuddyModel
    /// Quartz origin of this screen (global points, top-left).
    let origin: CGPoint
    let size: CGSize

    func local(_ p: CGPoint) -> CGPoint { CGPoint(x: p.x - origin.x, y: p.y - origin.y) }

    var body: some View {
        let pose = model.pose
        let tip = local(pose.tip)
        let center = CGPoint(x: tip.x + Theme.Buddy.tipToCenter.width, y: tip.y + Theme.Buddy.tipToCenter.height)
        let onThisScreen = CGRect(origin: .zero, size: size).insetBy(dx: -60, dy: -60).contains(tip)
        let ants = model.ink.filter { $0.shape == "ants" }
        let drawings = model.ink.filter { $0.shape != "ants" }
        ZStack(alignment: .topLeading) {
            Color.clear
            if !drawings.isEmpty { InkLayer(inks: drawings, origin: origin, time: pose.time) }
            if !ants.isEmpty {
                AntsLayer(inks: ants, origin: origin, time: pose.time)
                    .frame(width: size.width, height: size.height)
                    .allowsHitTesting(false)
            }
            if !pose.trail.isEmpty && !Theme.Motion.reduce {
                Canvas { ctx, _ in
                    for d in pose.trail {
                        let p = local(d.point)
                        ctx.fill(Path(ellipseIn: CGRect(x: p.x - d.size / 2, y: p.y - d.size / 2, width: d.size, height: d.size)),
                                 with: .color(Theme.Palette.canopy.opacity(d.alpha)))
                    }
                }
                .allowsHitTesting(false)
            }
            if let r = model.ripple {
                let k = max(0, (pose.time - r.time) / 0.6)
                Circle().stroke(Theme.Palette.canopy, lineWidth: 2)
                    .frame(width: 26, height: 26)
                    .scaleEffect(0.4 + 1.2 * k)
                    .opacity(max(0, 0.7 * (1 - k)))
                    .position(local(r.point))
                    .allowsHitTesting(false)
            }
            if model.visible && onThisScreen {
                BuddyView(state: model.state, micLevel: model.micLevel, time: pose.time, breath: pose.breath,
                          burst: model.burstStart.map { pose.time - $0 })
                    .scaleEffect(pose.scale, anchor: UnitPoint(x: 16 / 28, y: 16 / 28))
                    .rotationEffect(.degrees(pose.tilt), anchor: UnitPoint(x: 16 / 28, y: 16 / 28))
                    .position(x: tip.x - 3 + 14 + pose.shake, y: tip.y - 3 + 14)
                    .allowsHitTesting(false)
                if let b = model.bubble {
                    let flip = center.x + 24 + 240 > size.width
                    let w: CGFloat = 264, h: CGFloat = 140
                    // Tail tip sits 16 pt from the body centre (bubble edge 24 pt).
                    let x = flip ? center.x - 16 - w / 2 : center.x + 16 + w / 2
                    SpeechBubble(bubble: b, time: pose.time, tailOnLeft: !flip)
                        .frame(width: w, height: h, alignment: flip ? .trailing : .leading)
                        .position(x: x, y: center.y)
                        .allowsHitTesting(false)
                }
                // Pill: centred on the body centre, its centre 22 pt + half height below it.
                PillContent(model: model, time: pose.time)
                    .background(GeometryReader { g in
                        Color.clear.preference(key: PillFrameKey.self, value: g.frame(in: .named("overlay")))
                    })
                    .frame(width: 600, height: 60)
                    .position(x: center.x, y: center.y + Theme.Buddy.pillGap + 15)
            }
        }
        .coordinateSpace(name: "overlay")
        .frame(width: size.width, height: size.height)
        .onPreferenceChange(PillFrameKey.self) { r in
            model.pillRect = r.isNull ? nil : r.offsetBy(dx: origin.x, dy: origin.y)
        }
        .accessibilityHidden(model.confirm == nil)
    }
}

/// The SwiftUI colour of a grammar `COLOR` (name or hex).
extension InkColor {
    public var color: Color { Color(.sRGB, red: r, green: g, blue: b, opacity: a) }
}

/// All ink on one screen, drawn in one canvas. Shapes are clipped to their
/// `clip` rects (the target app's windows); labels and text are not, so a
/// label next to a window edge stays readable.
///
/// Skydive ink: `line` (rect.origin to `end`), `arc` (rect bounds the circle;
/// `start`/`endAngle` degrees clockwise from 3 o'clock), `polyline`
/// (`points`), `rect`, `circle` with an optional `fill`, and `label` lines as
/// `text` or an SF Symbol (`symbol`). `width`/`size` are points; nil keeps the
/// shape's own default. Every drawing carries the `inkID` the line named, so
/// `erase id NAME` can take it back. A `platter` (translucent `fill`, `tint`
/// hairline, corner `radius`) is drawn first, under every stroke, so what was
/// drawn over it stays readable.
struct InkLayer: View {
    let inks: [BuddyModel.Ink]
    let origin: CGPoint
    let time: Double

    /// Platters first, then the rest in the order drawn: a tray goes under
    /// the strokes made over it, whatever order the lines came in.
    static func drawOrder(_ inks: [BuddyModel.Ink]) -> [BuddyModel.Ink] {
        inks.filter { $0.shape == "platter" } + inks.filter { $0.shape != "platter" }
    }

    var body: some View {
        Canvas { ctx, size in
            for ink in Self.drawOrder(inks) { draw(&ctx, ink, size: size) }
        }
        .allowsHitTesting(false)
    }

    func draw(_ ctx: inout GraphicsContext, _ ink: BuddyModel.Ink, size: CGSize) {
        var c = ctx
        c.opacity = ink.opacity(at: time)
        // Not standardized: a line's or arrow's rect runs origin -> `end` and may have a negative size.
        let r = ink.rect.offsetBy(dx: -origin.x, dy: -origin.y)
        let textLike = ["label", "text", "symbol"].contains(ink.shape)
        if let clip = ink.clip, !textLike {
            var p = Path()
            for w in clip { p.addRect(w.offsetBy(dx: -origin.x, dy: -origin.y)) }
            c.clip(to: p)
        }
        switch ink.shape {
        case "circle":
            let p = Path(ellipseIn: r)
            if let fill = ink.fill { c.fill(p, with: .color(fill)) }
            c.stroke(p, with: .color(ink.color), style: Self.stroke(ink, default: 3))
        case "platter":
            // A soft tray: the session already faded the fill (0.18, or an
            // explicit #RRGGBBAA alpha times 0.6); the hairline is the tint at
            // half. The radius never exceeds half the short side.
            let radius = min(ink.radius ?? 12, min(max(r.width, 0), max(r.height, 0)) / 2)
            let p = Path(roundedRect: r, cornerRadius: max(0, radius))
            if let fill = ink.fill { c.fill(p, with: .color(fill)) }
            c.stroke(p, with: .color((ink.tint ?? ink.color).opacity(0.5)), style: StrokeStyle(lineWidth: 1))
        case "highlight":
            let p = Path(roundedRect: r.insetBy(dx: -3, dy: -3), cornerRadius: 6)
            c.fill(p, with: .color(ink.color.opacity(0.14)))
            c.stroke(p, with: .color(ink.color), lineWidth: 2.5)
        case "arrow":
            guard let e = ink.end else { return }
            Self.arrow(&c, from: r.origin, to: CGPoint(x: e.x - origin.x, y: e.y - origin.y), color: ink.color)
        case "label":
            Self.label(&c, ink.text ?? "", near: r, size: size, color: ink.color)
        case "line":
            guard let e = ink.end else { return }
            var p = Path()
            p.move(to: r.origin)
            p.addLine(to: CGPoint(x: e.x - origin.x, y: e.y - origin.y))
            c.stroke(p, with: .color(ink.color), style: Self.stroke(ink, default: 3))
        case "arc":
            guard let s = ink.start, let e = ink.endAngle else { return }
            var p = Path()
            p.addArc(center: CGPoint(x: r.midX, y: r.midY), radius: min(r.width, r.height) / 2,
                     startAngle: .degrees(Double(s)), endAngle: .degrees(Double(e)), clockwise: true)
            c.stroke(p, with: .color(ink.color), style: Self.stroke(ink, default: 3))
        case "polyline":
            guard let pts = ink.points, pts.count >= 2 else { return }
            var p = Path()
            p.move(to: CGPoint(x: pts[0].x - origin.x, y: pts[0].y - origin.y))
            for q in pts.dropFirst() { p.addLine(to: CGPoint(x: q.x - origin.x, y: q.y - origin.y)) }
            if pts.first == pts.last { p.closeSubpath() }
            c.stroke(p, with: .color(ink.color), style: Self.stroke(ink, default: 3))
        case "rect":
            let p = Path(r)
            if let fill = ink.fill { c.fill(p, with: .color(fill)) }
            c.stroke(p, with: .color(ink.color), style: Self.stroke(ink, default: 3))
        case "text":
            Self.text(&c, ink.text ?? "", at: CGPoint(x: r.midX, y: r.midY), size: ink.size ?? 14, color: ink.color)
        case "symbol":
            // `[sf:name]`: the grammar's symbol token, drawn tinted.
            let name = String((ink.text ?? "").dropFirst(4).dropLast())
            Self.symbol(&c, name, at: CGPoint(x: r.midX, y: r.midY), size: ink.size ?? 28, color: ink.color)
        case "ants":
            break  // marching ants are a CAShapeLayer (AntsLayer), not drawn here
        default:  // rect (inspect)
            c.stroke(Path(roundedRect: r, cornerRadius: 6), with: .color(ink.color),
                     style: StrokeStyle(lineWidth: 2, dash: [6, 4]))
        }
    }

    /// The line's `width N` (points), else the shape's own default.
    static func stroke(_ ink: BuddyModel.Ink, default def: CGFloat) -> StrokeStyle {
        StrokeStyle(lineWidth: ink.width ?? def, lineCap: .round, lineJoin: .round)
    }

    /// A `label X Y "text"` line: centred on the point, in its colour and size.
    static func text(_ c: inout GraphicsContext, _ text: String, at p: CGPoint, size: CGFloat, color: Color) {
        guard !text.isEmpty else { return }
        let t = c.resolve(Text(text).font(.system(size: size, weight: .semibold)).foregroundColor(color))
        c.draw(t, at: p)
    }

    /// An SF Symbol tinted `color`, centred on the point; nothing for an unknown name.
    static func symbol(_ c: inout GraphicsContext, _ name: String, at p: CGPoint, size: CGFloat, color: Color) {
        guard let img = symbolImage(name, size: size, color: color) else { return }
        c.draw(Image(nsImage: img), at: p)
    }

    static func symbolImage(_ name: String, size: CGFloat, color: Color) -> NSImage? {
        let key = "\(name)|\(size)|\(color)" as NSString
        if let hit = symbolCache.object(forKey: key) { return hit }
        let config = NSImage.SymbolConfiguration(pointSize: size, weight: .semibold)
        guard let base = NSImage(systemSymbolName: name, accessibilityDescription: nil)?.withSymbolConfiguration(config) else { return nil }
        let img = NSImage(size: base.size, flipped: false) { rect in
            base.draw(in: rect)
            NSColor(color).setFill()
            rect.fill(using: .sourceIn)
            return true
        }
        symbolCache.setObject(img, forKey: key)
        return img
    }

    /// Tinted symbols, cached: the canvas asks again at 60 fps while the drawing is up.
    private static let symbolCache: NSCache<NSString, NSImage> = {
        let cache = NSCache<NSString, NSImage>()
        cache.countLimit = 64
        return cache
    }()

    static func arrow(_ c: inout GraphicsContext, from a: CGPoint, to b: CGPoint, color: Color) {
        let angle = atan2(b.y - a.y, b.x - a.x), head: CGFloat = 14
        var line = Path()
        line.move(to: a)
        line.addLine(to: CGPoint(x: b.x - cos(angle) * head * 0.6, y: b.y - sin(angle) * head * 0.6))
        c.stroke(line, with: .color(color), style: StrokeStyle(lineWidth: 3, lineCap: .round))
        var tip = Path()
        tip.move(to: b)
        tip.addLine(to: CGPoint(x: b.x - cos(angle - .pi / 7) * head, y: b.y - sin(angle - .pi / 7) * head))
        tip.addLine(to: CGPoint(x: b.x - cos(angle + .pi / 7) * head, y: b.y - sin(angle + .pi / 7) * head))
        tip.closeSubpath()
        c.fill(tip, with: .color(color))
    }

    /// A bubble below the target (above it near the bottom edge), kept on screen.
    static func label(_ c: inout GraphicsContext, _ text: String, near r: CGRect, size: CGSize, color: Color) {
        guard !text.isEmpty else { return }
        let t = c.resolve(Text(text).font(Theme.Typography.headline).foregroundColor(.white))
        let m = t.measure(in: CGSize(width: 280, height: 60))
        let w = m.width + 20, h = m.height + 10
        let below = r.maxY + 10 + h < size.height
        let x = min(max(8, r.midX - w / 2), size.width - w - 8)
        let y = below ? r.maxY + 10 : r.minY - 10 - h
        let box = CGRect(x: x, y: y, width: w, height: h)
        c.fill(Path(roundedRect: box, cornerRadius: h / 2), with: .color(color))
        c.draw(t, in: box.insetBy(dx: 10, dy: 5))
    }
}

/// Marching ants around a selection (`selection X1 Y1 X2 Y2`): one
/// CAShapeLayer per `ants` ink, its dash offset marched by Core Animation
/// (still under Reduce Motion). Each frame brings the ink's rect and fade,
/// and a layer goes when its ink does.
struct AntsLayer: NSViewRepresentable {
    let inks: [BuddyModel.Ink]
    let origin: CGPoint
    let time: Double

    /// A layer that knows which ink it draws.
    final class AntsShapeLayer: CAShapeLayer {
        var inkID: UUID?
    }

    /// Layer-hosting and flipped, so a sublayer's frame uses top-left origin like the ink.
    final class HostView: NSView {
        var layers: [UUID: AntsShapeLayer] = [:]
        override var isFlipped: Bool { true }
    }

    func makeNSView(context: Context) -> HostView {
        let v = HostView()
        v.layer = CALayer()
        v.wantsLayer = true
        return v
    }

    func updateNSView(_ v: HostView, context: Context) {
        var live: Set<UUID> = []
        for ink in inks {
            live.insert(ink.id)
            let l: AntsShapeLayer
            if let have = v.layers[ink.id] {
                l = have
            } else {
                l = AntsShapeLayer()
                l.inkID = ink.id
                l.fillColor = nil
                l.strokeColor = NSColor(Theme.Palette.canopy).cgColor
                l.lineWidth = 1.5
                l.lineCap = .round
                l.lineDashPattern = [5, 4]
                v.layer?.addSublayer(l)
                v.layers[ink.id] = l
                if !Theme.Motion.reduce {
                    let march = CABasicAnimation(keyPath: "lineDashOffset")
                    march.fromValue = 0
                    march.toValue = -9  // one dash period (5 + 4) per half second
                    march.duration = 0.5
                    march.repeatCount = .infinity
                    l.add(march, forKey: "ants")
                }
            }
            let r = ink.rect.standardized.offsetBy(dx: -origin.x, dy: -origin.y).insetBy(dx: -3, dy: -3)
            if l.frame != r {
                l.frame = r
                l.path = CGPath(roundedRect: CGRect(origin: .zero, size: r.size), cornerWidth: 4, cornerHeight: 4, transform: nil)
            }
            let opacity = Float(ink.opacity(at: time))
            if l.opacity != opacity { l.opacity = opacity }
        }
        for (id, l) in v.layers where !live.contains(id) {
            l.removeFromSuperlayer()
            v.layers[id] = nil
        }
    }
}

/// Confirmation pill when a confirm is pending, else the label pill.
struct PillContent: View {
    @ObservedObject var model: BuddyModel
    let time: Double
    var body: some View {
        Group {
            if let c = model.confirm {
                ConfirmPill(summary: c.summary, remaining: c.remaining(at: time), total: c.total, hovering: c.hoverStart != nil,
                            onApprove: { model.answerConfirm(true) }, onCancel: { model.answerConfirm(false) })
                    .onHover { model.hoverConfirm($0) }
            } else if model.state != .idle && !model.labelText.isEmpty {
                LabelPill(state: model.state, text: model.labelText, time: time, onStop: { model.onStop?() })
            }
        }
        .animation(Theme.Motion.snappy, value: model.state)
    }
}

/// Owns the overlay windows and steps the model at 60 Hz.
public final class OverlayController {
    public let model: BuddyModel
    var panels: [OverlayPanel] = []
    var timer: Timer?
    var observer: NSObjectProtocol?

    public init(model: BuddyModel = BuddyModel()) {
        self.model = model
    }

    public func show() {
        rebuild()
        timer?.invalidate()
        let t = Timer(timeInterval: 1.0 / 60, repeats: true) { [weak self] _ in self?.step() }
        RunLoop.main.add(t, forMode: .common)
        timer = t
        if observer == nil {
            observer = NotificationCenter.default.addObserver(
                forName: NSApplication.didChangeScreenParametersNotification, object: nil, queue: .main
            ) { [weak self] _ in self?.rebuild() }
        }
    }

    public func hide() {
        timer?.invalidate()
        timer = nil
        panels.forEach { $0.orderOut(nil) }
        OwnWindows.setTakingClicks([])
    }

    /// Let the model see Skywan: include the overlay in screen capture.
    public func setVisibleToCapture(_ on: Bool) {
        visibleToCapture = on
        panels.forEach { $0.sharingType = on ? .readOnly : .none }
    }

    /// True when the user lets the model see Skywan: then anything on the
    /// pill can reach the model through a frame.
    public private(set) var visibleToCapture = false

    /// Window numbers to exclude from capture by id (belt and braces).
    public var windowNumbers: [Int] { panels.map(\.windowNumber) }

    func rebuild() {
        for p in panels {
            p.orderOut(nil)
            OwnWindows.set(p.windowNumber, ignoresMouseEvents: false)  // the number may go to another window of ours
        }
        panels = NSScreen.screens.map { screen in
            let id = (screen.deviceDescription[NSDeviceDescriptionKey("NSScreenNumber")] as? NSNumber)?.uint32Value ?? CGMainDisplayID()
            let p = OverlayPanel(screen: screen, displayID: id)
            let b = CGDisplayBounds(id)
            let host = NSHostingView(rootView: OverlayRootView(model: model, origin: b.origin, size: b.size))
            p.contentView = host
            p.orderFrontRegardless()
            OwnWindows.set(p.windowNumber, ignoresMouseEvents: p.ignoresMouseEvents)
            return p
        }
    }

    func step() {
        let pointer = Displays.pointer
        model.advance(pointer: pointer)
        // Clicks pass through except over a pill.
        let pill = model.pillRect?.insetBy(dx: -2, dy: -2)
        // The pill takes clicks once the pointer reaches it, so drive mode
        // treats it as a window on top even while the panel lets clicks through.
        OwnWindows.setTakingClicks(pill.map { [$0] } ?? [])
        let overPill = pill?.contains(pointer) ?? false
        for p in panels where p.ignoresMouseEvents == overPill {
            p.ignoresMouseEvents = !overPill
        }
    }
}
