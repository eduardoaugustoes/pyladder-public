import AppKit
import Foundation

/// Draws one Markdown table as a grid.
///
/// Styling is deliberately light: hairline rules and generous padding, no outer
/// box and no row striping. The grid has to sit inside running prose without
/// turning the page into a spreadsheet, so the only lines drawn are the ones
/// that answer "which column is this?" — between columns, and under the header.
@MainActor
public final class TableView: NSView {

    /// Room around a cell's text. Generous on purpose: the rows are told apart
    /// by space rather than by a rule per row, so the space has to be real.
    public static let padding = NSSize(width: 14, height: 9)

    private let table: MarkdownTable
    private let layout: TableLayout
    private let expandButton = NSButton()
    private var trackingAreaForHover: NSTrackingArea?

    /// Called when the expand button is clicked.
    public var onExpand: (() -> Void)?

    /// Whether the hover control is offered at all. Off in the full-screen
    /// window, where there is nothing left to expand into.
    public var showsExpandControl = true {
        didSet { if !showsExpandControl { expandButton.isHidden = true } }
    }

    public var gridSize: NSSize { layout.size }

    public init(table: MarkdownTable) {
        self.table = table
        self.layout = TableLayout(table: table, padding: Self.padding)
        super.init(frame: NSRect(origin: .zero, size: layout.size))
        addExpandButton()
    }

    @available(*, unavailable)
    required init?(coder: NSCoder) { fatalError("not from a nib") }

    public override var intrinsicContentSize: NSSize { layout.size }

    public override var isFlipped: Bool { true }

    // MARK: Drawing

    public override func draw(_ dirtyRect: NSRect) {
        let hairline = 1 / (window?.backingScaleFactor ?? 2)
        drawRules(hairline: hairline)
        drawCells()
    }

    /// Rules, in the order a reader needs them.
    ///
    /// Only two lines do real work: the one under the header, which separates the
    /// labels from the data, and the ones between columns, which answer "which
    /// column is this?". Row rules are deliberately absent — with this much cell
    /// padding the rows already read as rows, and ruling every one of them turns
    /// the grid into ruled paper. The header also takes a tinted band rather than
    /// a heavier line, because weight reads as structure where a thicker rule
    /// just reads as a thicker rule.
    private func drawRules(hairline: CGFloat) {
        guard layout.rowCount > 0 else { return }

        // The header's band, drawn first so every rule sits on top of it.
        if table.header != nil {
            NSColor.separatorColor.withAlphaComponent(0.18).setFill()
            NSRect(x: 0, y: 0, width: layout.size.width, height: layout.rowHeight).fill()
        }

        // Between columns, stopping short of the header band's top edge so the
        // head reads as one strip rather than a row of boxes.
        NSColor.separatorColor.withAlphaComponent(0.55).setFill()
        let columnTop = table.header == nil ? 0 : layout.rowHeight
        for column in 1..<max(1, layout.columnWidths.count) {
            NSRect(
                x: layout.x(ofColumn: column), y: columnTop,
                width: hairline, height: layout.size.height - columnTop
            ).fill()
        }

        // Under the header — the one rule that carries meaning.
        if table.header != nil {
            NSColor.separatorColor.setFill()
            NSRect(
                x: 0, y: layout.rowHeight - hairline,
                width: layout.size.width, height: hairline
            ).fill()
        }
    }

    private func drawCells() {
        var rowIndex = 0
        if let header = table.header {
            draw(row: header, at: rowIndex, bold: true)
            rowIndex += 1
        }
        for row in table.rows {
            draw(row: row, at: rowIndex, bold: false)
            rowIndex += 1
        }
    }

    private func draw(row: [NSAttributedString], at rowIndex: Int, bold: Bool) {
        let y = layout.rowHeight * CGFloat(rowIndex) + Self.padding.height

        for (column, cell) in row.enumerated() where column < layout.columnWidths.count {
            let text = bold ? emboldened(cell) : cell
            let available = layout.columnWidths[column] - Self.padding.width * 2
            let width = text.size().width
            let inset: CGFloat

            switch table.alignments[column] {
            case .left:   inset = 0
            case .center: inset = max(0, (available - width) / 2)
            case .right:  inset = max(0, available - width)
            }

            text.draw(at: NSPoint(
                x: layout.x(ofColumn: column) + Self.padding.width + inset,
                y: y
            ))
        }
    }

    /// The header's weight is applied at draw time rather than baked into the
    /// cell, so the same `MarkdownTable` can be drawn in either context.
    private func emboldened(_ cell: NSAttributedString) -> NSAttributedString {
        let copy = NSMutableAttributedString(attributedString: cell)
        copy.enumerateAttribute(.font, in: NSRange(location: 0, length: copy.length)) {
            value, range, _ in
            let font = value as? NSFont ?? NSFont.systemFont(ofSize: 13)
            var traits = font.fontDescriptor.symbolicTraits
            traits.insert(.bold)
            let descriptor = font.fontDescriptor.withSymbolicTraits(traits)
            copy.addAttribute(
                .font,
                value: NSFont(descriptor: descriptor, size: font.pointSize) ?? font,
                range: range
            )
        }
        return copy
    }

    // MARK: Hover

    private func addExpandButton() {
        expandButton.image = NSImage(
            systemSymbolName: "arrow.up.left.and.arrow.down.right",
            accessibilityDescription: "Open table full screen"
        )
        expandButton.isBordered = false
        expandButton.bezelStyle = .smallSquare
        expandButton.target = self
        expandButton.action = #selector(expandClicked)
        expandButton.isHidden = true
        expandButton.toolTip = "Open table full screen"
        expandButton.frame = NSRect(
            x: max(0, layout.size.width - 22), y: 2, width: 20, height: 20
        )
        addSubview(expandButton)
    }

    @objc private func expandClicked() {
        onExpand?()
    }

    public override func updateTrackingAreas() {
        super.updateTrackingAreas()
        if let existing = trackingAreaForHover { removeTrackingArea(existing) }
        let area = NSTrackingArea(
            rect: bounds,
            options: [.mouseEnteredAndExited, .activeInKeyWindow, .inVisibleRect],
            owner: self
        )
        addTrackingArea(area)
        trackingAreaForHover = area
    }

    public override func mouseEntered(with event: NSEvent) {
        guard showsExpandControl else { return }
        expandButton.isHidden = false
    }

    public override func mouseExited(with event: NSEvent) {
        expandButton.isHidden = true
    }
}
