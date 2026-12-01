import AppKit
import Foundation
import Testing
@testable import PyLadderMarkdown

/// What these tests protect.
///
/// A table renders into a view hosted by `NSTextAttachmentViewProvider`, and the
/// text system asks the *attachment*, not the view, how much room to reserve.
/// The first attempt let the provider track the view's bounds instead — and an
/// `NSScrollView` answers `noIntrinsicMetric` (-1) to that question, so the
/// table was laid out with no size at all: a blank gap in the document, with the
/// grid clipped away inside it.
///
/// These tests assert the attachment reports a real size, because "the table is
/// invisible" is indistinguishable from "the table is missing" on screen, and
/// neither shows up in a test that only inspects the parsed grid.
@MainActor
@Suite("A table reserves real space in the text flow")
struct TableBoundsTests {

    private func table() -> MarkdownTable {
        MarkdownRenderer().parsedTableForTesting("""
        | Verb | Does |
        | --- | --- |
        | `add` | Author one card from a JSON spec |
        | `lint` | Run every gate over an existing deck |
        """)!
    }

    private func bounds(lineWidth: CGFloat) -> CGRect {
        TableAttachment(table: table()).attachmentBounds(
            for: [:],
            location: DummyLocation(),
            textContainer: nil,
            proposedLineFragment: CGRect(x: 0, y: 0, width: lineWidth, height: 20),
            position: .zero
        )
    }

    @Test("the attachment reports the grid's own height")
    func reportsHeight() {
        let expected = TableLayout(table: table(), padding: TableView.padding).size
        let rect = bounds(lineWidth: 2000)

        #expect(rect.height == expected.height,
                "height must be the grid's, got \(rect.height) want \(expected.height)")
        #expect(rect.height > 1, "a table with three rows cannot be 1pt tall")
    }

    @Test("a table narrower than the line keeps its natural width")
    func narrowTableKeepsWidth() {
        let expected = TableLayout(table: table(), padding: TableView.padding).size
        let rect = bounds(lineWidth: 2000)

        #expect(rect.width == expected.width,
                "got \(rect.width) want \(expected.width)")
    }

    @Test("a table wider than the line is capped to the line, not to nothing")
    func wideTableIsCapped() {
        let rect = bounds(lineWidth: 120)

        #expect(rect.width == 120, "capped to the available width, got \(rect.width)")
        #expect(rect.width > 1, "never collapses to zero")
    }
}

/// Minimal `NSTextLocation`, since `attachmentBounds` requires one and the
/// implementation under test does not read it.
private final class DummyLocation: NSObject, NSTextLocation {
    func compare(_ location: any NSTextLocation) -> ComparisonResult { .orderedSame }
}
