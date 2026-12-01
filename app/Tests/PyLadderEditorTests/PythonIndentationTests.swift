import Testing
@testable import PyLadderEditor

@Suite("Tab means four spaces")
struct PythonIndentationTests {

    @Test("a tab at the start of a line indents one PEP 8 level")
    func tabAtLineStart() {
        #expect(PythonIndentation.spacesForTab(atColumn: 0) == "    ")
    }

    @Test("a tab never produces a tab character")
    func neverEmitsATab() {
        // The whole point: what reaches the file is spaces, so Python never
        // sees the mix it raises TabError over.
        for column in 0..<16 {
            let inserted = PythonIndentation.spacesForTab(atColumn: column)
            #expect(!inserted.contains("\t"))
            #expect(inserted.allSatisfy { $0 == " " })
        }
    }

    @Test("a tab mid-line advances to the next indent stop, not a full level")
    func tabSnapsToTheGrid() {
        // From column 6 the next stop is 8 — two spaces. Inserting four would
        // land on 10 and drift off the grid for every later line.
        #expect(PythonIndentation.spacesForTab(atColumn: 6) == "  ")
        #expect(PythonIndentation.spacesForTab(atColumn: 5) == "   ")
        #expect(PythonIndentation.spacesForTab(atColumn: 7) == " ")
    }

    @Test("a caret already on a stop moves a whole level")
    func tabOnAStopMovesAFullLevel() {
        #expect(PythonIndentation.spacesForTab(atColumn: 4) == "    ")
        #expect(PythonIndentation.spacesForTab(atColumn: 8) == "    ")
    }

    @Test("indent width counts a literal tab as a full level")
    func tabCountsAsALevel() {
        #expect(PythonIndentation.indentWidth(of: "    x") == 4)
        #expect(PythonIndentation.indentWidth(of: "\tx") == 4)
        #expect(PythonIndentation.indentWidth(of: "\t\tx") == 8)
        #expect(PythonIndentation.indentWidth(of: "x") == 0)
    }

    @Test("dedent removes one level")
    func dedentOneLevel() {
        #expect(PythonIndentation.dedented("        x") == "    ")
        #expect(PythonIndentation.dedented("    x") == "")
    }

    @Test("dedent snaps a ragged line onto the grid")
    func dedentSnapsToTheGrid() {
        // Six spaces dedents to four, not two: the stop below, so a line that
        // drifted off the grid is pulled back onto it.
        #expect(PythonIndentation.dedented("      x") == "    ")
        #expect(PythonIndentation.dedented("  x") == "")
    }

    @Test("dedenting an unindented line does nothing")
    func dedentAtLeftMarginDoesNothing() {
        #expect(PythonIndentation.dedented("x") == nil)
        #expect(PythonIndentation.dedented("") == nil)
    }

    @Test("one indent level is four spaces")
    func unitIsFourSpaces() {
        #expect(PythonIndentation.unit == "    ")
        #expect(PythonIndentation.width == 4)
    }
}
