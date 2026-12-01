import AppKit
import Testing
@testable import PyLadderEditor

/// What actually reaches the file when the Tab key is pressed.
///
/// The rules themselves are covered in `PythonIndentationTests`; these prove
/// the text view applies them — that a `.py` buffer cannot end up holding a tab
/// character no matter how one arrives.
@MainActor
@Suite("A Python buffer never holds a tab")
struct PythonCodeTextViewTests {

    /// Built over TextKit 2 exactly as the editor builds it, so these tests
    /// exercise the same object the user types into.
    private func makeTextView(_ text: String = "") -> PythonCodeTextView {
        let container = NSTextContainer()
        let layoutManager = NSTextLayoutManager()
        let contentStorage = NSTextContentStorage()
        contentStorage.addTextLayoutManager(layoutManager)
        layoutManager.textContainer = container

        let textView = PythonCodeTextView(
            frame: .init(x: 0, y: 0, width: 400, height: 300),
            textContainer: container
        )
        textView.string = text
        return textView
    }

    @Test("pressing Tab inserts spaces, not a tab")
    func tabInsertsSpaces() {
        let textView = makeTextView()
        textView.insertTab(nil)

        #expect(textView.string == "    ")
        #expect(!textView.string.contains("\t"))
    }

    @Test("pressing Tab mid-line lands on the next indent stop")
    func tabSnapsToTheGrid() {
        let textView = makeTextView("ab")
        textView.setSelectedRange(NSRange(location: 2, length: 0))
        textView.insertTab(nil)

        // Column 2 → the stop at 4, so two spaces.
        #expect(textView.string == "ab  ")
    }

    @Test("indent stops are measured from the line, not the document")
    func columnIsRelativeToItsLine() {
        // A second line's column must not count the first line's characters —
        // otherwise indentation drifts further off the grid the longer the file
        // gets, which is invisible until Python rejects it.
        let textView = makeTextView("xxxxxxx\nab")
        textView.setSelectedRange(NSRange(location: 10, length: 0))
        textView.insertTab(nil)

        #expect(textView.string == "xxxxxxx\nab  ")
    }

    @Test("a pasted tab becomes spaces")
    func pastedTabIsConverted() {
        let textView = makeTextView()
        textView.insertText("\tif x:", replacementRange: NSRange(location: 0, length: 0))

        #expect(textView.string == "    if x:")
        #expect(!textView.string.contains("\t"))
    }

    @Test("text with no tab is inserted untouched")
    func ordinaryTextIsUnchanged() {
        let textView = makeTextView()
        textView.insertText("value = 1", replacementRange: NSRange(location: 0, length: 0))

        #expect(textView.string == "value = 1")
    }

    @Test("Shift-Tab removes one level")
    func backtabDedents() {
        let textView = makeTextView("        x")
        textView.setSelectedRange(NSRange(location: 9, length: 0))
        textView.insertBacktab(nil)

        #expect(textView.string == "    x")
    }

    @Test("Shift-Tab at the left margin leaves the line alone")
    func backtabAtMarginDoesNothing() {
        let textView = makeTextView("x")
        textView.setSelectedRange(NSRange(location: 1, length: 0))
        textView.insertBacktab(nil)

        #expect(textView.string == "x")
    }

    @Test("Tab indents every line of a multi-line selection")
    func tabIndentsABlock() {
        let textView = makeTextView("a\nb")
        textView.setSelectedRange(NSRange(location: 0, length: 3))
        textView.insertTab(nil)

        #expect(textView.string == "    a\n    b")
    }

    @Test("indenting a block leaves blank lines clean")
    func blankLinesGetNoTrailingWhitespace() {
        // Indenting an empty line would leave four invisible spaces behind —
        // whitespace nobody typed and every linter flags.
        let textView = makeTextView("a\n\nb")
        textView.setSelectedRange(NSRange(location: 0, length: 4))
        textView.insertTab(nil)

        #expect(textView.string == "    a\n\n    b")
    }

    @Test("the notice fires when a tab was replaced")
    func noticeFiresOnSubstitution() {
        let textView = makeTextView()
        var announced = 0
        textView.onIndentSubstitution = { announced += 1 }

        textView.insertTab(nil)

        #expect(announced == 1)
    }

    @Test("the notice stays quiet for a dedent")
    func noticeSilentOnDedent() {
        // Nothing was substituted, so there is nothing to explain.
        let textView = makeTextView("        x")
        textView.setSelectedRange(NSRange(location: 9, length: 0))
        var announced = 0
        textView.onIndentSubstitution = { announced += 1 }

        textView.insertBacktab(nil)

        #expect(announced == 0)
    }

    @Test("the notice stays quiet for ordinary typing")
    func noticeSilentOnPlainText() {
        let textView = makeTextView()
        var announced = 0
        textView.onIndentSubstitution = { announced += 1 }

        textView.insertText("x = 1", replacementRange: NSRange(location: 0, length: 0))

        #expect(announced == 0)
    }
}
