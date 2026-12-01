import Foundation
import Testing
@testable import PyLadderMarkdown

/// Anchors tie a rendered block back to the source line it came from, so the two
/// halves of the Markdown split can scroll together.
///
/// Foundation's parser does not help here: `AttributedString.MarkdownSourcePosition`
/// exists in the API but comes back `nil` on every run, under every parsing
/// option. The map has to be built, and the way it is built is a heuristic —
/// match a block's opening words against the source, searching forward only.
///
/// Two properties make the heuristic safe to scroll on, and both are tested:
/// anchors never move backwards, and a block that cannot be found is skipped
/// rather than guessed at. A wrong anchor scrolls the reader somewhere
/// confidently wrong, which is worse than not scrolling at all.
@MainActor
@Suite("SourceAnchors — rendered blocks map back to source lines")
struct SourceAnchorTests {

    @Test("a heading anchors to its own line")
    func headingAnchors() {
        let source = """
        # Title

        Body text here.
        """
        let anchors = SourceAnchors(markdown: source)

        #expect(anchors.line(forCharacter: 0) == 0, "the heading is on line 0")
    }

    @Test("a paragraph after a heading anchors past it")
    func paragraphAnchorsAfterHeading() {
        let source = """
        # Title

        Body text here.
        """
        let anchors = SourceAnchors(markdown: source)
        let rendered = MarkdownRenderer().render(source).string
        let bodyStart = (rendered as NSString).range(of: "Body text").location

        #expect(anchors.line(forCharacter: bodyStart) == 2,
                "the body is on source line 2, after the heading and its blank line")
    }

    /// The case that broke the first attempt: a rendered block joins wrapped
    /// lines, so a long probe straddles the wrap and matches nothing. Anchoring
    /// on the opening words survives it.
    @Test("a hard-wrapped paragraph anchors to its first line")
    func hardWrappedParagraphAnchorsToItsFirstLine() {
        let source = """
        # Title

        This paragraph is hard wrapped
        across two source lines.
        """
        let anchors = SourceAnchors(markdown: source)
        let rendered = MarkdownRenderer().render(source).string
        let start = (rendered as NSString).range(of: "This paragraph").location

        #expect(anchors.line(forCharacter: start) == 2,
                "anchors to where the paragraph starts, not where it wraps")
    }

    /// The second thing that broke it: the rendered text has syntax stripped,
    /// so `**Status:**` in source is `Status:` in the block.
    @Test("a paragraph whose first words are bold still anchors")
    func inlineSyntaxDoesNotPreventAnchoring() {
        let source = """
        Intro line.

        **Status:** design decision, recorded here.
        """
        let anchors = SourceAnchors(markdown: source)
        let rendered = MarkdownRenderer().render(source).string
        let start = (rendered as NSString).range(of: "Status:").location

        #expect(anchors.line(forCharacter: start) == 2)
    }

    @Test("anchors never move backwards")
    func anchorsAreMonotonic() {
        let source = """
        # One

        Alpha beta gamma delta.

        ## Two

        Alpha beta gamma delta.

        Final paragraph of the document.
        """
        let anchors = SourceAnchors(markdown: source)
        let lines = anchors.allAnchors.map(\.line)

        #expect(lines == lines.sorted(),
                "a repeated paragraph must not send the anchor backwards: \(lines)")
    }

    @Test("a code block anchors to its fence, not into the code")
    func codeBlockAnchorsToItsFence() {
        let source = """
        Before the code.

        ```swift
        let a = 1
        ```
        """
        let anchors = SourceAnchors(markdown: source)
        let rendered = MarkdownRenderer().render(source).string
        let start = (rendered as NSString).range(of: "let a = 1").location
        let line = anchors.line(forCharacter: start)

        #expect(line == 2 || line == 3,
                "the fence is line 2 and its first code line is 3, got \(String(describing: line))")
    }

    /// A table is now one attachment rather than a run of text cells, so it
    /// carries one anchor instead of one per row. Scrolling through a table's
    /// source holds the preview at the table rather than stepping row by row:
    /// coarser, but never wrong, because a lookup resolves to the nearest
    /// anchor at or before the target. Per-cell anchoring was never available
    /// anyway — single-character cells are deliberately skipped.
    @Test("a table anchors to its own source line")
    func tableAnchors() {
        let source = """
        Intro.

        | Term | Meaning |
        | --- | --- |
        | alpha | first |
        | beta | second |
        """
        let anchors = SourceAnchors(markdown: source)
        let rendered = MarkdownRenderer().render(source).string
        let start = (rendered as NSString).range(of: "\u{FFFC}").location

        #expect(start != NSNotFound, "the table renders as an attachment")
        #expect(anchors.line(forCharacter: start) == 2,
                "the table starts on source line 2, got \(String(describing: anchors.line(forCharacter: start)))")
    }

    @Test("the reverse lookup finds the block shown at a source line")
    func reverseLookupFindsTheBlock() {
        let source = """
        # Title

        First paragraph here.

        Second paragraph here.
        """
        let anchors = SourceAnchors(markdown: source)
        let rendered = MarkdownRenderer().render(source).string
        let character = anchors.character(forLine: 4)

        let second = (rendered as NSString).range(of: "Second paragraph").location
        #expect(character == second,
                "line 4 is the second paragraph, which starts at \(second)")
    }

    @Test("a line inside a block resolves to that block, not the next one")
    func lineInsideABlockResolvesToIt() {
        let source = """
        First paragraph is wrapped
        over two lines here.

        Second paragraph.
        """
        let anchors = SourceAnchors(markdown: source)
        let rendered = MarkdownRenderer().render(source).string

        // Line 1 is the continuation of the first paragraph.
        let character = anchors.character(forLine: 1)
        let first = (rendered as NSString).range(of: "First paragraph").location
        #expect(character == first, "a wrapped continuation belongs to its own block")
    }

    // MARK: Degenerate input

    @Test("an empty document produces no anchors and answers nil")
    func emptyDocument() {
        let anchors = SourceAnchors(markdown: "")
        #expect(anchors.allAnchors.isEmpty)
        #expect(anchors.line(forCharacter: 0) == nil)
        #expect(anchors.character(forLine: 0) == nil)
    }

    @Test("a character past the end resolves to the last block")
    func characterPastTheEnd() {
        let source = "# Title\n\nBody.\n"
        let anchors = SourceAnchors(markdown: source)
        #expect(anchors.line(forCharacter: 10_000) != nil,
                "past the end is the last block, not a crash")
    }

    /// Frontmatter is the known miss: Foundation renders `date: ...` and
    /// `status: ...` as one paragraph, while the source keeps them on separate
    /// lines, so the joined block matches no single line. It must degrade to a
    /// skipped anchor rather than a wrong one.
    @Test("frontmatter that cannot be matched is skipped, not guessed")
    func unmatchableFrontmatterIsSkipped() {
        let source = """
        ---
        date: 2026-09-17
        status: active
        ---

        # Real Title

        Body text.
        """
        let anchors = SourceAnchors(markdown: source)
        let lines = anchors.allAnchors.map(\.line)

        #expect(lines == lines.sorted(), "still monotonic despite the miss")
        let rendered = MarkdownRenderer().render(source).string
        if (rendered as NSString).range(of: "Body text").location != NSNotFound {
            let body = (rendered as NSString).range(of: "Body text").location
            #expect(anchors.line(forCharacter: body) ?? 0 >= 5,
                    "the body still anchors below the frontmatter")
        }
    }
}
