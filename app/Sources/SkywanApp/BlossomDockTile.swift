import AppKit
import Combine
import QuartzCore
import SkywanClient

/// Skywan's Dock icon: a soft blossom of six translucent petals that
/// brightens with the voice and dims between words, and turns with the
/// companion's state, on the indigo → cyan gradient.
///
///   idle       still and dim (the app icon as drawn)
///   listening  follows the microphone level (rise 80 ms, fall 300 ms)
///   thinking   a slow shimmer travelling around the petals
///   working    the petals turn (one turn in 6 s)
///   paused     amber, still
///   error      one red pulse, then dim red
///   done       a brief green glow, then idle
///
/// Nothing happens on a menu-bar-only Skywan: the tile attaches only when
/// the app has a Dock icon, or when `skywanBlossomDockTile` is true in
/// UserDefaults, which also gives Skywan a Dock icon (Settings > General).
public final class BlossomDockTile {
    public enum State: Equatable, CaseIterable {
        case idle, listening, thinking, working, paused, error, done

        /// The companion's state, as the Dock shows it (waiting = paused).
        public init(buddy: BuddyState) {
            switch buddy {
            case .idle: self = .idle
            case .listening: self = .listening
            case .thinking: self = .thinking
            case .working: self = .working
            case .waiting, .paused: self = .paused
            case .error: self = .error
            case .done: self = .done
            }
        }
    }

    public static let shared = BlossomDockTile()

    /// Voice smoothing: how fast the petals brighten (attack) and dim (release).
    public static let riseTime: TimeInterval = 0.08
    public static let fallTime: TimeInterval = 0.30
    /// Animation runs at 30 fps, and only while something moves.
    public static let framesPerSecond = 30
    /// `skywanBlossomDockTile` in UserDefaults: false turns the tile off, true
    /// turns it on (and gives a menu-bar-only Skywan a Dock icon); unset follows
    /// whether the app shows a Dock icon.
    static let settingKey = "skywanBlossomDockTile"
    static let errorPulse: Double = 0.6
    static let doneGlow: Double = 1.2
    static let turnSeconds: Double = 6

    private var view: BlossomDockView?
    private var subs = Set<AnyCancellable>()
    let clock = BlossomFrameClock()
    /// False in tests: the live 30 fps timer never starts, so `advance(by:)`
    /// is the only thing that moves a frame (deterministic on slow runners).
    var liveClock = true
    var frame = BlossomFrame()
    private var target: CGFloat = 0
    /// True while this tile gave the app its Dock icon (so it can take it back).
    private var promotedPolicy = false

    public init() {}

    public var isAttached: Bool { view != nil }

    // MARK: - Public API

    /// The microphone level, 0...1. The petals follow it with attack/release
    /// smoothing; a menu-bar-only Skywan stores it and draws nothing.
    public func update(level: CGFloat) {
        target = min(1, max(0, level))
        kick()
    }

    /// The companion's state: changes the petals' colour and motion.
    public func set(_ state: State) {
        guard state != frame.state else { return }
        frame.state = state
        frame.phase = 0
        frame.reduceMotion = Theme.Motion.reduce
        if state != .working { frame.spin = 0 }
        kick()
    }

    /// Attach to the Dock tile when there is one, then follow the companion
    /// model's published mic level and state. Called once at launch.
    public func start() {
        _ = attachIfAvailable()
    }

    /// Re-reads the setting (Settings toggles it). Attaches or detaches, and
    /// returns whether a Blossom tile is shown now.
    @discardableResult
    public func refresh() -> Bool {
        if wantsTile() { return attachIfAvailable() }
        detach()
        return false
    }

    // MARK: - Attachment

    private func wantsTile() -> Bool {
        let override = UserDefaults.standard.object(forKey: Self.settingKey) as? Bool
        if override == false { return false }
        if let app = NSApp, app.activationPolicy() == .regular { return true }
        return override == true
    }

    @discardableResult
    func attachIfAvailable() -> Bool {
        if view != nil { return true }
        guard let app = NSApp, wantsTile() else { return false }
        if app.activationPolicy() != .regular {
            // Opt-in from a menu-bar-only Skywan: the Dock can only show what has an icon.
            app.setActivationPolicy(.regular)
            promotedPolicy = true
        }
        let v = BlossomDockView()
        v.model = frame
        app.dockTile.contentView = v
        view = v
        bind()
        redraw()
        kick()
        return true
    }

    func detach() {
        guard view != nil else { return }
        clock.stop()
        NSApp?.dockTile.contentView = nil
        view = nil
        subs.removeAll()
        if promotedPolicy {
            promotedPolicy = false
            NSApp?.setActivationPolicy(.accessory)
        }
    }

    private func bind() {
        guard subs.isEmpty else { return }
        let model = AppState.shared.overlay.model
        model.$micLevel
            .receive(on: DispatchQueue.main)
            .sink { [weak self] in self?.update(level: CGFloat($0)) }
            .store(in: &subs)
        model.$state
            .receive(on: DispatchQueue.main)
            .sink { [weak self] in self?.set(State(buddy: $0)) }
            .store(in: &subs)
    }

    // MARK: - Frames

    /// One step of the smoothing: toward the target with `riseTime` going up
    /// and `fallTime` going down. Exposed for tests.
    public static func smoothed(level: CGFloat, toward target: CGFloat, dt: Double) -> CGFloat {
        guard target != level else { return target }
        if abs(target - level) < 0.002 { return target }
        let tau = target > level ? riseTime : fallTime
        return level + (target - level) * CGFloat(1 - exp(-dt / tau))
    }

    /// What moves: the level still settling, or a state with an animation.
    var isAnimating: Bool {
        if abs(target - frame.level) >= 0.002 { return true }
        switch frame.state {
        case .thinking: return true  // a brightness shimmer, not motion
        case .working: return !frame.reduceMotion  // the turning stops under Reduce Motion
        case .error: return frame.phase < Self.errorPulse
        case .done: return frame.phase < Self.doneGlow
        case .idle, .listening, .paused: return false
        }
    }

    private func kick() {
        guard view != nil, isAnimating else { return }
        clock.handler = { [weak self] dt in self?.advance(by: dt) }
        if liveClock { clock.start() }
    }

    /// The frame step (also what tests drive): smooth the level, advance the
    /// phase, turn the petals, end the transients, and redraw.
    func advance(by dt: Double) {
        frame.level = Self.smoothed(level: frame.level, toward: target, dt: dt)
        frame.phase += dt
        frame.reduceMotion = Theme.Motion.reduce
        switch frame.state {
        case .working:
            if !frame.reduceMotion { frame.spin += dt * 2 * .pi / Self.turnSeconds }
        case .done where frame.phase >= Self.doneGlow:
            frame.state = .idle  // the glow was the point; back to the still icon
            frame.phase = 0
        default:
            break
        }
        redraw()
        if !isAnimating { clock.stop() }
    }

    private func redraw() {
        guard let v = view else { return }
        v.model = frame
        v.needsDisplay = true
        NSApp?.dockTile.display()
    }
}

/// 30 fps clock on the main run loop, running only while something moves.
/// (A timer rather than a display link: the Dock tile has no view hierarchy
/// to tie a link to, and 30 fps is all a Dock icon needs.)
final class BlossomFrameClock {
    private var timer: Timer?
    private var last: CFTimeInterval = 0
    var handler: ((Double) -> Void)?
    var isRunning: Bool { timer != nil }

    func start() {
        guard timer == nil else { return }
        let t = Timer(timeInterval: 1 / Double(BlossomDockTile.framesPerSecond), repeats: true) { [weak self] _ in self?.tick() }
        RunLoop.main.add(t, forMode: .common)
        last = 0
        timer = t
    }

    func stop() {
        timer?.invalidate()
        timer = nil
    }

    private func tick() {
        let now = CACurrentMediaTime()
        let dt = last == 0 ? 1 / Double(BlossomDockTile.framesPerSecond) : min(0.05, now - last)
        last = now
        handler?(dt)
    }
}

/// Everything one frame of the blossom needs.
struct BlossomFrame: Equatable {
    var state: BlossomDockTile.State = .idle
    var level: CGFloat = 0
    var phase: Double = 0
    var spin: Double = 0
    var reduceMotion = false
}

/// The Dock tile's content view: draws the current frame, nothing else.
final class BlossomDockView: NSView {
    var model = BlossomFrame() { didSet { needsDisplay = true } }
    override var isOpaque: Bool { false }
    override var isFlipped: Bool { true }

    override func draw(_ dirtyRect: NSRect) {
        guard let ctx = NSGraphicsContext.current?.cgContext else { return }
        BlossomRenderer.draw(in: bounds, frame: model, in: ctx)
    }

    /// The frame as a bitmap (screenshots, tests).
    func bitmap(size: CGFloat = 256) -> NSBitmapImageRep? {
        let save = frame
        frame = NSRect(x: 0, y: 0, width: size, height: size)
        defer { frame = save }
        guard let rep = bitmapImageRepForCachingDisplay(in: bounds) else { return nil }
        cacheDisplay(in: bounds, to: rep)
        return rep
    }
}

/// Pure drawing of one blossom frame, shared by the Dock tile and tests.
/// Colours are fixed sRGB (a Dock icon does not follow the appearance).
enum BlossomRenderer {
    static let petalCount = 6

    /// Petal colours (inner, outer) and brightness for a frame.
    struct Look {
        var inner: [UInt32]
        var outer: [UInt32]
        var alphas: [CGFloat]
        var core: CGFloat
        var glowAlpha: CGFloat
    }

    static func mix(_ a: UInt32, _ b: UInt32, _ t: Double) -> UInt32 {
        func ch(_ shift: UInt32) -> UInt32 {
            let x = Double((a >> shift) & 0xFF), y = Double((b >> shift) & 0xFF)
            return UInt32((x + (y - x) * t).rounded())
        }
        return (ch(16) << 16) | (ch(8) << 8) | ch(0)
    }

    static func look(for f: BlossomFrame) -> Look {
        let n = Double(petalCount - 1)
        var inner = (0..<petalCount).map { mix(Theme.Palette.Accent.indigoHi, Theme.Palette.Accent.cyan, Double($0) / n) }
        var outer = (0..<petalCount).map { mix(Theme.Palette.Accent.indigo, Theme.Palette.Accent.cyanDeep, Double($0) / n) }
        var alphas = [CGFloat](repeating: 0.58, count: petalCount)
        var core: CGFloat = 0
        var glow: CGFloat = 0.16 + 0.30 * f.level
        switch f.state {
        case .idle:
            break
        case .listening:
            alphas = [CGFloat](repeating: 0.30 + 0.65 * f.level, count: petalCount)
            core = f.level
            glow = 0.16 + 0.45 * f.level
        case .thinking:
            // A slow shimmer travelling around the petals (2.4 s per lap).
            let wave: Double = 0.5 + 0.5 * sin(f.phase * 2 * .pi / 2.4)
            alphas = (0..<petalCount).map { i -> CGFloat in
                let phase: Double = f.phase * 2 * .pi / 2.4 - Double(i) * 0.9
                let local: Double = 0.5 + 0.5 * sin(phase)
                return 0.58 + 0.30 * CGFloat(local)
            }
            core = CGFloat(wave) * 0.6
            glow = 0.20 + 0.25 * CGFloat(wave)
            inner = inner.map { mix($0, 0xFFFFFF, 0.18) }
        case .working:
            alphas = [CGFloat](repeating: 0.72, count: petalCount)
            core = 0.5
            glow = 0.34
        case .paused:
            inner = Array(repeating: 0xFFC84A, count: petalCount)
            outer = Array(repeating: 0xE8A010, count: petalCount)
            alphas = [CGFloat](repeating: 0.60, count: petalCount)
            core = 0.3
            glow = 0.26
        case .error:
            let pulse = max(0, 1 - f.phase / BlossomDockTile.errorPulse)
            inner = Array(repeating: 0xFF8AA0, count: petalCount)
            outer = Array(repeating: 0xE3365A, count: petalCount)
            alphas = [CGFloat](repeating: 0.50 + 0.45 * CGFloat(pulse), count: petalCount)
            core = CGFloat(pulse) * 0.8
            glow = 0.18 + 0.40 * CGFloat(pulse)
        case .done:
            let g = max(0, 1 - f.phase / BlossomDockTile.doneGlow)
            inner = Array(repeating: 0x8FF0C8, count: petalCount)
            outer = Array(repeating: 0x1FA971, count: petalCount)
            alphas = [CGFloat](repeating: 0.55 + 0.40 * CGFloat(g), count: petalCount)
            core = CGFloat(g) * 0.8
            glow = 0.20 + 0.40 * CGFloat(g)
        }
        return Look(inner: inner, outer: outer, alphas: alphas, core: core, glowAlpha: glow)
    }

    static func color(_ hex: UInt32, _ alpha: CGFloat = 1) -> CGColor {
        CGColor(srgbRed: CGFloat((hex >> 16) & 0xFF) / 255, green: CGFloat((hex >> 8) & 0xFF) / 255,
                blue: CGFloat(hex & 0xFF) / 255, alpha: alpha)
    }

    /// Draws into `rect` (top-left origin, as `NSView.draw` with `isFlipped`).
    static func draw(in rect: CGRect, frame f: BlossomFrame, in ctx: CGContext) {
        let s = min(rect.width, rect.height)
        guard s > 0 else { return }
        let box = CGRect(x: rect.midX - s * 0.46, y: rect.midY - s * 0.46, width: s * 0.92, height: s * 0.92)
        let radius = box.width * 0.225
        let squircle = CGPath(roundedRect: box, cornerWidth: radius, cornerHeight: radius, transform: nil)
        let look = look(for: f)

        ctx.saveGState()
        ctx.setShadow(offset: CGSize(width: 0, height: s * 0.018), blur: s * 0.032, color: color(0x000000, 0.32))
        ctx.addPath(squircle)
        ctx.setFillColor(color(0x0E1222))
        ctx.fillPath()
        ctx.restoreGState()

        ctx.saveGState()
        ctx.addPath(squircle)
        ctx.clip()

        // Midnight gradient, the same as the app icon.
        let bg = CGGradient(colorsSpace: CGColorSpace(name: CGColorSpace.sRGB)!,
                            colors: [color(0x1C2344), color(0x121730), color(0x0B0E1A)] as CFArray, locations: [0, 0.55, 1])!
        ctx.drawLinearGradient(bg, start: CGPoint(x: box.minX, y: box.minY), end: CGPoint(x: box.maxX, y: box.maxY), options: [])

        // Ambient glow behind the blossom, brighter with the voice.
        let c = CGPoint(x: box.midX, y: box.midY)
        let glowR = box.width * 0.62
        ctx.drawRadialGradient(
            CGGradient(colorsSpace: CGColorSpace(name: CGColorSpace.sRGB)!,
                       colors: [color(Theme.Palette.Accent.indigo, look.glowAlpha), color(Theme.Palette.Accent.blue, look.glowAlpha * 0.4),
                                color(Theme.Palette.Accent.cyan, 0)] as CFArray, locations: [0, 0.5, 1])!,
            startCenter: c, startRadius: 0, endCenter: c, endRadius: glowR, options: [])

        // Six petals around the centre; level lifts them a little.
        let scale = 1 + 0.08 * f.level
        let orbit = s * 0.17 * scale
        let pr = s * 0.13 * scale
        let cs = CGColorSpace(name: CGColorSpace.sRGB)!
        for i in 0..<petalCount {
            let a = f.spin - .pi / 2 + Double(i) * 2 * .pi / Double(petalCount)
            let pc = CGPoint(x: c.x + orbit * CGFloat(cos(a)), y: c.y + orbit * CGFloat(sin(a)))
            let g = CGGradient(colorsSpace: cs,
                               colors: [color(look.inner[i], look.alphas[i]), color(look.outer[i], look.alphas[i] * 0.92), color(look.outer[i], 0)] as CFArray,
                               locations: [0, 0.78, 1])!
            ctx.drawRadialGradient(g, startCenter: pc, startRadius: 0, endCenter: pc, endRadius: pr, options: [])
            // A faint edge so each petal reads as a petal.
            ctx.setStrokeColor(color(0xFFFFFF, 0.07))
            ctx.setLineWidth(max(1, s * 0.006))
            ctx.strokeEllipse(in: CGRect(x: pc.x - pr * 0.92, y: pc.y - pr * 0.92, width: pr * 1.84, height: pr * 1.84))
        }

        // Core: a soft white glow and a small bright centre, breathing with the voice.
        if look.core > 0 {
            ctx.drawRadialGradient(
                CGGradient(colorsSpace: cs, colors: [color(0xFFFFFF, 0.55 * look.core), color(0xFFFFFF, 0)] as CFArray, locations: [0, 1])!,
                startCenter: c, startRadius: 0, endCenter: c, endRadius: s * 0.16, options: [])
        }
        ctx.setFillColor(color(0xFFFFFF, 0.55 + 0.40 * look.core))
        ctx.fillEllipse(in: CGRect(x: c.x - s * 0.035 * (1 + look.core), y: c.y - s * 0.035 * (1 + look.core),
                                   width: s * 0.07 * (1 + look.core), height: s * 0.07 * (1 + look.core)))

        // Glass rim.
        ctx.addPath(squircle)
        ctx.setStrokeColor(color(0xFFFFFF, 0.14))
        ctx.setLineWidth(max(1, s * 0.008))
        ctx.strokePath()
        ctx.restoreGState()
    }
}
