import Foundation
import Testing
@testable import PyLadderEditor

@Suite("PythonTokenProvider — incremental results equal a fresh lex")
struct PythonTokenProviderTests {

    private static let source = """
        import os


        class Repository:
            \"\"\"Stores things.

            With a "quoted" word inside the docstring.
            \"\"\"

            def __init__(self, path):
                self.path = path  # where it lives
                self.count = 0

            def find(self, key):
                query = f"SELECT {key}"
                return {"q": query}
        """

    private func fullRange(_ text: String) -> NSRange {
        NSRange(location: 0, length: text.utf16.count)
    }

    /// Comparable form, so two token sets can be checked for equality.
    private func normalized(
        _ tokens: [(NSRange, ScopeName)]
    ) -> [String] {
        tokens
            .map { "\($0.0.location):\($0.0.length):\($0.1.rawValue)" }
            .sorted()
    }

    @Test("a cold provider tokenizes the whole document")
    func tokenizesFromCold() {
        let provider = PythonTokenProvider()
        let tokens = provider.tokens(in: Self.source, range: fullRange(Self.source))

        #expect(!tokens.isEmpty)
        #expect(tokens.contains { $0.1 == .keyword })
        #expect(tokens.contains { $0.1 == .string })
        #expect(tokens.contains { $0.1 == .comment })
    }

    @Test("after an edit, incremental output matches a fresh provider exactly")
    func incrementalMatchesFresh() {
        // The property that makes caching safe: reusing state must never change
        // the answer. Every kind of edit is tried, including the one that
        // changes the meaning of the whole rest of the file.
        let edits: [(name: String, text: String)] = [
            ("edit a line", Self.source.replacingOccurrences(
                of: "self.count = 0", with: "self.count = 42")),
            ("add a line", Self.source.replacingOccurrences(
                of: "import os", with: "import os\nimport sys")),
            ("remove a line", Self.source.replacingOccurrences(
                of: "        self.count = 0\n", with: "")),
            ("open a docstring", Self.source.replacingOccurrences(
                of: "import os", with: "import os\nx = \"\"\"")),
            ("add a comment", Self.source.replacingOccurrences(
                of: "import os", with: "import os  # standard library")),
        ]

        for edit in edits {
            let warm = PythonTokenProvider()
            _ = warm.tokens(in: Self.source, range: fullRange(Self.source))
            warm.invalidate(from: 0, in: edit.text)
            let incremental = warm.tokens(in: edit.text, range: fullRange(edit.text))

            let cold = PythonTokenProvider()
            let fresh = cold.tokens(in: edit.text, range: fullRange(edit.text))

            #expect(normalized(incremental) == normalized(fresh),
                    "\(edit.name): incremental output diverged from a fresh lex")
        }
    }

    @Test("only the requested range is returned")
    func respectsRequestedRange() {
        // Highlighting a line nobody is looking at costs the same as one they
        // are, and there are far more of them.
        let provider = PythonTokenProvider()
        let all = provider.tokens(in: Self.source, range: fullRange(Self.source))

        let firstLineLength = Self.source.components(separatedBy: "\n")[0].utf16.count
        let head = provider.tokens(
            in: Self.source, range: NSRange(location: 0, length: firstLineLength)
        )

        #expect(head.count < all.count, "a viewport request must return less")
        #expect(head.allSatisfy { $0.0.location <= firstLineLength })
    }

    @Test("token ranges are UTF-16 offsets, so non-ASCII lines stay aligned")
    func handlesNonASCII() {
        // A Character offset applied as a text attribute range would color the
        // wrong span the moment an emoji or accent appears.
        let text = "s = '👨‍👩‍👧'\nx = None\n"
        let provider = PythonTokenProvider()
        let tokens = provider.tokens(in: text, range: fullRange(text))

        let utf16 = Array(text.utf16)
        for (range, _) in tokens {
            #expect(NSMaxRange(range) <= utf16.count,
                    "range \(range) exceeds the document's \(utf16.count) UTF-16 units")
        }

        // `None` on line two must be found at its true UTF-16 offset.
        let noneOffset = (text as NSString).range(of: "None").location
        #expect(tokens.contains { $0.0.location == noneOffset && $0.1 == .keyword })
    }

    @Test("invalidating everything still yields correct tokens")
    func fullInvalidationIsCorrect() {
        let provider = PythonTokenProvider()
        _ = provider.tokens(in: Self.source, range: fullRange(Self.source))
        provider.invalidateAll()
        let after = provider.tokens(in: Self.source, range: fullRange(Self.source))

        let fresh = PythonTokenProvider()
            .tokens(in: Self.source, range: fullRange(Self.source))
        #expect(normalized(after) == normalized(fresh))
    }

    @Test("repeated identical requests are stable")
    func repeatedRequestsAreStable() {
        let provider = PythonTokenProvider()
        let first = provider.tokens(in: Self.source, range: fullRange(Self.source))
        let second = provider.tokens(in: Self.source, range: fullRange(Self.source))

        #expect(normalized(first) == normalized(second))
    }

    @Test("an empty document yields nothing and does not trap")
    func handlesEmptyDocument() {
        let provider = PythonTokenProvider()
        #expect(provider.tokens(in: "", range: NSRange(location: 0, length: 0)).isEmpty)
    }

    @Test("a document replaced wholesale re-lexes rather than reusing state")
    func handlesDocumentReplacement() {
        // Switching tabs hands the provider an unrelated document; reusing the
        // previous one's cached state would color it with the wrong answers.
        let provider = PythonTokenProvider()
        _ = provider.tokens(in: Self.source, range: fullRange(Self.source))

        let other = "x = 1\ny = 2\n"
        provider.invalidateAll()
        let tokens = provider.tokens(in: other, range: fullRange(other))
        let fresh = PythonTokenProvider().tokens(in: other, range: fullRange(other))

        #expect(normalized(tokens) == normalized(fresh))
    }

    @Test("editing one line re-lexes a handful, not the whole document")
    func stopsEarlyOnConvergence() {
        // Counted rather than timed. Comparing two sub-millisecond wall clocks
        // fails randomly under parallel test load — which it did — and a test
        // that fails randomly is worse than no test. Counting the work is both
        // deterministic and a more direct statement of what should happen.
        let manyLines = (0..<2000).map { "x_\($0) = \($0)" }.joined(separator: "\n")
        let provider = PythonTokenProvider()
        _ = provider.tokens(in: manyLines, range: fullRange(manyLines))
        #expect(provider.linesLexedInLastRefresh == 2000, "the cold pass reads everything")

        var edited = manyLines.components(separatedBy: "\n")
        edited[500] = "x_500 = 99999"
        let text = edited.joined(separator: "\n")
        let offset = text.components(separatedBy: "\n")[0..<500]
            .joined(separator: "\n").utf16.count

        provider.invalidate(from: offset, in: text)
        _ = provider.tokens(in: text, range: fullRange(text))

        // Re-lexing runs from the invalidated line to just past the edit, then
        // stops as soon as the carried state matches. It must not walk the
        // remaining 1499 lines.
        #expect(provider.linesLexedInLastRefresh < 20,
                "expected a handful of lines, re-lexed \(provider.linesLexedInLastRefresh)")
    }

    @Test("opening a docstring re-lexes everything below it")
    func doesNotStopEarlyWhenMeaningChanges() {
        // The other half of the contract: stopping early is only correct when
        // nothing below changed meaning. Here everything below did.
        let lines = (0..<200).map { "x_\($0) = \($0)" }.joined(separator: "\n")
        let provider = PythonTokenProvider()
        _ = provider.tokens(in: lines, range: fullRange(lines))

        var edited = lines.components(separatedBy: "\n")
        edited[0] = "s = \"\"\"opened"
        let text = edited.joined(separator: "\n")

        provider.invalidate(from: 0, in: text)
        _ = provider.tokens(in: text, range: fullRange(text))

        #expect(provider.linesLexedInLastRefresh == 200,
                "every line below an opened docstring is now inside a string")
    }
}

@Suite("Viewport ranges stay inside the document")
struct ViewportClampTests {
    private let overscan = 2_000

    private func clamp(start: Int, end: Int, total: Int) -> NSRange {
        PythonTokenProvider.clampedRange(
            start: start, end: end, total: total, overscan: overscan
        )
    }

    @Test("a stale viewport past the end of a shrunken document is clamped")
    func clampsStaleViewport() {
        // Measured: replacing a 48,779-character document with a 6-character
        // one leaves the layout controller reporting an end offset of 357.
        let range = clamp(start: 300, end: 357, total: 6)

        #expect(range.location == 0)
        #expect(NSMaxRange(range) <= 6)
    }

    @Test("a viewport whose START is past the end still yields a usable range")
    func clampsLowerBoundToo() {
        // Clamping only the upper bound keeps addAttributes safe but leaves the
        // location past the end — a valid-looking empty range at an impossible
        // place, where highlighting silently stops instead of crashing.
        let range = clamp(start: 50_000, end: 50_100, total: 6)

        #expect(range.location <= 6, "location \(range.location) is outside a 6-char document")
        #expect(NSMaxRange(range) <= 6)
    }

    @Test("an empty document yields an empty range at zero")
    func handlesEmptyDocument() {
        let range = clamp(start: 0, end: 0, total: 0)

        #expect(range.location == 0)
        #expect(range.length == 0)
    }

    @Test("a normal viewport is widened by the overscan")
    func widensNormalViewport() {
        let range = clamp(start: 5_000, end: 6_000, total: 48_779)

        #expect(range.location == 3_000)
        #expect(NSMaxRange(range) == 8_000)
    }

    @Test("the overscan never pushes past the document")
    func overscanRespectsTheEnd() {
        let range = clamp(start: 100, end: 200, total: 250)

        #expect(NSMaxRange(range) == 250)
    }

    @Test("every clamped range is applicable to the document")
    func rangesAreAlwaysValid() {
        // The property that matters: whatever the viewport reports, the result
        // can be handed to addAttributes without checking it again.
        for total in [0, 1, 6, 100, 48_779] {
            for start in [-5_000, 0, 3, 100, 50_000] {
                for end in [-1, 0, 7, 357, 60_000] {
                    let range = clamp(start: start, end: end, total: total)
                    #expect(range.location >= 0)
                    #expect(range.length >= 0)
                    #expect(NSMaxRange(range) <= total,
                            "start=\(start) end=\(end) total=\(total) gave \(range)")
                }
            }
        }
    }
}
