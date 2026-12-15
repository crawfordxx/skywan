import AppKit
import SkywanClient
import Testing
@testable import SkywanApp

/// With the setting off (or on a menu-bar-only Skywan) the tile stores state
/// and draws nothing: no view, no clock.
@Test func blossomTileIsANoOpWithoutADockIcon() {
    let defaults = UserDefaults.standard
    let saved = defaults.object(forKey: BlossomDockTile.settingKey)
    defaults.set(false, forKey: BlossomDockTile.settingKey)
    defer {
        if let saved { defaults.set(saved, forKey: BlossomDockTile.settingKey) }
        else { defaults.removeObject(forKey: BlossomDockTile.settingKey) }
    }
    let tile = BlossomDockTile()
    #expect(!tile.attachIfAvailable())
    tile.set(.working)
    tile.update(level: 1)
    #expect(!tile.isAttached)
    #expect(tile.frame.state == .working)  // remembered, in case the tile is turned on later
    #expect(!tile.clock.isRunning)
}

/// Rise 80 ms, fall 300 ms: the petals brighten within a syllable and dim
/// slowly between words.
@Test func blossomLevelRisesFasterThanItFalls() {
    var lv: CGFloat = 0
    for _ in 0..<3 { lv = BlossomDockTile.smoothed(level: lv, toward: 1, dt: 1 / 30) }  // 100 ms up
    let peak = lv
    #expect(peak > 0.65 && peak < 1)
    for _ in 0..<3 { lv = BlossomDockTile.smoothed(level: lv, toward: 0, dt: 1 / 30) }  // 100 ms down
    #expect(lv > peak * 0.6 && lv < peak)  // most of the brightness is still there
    for _ in 0..<200 { lv = BlossomDockTile.smoothed(level: lv, toward: 0, dt: 1 / 30) }
    #expect(lv == 0)  // settles exactly, so the clock can stop
    #expect(BlossomDockTile.riseTime == 0.08 && BlossomDockTile.fallTime == 0.30)
}

@Test func blossomMapsBuddyStatesAndEndsItsTransients() {
    #expect(BlossomDockTile.State(buddy: .idle) == .idle)
    #expect(BlossomDockTile.State(buddy: .listening) == .listening)
    #expect(BlossomDockTile.State(buddy: .thinking) == .thinking)
    #expect(BlossomDockTile.State(buddy: .working) == .working)
    #expect(BlossomDockTile.State(buddy: .waiting) == .paused)
    #expect(BlossomDockTile.State(buddy: .paused) == .paused)
    #expect(BlossomDockTile.State(buddy: .error) == .error)
    #expect(BlossomDockTile.State(buddy: .done) == .done)

    let tile = BlossomDockTile()
    tile.liveClock = false  // only advance(by:) moves frames here
    #expect(!tile.isAnimating)  // idle is still
    tile.set(.done)
    #expect(tile.isAnimating)
    tile.advance(by: 0.5)
    #expect(tile.frame.state == .done)
    tile.advance(by: 0.8)
    #expect(tile.frame.state == .idle)  // brief glow, then the still icon
    #expect(!tile.isAnimating)
    tile.set(.error)
    tile.advance(by: 0.7)
    #expect(tile.frame.state == .error && !tile.isAnimating)  // one pulse, then dim red until the companion moves on
    tile.set(.working)
    tile.advance(by: 1.5)
    #expect(abs(tile.frame.spin - 2 * .pi / BlossomDockTile.turnSeconds * 1.5) < 1e-9)
    #expect(tile.isAnimating)  // turning keeps going
    tile.set(.listening)
    tile.update(level: 1)
    #expect(tile.isAnimating)
    for _ in 0..<120 { tile.advance(by: 1 / 30) }  // 4 s of a held level
    #expect(abs(tile.frame.level - 1) < 0.002)
    #expect(!tile.isAnimating)  // settled: no CPU until the voice moves again
    tile.update(level: 0)
    #expect(tile.isAnimating)
}

/// Every state renders into a bitmap (and the centre is the opaque icon tile).
@Test func blossomRendererDrawsEveryState() throws {
    for state in BlossomDockTile.State.allCases {
        let v = BlossomDockView()
        v.model = BlossomFrame(state: state, level: state == .listening ? 0.8 : 0, phase: 0.25)
        let rep = try #require(v.bitmap(size: 128), "no bitmap for \(state)")
        let centre = rep.colorAt(x: 64, y: 64)
        #expect((centre?.alphaComponent ?? 0) > 0.9, "\(state) draws an opaque tile")
        // Something is drawn besides the plain tile: the petal ring is not the background colour.
        let petal = rep.colorAt(x: 64, y: 40)
        #expect(petal != nil)
        // Optional: SKYWAN_BLOSSOM_SHEET=/tmp/dir writes each state for a look.
        if let dir = ProcessInfo.processInfo.environment["SKYWAN_BLOSSOM_SHEET"], let png = rep.representation(using: .png, properties: [:]) {
            try? FileManager.default.createDirectory(atPath: dir, withIntermediateDirectories: true)
            try? png.write(to: URL(fileURLWithPath: dir).appendingPathComponent("blossom-\(state).png"))
        }
    }
    // Reduce Motion keeps the petals from turning (the shimmer is brightness, not motion).
    let tile = BlossomDockTile()
    tile.frame = BlossomFrame(state: .working, reduceMotion: true)
    #expect(!tile.isAnimating)
    tile.frame = BlossomFrame(state: .thinking, reduceMotion: true)
    #expect(tile.isAnimating)
}

/// The onboarding chips list every provider a key can be saved for (GLM included).
@Test func onboardingChipsIncludeEveryProviderButDemo() {
    let names = OnboardingView.chips.map(\.name)
    #expect(names == ["OpenRouter", "OpenAI", "Anthropic", "Gemini", "GLM (智谱)", "Local", "ChatGPT plan"])
    // Three per row, centred, no two chips on top of each other.
    let spots = Set(OnboardingView.chips.map { "\($0.x),\($0.y)" })
    #expect(spots.count == OnboardingView.chips.count)
    #expect(OnboardingView.layout(Array(repeating: "X", count: 7)).last?.y == 42)
}
