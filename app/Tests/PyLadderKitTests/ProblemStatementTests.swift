import Testing
@testable import PyLadderKit

@Suite("ProblemStatement — prose and code are told apart")
struct ProblemStatementTests {
    @Test("a lead-in line followed by an indented block splits into prose, then code")
    func leadInThenIndented() {
        let text = "Write it.\n\nThe stack object:\n    stack.empty()  -> bool\n    stack.push(x)\n\nThen stop."
        #expect(ProblemStatement.blocks(text) == [
            .prose("Write it."),
            .prose("The stack object:"),
            .code("stack.empty()  -> bool\nstack.push(x)"),
            .prose("Then stop."),
        ])
    }

    @Test("a bare class with indented methods is one code block, indentation kept")
    func bareClass() {
        let text = "Keep these:\n\nclass Inventory:\n    def item_get(self, name): ...\n\nCounts are integers."
        #expect(ProblemStatement.blocks(text) == [
            .prose("Keep these:"),
            .code("class Inventory:\n    def item_get(self, name): ..."),
            .prose("Counts are integers."),
        ])
    }

    @Test("a one-line signature is code")
    func oneLineSignature() {
        #expect(ProblemStatement.blocks("def valid_palindrome(s: str) -> bool: ...") == [
            .code("def valid_palindrome(s: str) -> bool: ..."),
        ])
    }

    @Test("a fence is code even when its lines are not indented, and may hold blank lines")
    func fenced() {
        let text = "Intro.\n```python\nclass Match(Enum):\n\n    YES = 'YES'\n```\nAfter."
        #expect(ProblemStatement.blocks(text) == [
            .prose("Intro."),
            .code("class Match(Enum):\n\n    YES = 'YES'"),
            .prose("After."),
        ])
    }

    @Test("wrapped prose lines join into one paragraph")
    func wrappedProse() {
        #expect(ProblemStatement.blocks("one\ntwo\n\nthree") == [.prose("one two"), .prose("three")])
    }

    @Test("backticks mark inline code; a stray asterisk is left alone")
    func inline() {
        #expect(ProblemStatement.inlineSpans("Each *_AT method calls `item_get` first.") == [
            InlineSpan("Each *_AT method calls ", isCode: false),
            InlineSpan("item_get", isCode: true),
            InlineSpan(" first.", isCode: false),
        ])
    }
}
