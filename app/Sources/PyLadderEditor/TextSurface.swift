import AppKit

/// TextSurface — owns the editable text, cursor, selection, and IME.
///
/// It is a plain, correctly-behaved `NSTextView`: it does NOT intercept keys and
/// does NOT accept text pushed back in on every edit. That restraint is the whole
/// fix — the previous editor set `textView.string` on every keystroke, which wiped
/// the cursor, selection, and in-flight accent composition (São → ã). Here the
/// text view is the sole source of truth; the outside world only *reads* it (via
/// `currentText`) and *resets* it between exercises (via `reset(to:)`), never
/// mid-edit.
///
/// TextKit 2 is locked in at construction. We never touch `.layoutManager`
/// (first access silently, permanently downgrades to TextKit 1) so the modern
/// layout path — and the future highlighting seam — stays available.
final class TextSurface: NSTextView {
    /// The full text the user has typed — the source of truth for grading.
    var currentText: String { string }

    static func make() -> (scroll: NSScrollView, surface: TextSurface) {
        let container = NSTextContainer()
        let layoutManager = NSTextLayoutManager()      // TextKit 2
        let contentStorage = NSTextContentStorage()
        contentStorage.addTextLayoutManager(layoutManager)
        layoutManager.textContainer = container

        let surface = TextSurface(frame: .zero, textContainer: container)
        surface.isRichText = false
        surface.font = .monospacedSystemFont(ofSize: 18, weight: .regular)
        surface.textColor = .labelColor
        surface.insertionPointColor = NSColor.controlAccentColor
        surface.backgroundColor = .clear
        surface.drawsBackground = false
        surface.isVerticallyResizable = true
        surface.textContainerInset = NSSize(width: 14, height: 12)
        surface.allowsUndo = true

        let scroll = NSScrollView()
        scroll.documentView = surface
        scroll.drawsBackground = false
        scroll.hasVerticalScroller = false
        // Neither wrapping nor scrolling worked before: the surface said it would
        // not resize horizontally, but the container was never told to track that
        // width, so it kept its default infinite width and long lines simply ran
        // off the edge unreachable. `apply` sets the three coupled properties
        // together, which is the only way either mode is coherent.
        surface.applyWrapMode(.wrap, scroll: scroll)
        return (scroll, surface)
    }

    /// How a line too wide for the viewport is presented.
    enum WrapMode {
        /// Continue the logical line on the next visual row. No horizontal scroll.
        case wrap
        /// Keep one logical line on one visual row, reachable by scrolling sideways.
        case scroll
    }

    /// Switch presentation without touching the text.
    ///
    /// The three properties below are a set: the container width, whether it
    /// tracks the view, and whether the view may grow horizontally. Setting any
    /// one alone yields a broken state — which is exactly the bug this replaced.
    func applyWrapMode(_ mode: WrapMode, scroll: NSScrollView) {
        guard let container = textContainer else { return }
        switch mode {
        case .wrap:
            container.widthTracksTextView = true
            container.size = NSSize(width: scroll.contentSize.width,
                                    height: .greatestFiniteMagnitude)
            isHorizontallyResizable = false
            maxSize = NSSize(width: scroll.contentSize.width,
                             height: .greatestFiniteMagnitude)
            autoresizingMask = [.width]
            frame.size.width = scroll.contentSize.width
            scroll.hasHorizontalScroller = false
        case .scroll:
            container.widthTracksTextView = false
            container.size = NSSize(width: CGFloat.greatestFiniteMagnitude,
                                    height: CGFloat.greatestFiniteMagnitude)
            isHorizontallyResizable = true
            maxSize = NSSize(width: CGFloat.greatestFiniteMagnitude,
                             height: CGFloat.greatestFiniteMagnitude)
            autoresizingMask = []
            scroll.hasHorizontalScroller = true
        }
    }

    /// Replace the whole document — ONLY for loading/resetting between exercises,
    /// never mid-edit. Guarded against clobbering in-flight IME composition.
    func reset(to text: String) {
        guard string != text, !hasMarkedText() else { return }
        string = text
    }

    /// ⌘↵ submits. Reported to the outside via `onSubmit`; the surface itself
    /// does not decide what submit means.
    var onSubmit: (() -> Void)?

    /// ⌘↵ is caught here, at the keystroke, because AppKit never turns it into
    /// a text-editing command: measured, a Return with Command held dispatches
    /// `noop:`, while a plain Return dispatches `insertNewline:`. Return is
    /// `keyCode` 36.
    ///
    /// The previous implementation instead overrode `doCommand(by:)`, treating
    /// `insertNewline:` as a submit whenever `NSApp.currentEvent` reported
    /// Command held. Since ⌘↵ never produces `insertNewline:`, that branch could
    /// only ever fire on a **plain** Return whose ambient modifier state was
    /// stale — Command still reported held a few milliseconds after release. It
    /// then returned without calling `super`, so **no newline was inserted**,
    /// while auto-indent had already applied on its own path. That is why the
    /// corruption looked like `heappop(self.heap)\t\treturn item`: the indent
    /// landed, the newline did not, and Python parsed one line where the editor
    /// drew two, reporting `invalid syntax` on a line that was visibly correct.
    ///
    /// Measured in the live database before this fix: 4 of 201 failed attempts
    /// carried a swallowed newline (A114 Jul 21, A57 Aug 28, A128 and A184 both
    /// Sep 1). Submit still worked only because ⌘↵ is also bound at the SwiftUI
    /// layer; this override had become pure liability.
    override func keyDown(with event: NSEvent) {
        if event.keyCode == 36, event.modifierFlags.contains(.command) {
            onSubmit?()
            return
        }
        super.keyDown(with: event)
    }
}
