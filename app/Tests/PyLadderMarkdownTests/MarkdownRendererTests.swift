import AppKit
import Foundation
import Testing
@testable import PyLadderMarkdown

/// What these tests protect.
///
/// The preview pane shipped with no test coverage and two bugs that made most
/// of this repo's documents unreadable. Both were invisible to the eye that
/// wrote them and obvious the moment anything asserted on the output:
///
/// 1. Every attribute run was treated as a block, so a paragraph containing
///    `code` or *emphasis* was split into a paragraph per fragment. The corpus
///    carries ~22k inline spans, so this affected nearly every file.
/// 2. Inline traits overwrote each other instead of combining, so the `code`
///    inside **bold `code`** lost its boldness (482 occurrences in the corpus).
///
/// The rule the tests encode: a block's identity decides separation, and inline
/// styling happens strictly *inside* one block. Assertions are on the rendered
/// string rather than on fonts wherever possible, because the visible defect
/// was always the text shape.
@MainActor
@Suite("MarkdownRenderer — blocks separate, inline spans do not")
struct MarkdownRendererTests {

    private func render(_ markdown: String) -> String {
        MarkdownRenderer().render(markdown).string
    }

    // MARK: Paragraph reflow — the primary bug

    @Test("a hard-wrapped paragraph reflows into one paragraph")
    func hardWrappedParagraphReflows() {
        let out = render("""
        One two three four five six seven
        eight nine ten eleven twelve.
        """)

        #expect(!out.contains("\n"),
                "a soft line break is a space, not a break: \(out.debugDescription)")
        #expect(out == "One two three four five six seven eight nine ten eleven twelve.")
    }

    @Test("emphasis mid-sentence does not break the line")
    func emphasisDoesNotBreakTheLine() {
        let out = render("All three train *doing*.")
        #expect(out == "All three train doing.")
    }

    @Test("inline code mid-sentence does not break the line")
    func inlineCodeDoesNotBreakTheLine() {
        let out = render("Derived by `atomctl` (`atomctl.py:502`) from a spec.")
        #expect(out == "Derived by atomctl (atomctl.py:502) from a spec.")
    }

    @Test("several inline spans in one sentence stay on one line")
    func manyInlineSpansStayOnOneLine() {
        let out = render("A **bold** and *italic* and `code` and **more** here.")
        #expect(out == "A bold and italic and code and more here.")
    }

    // MARK: Real block boundaries must survive

    @Test("two paragraphs stay two paragraphs")
    func twoParagraphsSeparate() {
        let out = render("First paragraph.\n\nSecond paragraph.")
        #expect(out == "First paragraph.\n\nSecond paragraph.")
    }

    @Test("a heading separates from the paragraph beneath it")
    func headingSeparatesFromBody() {
        let out = render("# Title\n\nBody text.")
        #expect(out.hasPrefix("Title"))
        #expect(out.contains("\n\n"), "heading and body must not run together")
        #expect(out.hasSuffix("Body text."))
    }

    @Test("a heading containing inline code is still one heading")
    func headingWithInlineCodeIsOneLine() {
        let out = render("## The `atomctl` gate\n\nBody.")
        let firstLine = out.components(separatedBy: "\n")[0]
        #expect(firstLine == "The atomctl gate")
    }

    @Test("list items separate from one another")
    func listItemsSeparate() {
        let out = render("- first item\n- second item")
        let lines = out.components(separatedBy: "\n").filter { !$0.isEmpty }
        #expect(lines.count == 2, "expected two items, got: \(out.debugDescription)")
        #expect(lines[0].contains("first item"))
        #expect(lines[1].contains("second item"))
    }

    @Test("a list item containing inline styling is still one item")
    func listItemWithInlineStylingIsOneItem() {
        let out = render("- item **one**\n- item two")
        let lines = out.components(separatedBy: "\n").filter { !$0.isEmpty }
        #expect(lines.count == 2, "inline bold must not split an item: \(out.debugDescription)")
        #expect(lines[0].contains("item one"))
    }

    @Test("a code block keeps its own newlines and does not gain blank lines")
    func codeBlockKeepsItsNewlines() {
        let out = render("```swift\nlet a = 1\nlet b = 2\n```")
        #expect(out.contains("let a = 1\nlet b = 2"),
                "code block lines must stay adjacent: \(out.debugDescription)")
    }

    // MARK: Tables — the most common block construct in this repo

    /// The tab-separated layout these tests used to pin is gone: a tab advances
    /// to a fixed tab stop unrelated to the content, so columns never lined up.
    /// A table is now one attachment carrying a real grid.
    @Test("a table renders as a single attachment, not tab-separated text")
    func tableRendersAsAttachment() {
        let out = MarkdownRenderer().render("""
        | Term | Meaning |
        | --- | --- |
        | alpha | first |
        | beta | second |
        """)

        #expect(!out.string.contains("\t"),
                "no tabs remain: \(out.string.debugDescription)")
        #expect(out.string.contains("\u{FFFC}"),
                "an attachment character marks the table: \(out.string.debugDescription)")

        var found: MarkdownTable?
        out.enumerateAttribute(.attachment, in: NSRange(location: 0, length: out.length)) {
            value, _, _ in
            if let attachment = value as? TableAttachment { found = attachment.table }
        }

        #expect(found?.columnCount == 2)
        #expect(found?.rows.count == 2, "two body rows: \(String(describing: found?.rows.count))")
        #expect(found?.header?[0].string == "Term")
    }

    @Test("prose around a table is unaffected")
    func proseAroundTableSurvives() {
        let out = MarkdownRenderer().render("""
        Before the table.

        | a | b |
        | --- | --- |
        | 1 | 2 |

        After the table.
        """)

        #expect(out.string.contains("Before the table."))
        #expect(out.string.contains("After the table."))
    }

    // MARK: Inline traits combine rather than overwrite

    @Test("bold and italic together keep both traits")
    func boldItalicKeepsBothTraits() {
        let rendered = MarkdownRenderer().render("Normal ***bold italic*** text.")
        let range = (rendered.string as NSString).range(of: "bold italic")
        let font = rendered.attribute(.font, at: range.location, effectiveRange: nil) as? NSFont

        let traits = font?.fontDescriptor.symbolicTraits ?? []
        #expect(traits.contains(.bold), "bold was lost: \(font?.fontName ?? "nil")")
        #expect(traits.contains(.italic), "italic was lost: \(font?.fontName ?? "nil")")
    }

    @Test("code inside bold keeps the monospaced font and stays on the line")
    func codeInsideBoldKeepsMonospace() {
        let rendered = MarkdownRenderer().render("The **`run_spec` field** matters.")
        #expect(rendered.string == "The run_spec field matters.")

        let range = (rendered.string as NSString).range(of: "run_spec")
        let font = rendered.attribute(.font, at: range.location, effectiveRange: nil) as? NSFont
        #expect(font?.isFixedPitch == true, "inline code must stay monospaced")
    }

    // MARK: Degenerate input

    @Test("an empty document renders empty rather than crashing")
    func emptyDocument() {
        #expect(render("") == "")
    }

    @Test("an unclosed code fence still renders its text")
    func unclosedFenceStillRenders() {
        let out = render("Before.\n\n```swift\nlet a = 1")
        #expect(out.contains("let a = 1"),
                "a half-typed fence must not blank the preview")
    }
}
