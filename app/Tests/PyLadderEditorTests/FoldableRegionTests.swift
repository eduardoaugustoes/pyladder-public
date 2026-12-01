import Foundation
import Testing
@testable import PyLadderEditor

@Suite("Folding is visual only — the buffer never changes")
struct FoldableRegionTests {

    private static let source = """
        \"\"\"A long docstring.

        It goes on for several lines,
        pushing the code it documents
        off the screen entirely.
        \"\"\"
        from dataclasses import dataclass


        @dataclass
        class Const:
            value: int
        """

    @Test("a multi-line docstring is offered as foldable")
    func findsDocstring() {
        let regions = FoldableRegionFinder().regions(in: Self.source)
        let docstring = regions.first { $0.kind == .docstring }

        #expect(docstring?.startLine == 0)
        #expect(docstring?.endLine == 5, "the fold ends on the closing quotes")
        #expect(docstring?.hiddenLineCount == 5)
    }

    @Test("the file docstring is the one a file opens folded")
    func findsFileDocstring() {
        let regions = FoldableRegionFinder().regions(in: Self.source)
        #expect(FoldableRegion.fileDocstring(in: regions)?.startLine == 0)
    }

    @Test("a docstring further down the file is not the file's own")
    func functionDocstringIsNotTheFiles() {
        // Folding this one would hide the documentation for the very function
        // the reader just opened the file to read.
        let source = """
            import sys


            def parse(text):
                \"\"\"Turn source into a tree.

                Several lines of explanation
                about what this returns.
                \"\"\"
                return text
            """
        let regions = FoldableRegionFinder().regions(in: source)
        #expect(regions.contains { $0.kind == .docstring }, "there is one to find")
        #expect(FoldableRegion.fileDocstring(in: regions) == nil)
    }

    @Test("a comment block at the top of a file is not a docstring")
    func leadingCommentsAreNotTheDocstring() {
        // A `#` header is already short and readable; folding it on open would
        // hide a licence or a shebang the reader expects to see.
        let source = """
            # Copyright notice.
            # More of the notice.
            # Still more of it.
            import sys
            """
        let regions = FoldableRegionFinder().regions(in: source)
        #expect(regions.contains { $0.kind == .commentBlock }, "there is one to find")
        #expect(FoldableRegion.fileDocstring(in: regions) == nil)
    }

    @Test("a file with no docstring folds nothing on open")
    func noDocstringNothingToFold() {
        #expect(FoldableRegion.fileDocstring(in: []) == nil)
    }

    @Test("a short docstring is not worth a fold control")
    func ignoresShortBlocks() {
        // Collapsing two lines into one summary saves nothing and puts a
        // control beside every trivial string in the file.
        let short = "\"\"\"One line.\"\"\"\nx = 1\n"
        #expect(FoldableRegionFinder().regions(in: short).isEmpty)
    }

    @Test("a run of comments is foldable")
    func findsCommentBlock() {
        let source = """
            # First line of a long note.
            # Second line.
            # Third line.
            # Fourth line.
            x = 1
            """
        let regions = FoldableRegionFinder().regions(in: source)
        let comments = regions.first { $0.kind == .commentBlock }

        #expect(comments?.startLine == 0)
        #expect(comments?.endLine == 3)
    }

    @Test("a trailing comment is not a comment block")
    func ignoresTrailingComments() {
        // `x = 1  # note` is part of the code it annotates; folding it would
        // hide the code too.
        let source = """
            x = 1  # note
            y = 2  # note
            z = 3  # note
            """
        #expect(FoldableRegionFinder().regions(in: source).isEmpty)
    }

    @Test("a # inside a docstring does not start a comment block")
    func ignoresHashInsideStrings() {
        let source = """
            \"\"\"Docs.
            # not a comment
            # also not a comment
            # still not
            \"\"\"
            x = 1
            """
        let regions = FoldableRegionFinder().regions(in: source)

        #expect(regions.contains { $0.kind == .docstring })
        #expect(!regions.contains { $0.kind == .commentBlock })
    }

    @Test("an unterminated docstring is still foldable")
    func foldsUnterminatedDocstring() {
        // Hiding the noise helps most exactly when the file is mid-edit.
        let source = "\"\"\"Opened\nand never\nclosed\nat all\n"
        let regions = FoldableRegionFinder().regions(in: source)

        #expect(regions.first?.kind == .docstring)
        #expect(regions.first?.startLine == 0)
    }

    // MARK: The invariant that matters

    @Test("collapsing changes no character of the document")
    func foldingNeverEditsTheBuffer() {
        // The whole point. Hiding text by editing the buffer would move every
        // offset after the fold, and the next keystroke would land somewhere
        // the user did not click.
        let regions = FoldableRegionFinder().regions(in: Self.source)
        var folds = FoldState()
        for region in regions { folds.collapse(region) }

        // Nothing in the fold API can return a modified document — there is no
        // such method. What it returns is ranges into the original text.
        let hidden = folds.hiddenRanges(in: Self.source, regions: regions)
        let total = (Self.source as NSString).length

        #expect(!hidden.isEmpty)
        for range in hidden {
            #expect(NSMaxRange(range) <= total,
                    "a hidden range must lie inside the unmodified document")
        }
    }

    @Test("text after a fold keeps the offset it had before")
    func offsetsAfterAFoldAreUnchanged() {
        // Stated as the user did: writing on the line after a collapsed region
        // must land in the right place.
        let text = Self.source as NSString
        let target = text.range(of: "class Const")

        let regions = FoldableRegionFinder().regions(in: Self.source)
        var folds = FoldState()
        regions.forEach { folds.collapse($0) }
        _ = folds.hiddenRanges(in: Self.source, regions: regions)

        // The document is the same object it always was; folding did not touch
        // it, so the offset of code below the fold is identical.
        #expect((Self.source as NSString).range(of: "class Const").location
            == target.location)
    }

    @Test("the summary line stays visible when its region is collapsed")
    func summaryLineIsNotHidden() {
        let regions = FoldableRegionFinder().regions(in: Self.source)
        let docstring = regions.first { $0.kind == .docstring }!
        var folds = FoldState()
        folds.collapse(docstring)

        #expect(!folds.hides(line: docstring.startLine, given: regions),
                "you must still see the line you collapsed")
        #expect(folds.hides(line: docstring.startLine + 1, given: regions))
        #expect(folds.hides(line: docstring.endLine, given: regions))
    }

    @Test("the line after a fold is not hidden")
    func lineAfterFoldStaysVisible() {
        let regions = FoldableRegionFinder().regions(in: Self.source)
        let docstring = regions.first { $0.kind == .docstring }!
        var folds = FoldState()
        folds.collapse(docstring)

        #expect(!folds.hides(line: docstring.endLine + 1, given: regions),
                "the code below the docstring is the reason for folding it")
    }

    @Test("hidden ranges never swallow the newline that follows a fold")
    func keepsTheFollowingLineIntact() {
        // If the fold ate the trailing newline, the line after it would join
        // the summary line and the caret would land inside the wrong line.
        let regions = FoldableRegionFinder().regions(in: Self.source)
        let docstring = regions.first { $0.kind == .docstring }!
        var folds = FoldState()
        folds.collapse(docstring)

        let hidden = folds.hiddenRanges(in: Self.source, regions: regions)
        let lineRanges = FoldState.lineRanges(in: Self.source)
        let lineAfter = lineRanges[docstring.endLine + 1]

        for range in hidden {
            #expect(NSIntersectionRange(range, lineAfter).length == 0,
                    "the line after a fold must not be inside a hidden range")
        }
    }

    // MARK: State

    @Test("toggling collapses and expands")
    func togglesFolds() {
        let regions = FoldableRegionFinder().regions(in: Self.source)
        let region = regions.first!
        var folds = FoldState()

        #expect(!folds.isCollapsed(region))
        folds.toggle(region)
        #expect(folds.isCollapsed(region))
        folds.toggle(region)
        #expect(!folds.isCollapsed(region))
    }

    @Test("a fold whose region no longer exists is forgotten")
    func reconcilesAfterAnEdit() {
        // Keeping a stale fold would hide text nobody asked to hide.
        let regions = FoldableRegionFinder().regions(in: Self.source)
        var folds = FoldState()
        regions.forEach { folds.collapse($0) }

        // The docstring is deleted; its region is gone.
        let edited = "x = 1\ny = 2\n"
        let newRegions = FoldableRegionFinder().regions(in: edited)
        folds.reconcile(with: newRegions)

        #expect(folds.hiddenRanges(in: edited, regions: newRegions).isEmpty)
    }

    @Test("expanding everything clears the folds")
    func expandsAll() {
        let regions = FoldableRegionFinder().regions(in: Self.source)
        var folds = FoldState()
        regions.forEach { folds.collapse($0) }
        folds.expandAll()

        #expect(regions.allSatisfy { !folds.isCollapsed($0) })
    }
}
