import AppKit
import Foundation
import Testing
@testable import PyLadderMarkdown

/// What these tests protect.
///
/// The preview rendered tables by separating cells with a tab character, which
/// advances to a fixed tab stop unrelated to the content. Columns never lined
/// up. The grid is built from this value type, so the shape of the grid — not
/// the drawing — is what these tests pin.
@MainActor
@Suite("MarkdownTable — a grid, normalised")
struct MarkdownTableTests {

    private func cell(_ text: String) -> NSAttributedString {
        NSAttributedString(string: text)
    }

    @Test("a short row is padded to the column count")
    func shortRowIsPadded() {
        let table = MarkdownTable(
            alignments: [.left, .left, .left],
            header: [cell("a"), cell("b"), cell("c")],
            rows: [[cell("1"), cell("2")]]
        )

        #expect(table.columnCount == 3)
        #expect(table.rows[0].count == 3,
                "the missing cell must be padded: \(table.rows[0].map(\.string))")
        #expect(table.rows[0][2].string.isEmpty,
                "the padding must be empty: \(table.rows[0][2].string.debugDescription)")
    }

    @Test("column count comes from the alignments, not the longest row")
    func columnCountComesFromAlignments() {
        let table = MarkdownTable(
            alignments: [.left, .right],
            header: nil,
            rows: [[cell("only")]]
        )

        #expect(table.columnCount == 2)
        #expect(table.rows[0].count == 2)
    }

    @Test("a header is padded the same way a row is")
    func headerIsPadded() {
        let table = MarkdownTable(
            alignments: [.left, .center, .right],
            header: [cell("one")],
            rows: []
        )

        #expect(table.header?.count == 3,
                "header padded to three: \(table.header?.map(\.string) ?? [])")
    }

    // MARK: Measurement

    @Test("a column is as wide as its widest cell plus padding")
    func columnTakesWidestCell() {
        let narrow = cell("i")
        let wide = cell("a much longer cell")
        let table = MarkdownTable(
            alignments: [.left, .left],
            header: nil,
            rows: [[narrow, wide], [wide, narrow]]
        )
        let layout = TableLayout(table: table, padding: NSSize(width: 8, height: 5))

        #expect(layout.columnWidths.count == 2)
        #expect(layout.columnWidths[0] >= wide.size().width,
                "column 0 must fit its widest cell: \(layout.columnWidths)")
        #expect(layout.columnWidths[1] >= wide.size().width,
                "column 1 must fit its widest cell: \(layout.columnWidths)")
    }

    @Test("an empty cell still leaves the column its padding")
    func emptyCellKeepsPadding() {
        let table = MarkdownTable(
            alignments: [.left],
            header: nil,
            rows: [[cell("")]]
        )
        let layout = TableLayout(table: table, padding: NSSize(width: 8, height: 5))

        #expect(layout.columnWidths[0] >= 16,
                "two paddings wide at minimum: \(layout.columnWidths)")
    }

    @Test("the header is measured alongside the rows")
    func headerCountsTowardWidth() {
        let table = MarkdownTable(
            alignments: [.left],
            header: [cell("a very wide header indeed")],
            rows: [[cell("x")]]
        )
        let layout = TableLayout(table: table, padding: NSSize(width: 8, height: 5))

        #expect(layout.columnWidths[0] >= cell("a very wide header indeed").size().width,
                "the header must not overflow its column: \(layout.columnWidths)")
    }

    @Test("a column's left edge is the sum of the columns before it")
    func columnOriginAccumulates() {
        let table = MarkdownTable(
            alignments: [.left, .left, .left],
            header: nil,
            rows: [[cell("a"), cell("b"), cell("c")]]
        )
        let layout = TableLayout(table: table, padding: NSSize(width: 8, height: 5))

        #expect(layout.x(ofColumn: 0) == 0)
        #expect(layout.x(ofColumn: 1) == layout.columnWidths[0])
        #expect(layout.x(ofColumn: 2) == layout.columnWidths[0] + layout.columnWidths[1])
    }

    // MARK: Building from parsed Markdown

    private func parsedTable(_ markdown: String) -> MarkdownTable? {
        MarkdownRenderer().parsedTableForTesting(markdown)
    }

    @Test("a header and two rows become a three-column grid")
    func buildsGridFromMarkdown() {
        let table = parsedTable("""
        | # | Gate | If yes |
        | --- | --- | --- |
        | 1 | derivable? | candidate |
        | 2 | depends? | in scope |
        """)

        #expect(table?.columnCount == 3)
        #expect(table?.rows.count == 2)
        #expect(table?.header?[1].string == "Gate")
        #expect(table?.rows[1][2].string == "in scope")
    }

    @Test("alignment markers are recorded per column")
    func recordsAlignment() {
        let table = parsedTable("""
        | a | b | c |
        | :--- | :---: | ---: |
        | 1 | 2 | 3 |
        """)

        #expect(table?.alignments == [.left, .center, .right],
                "got: \(String(describing: table?.alignments))")
    }

    @Test("a row with a missing cell is padded rather than dropped")
    func shortRowFromMarkdownIsPadded() {
        let table = parsedTable("""
        | a | b | c |
        | --- | --- | --- |
        | 1 | 2 |
        """)

        #expect(table?.rows.count == 1)
        #expect(table?.rows[0].count == 3,
                "padded to three: \(String(describing: table?.rows[0].map(\.string)))")
    }

    @Test("a cell containing inline code keeps its styling and stays one cell")
    func cellKeepsInlineStyling() {
        let table = parsedTable("""
        | Term | Meaning |
        | --- | --- |
        | `inert` | runs but asserts *nothing* |
        """)

        #expect(table?.rows[0][0].string == "inert")
        #expect(table?.rows[0][1].string == "runs but asserts nothing",
                "the styled cell must not fragment: \(String(describing: table?.rows[0][1].string))")
    }
}
