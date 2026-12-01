import AppKit
import Foundation

/// Where every cell of a table sits.
///
/// Columns take their natural width — the widest cell in the column — and never
/// wrap, because the preview scrolls a wide table sideways rather than growing
/// it taller. Pure arithmetic over `NSAttributedString.size()`: no view, no
/// window, so the geometry can be tested directly.
@MainActor
public struct TableLayout {

    public let columnWidths: [CGFloat]
    public let rowHeight: CGFloat
    public let rowCount: Int
    private let padding: NSSize

    public init(table: MarkdownTable, padding: NSSize) {
        self.padding = padding

        let allRows = (table.header.map { [$0] } ?? []) + table.rows

        var widths = [CGFloat](repeating: 0, count: table.columnCount)
        var tallest: CGFloat = 0
        for row in allRows {
            for (column, cell) in row.enumerated() where column < widths.count {
                let size = cell.size()
                widths[column] = max(widths[column], size.width)
                tallest = max(tallest, size.height)
            }
        }

        self.columnWidths = widths.map { $0 + padding.width * 2 }
        self.rowHeight = tallest + padding.height * 2
        self.rowCount = allRows.count
    }

    public var size: NSSize {
        NSSize(
            width: columnWidths.reduce(0, +),
            height: rowHeight * CGFloat(rowCount)
        )
    }

    /// The left edge of a column, measured from the grid's origin.
    public func x(ofColumn column: Int) -> CGFloat {
        columnWidths.prefix(max(0, column)).reduce(0, +)
    }
}
