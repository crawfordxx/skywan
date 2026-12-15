import AppKit
import SkywanClient
import SkywanCore
import SwiftUI

/// Replies typed out on the screen, over everything, without getting in the
/// way: a transparent full-display panel that ignores the mouse (you keep
/// clicking the windows underneath), showing the reply as it is written, the
/// actions as they complete, and a short receipt when the task ends. The text
/// is drawn, not an editable field, so it cannot be selected or copied.
final class ReplyOverlay {
    let state: AppState
    private(set) var panel: NSPanel?
    private var observer: Any?

    init(state: AppState) {
        self.state = state
        observer = state.$tasks.combineLatest(state.$rawReply, state.$displayReply, state.$replyOverlay).sink { [weak self] _, _, _, _ in
            DispatchQueue.main.async { self?.refresh() }
        }
    }

    var isVisible: Bool { panel?.isVisible == true }

    func refresh() {
        guard state.replyOverlay, state.contentWorthShowing else { panel?.orderOut(nil); return }
        let p = panel ?? makePanel()
        panel = p
        position(p)
        if !p.isVisible { p.orderFrontRegardless() }
    }

    /// Under the top bar when it is visible (same display), else at the top
    /// centre of the display under the pointer.
    func position(_ p: NSPanel) {
        let width: CGFloat = 680
        let height: CGFloat = min(420, max(96, contentHeight))
        let anchor = state.composerFrame ?? defaultTopRect()
        let x = anchor.midX - width / 2
        let y = anchor.minY - height - 6
        p.setFrame(NSRect(x: x, y: y, width: width, height: height), display: false)
    }

    private var contentHeight: CGFloat {
        let lines = state.receiptLines.count
        let text = state.displayReply
        let textLines = max(1, min(6, (text.count / 38) + 1))
        return 48 + CGFloat(textLines) * 22 + CGFloat(min(lines, 8)) * 20 + (lines > 0 ? 24 : 0)
    }

    private func defaultTopRect() -> NSRect {
        let mouse = NSEvent.mouseLocation
        let screen = NSScreen.screens.first { NSMouseInRect(mouse, $0.frame, false) } ?? NSScreen.main ?? NSScreen.screens.first
        let visible = screen?.visibleFrame ?? NSRect(x: 0, y: 0, width: 1440, height: 900)
        return NSRect(x: visible.midX - 340, y: visible.maxY - 40, width: 680, height: 40)
    }

    private func makePanel() -> NSPanel {
        let p = NSPanel(contentRect: .zero, styleMask: [.borderless, .nonactivatingPanel], backing: .buffered, defer: false)
        p.isOpaque = false
        p.backgroundColor = .clear
        p.hasShadow = false
        p.level = .floating  // above windows, below the menu bar
        p.ignoresMouseEvents = true  // clicks go to whatever is underneath
        p.hidesOnDeactivate = false
        p.isReleasedWhenClosed = false
        p.collectionBehavior = [.canJoinAllSpaces, .fullScreenAuxiliary, .stationary, .ignoresCycle]
        let host = NSHostingView(rootView: ReplyOverlayView(state: state).frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .top))
        host.sizingOptions = []
        p.contentView = host
        return p
    }
}

/// The glass card: your request, the reply typed live, the actions as a receipt.
struct ReplyOverlayView: View {
    @ObservedObject var state: AppState

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            if let title = state.receiptTitle {
                HStack(spacing: 0) {
                    Spacer(minLength: 24)
                    Text(title).font(T.caption).foregroundStyle(P.ink2).lineLimit(1)
                        .padding(.horizontal, 10).padding(.vertical, 5)
                        .background(Capsule().fill(P.canopySoft))
                }
            }
            HStack(alignment: .top, spacing: 10) {
                Image(systemName: "sparkles").font(.system(size: 13, weight: .semibold)).foregroundStyle(P.canopy).padding(.top, 3)
                    .accessibilityHidden(true)
                Text(state.displayReply + (state.replyTyping ? "▍" : ""))
                    .font(.system(size: 17, weight: .medium))
                    .foregroundStyle(P.ink)
                    .lineSpacing(4)
                    .lineLimit(8)
                    .multilineTextAlignment(.leading)
                    .fixedSize(horizontal: false, vertical: true)
                    .accessibilityLabel(state.displayReply.isEmpty ? "Thinking" : state.displayReply)
            }
            if !state.receiptLines.isEmpty {
                Rectangle().fill(P.hairline).frame(height: 0.5)
                VStack(alignment: .leading, spacing: 3) {
                    ForEach(state.receiptLines) { line in
                        HStack(spacing: 8) {
                            Image(systemName: line.icon).font(.system(size: 10, weight: .semibold))
                                .foregroundStyle(line.done ? P.canopy : P.ink3).frame(width: 12)
                            Text(line.text).font(T.caption).foregroundStyle(line.done ? P.ink2 : P.ink3).lineLimit(1)
                        }
                        .accessibilityElement(children: .combine)
                    }
                }
            }
        }
        .padding(16)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(
            RoundedRectangle(cornerRadius: 18, style: .continuous)
                .fill(.ultraThinMaterial)
                .overlay(RoundedRectangle(cornerRadius: 18, style: .continuous).stroke(P.hairline, lineWidth: 0.5))
        )
        .clipShape(RoundedRectangle(cornerRadius: 18, style: .continuous))
        .padding(.horizontal, 12)
        .opacity(state.replyFading ? 0 : 1)
        .animation(.easeInOut(duration: 0.6), value: state.replyFading)
    }
}

/// One line of the receipt: an action as it completed.
struct ReceiptLine: Identifiable, Equatable {
    let id: String
    let text: String
    let done: Bool
    var icon: String { done ? "checkmark" : "circle.fill" }
}
