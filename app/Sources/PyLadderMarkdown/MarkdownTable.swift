import AppKit
import Foundation

/// A parsed Markdown table: styled cells arranged in a grid.
///
/// Holds *already-styled* text, so inline emphasis and code inside a cell are
/// preserved by construction rather than re-derived at draw time. Knows nothing
/// about fonts, widths, or drawing — that separation is what makes the grid's
/// shape testable without a window.
@MainActor
public struct MarkdownTable {

    public enum Alignment: Sendable, Equatable {
        case left, center, right
    }

    /// One entry per column. This, not the longest row, defines the width of
    /// the grid: Foundation reports the declared column count, and a row that
    /// disagrees is the row that is wrong.
    public var alignments: [Alignment]
    public var header: [NSAttributedString]?
    public var rows: [[NSAttributedString]]

    public var columnCount: Int { alignments.count }

    /// Rows arrive ragged and leave rectangular.
    ///
    /// Foundation omits the runs for cells a row never wrote, so a short row
    /// reaches us with gaps rather than blanks. Padding here means every later
    /// stage — measurement, drawing — can index a row by column without
    /// checking bounds. Over-long rows need no handling: the parser truncates
    /// them before we ever see them.
    public init(
        alignments: [Alignment],
        header: [NSAttributedString]?,
        rows: [[NSAttributedString]]
    ) {
        self.alignments = alignments
        let width = alignments.count
        self.header = header.map { Self.padded($0, to: width) }
        self.rows = rows.map { Self.padded($0, to: width) }
    }

    private static func padded(
        _ cells: [NSAttributedString], to width: Int
    ) -> [NSAttributedString] {
        guard cells.count < width else { return cells }
        return cells + (cells.count..<width).map { _ in NSAttributedString(string: "") }
    }
}
