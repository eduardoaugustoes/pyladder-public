import Foundation
import Testing
@testable import PyLadderEditor

@Suite("Fold ranges stay inside the document")
struct FoldBoundsTests {
    @Test("a fold region naming lines past the end yields no range")
    func staleRegionIsIgnored() {
        // Regions are recomputed after every edit, but a fold could name lines
        // that a deletion removed before the recompute lands.
        let text = "x = 1\n"
        let stale = FoldableRegion(startLine: 50, endLine: 90, kind: .docstring)
        var folds = FoldState()
        folds.collapse(stale)

        let hidden = folds.hiddenRanges(in: text, regions: [stale])
        let total = (text as NSString).length

        for range in hidden {
            #expect(NSMaxRange(range) <= total, "\(range) exceeds \(total)")
        }
    }

    @Test("every hidden range is applicable, whatever the region says")
    func hiddenRangesAreAlwaysValid() {
        let texts = ["", "x\n", "a\nb\nc\n", String(repeating: "line\n", count: 50)]
        let regions = [
            FoldableRegion(startLine: 0, endLine: 0, kind: .docstring),
            FoldableRegion(startLine: 0, endLine: 999, kind: .docstring),
            FoldableRegion(startLine: 999, endLine: 1000, kind: .commentBlock),
            FoldableRegion(startLine: 2, endLine: 1, kind: .docstring),   // inverted
        ]
        for text in texts {
            var folds = FoldState()
            regions.forEach { folds.collapse($0) }
            let total = (text as NSString).length
            for range in folds.hiddenRanges(in: text, regions: regions) {
                #expect(range.location >= 0)
                #expect(range.length >= 0)
                #expect(NSMaxRange(range) <= total,
                        "text len \(total) gave \(range)")
            }
        }
    }
}

@Suite("Line ranges count real lines only")
struct LineRangeTests {
    @Test("a newline-terminated file has no phantom line after it")
    func noTrailingPhantomLine() {
        // components(separatedBy:) yields a trailing empty element, and taking
        // that literally numbered a line that does not exist at the bottom of
        // the gutter — on essentially every Python file, since they are all
        // newline-terminated.
        #expect(FoldState.lineRanges(in: "x = 1\ny = 2\n").count == 2)
        #expect(FoldState.lineRanges(in: "x = 1\n").count == 1)
    }

    @Test("a file without a trailing newline counts the same")
    func unterminatedFileIsUnchanged() {
        #expect(FoldState.lineRanges(in: "x = 1\ny = 2").count == 2)
    }

    @Test("an empty document has exactly one empty line")
    func emptyDocumentHasOneLine() {
        // The caret has to sit somewhere.
        #expect(FoldState.lineRanges(in: "").count == 1)
    }

    @Test("a file of only a newline has one line")
    func loneNewline() {
        #expect(FoldState.lineRanges(in: "\n").count == 1)
    }

    @Test("blank lines in the middle are still lines")
    func interiorBlankLinesCount() {
        #expect(FoldState.lineRanges(in: "a\n\n\nb\n").count == 4)
    }

    @Test("every range lies inside the text")
    func rangesAreValid() {
        for text in ["", "\n", "a\n", "a\nb\n", "a\nb", String(repeating: "x\n", count: 50)] {
            let total = (text as NSString).length
            for range in FoldState.lineRanges(in: text) {
                #expect(NSMaxRange(range) <= total, "\(range) exceeds \(total)")
            }
        }
    }
}
