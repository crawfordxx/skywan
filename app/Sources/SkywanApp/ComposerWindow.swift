import AppKit
import SkywanClient
import SkywanCore
import SwiftUI

/// The top-of-screen composer, as in Skydive and the ChatGPT app: a glass bar
/// under the menu bar, centred on the display you are on, with the ask field,
/// the talk button, the mode pill and the last reply. A tap of ⌃Space opens it
/// (a hold still talks); Esc, Enter or clicking elsewhere closes it.
final class ComposerWindow: NSObject, NSWindowDelegate {
    let state: AppState
    private(set) var window: ComposerPanel?
    private var followTimer: Timer?
    private var lastDisplay: CGDirectDisplayID = 0
    private var sizeObserver: Any?
    /// Opens the popover (tasks, history, settings) from the bar's list button.
    var onOpenPanel: (() -> Void)?
    /// The bar moved (another display, resized): the reply overlay follows.
    var onMove: ((NSRect) -> Void)?

    init(state: AppState) {
        self.state = state
        super.init()
    }

    var isVisible: Bool { window?.isVisible == true }

    func toggle() { isVisible ? hide() : show() }

    func show() {
        let w = window ?? makeWindow()
        window = w
        w.hidesOnDeactivate = !state.composerStays
        lastDisplay = 0
        position(w)
        w.makeKeyAndOrderFront(nil)
        state.composerVisible = true
        startFollowing()
    }

    /// Shown without taking the keyboard (at launch, or when another app is frontmost).
    func show(passive: Bool) {
        let w = window ?? makeWindow()
        window = w
        w.hidesOnDeactivate = !state.composerStays
        lastDisplay = 0
        position(w)
        w.orderFrontRegardless()
        state.composerVisible = true
        startFollowing()
    }

    /// × or Esc: the bar folds back into the menu-bar icon.
    func hide() {
        stopFollowing()
        window?.orderOut(nil)
        state.composerVisible = false
    }

    /// The bar follows the pointer: moving to another display moves the bar
    /// there (checked 4 times a second while it is visible), so it is always
    /// on the screen you are looking at.
    private func startFollowing() {
        stopFollowing()
        let t = Timer(timeInterval: 0.25, repeats: true) { [weak self] _ in self?.followMouse() }
        RunLoop.main.add(t, forMode: .common)
        followTimer = t
    }

    private func stopFollowing() {
        followTimer?.invalidate()
        followTimer = nil
    }

    private func followMouse() {
        guard let w = window, w.isVisible else { return stopFollowing() }
        // The display under the pointer (AppKit coordinates, bottom-left origin).
        let mouse = NSEvent.mouseLocation
        guard let screen = NSScreen.screens.first(where: { NSMouseInRect(mouse, $0.frame, false) }) else { return }
        let did = screen.deviceDescription[NSDeviceDescriptionKey("NSScreenNumber")] as? CGDirectDisplayID ?? 0
        guard did != 0, did != lastDisplay else { return }
        let first = lastDisplay == 0
        lastDisplay = did
        if !first { position(w) }  // the pointer changed display: the bar moves there
    }

    // Hiding when another app is clicked comes from hidesOnDeactivate; resigning
    // key alone must not hide the bar (a non-activating panel resigns key as
    // soon as the pointer moves, which made it vanish while the user looked at it).

    private func makeWindow() -> ComposerPanel {
        let w = ComposerPanel(contentRect: NSRect(x: 0, y: 0, width: ComposerBar.width, height: ComposerBar.height),
                              styleMask: [.borderless, .nonactivatingPanel, .fullSizeContentView],
                              backing: .buffered, defer: false)
        w.isOpaque = false
        w.backgroundColor = .clear
        w.hasShadow = true
        w.level = .floating
        // Transient by default (clicking another app puts it away, like Spotlight);
        // "stays until closed" keeps it on top across apps and displays.
        w.hidesOnDeactivate = !state.composerStays
        w.isMovableByWindowBackground = false
        w.isReleasedWhenClosed = false
        w.collectionBehavior = [.canJoinAllSpaces, .fullScreenAuxiliary, .transient]
        w.delegate = self
        w.becomesKeyOnlyIfNeeded = false
        let host = NSHostingView(rootView: ComposerBar(
            state: state,
            close: { [weak self] in self?.hide() },
            openPanel: { [weak self] in self?.onOpenPanel?() }
        ))
        host.sizingOptions = [.intrinsicContentSize]
        host.frame = NSRect(origin: .zero, size: NSSize(width: ComposerBar.width, height: ComposerBar.height))
        w.contentView = host
        // Grow with the reply panel; the top edge stays where it is.
        sizeObserver = state.$tasks.combineLatest(state.$label, state.$status).sink { [weak self] _, _, _ in
            DispatchQueue.main.async { [weak self] in self?.resize() }
        }
        return w
    }

    private func resize() {
        guard let w = window, let host = w.contentView, w.isVisible || !state.composerVisible else { return }
        let size = host.fittingSize
        guard size.height > 0, abs(size.height - w.frame.height) > 0.5 else { return }
        w.setContentSize(size)
        position(w)
    }

    private func reportMove() { if let w = window { onMove?(w.frame) } }

    /// Centred at the top of the display under the pointer (else the main
    /// display), `composerTopOffset` points below its visible top edge.
    private func position(_ w: NSPanel) {
        let mouse = NSEvent.mouseLocation
        let screen = NSScreen.screens.first { NSMouseInRect(mouse, $0.frame, false) } ?? NSScreen.main ?? NSScreen.screens.first
        guard let screen else { return }
        let visible = screen.visibleFrame
        let offset = CGFloat(state.composerTopOffset)
        let size = NSSize(width: ComposerBar.width, height: ComposerBar.height)
        w.setFrameOrigin(NSPoint(x: visible.midX - size.width / 2, y: visible.maxY - size.height - offset))
        reportMove()
    }
}

/// A panel that takes keyboard focus for its field without activating the app,
/// like Spotlight: the app you were in keeps running behind it.
final class ComposerPanel: NSPanel {
    override var canBecomeKey: Bool { true }
    override var canBecomeMain: Bool { false }
}

struct ComposerBar: View {
    static let width: CGFloat = 720
    static let height: CGFloat = 96
    @ObservedObject var state: AppState
    var close: () -> Void = {}
    var openPanel: () -> Void = {}
    @FocusState private var focused: Bool

    var body: some View {
        VStack(spacing: 0) {
            HStack(spacing: 10) {
                talkButton
                TextField("Ask Skywan to do something  ·  Enter to send, Esc to close", text: $state.draft)
                    .textFieldStyle(.plain)
                    .font(T.body)
                    .foregroundStyle(P.ink)
                    .focused($focused)
                    .onSubmit { send() }
                    .onExitCommand { close() }
                if state.listening {
                    levelBars
                } else {
                    sendButton
                }
                // Tasks, history and settings live in the panel behind this button.
                Button { openPanel() } label: {
                    Image(systemName: "list.bullet").font(.system(size: 12, weight: .semibold)).foregroundStyle(P.ink2)
                        .frame(width: 24, height: 24)
                }
                .buttonStyle(.plain)
                .help("Tasks, history and settings")
                .accessibilityLabel("Open the Skywan panel")
                // × folds the bar back into the menu-bar icon.
                Button(action: close) {
                    Image(systemName: "xmark").font(.system(size: 11, weight: .semibold)).foregroundStyle(P.ink2)
                        .frame(width: 24, height: 24)
                        .contentShape(Rectangle())
                }
                .buttonStyle(.plain)
                .help("Close (folds back into the menu bar; click the icon to bring it back)")
                .accessibilityLabel("Close the bar")
            }
            .padding(.horizontal, 12)
            .frame(height: 48)
            Rectangle().fill(focused ? AnyShapeStyle(Theme.Gradient.accentHorizontal) : AnyShapeStyle(P.hairline)).frame(height: focused ? 1.5 : 0.5)
            HStack(spacing: 10) {
                ModeSegments(mode: $state.mode, driveAllowed: state.driveConsent).frame(width: 300)
                Spacer(minLength: 6)
                Text(hint).font(T.caption).foregroundStyle(P.ink3).lineLimit(1)
                Text("Hold").font(T.caption).foregroundStyle(P.ink2)
                Keycap(text: Skywan.talkShortcut)
                Text("to talk").font(T.caption).foregroundStyle(P.ink2)
            }
            .padding(.horizontal, 12)
            .frame(height: 44)
        }
        .frame(width: Self.width, height: Self.height)
        .frame(width: Self.width)
        .glassPlatter(material: .hudWindow)
        .onAppear { DispatchQueue.main.async { focused = true } }
        // ⌘Q with the bar focused closes the bar (as a text field user expects),
        // not the whole app; ⌘Q elsewhere still quits Skywan.
        .background(Button("Close") { close() }.keyboardShortcut("q", modifiers: .command).opacity(0).frame(width: 0, height: 0))
    }

    private var hint: String {
        if let t = state.current { return t.title.isEmpty ? "Working…" : t.title }
        if let n = state.brainNote, state.status != .connected { return n }
        return state.status == .connected ? "Connected · \(state.provider) \(state.model)" : "Not connected"
    }

    private func send() {
        let text = state.draft
        guard !text.trimmingCharacters(in: .whitespaces).isEmpty else { return }
        state.ask(text)
        close()
    }

    private var talkButton: some View {
        Button { state.listening ? state.stopListening() : state.startListening() } label: {
            ZStack {
                if state.listening {
                    Circle().stroke(P.canopy.opacity(0.30), lineWidth: 3).scaleEffect(1.25)
                    Circle().fill(Theme.Gradient.accentHorizontal)
                } else {
                    Circle().stroke(P.canopy, lineWidth: 1.2)
                }
                Image(systemName: "mic.fill").font(.system(size: 11, weight: .semibold))
                    .foregroundStyle(state.listening ? .white : P.canopy)
            }
            .frame(width: 28, height: 28)
        }
        .buttonStyle(.plain)
        .accessibilityLabel(state.listening ? "Stop listening" : "Talk")
        .help("Talk: hold \(Skywan.talkShortcut)")
    }

    private var sendButton: some View {
        Button(action: send) {
            Image(systemName: "arrow.up").font(.system(size: 11, weight: .bold)).foregroundStyle(.white)
                .frame(width: 24, height: 24)
                .background(Circle().fill(state.draft.isEmpty ? AnyShapeStyle(P.canopy.opacity(0.35)) : AnyShapeStyle(Theme.Gradient.accentHorizontal)))
        }
        .buttonStyle(.plain)
        .keyboardShortcut(.defaultAction)
        .disabled(state.draft.isEmpty)
        .accessibilityLabel("Send")
    }

    /// The voice as five bars (the Blossom's idea): the level lifts them.
    private var levelBars: some View {
        HStack(spacing: 3) {
            ForEach(0..<5, id: \.self) { i in
                let level = state.overlay.model.micLevel
                let threshold = [0.05, 0.15, 0.3, 0.5, 0.7][i]
                RoundedRectangle(cornerRadius: 1.5)
                    .fill(level > threshold ? AnyShapeStyle(Theme.Gradient.accentHorizontal) : AnyShapeStyle(P.canopy.opacity(0.25)))
                    .frame(width: 3, height: 6 + CGFloat(i) * 3)
            }
        }
        .frame(width: 28, height: 28)
        .accessibilityLabel(state.listening ? "Listening" : "")
    }
}
