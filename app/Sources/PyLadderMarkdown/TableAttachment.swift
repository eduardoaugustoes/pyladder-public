import AppKit
import Foundation

/// A table, embedded in the text flow as a single attachment.
///
/// TextKit 2 renders an attachment through a view provider, which is what lets
/// a table draw borders, scroll sideways on its own, and carry a button —
/// none of which an attributed string can do. The cost is that the whole table
/// occupies one character (`U+FFFC`), which is why scroll-lock resolves a table
/// to a single anchor.
///
/// The class itself is deliberately *not* `@MainActor`: `NSTextAttachment`'s
/// `viewProvider` override is nonisolated, so an isolated `self` could never be
/// referenced from it. Isolation is applied to the members that build views
/// instead, which is where it actually belongs.
public final class TableAttachment: NSTextAttachment {

    /// Immutable, so it can be read from the nonisolated override safely.
    public let table: MarkdownTable

    /// Opens a table full screen.
    ///
    /// Type-level rather than per-instance because the nonisolated
    /// `viewProvider` override cannot read isolated instance state, and because
    /// every table in the preview expands the same way. A host that wants to
    /// present tables differently replaces this once.
    @MainActor public static var expandHandler: ((MarkdownTable) -> Void)? = { table in
        TableWindow.show(table)
    }

    public init(table: MarkdownTable) {
        self.table = table
        super.init(data: nil, ofType: nil)
    }

    @available(*, unavailable)
    required init?(coder: NSCoder) { fatalError("not from a nib") }

    /// TextKit asks for the view on the main thread, but the override itself is
    /// not isolated, so the hop has to be asserted rather than assumed. If this
    /// ever fires, the caller is off the main thread and the bug is there.
    public override func viewProvider(
        for parentView: NSView?,
        location: NSTextLocation,
        textContainer: NSTextContainer?
    ) -> NSTextAttachmentViewProvider? {
        let provider = NSTextAttachmentViewProvider(
            textAttachment: self,
            parentView: parentView,
            textLayoutManager: textContainer?.textLayoutManager,
            location: location
        )
        let table = self.table
        provider.view = MainActor.assumeIsolated {
            Self.scrollingGrid(for: table, onExpand: TableAttachment.expandHandler)
        }
        // Left false deliberately. Tracking the view's bounds asks the view how
        // big it is, and a scroll view answers `noIntrinsicMetric` — which sized
        // the attachment to nothing and clipped the table into an invisible gap.
        // `attachmentBounds` states the size instead.
        provider.tracksTextAttachmentViewBounds = false
        return provider
    }

    /// The space the table occupies in the text flow.
    ///
    /// The grid's natural size, capped to the width actually available, so a
    /// wide table takes the full line and scrolls within it rather than forcing
    /// the text container wider.
    public override func attachmentBounds(
        for attributes: [NSAttributedString.Key: Any],
        location: NSTextLocation,
        textContainer: NSTextContainer?,
        proposedLineFragment: CGRect,
        position: CGPoint
    ) -> CGRect {
        let table = self.table
        return MainActor.assumeIsolated {
            let grid = TableLayout(table: table, padding: TableView.padding).size
            let available = proposedLineFragment.width
            let width = available > 1 ? min(grid.width, available) : grid.width
            return CGRect(x: 0, y: 0, width: width, height: grid.height)
        }
    }

    /// The grid, inside its own horizontal scroll view.
    ///
    /// A wide table scrolls rather than wrapping, so a row stays one line and
    /// remains scannable.
    ///
    /// The scroll view reports the grid's size as its intrinsic size. A stock
    /// `NSScrollView` answers `noIntrinsicMetric` to that question, and anything
    /// asking how big this attachment is would then get nothing.
    @MainActor
    private static func scrollingGrid(
        for table: MarkdownTable,
        onExpand: ((MarkdownTable) -> Void)?
    ) -> NSView {
        let grid = TableView(table: table)
        grid.onExpand = { onExpand?(table) }

        let scroll = SizedScrollView(gridSize: grid.gridSize)
        scroll.documentView = grid
        scroll.hasHorizontalScroller = true
        scroll.hasVerticalScroller = false
        scroll.autohidesScrollers = true
        scroll.drawsBackground = false
        scroll.borderType = .noBorder
        scroll.frame = NSRect(origin: .zero, size: grid.gridSize)
        // A reused scroll view can arrive scrolled, which clips the first column
        // out of view and makes the table look as though it starts mid-row.
        scroll.contentView.scroll(to: .zero)
        return scroll
    }
}

/// A scroll view that knows how big its content wants to be.
@MainActor
private final class SizedScrollView: NSScrollView {

    private let gridSize: NSSize

    init(gridSize: NSSize) {
        self.gridSize = gridSize
        super.init(frame: NSRect(origin: .zero, size: gridSize))
    }

    @available(*, unavailable)
    required init?(coder: NSCoder) { fatalError("not from a nib") }

    override var intrinsicContentSize: NSSize { gridSize }
}
