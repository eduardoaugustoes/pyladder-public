import AppKit
import PyLadderMarkdown

/// Keeps the two halves of a Markdown split showing the same place.
///
/// Scrolling is matched by **content**, not by proportion: the source line at the
/// top of the editor is resolved to the block it produced, and the preview is
/// scrolled to that block. Proportional sync is cheaper but drifts wherever the
/// two sides differ in height — a fenced code block is tall in both, a wrapped
/// paragraph is three source lines and one rendered line — so on a long document
/// the halves end up a screen apart.
///
/// **The re-entrancy problem.** Scrolling the preview posts a bounds-change
/// notification, which would scroll the source, which would scroll the preview.
/// `isEchoing` breaks that loop: whichever pane the user touched wins, and the
/// reply it provokes is ignored. Without it the two views fight and jitter.
@MainActor
final class MarkdownScrollLock {


    private weak var source: NSScrollView?
    private weak var preview: NSScrollView?
    private var anchors: SourceAnchors?
    private var isEchoing = false
    private var observations: [NSObjectProtocol] = []

    /// Whether the panes are currently tied together.
    var isEnabled = false {
        didSet {
            guard isEnabled != oldValue else { return }
            // Turning it on aligns the panes rather than waiting for the next
            // scroll, or the toggle looks like it did nothing.
            //
            // On the next runloop turn, though, not now: `connect` runs from
            // `makeNSView`, before the text view has been laid out or sized.
            // Measured then, the visible rect covers the whole unlaid-out
            // document and the "top" line reads as the *last* one — which threw
            // the preview to the bottom of the document the moment the toggle
            // was clicked.
            guard isEnabled else { return }
            DispatchQueue.main.async { [weak self] in self?.syncFromSource() }
        }
    }

    /// Drop both observations.
    ///
    /// Explicit rather than in `deinit`: a nonisolated `deinit` cannot read
    /// main-actor state under Swift 6. In practice the lock lives as long as the
    /// screen does, and `connect` already clears prior observations, so this is
    /// for teardown that wants to be deliberate about it.
    func disconnect() {
        stopObserving()
        source = nil
        preview = nil
    }

    /// Attach to both panes. Safe to call repeatedly; only new views are wired.
    func connect(source: NSScrollView, preview: NSScrollView) {
        guard self.source !== source || self.preview !== preview else { return }
        stopObserving()

        self.source = source
        self.preview = preview

        observe(source) { [weak self] in self?.syncFromSource() }
        observe(preview) { [weak self] in self?.syncFromPreview() }
    }

    /// The document changed, so the map from source lines to blocks did too.
    func documentChanged(markdown: String) {
        anchors = SourceAnchors(markdown: markdown)
    }

    // MARK: Observation

    private func observe(_ scrollView: NSScrollView, onScroll: @escaping () -> Void) {
        let clip = scrollView.contentView
        clip.postsBoundsChangedNotifications = true
        let token = NotificationCenter.default.addObserver(
            forName: NSView.boundsDidChangeNotification,
            object: clip,
            queue: .main
        ) { _ in MainActor.assumeIsolated(onScroll) }
        observations.append(token)
    }

    private func stopObserving() {
        for token in observations { NotificationCenter.default.removeObserver(token) }
        observations.removeAll()
    }

    // MARK: Syncing

    private func syncFromSource() {
        guard isEnabled, !isEchoing,
              let source, let preview, let anchors,
              let sourceText = source.documentView as? NSTextView,
              let previewText = preview.documentView as? NSTextView
        else { return }

        let line = lineAtTop(of: sourceText, in: source)
        guard let character = anchors.character(forLine: line) else { return }

        scroll(preview, text: previewText, toCharacter: character)
    }

    private func syncFromPreview() {
        guard isEnabled, !isEchoing,
              let source, let preview, let anchors,
              let sourceText = source.documentView as? NSTextView,
              let previewText = preview.documentView as? NSTextView
        else { return }

        let character = characterAtTop(of: previewText, in: preview)
        guard let line = anchors.line(forCharacter: character),
              let target = characterStarting(line: line, in: sourceText.string)
        else { return }

        scroll(source, text: sourceText, toCharacter: target)
    }

    /// Put `character` at the top of the pane, suppressing the echo it causes.
    private func scroll(_ scrollView: NSScrollView, text: NSTextView, toCharacter character: Int) {
        guard let y = offsetOfCharacter(character, in: text) else { return }

        let maxY = max(0, (text.frame.height) - scrollView.contentView.bounds.height)
        let clamped = max(0, min(y, maxY))
        guard abs(scrollView.contentView.bounds.origin.y - clamped) > 0.5 else { return }

        // Cleared on the next runloop turn, not on the next line.
        //
        // `scroll(to:)` posts its bounds-change notification asynchronously, so
        // resetting the flag immediately reopens the gate before the echo
        // arrives — the echo then scrolls the other pane back, and the two fight.
        // Worse, the window where the flag is up swallows the user's own scroll
        // events. Holding it until the notification has drained is what makes the
        // suppression actually cover the echo it is for.
        isEchoing = true
        scrollView.contentView.scroll(to: NSPoint(x: 0, y: clamped))
        scrollView.reflectScrolledClipView(scrollView.contentView)
        DispatchQueue.main.async { [weak self] in self?.isEchoing = false }
    }

    // MARK: Positions

    /// Zero-based source line currently at the top of the editor.
    private func lineAtTop(of text: NSTextView, in scrollView: NSScrollView) -> Int {
        lineNumber(forCharacter: characterAtTop(of: text, in: scrollView), in: text.string)
    }

    /// First character visible at the top of a pane.
    ///
    /// **TextKit 2 only, deliberately.** The obvious implementation reaches for
    /// `NSTextView.layoutManager` and its glyph APIs, and that is a trap: reading
    /// that one property silently and permanently downgrades the view to
    /// TextKit 1. The preview renders tables through
    /// `NSTextAttachmentViewProvider`, which TextKit 1 never calls, so the
    /// downgrade replaced every table in the document with a generic placeholder
    /// icon. Layout fragments answer the same question without touching it.
    private func characterAtTop(of text: NSTextView, in scrollView: NSScrollView) -> Int {
        guard let layout = text.textLayoutManager,
              let content = layout.textContentManager
        else { return 0 }

        // A pane that has not been laid out yet has no meaningful top. Reading it
        // returns the end of the document, not the beginning, so answer 0 — the
        // start — rather than a confident wrong position.
        guard scrollView.contentView.bounds.height > 1, text.frame.height > 1 else { return 0 }

        // The visible rect in the text view's coordinates: the clip view's
        // bounds, less the inset the text is drawn with.
        var visible = scrollView.contentView.bounds
        visible.origin.y -= text.textContainerInset.height
        visible.origin.y = max(0, visible.origin.y)

        // The first fragment whose bottom edge is below the top of the visible
        // rect is the one showing there.
        var character = 0
        layout.enumerateTextLayoutFragments(
            from: layout.documentRange.location, options: [.ensuresLayout]
        ) { fragment in
            guard fragment.layoutFragmentFrame.maxY > visible.origin.y else { return true }
            character = content.offset(
                from: content.documentRange.location,
                to: fragment.rangeInElement.location
            )
            return false
        }
        return character
    }

    /// The vertical offset to scroll to so `character` sits at the top.
    ///
    /// The TextKit 2 counterpart of `boundingRect(forGlyphRange:in:)`, and
    /// TextKit 2 for the same reason `characterAtTop` is: see its note.
    private func offsetOfCharacter(_ character: Int, in text: NSTextView) -> CGFloat? {
        guard let layout = text.textLayoutManager,
              let content = layout.textContentManager
        else { return nil }

        let length = (text.string as NSString).length
        let safe = max(0, min(character, max(0, length - 1)))
        guard let location = content.location(content.documentRange.location, offsetBy: safe)
        else { return nil }

        var y: CGFloat?
        layout.enumerateTextLayoutFragments(from: location, options: [.ensuresLayout]) { fragment in
            y = fragment.layoutFragmentFrame.minY
            return false
        }

        // Fragment frames are in container coordinates; the clip view scrolls in
        // text-view coordinates, which are offset by the inset. Adding it back is
        // the inverse of what `characterAtTop` subtracts.
        return y.map { $0 + text.textContainerInset.height }
    }

    private func lineNumber(forCharacter index: Int, in string: String) -> Int {
        let ns = string as NSString
        guard ns.length > 0 else { return 0 }
        let upTo = ns.substring(to: max(0, min(index, ns.length)))
        return upTo.reduce(0) { $1 == "\n" ? $0 + 1 : $0 }
    }

    private func characterStarting(line: Int, in string: String) -> Int? {
        guard line >= 0 else { return nil }
        var remaining = line
        var index = 0
        let ns = string as NSString
        guard line > 0 else { return 0 }

        while index < ns.length {
            if ns.character(at: index) == 10 {
                remaining -= 1
                if remaining == 0 { return index + 1 }
            }
            index += 1
        }
        return nil
    }
}
