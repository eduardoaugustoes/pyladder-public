import AppKit
import PyLadderEditor

/// The strip down the left of the editor: line numbers, and a control on the
/// lines that can be collapsed.
///
/// An `NSRulerView` rather than a view drawn beside the text, because the ruler
/// is what AppKit scrolls in lockstep with the document. Drawing our own would
/// mean mirroring the scroll position by hand and getting it subtly wrong at
/// every bounce and every live resize.
@MainActor
final class FoldGutter: NSRulerView {
    /// Asked which lines can fold and which are folded, so the gutter holds no
    /// opinion about the text — it only draws what the coordinator knows.
    weak var coordinator: EditorTextCoordinator?

    private static let width: CGFloat = 44
    private static let font = NSFont.monospacedSystemFont(ofSize: 10, weight: .regular)

    init(textView: NSTextView, scrollView: NSScrollView) {
        super.init(scrollView: scrollView, orientation: .verticalRuler)
        clientView = textView
        ruleThickness = Self.width
    }

    required init(coder: NSCoder) {
        fatalError("not used")
    }

    override func drawHashMarksAndLabels(in rect: NSRect) {
        guard let textView = clientView as? NSTextView,
              let layoutManager = textView.textLayoutManager,
              let contentManager = layoutManager.textContentManager,
              // A ruler can be asked to draw before it is in a scroll view;
              // force-unwrapping here would crash on that first pass.
              let scrollView = textView.enclosingScrollView else { return }

        let text = textView.string
        let lineRanges = FoldState.lineRanges(in: text)
        let regions = coordinator?.foldableRegions ?? []
        let inset = textView.textContainerInset.height
        let scrollOffset = scrollView.contentView.bounds.minY

        // Only the fragments on screen are enumerated, so a long file costs the
        // same as a short one.
        layoutManager.enumerateTextLayoutFragments(
            from: layoutManager.documentRange.location,
            options: [.ensuresLayout, .ensuresExtraLineFragment]
        ) { fragment in
            let frame = fragment.layoutFragmentFrame
            let y = frame.minY + inset - scrollOffset

            // Stop once past the bottom of what is being drawn.
            guard y < rect.maxY + frame.height else { return false }
            guard y + frame.height > rect.minY - frame.height else { return true }

            let offset = contentManager.offset(
                from: contentManager.documentRange.location,
                to: fragment.rangeInElement.location
            )
            guard let line = lineRanges.firstIndex(where: {
                NSLocationInRange(offset, $0) || $0.location == offset
            }) else { return true }

            draw(line: line, at: y, height: frame.height, regions: regions)
            return true
        }
    }

    private func draw(line: Int, at y: CGFloat, height: CGFloat, regions: [FoldableRegion]) {
        let number = "\(line + 1)"
        let isFoldable = regions.contains { $0.startLine == line }
        let isCollapsed = coordinator?.isCollapsed(atLine: line) ?? false

        let attributes: [NSAttributedString.Key: Any] = [
            .font: Self.font,
            .foregroundColor: isFoldable
                ? NSColor.secondaryLabelColor
                : NSColor.tertiaryLabelColor,
        ]
        let size = (number as NSString).size(withAttributes: attributes)
        (number as NSString).draw(
            at: NSPoint(x: Self.width - size.width - 14, y: y + (height - size.height) / 2),
            withAttributes: attributes
        )

        guard isFoldable else { return }

        // A disclosure triangle in the same idiom as every other one on the
        // system: pointing down when open, right when collapsed.
        let symbol = isCollapsed ? "chevron.right" : "chevron.down"
        let configuration = NSImage.SymbolConfiguration(pointSize: 8, weight: .bold)
        guard let image = NSImage(
            systemSymbolName: symbol, accessibilityDescription: nil
        )?.withSymbolConfiguration(configuration) else { return }

        let tint = NSColor.secondaryLabelColor
        image.isTemplate = true
        let box = NSRect(x: Self.width - 11, y: y + (height - 9) / 2, width: 9, height: 9)
        tint.set()
        image.draw(in: box, from: .zero, operation: .sourceOver, fraction: 0.9)
    }

    // MARK: Clicking

    override func mouseDown(with event: NSEvent) {
        guard let line = line(at: convert(event.locationInWindow, from: nil)) else {
            super.mouseDown(with: event)
            return
        }
        coordinator?.toggleFold(atLine: line)
        needsDisplay = true
    }

    /// Which line a point in the gutter sits beside.
    private func line(at point: NSPoint) -> Int? {
        guard let textView = clientView as? NSTextView,
              let layoutManager = textView.textLayoutManager,
              let contentManager = layoutManager.textContentManager,
              let scrollView = textView.enclosingScrollView else { return nil }

        let documentY = point.y + scrollView.contentView.bounds.minY
            - textView.textContainerInset.height
        let lineRanges = FoldState.lineRanges(in: textView.string)
        var found: Int?

        layoutManager.enumerateTextLayoutFragments(
            from: layoutManager.documentRange.location,
            options: [.ensuresLayout]
        ) { fragment in
            let frame = fragment.layoutFragmentFrame
            guard documentY >= frame.minY, documentY < frame.maxY else { return true }

            let offset = contentManager.offset(
                from: contentManager.documentRange.location,
                to: fragment.rangeInElement.location
            )
            found = lineRanges.firstIndex {
                NSLocationInRange(offset, $0) || $0.location == offset
            }
            return false
        }
        return found
    }
}
