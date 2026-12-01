import AppKit
import PyLadderEditor

/// Paints syntax colors onto a text view, from the tokens a language
/// profile's provider yields.
///
/// Two rules keep this from stalling the main thread while someone types:
///
/// **Only the viewport is painted.** Coloring a line nobody is looking at costs
/// exactly what coloring a visible one costs, and in a 3000-line file there are
/// far more of them. The visible range is asked for, plus a margin so scrolling
/// does not reveal uncolored text before the next pass catches up.
///
/// **Only attributes change, never characters.** Coloring runs as a separate
/// `beginEditing`/`endEditing` pass after an edit has settled — never inline in
/// `didProcessEditing`, which would union edited ranges and move the insertion
/// point. That was a real bug in this editor's history, and the rule that
/// prevents it is written into `editor-architecture.md`.
@MainActor
final class CodeHighlighter {
    private let provider: TokenProvider

    init(provider: TokenProvider) {
        self.provider = provider
    }

    /// How much beyond the viewport to color, in characters. Enough that a
    /// flick of the scroll wheel lands on colored text.
    private static let overscan = 2_000

    /// Re-color after an edit.
    func apply(to textView: NSTextView) {
        provider.invalidate(from: textView.selectedRange().location, in: textView.string)
        paint(textView)
    }

    /// Color everything visible, from scratch — for a newly built view.
    func applyAll(to textView: NSTextView) {
        provider.invalidateAll()
        paint(textView)
    }

    private func paint(_ textView: NSTextView) {
        guard let storage = textView.textStorage else { return }
        let text = textView.string
        let total = (text as NSString).length
        guard total > 0 else { return }

        let range = visibleRange(of: textView, total: total)
        let tokens = provider.tokens(in: text, range: range)

        storage.beginEditing()
        // Reset only the range being repainted. Resetting the whole document
        // would be a full-length attribute pass on every keystroke.
        storage.addAttributes(
            [.foregroundColor: NSColor.labelColor, .font: codeFont], range: range
        )
        for (tokenRange, scope) in tokens
        where NSMaxRange(tokenRange) <= total {
            storage.addAttributes(attributes(for: scope), range: tokenRange)
        }
        storage.endEditing()
    }

    // MARK: Bracket matching

    /// Where the marks currently are, so they can be lifted again.
    ///
    /// Remembered rather than recomputed from the caret's old position, because
    /// the text may have changed underneath them — after an edit the old
    /// offsets are the only record of which characters were painted, and
    /// clearing "wherever the pair is now" would leave the previous mark behind.
    private var markedBrackets: [NSRange] = []

    /// Mark the bracket beside the caret and its partner, clearing any earlier
    /// pair.
    ///
    /// A tinted block rather than a recolored glyph: the pair reads as "these
    /// two go together" at a glance, which is the whole job — a third syntax
    /// color would have to be learned before it meant anything.
    func showBracketPair(in textView: NSTextView) {
        guard let storage = textView.textStorage else { return }
        let total = storage.length

        storage.beginEditing()
        for range in markedBrackets where NSMaxRange(range) <= total {
            storage.removeAttribute(.backgroundColor, range: range)
            // Put the glyph's color back. Restored to `labelColor` rather than
            // to a remembered value because a bracket is never inside a string
            // or comment — those are the ranges the matcher skips — so the base
            // color is the only one the syntax pass can have given it.
            storage.addAttributes([.foregroundColor: NSColor.labelColor], range: range)
        }
        markedBrackets = []

        // Only with a plain caret. Over a selection the highlight competes with
        // the selection's own tint and says nothing the selection does not.
        let selection = textView.selectedRange()
        if selection.length == 0, total > 0 {
            let text = textView.string
            // Literal ranges are asked for over the viewport, not the document:
            // a pair whose partner is off screen cannot be shown anyway, so
            // paying a full-document token pass on every caret move would buy
            // nothing. A bracket beyond the overscan simply goes unmarked.
            let literals = provider.tokens(in: text, range: visibleRange(of: textView, total: total))
                .filter { $0.1 == .string || $0.1 == .comment }
                .map(\.0)

            if let pair = BracketMatch.pair(
                caret: selection.location, in: text, ignoring: literals
            ) {
                for location in [pair.open, pair.close] where location < total {
                    let range = NSRange(location: location, length: 1)
                    // The foreground is forced dark as well as the background
                    // tinted: a bracket keeps whatever color the syntax pass
                    // gave it, and a mid-grey `(` on a bright yellow block is
                    // unreadable — the mark would hide the character it is
                    // pointing at.
                    storage.addAttributes(
                        [.backgroundColor: markColor, .foregroundColor: NSColor.black],
                        range: range
                    )
                    markedBrackets.append(range)
                }
            }
        }
        storage.endEditing()
    }

    /// Yellow, and opaque enough to read at a glance.
    ///
    /// The accent color was the obvious choice and the wrong one: on a dark
    /// theme it is a blue that sits a few percent off the background, so the
    /// mark was invisible at exactly the moment it was needed. Yellow is the one
    /// hue this palette does not already spend on syntax — pink, green, orange,
    /// teal, and blue are all taken — so a yellow block cannot be mistaken for a
    /// token color.
    private var markColor: NSColor {
        NSColor.systemYellow.withAlphaComponent(0.7)
    }

    /// The characters on screen, widened by the overscan and clamped to the
    /// document.
    private func visibleRange(of textView: NSTextView, total: Int) -> NSRange {
        guard let scrollView = textView.enclosingScrollView,
              let layoutManager = textView.textLayoutManager,
              let contentManager = layoutManager.textContentManager else {
            return NSRange(location: 0, length: total)
        }

        let visibleRect = scrollView.contentView.bounds
        guard let viewport = layoutManager.textViewportLayoutController.viewportRange else {
            // Before first layout there is no viewport yet; color the head of
            // the document, which is what will be on screen.
            _ = visibleRect
            return NSRange(location: 0, length: min(total, Self.overscan))
        }

        let start = contentManager.offset(
            from: contentManager.documentRange.location, to: viewport.location
        )
        let end = contentManager.offset(
            from: contentManager.documentRange.location, to: viewport.endLocation
        )

        // The clamping lives in PyLadderEditor, where it can be tested without
        // a window — an executable target cannot be imported by tests.
        return PythonTokenProvider.clampedRange(
            start: start, end: end, total: total, overscan: Self.overscan
        )
    }

    private var codeFont: NSFont {
        .monospacedSystemFont(ofSize: 13, weight: .regular)
    }

    /// Scope → color. A deliberately small palette: enough contrast to read
    /// structure at a glance, not a rainbow that makes every line shout.
    private func attributes(for scope: ScopeName) -> [NSAttributedString.Key: Any] {
        let color: NSColor
        switch scope {
        case .keyword: color = .systemPink
        case .string: color = .systemGreen
        case .comment: color = .secondaryLabelColor
        case .number: color = .systemOrange
        case .builtin: color = .systemTeal
        case .definitionName: color = .systemBlue
        default: color = .labelColor
        }
        return [.foregroundColor: color]
    }
}
