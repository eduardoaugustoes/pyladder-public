import AppKit
import PyLadderEditor

/// Draws a collapsed region as a single summary line.
///
/// **Nothing here edits the buffer.** Folding is done entirely with text
/// attributes: the hidden characters keep their positions, their offsets, and
/// their place in every range the rest of the app holds. That is what makes
/// typing on the line after a fold land where it should — the text below a
/// collapsed docstring is at exactly the offset it was at before, because it
/// never moved.
///
/// The mechanism is a zero-size attachment-like glyph: hidden text is given a
/// font of size ~0 and a clear color, so it occupies no visual line while still
/// occupying its characters. TextKit 2 lays out what it is given; giving it
/// nothing to draw is how a line disappears without being deleted.
@MainActor
struct FoldingDecorator {
    static let codeFont = NSFont.monospacedSystemFont(ofSize: 13, weight: .regular)
    /// Near-zero rather than zero: a zero-point font is a degenerate case some
    /// layout paths refuse, and 0.01pt is indistinguishable from hidden.
    static let hiddenFont = NSFont.monospacedSystemFont(ofSize: 0.01, weight: .regular)


    /// Apply the current folds to a text view.
    ///
    /// Idempotent: calling it twice with the same state produces the same
    /// result, so it can run after every edit without accumulating attributes.
    func apply(
        folds: FoldState,
        regions: [FoldableRegion],
        to textView: NSTextView
    ) {
        guard let storage = textView.textStorage else { return }
        let text = textView.string
        let full = NSRange(location: 0, length: (text as NSString).length)
        guard full.length > 0 else { return }

        storage.beginEditing()
        defer { storage.endEditing() }

        // Undo the previous pass over the ranges it actually touched, rather
        // than stamping the whole document.
        //
        // Two bugs lived here. The font was re-applied across the entire
        // document on every keystroke — the exact full-length attribute pass
        // `CodeHighlighter` avoids by design, defeated by the collaborator
        // that runs right after it. And the summary line's background was added
        // but never removed, so unfolding a docstring left its blue band behind
        // for the rest of the session, one band per fold ever toggled.
        storage.enumerateAttribute(.foldedText, in: full) { value, range, _ in
            guard value != nil else { return }
            storage.removeAttribute(.foldedText, range: range)
            storage.addAttribute(.font, value: Self.codeFont, range: range)
            storage.addAttribute(.foregroundColor, value: NSColor.labelColor, range: range)
        }
        storage.removeAttribute(.backgroundColor, range: full)

        for range in folds.hiddenRanges(in: text, regions: regions)
        where NSMaxRange(range) <= full.length {
            // Zero-height, invisible, and unselectable-looking — the characters
            // are still there and still addressable.
            storage.addAttributes([
                .font: Self.hiddenFont,
                .foregroundColor: NSColor.clear,
                .foldedText: true,
            ], range: range)
        }

        markSummaryLines(folds: folds, regions: regions, storage: storage, text: text)
    }

    /// Give each collapsed region's summary line a visible marker, so a fold
    /// reads as folded rather than as a file that mysteriously stops.
    private func markSummaryLines(
        folds: FoldState,
        regions: [FoldableRegion],
        storage: NSTextStorage,
        text: String
    ) {
        let lineRanges = FoldState.lineRanges(in: text)
        for region in regions where folds.isCollapsed(region) {
            guard region.startLine < lineRanges.count else { continue }
            let line = lineRanges[region.startLine]
            guard line.length > 0, NSMaxRange(line) <= storage.length else { continue }

            storage.addAttribute(
                .backgroundColor,
                value: NSColor.systemBlue.withAlphaComponent(0.10),
                range: line
            )
        }
    }
}

extension NSAttributedString.Key {
    /// Marks characters hidden by a fold. Used only to find and clear them on
    /// the next pass — never to decide what the text *is*.
    static let foldedText = NSAttributedString.Key("pyladder.foldedText")
}
