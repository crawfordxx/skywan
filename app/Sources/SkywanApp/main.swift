import AppKit
import Carbon
import SkywanClient
import SkywanCore
import SwiftUI

// Skywan: menu-bar app. The Drop lives on screen; this shell is the quiet
// utility around it (popover, onboarding, settings, history).
//
//   Skywan.app                      normal launch
//   SkywanApp --shot popover|onboarding|settings|history [--theme light|dark] [--frame-file PATH]
//                                     render one window with sample data for screenshots
//                                     (no brain connection, no microphone, no prompts)

final class AppDelegate: NSObject, NSApplicationDelegate, NSPopoverDelegate {
    let state = AppState.shared
    var statusItem: NSStatusItem?
    let popover = NSPopover()
    var windows: [String: NSWindow] = [:]
    var hotkey: Hotkey?
    var hotkeyDownAt: TimeInterval = 0
    var hotkeyTalkWorkItem: DispatchWorkItem?
    lazy var composer = ComposerWindow(state: state)
    lazy var replyOverlay = ReplyOverlay(state: state)
    var labelObserver: Any?
    var indicatorObserver: Any?
    var listeningObserver: Any?

    /// An accessory app shows no menu bar, but AppKit still finds the editing shortcuts
    /// (Cmd+V, Cmd+C, Cmd+A, Cmd+Z) through the main menu's key equivalents. Without one,
    /// nothing sends them to the focused field, so a key could not be pasted.
    func installMenu() {
        let main = NSMenu()
        let appItem = NSMenuItem()
        let appMenu = NSMenu()
        appMenu.addItem(withTitle: "Quit Skywan", action: #selector(NSApplication.terminate(_:)), keyEquivalent: "q")
        appItem.submenu = appMenu
        main.addItem(appItem)
        let editItem = NSMenuItem()
        let edit = NSMenu(title: "Edit")
        edit.addItem(withTitle: "Undo", action: Selector(("undo:")), keyEquivalent: "z")
        edit.addItem(withTitle: "Redo", action: Selector(("redo:")), keyEquivalent: "Z")
        edit.addItem(.separator())
        edit.addItem(withTitle: "Cut", action: #selector(NSText.cut(_:)), keyEquivalent: "x")
        edit.addItem(withTitle: "Copy", action: #selector(NSText.copy(_:)), keyEquivalent: "c")
        edit.addItem(withTitle: "Paste", action: #selector(NSText.paste(_:)), keyEquivalent: "v")
        edit.addItem(withTitle: "Select All", action: #selector(NSText.selectAll(_:)), keyEquivalent: "a")
        editItem.submenu = edit
        main.addItem(editItem)
        NSApp.mainMenu = main
    }

    func applicationDidFinishLaunching(_ n: Notification) {
        installMenu()
        let item = NSStatusBar.system.statusItem(withLength: NSStatusItem.squareLength)
        item.button?.image = StatusIcon.image(running: false)
        item.button?.target = self
        item.button?.action = #selector(toggleComposer)
        item.button?.setAccessibilityLabel("Skywan")
        item.button?.toolTip = "Skywan: show or hide the bar. Hold \(Skywan.talkShortcut) to talk"
        statusItem = item

        popover.behavior = .transient
        popover.delegate = self
        popover.contentViewController = NSHostingController(rootView: PopoverView(
            state: state, openSettings: { [weak self] in self?.show("settings") }, openHistory: { [weak self] in self?.show("history") }))

        state.overlay.model.visible = state.showBuddy
        state.overlay.model.followPointer = state.followCursor
        state.overlay.show()
        // The Dock icon follows the voice and the companion (no-op without a Dock icon).
        BlossomDockTile.shared.start()
        labelObserver = state.$label.sink { [weak self] s in
            self?.statusItem?.button?.image = StatusIcon.image(running: s != .idle)
            DispatchQueue.main.async { self?.refreshIndicator() }  // after the new label is set
        }
        // While connected, frames stream: the menu bar says what goes where.
        indicatorObserver = state.$status.combineLatest(state.$live, state.$captureMode, state.$privateApp).sink { [weak self] _ in
            DispatchQueue.main.async { self?.refreshIndicator() }
        }
        listeningObserver = state.$listening.sink { [weak self] _ in DispatchQueue.main.async { self?.refreshIndicator() } }
        state.showDisclosure = { [weak self] in
            guard let self, self.windows["onboarding"]?.isVisible != true else { return }
            self.show("disclosure")
        }

        // ⌃Space: hold to talk; a tap (under 0.3 s) opens the top-of-screen composer.
        hotkey = Hotkey(keyCode: UInt32(kVK_Space), modifiers: UInt32(controlKey),
                        down: { [weak self] in
                            guard let self else { return }
                            self.hotkeyDownAt = Date().timeIntervalSinceReferenceDate
                            // A tap opens the bar and must not touch the microphone: the
                            // engine starts only once the keys have been held for a moment.
                            self.hotkeyTalkWorkItem?.cancel()
                            let work = DispatchWorkItem { [weak self] in self?.state.startListening() }
                            self.hotkeyTalkWorkItem = work
                            DispatchQueue.main.asyncAfter(deadline: .now() + 0.25, execute: work)
                        },
                        up: { [weak self] in
                            guard let self else { return }
                            self.hotkeyTalkWorkItem?.cancel()
                            self.hotkeyTalkWorkItem = nil
                            self.state.stopListening()
                            if self.state.composerTap, Date().timeIntervalSinceReferenceDate - self.hotkeyDownAt < 0.3 {
                                DispatchQueue.main.asyncAfter(deadline: .now() + 0.05) { self.composer.show() }
                            }
                        })
        composer.onOpenPanel = { [weak self] in self?.showPopover() }
        composer.onMove = { [weak self] frame in
            self?.state.composerFrame = frame
            self?.replyOverlay.refresh()
        }
        _ = replyOverlay  // starts observing tasks and streamed replies
        if !state.onboarded { show("onboarding") } else {
            state.connect()
            // The bar is a resident part of Skywan: it is there from launch unless it was closed.
            if state.composerVisible { DispatchQueue.main.asyncAfter(deadline: .now() + 0.6) { [weak self] in self?.composer.show(passive: true) } }
        }
    }

    /// Deep links, for hosts and scripts: skywan://composer opens the top-of-screen
    /// bar, skywan://close hides it, skywan://popover toggles the dialog,
    /// skywan://stop stops the task, skywan://ask?text=... starts one.
    func application(_ application: NSApplication, open urls: [URL]) {
        for url in urls {
            let target = (url.host ?? url.pathComponents.dropFirst().first ?? "").lowercased()
            switch target {
            case "composer", "bar": composer.show()
            case "close": composer.hide(); popover.performClose(nil)
            case "popover", "dialog": togglePopover()
            case "stop": state.stop()
            case "permissions", "allow":
                // Ask for Screen Recording (the system prompt) and open the pane.
                PermissionsModel.open("Privacy_ScreenCapture")
            case "ask":
                let comps = URLComponents(url: url, resolvingAgainstBaseURL: false)
                let text = comps?.queryItems?.first { $0.name == "text" }?.value ?? ""
                if !text.isEmpty { state.ask(text); composer.show() }
            default: break
            }
        }
    }

    func applicationWillTerminate(_ n: Notification) {
        state.session?.close()
        state.brain.stop()  // only stops a brain this app started
    }

    /// "Screen → OpenAI" next to the icon while frames stream, with the full
    /// sentence as tooltip and accessibility label; the bare icon otherwise.
    func refreshIndicator() {
        guard let item = statusItem, let b = item.button else { return }
        let word = state.label == .idle ? "" : ", \(state.label.word)"
        if state.status == .connected {
            // Icon only by default: on a crowded menu bar a wide text item gets
            // pushed out of sight. The sentence stays in the tooltip and the
            // accessibility label; Settings can bring the text back.
            if state.menuBarText {
                item.length = NSStatusItem.variableLength
                b.imagePosition = .imageLeading
                b.title = " " + state.menuBarTitle
            } else {
                item.length = NSStatusItem.squareLength
                b.imagePosition = .imageOnly
                b.title = ""
            }
            b.image = StatusIcon.image(running: true)  // the dot: frames are leaving this Mac
            b.toolTip = "\(state.sendingText). Click to show or hide the bar. Hold \(Skywan.talkShortcut) to talk."
            b.setAccessibilityLabel("Skywan\(word). \(state.sendingText)")
        } else {
            item.length = NSStatusItem.squareLength
            b.title = ""
            b.imagePosition = .imageOnly
            b.toolTip = "Skywan: click to show or hide the bar. Hold \(Skywan.talkShortcut) to talk. Not sending anything."
            b.setAccessibilityLabel("Skywan\(word)")
        }
    }

    /// Clicking the menu-bar icon toggles the resident bar: closed (×) folds it
    /// back here, a click brings it out again.
    @objc func toggleComposer() {
        if composer.isVisible { composer.hide() } else { composer.show() }
    }

    /// The popover with tasks, history and settings (also `skywan://popover`).
    @objc func togglePopover() {
        guard let b = statusItem?.button else { return }
        if popover.isShown { popover.performClose(nil) } else { showPopover() }
    }

    private func showPopover() {
        guard let b = statusItem?.button else { return }
        if popover.isShown { return }
        popover.show(relativeTo: b.bounds, of: b, preferredEdge: .minY)
    }

    func show(_ name: String) {
        popover.performClose(nil)
        if let w = windows[name] {
            w.makeKeyAndOrderFront(nil)
            NSApp.activate(ignoringOtherApps: true)
            return
        }
        let w = AppWindows.make(name, state: state) { [weak self] in
            self?.windows[name]?.close()
            if name != "disclosure" { self?.state.connect() }  // accepting connects by itself
        }
        w.isReleasedWhenClosed = false
        w.center()
        windows[name] = w
        w.makeKeyAndOrderFront(nil)
        NSApp.activate(ignoringOtherApps: true)
    }
}

enum AppWindows {
    static func make(_ name: String, state: AppState, onboardingDone: @escaping () -> Void = {}) -> NSWindow {
        let view: AnyView
        var style: NSWindow.StyleMask = [.titled, .closable, .miniaturizable]
        var title = "Skywan"
        switch name {
        case "onboarding":
            view = AnyView(OnboardingView(state: state, finish: onboardingDone))
            style.insert(.fullSizeContentView)
        case "settings":
            view = AnyView(SettingsView(state: state))
            title = "Settings"
            style.insert(.fullSizeContentView)
        case "history":
            view = AnyView(HistoryView(state: state))
            title = "History"
            style.insert(.fullSizeContentView)
        case "disclosure":
            view = AnyView(DisclosureView(state: state, done: onboardingDone))
            title = "What Skywan sends"
        default:
            view = AnyView(PopoverView(state: state).background(.regularMaterial))
        }
        let host = NSHostingController(rootView: view)
        let w = NSWindow(contentViewController: host)
        w.styleMask = style
        w.title = title
        if name == "onboarding" {
            w.titlebarAppearsTransparent = true
            w.titleVisibility = .hidden
        }
        if name == "settings" || name == "history" {
            // Quiet chrome like the mock: no visible title, content runs under the bar.
            w.titleVisibility = .hidden
            w.titlebarAppearsTransparent = true
        }
        return w
    }
}

/// Menu-bar icon: Drop outline as a template image, plus a canopy dot while a task runs.
enum StatusIcon {
    static func image(running: Bool) -> NSImage {
        let size = NSSize(width: 18, height: 18)
        let img = NSImage(size: size, flipped: true) { _ in
            let k: CGFloat = 14 / 28
            let p = NSBezierPath()
            func pt(_ x: CGFloat, _ y: CGFloat) -> NSPoint { NSPoint(x: 2 + x * k, y: 2 + y * k) }
            p.move(to: pt(3, 3))
            p.line(to: pt(18.43, 7.34))
            p.appendArc(withCenter: pt(16, 16), radius: 9 * k, startAngle: atan2(7.34 - 16, 18.43 - 16) * 180 / .pi,
                        endAngle: atan2(18.43 - 16, 7.34 - 16) * 180 / .pi, clockwise: false)
            p.close()
            p.lineWidth = 1.4
            NSColor.black.setStroke()
            p.stroke()
            if running {
                NSColor(srgbRed: 0.353, green: 0.361, blue: 0.941, alpha: 1).setFill()  // Theme.Palette.Accent.indigo
                NSBezierPath(ovalIn: NSRect(x: 13, y: 13, width: 4, height: 4)).fill()
            }
            return true
        }
        img.isTemplate = !running
        return img
    }
}

/// Global hotkey with press and release (push to talk), via Carbon.
final class Hotkey {
    var ref: EventHotKeyRef?
    var handler: EventHandlerRef?
    let down: () -> Void
    let up: () -> Void

    init(keyCode: UInt32, modifiers: UInt32, down: @escaping () -> Void, up: @escaping () -> Void) {
        self.down = down
        self.up = up
        var types = [EventTypeSpec(eventClass: OSType(kEventClassKeyboard), eventKind: UInt32(kEventHotKeyPressed)),
                     EventTypeSpec(eventClass: OSType(kEventClassKeyboard), eventKind: UInt32(kEventHotKeyReleased))]
        let me = Unmanaged.passUnretained(self).toOpaque()
        InstallEventHandler(GetApplicationEventTarget(), { _, event, data in
            guard let data, let event else { return noErr }
            let hk = Unmanaged<Hotkey>.fromOpaque(data).takeUnretainedValue()
            if GetEventKind(event) == UInt32(kEventHotKeyPressed) { hk.down() } else { hk.up() }
            return noErr
        }, 2, &types, me, &handler)
        let status = RegisterEventHotKey(keyCode, modifiers, EventHotKeyID(signature: OSType(0x4646_4C4C), id: 1), GetApplicationEventTarget(), 0, &ref)
        if status != noErr {
            // -9878: another app (or the system's input-source shortcut) owns the combo.
            NSLog("Skywan: talk shortcut registration failed (OSStatus %d)", status)
        }
    }

    deinit {
        if let ref { UnregisterEventHotKey(ref) }
        if let handler { RemoveEventHandler(handler) }
    }
}

// MARK: - Entry

let argv = CommandLine.arguments
let app = NSApplication.shared
if let i = argv.firstIndex(of: "--shot"), i + 1 < argv.count {
    Shots.run(name: argv[i + 1], argv: argv)
} else {
    let delegate = AppDelegate()
    app.delegate = delegate
    app.setActivationPolicy(.accessory)
    withExtendedLifetime(delegate) { app.run() }
}
