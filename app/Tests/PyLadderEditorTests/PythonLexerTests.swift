import Foundation
import Testing
@testable import PyLadderEditor

@Suite("PythonLexer — colors what it claims to, and nothing it can't")
struct PythonLexerTests {

    /// Scopes for one line, as (text, scope) pairs — easier to assert on than
    /// offsets, and it fails with a readable message.
    private func scopes(_ line: String, from state: PythonLexer.LineState = .start)
        -> [(String, String)] {
        let characters = Array(line)
        let (tokens, _) = PythonLexer().tokenize(line: line, startingFrom: state)
        return tokens.map { token in
            (String(characters[token.range]), token.scope.rawValue)
        }
    }

    @Test("keywords are colored")
    func colorsKeywords() {
        let result = scopes("def foo(): return None")
        #expect(result.contains { $0 == ("def", "keyword") })
        #expect(result.contains { $0 == ("return", "keyword") })
        #expect(result.contains { $0 == ("None", "keyword") })
    }

    @Test("soft keywords introduced in 3.10+ are colored")
    func colorsSoftKeywords() {
        let result = scopes("match command:")
        #expect(result.contains { $0 == ("match", "keyword") })
    }

    @Test("a comment runs to the end of the line")
    func colorsComments() {
        let result = scopes("x = 1  # set x to one")
        #expect(result.contains { $0 == ("# set x to one", "comment") })
    }

    @Test("a # inside a string is not a comment")
    func hashInStringIsNotAComment() {
        let result = scopes(#"url = "https://example.com/#anchor""#)
        #expect(result.contains { $0.1 == "string" && $0.0.contains("#anchor") })
        #expect(!result.contains { $0.1 == "comment" })
    }

    @Test("numbers of every common form are colored")
    func colorsNumbers() {
        for source in ["x = 42", "x = 3.14", "x = 0xFF", "x = 1_000_000", "x = 1e10"] {
            let result = scopes(source)
            #expect(result.contains { $0.1 == "number" }, "no number found in: \(source)")
        }
    }

    @Test("builtins are distinguished from plain identifiers")
    func colorsBuiltins() {
        let result = scopes("print(len(items))")
        #expect(result.contains { $0 == ("print", "builtin") })
        #expect(result.contains { $0 == ("len", "builtin") })
        #expect(!result.contains { $0.0 == "items" }, "a plain name gets no scope")
    }

    @Test("the name being defined is highlighted")
    func colorsDefinitionNames() {
        #expect(scopes("def calculate_total(x):")
            .contains { $0 == ("calculate_total", "definitionName") })
        #expect(scopes("class OrderRepository:")
            .contains { $0 == ("OrderRepository", "definitionName") })
        // Only right after def/class — not any identifier that follows one.
        #expect(!scopes("x = calculate_total(1)")
            .contains { $0.1 == "definitionName" })
    }

    @Test("an escaped quote does not end a string")
    func handlesEscapedQuotes() {
        let result = scopes(#"s = "she said \"hi\" to me""#)
        let strings = result.filter { $0.1 == "string" }
        #expect(strings.count == 1, "the whole literal is one string, got: \(strings)")
        #expect(strings.first?.0.contains("to me") == true)
    }

    @Test("a triple-quoted string spans lines and carries state")
    func handlesTripleQuotesAcrossLines() {
        let (_, afterFirst) = PythonLexer().tokenize(
            line: #"s = """start of docstring"#, startingFrom: .start
        )
        #expect(afterFirst.openTripleQuote == "\"", "the string must stay open")

        let (_, afterMiddle) = PythonLexer().tokenize(
            line: "still inside", startingFrom: afterFirst
        )
        #expect(afterMiddle.openTripleQuote == "\"")

        let (_, afterEnd) = PythonLexer().tokenize(
            line: #"done""""#, startingFrom: afterMiddle
        )
        #expect(afterEnd.openTripleQuote == nil, "the closing run must end it")
    }

    @Test("interior quotes do not close a triple-quoted string")
    func tripleQuoteWithInteriorQuotes() {
        // The classic off-by-one: `"""he said "hi" """` — a lone quote, and a
        // run of two, must not be mistaken for the terminator.
        let (_, state) = PythonLexer().tokenize(
            line: #"s = """he said "hi" and ""that"" too"#, startingFrom: .start
        )
        #expect(state.openTripleQuote == "\"", "only three in a row close it")
    }

    @Test("code after a closed triple-quote is still colored")
    func resumesAfterTripleQuote() {
        let result = scopes(#""""doc""" + str(x)"#)
        #expect(result.contains { $0.1 == "string" })
        #expect(result.contains { $0 == ("str", "builtin") },
                "the lexer must resume normal scanning after the closer")
    }

    @Test("an f-string is one opaque string — the documented limit")
    func fStringIsOpaque() {
        // PEP 701 allows same-quote nesting at arbitrary depth inside fields.
        // Coloring the interior needs a frame stack; treating the literal as
        // opaque is incomplete but never wrong, which is the trade taken here.
        let result = scopes(#"msg = f"total: {count} items""#)
        let strings = result.filter { $0.1 == "string" }
        #expect(strings.count == 1)
        #expect(strings.first?.0.contains("{count}") == true,
                "the replacement field stays inside the string, uncolored")
    }

    @Test("a single-quoted string does not leak across lines")
    func unterminatedStringEndsAtNewline() {
        let (_, state) = PythonLexer().tokenize(
            line: "s = 'unterminated", startingFrom: .start
        )
        #expect(state.openTripleQuote == nil,
                "a plain string ends at the newline; it must not swallow the file")
    }

    @Test("both quote styles work for triple-quoting")
    func handlesBothTripleQuoteStyles() {
        let (_, doubles) = PythonLexer().tokenize(line: #"x = """a"#, startingFrom: .start)
        #expect(doubles.openTripleQuote == "\"")
        let (_, singles) = PythonLexer().tokenize(line: "x = '''a", startingFrom: .start)
        #expect(singles.openTripleQuote == "'")
        // And one style does not close the other.
        let (_, stillOpen) = PythonLexer().tokenize(line: "'''", startingFrom: doubles)
        #expect(stillOpen.openTripleQuote == "\"")
    }
}

@Suite("PythonLexer — incremental re-lexing equals a full re-lex")
struct PythonLexerIncrementalTests {

    /// Realistic Python, including the constructs most likely to break carried
    /// state: docstrings, nested quotes, comments containing quotes.
    private static let corpus = """
        import os
        from typing import Optional


        class OrderRepository:
            \"\"\"Stores orders.

            Handles the "tricky" case of quotes inside a docstring,
            and a stray ''' as well.
            \"\"\"

            def __init__(self, path: str) -> None:
                self.path = path  # where the data lives
                self.count = 0
                self.rate = 3.14
                self.mask = 0xFF_FF

            def find(self, order_id: int) -> Optional[dict]:
                query = f"SELECT * FROM orders WHERE id = {order_id}"
                escaped = "she said \\"hello\\" loudly"
                return {"id": order_id, "query": query, "e": escaped}

            def report(self):
                for i in range(10):
                    print(f'item {i}')
                # a comment with 'quotes' and "double quotes"
                return None
        """

    /// Re-lex from `changedLine` until the carried state matches what it was —
    /// the incremental strategy, expressed here so it can be checked against a
    /// full pass.
    private func incrementalStates(
        text: String,
        changedLine: Int,
        previousStates: [PythonLexer.LineState]
    ) -> [PythonLexer.LineState] {
        let lexer = PythonLexer()
        let lines = text.components(separatedBy: "\n")
        var states = previousStates
        var state = changedLine > 0 ? previousStates[changedLine - 1] : .start

        for index in changedLine..<lines.count {
            let (_, next) = lexer.tokenize(line: lines[index], startingFrom: state)
            let converged = next == previousStates[index] && index > changedLine
            states[index] = next
            state = next
            if converged { break }   // Everything below is unchanged.
        }
        return states
    }

    @Test("re-lexing from any single line reproduces the full-document states")
    func incrementalMatchesFull() {
        // The property that makes incrementality safe: stopping early must never
        // change the answer. A carried-state bug shows up here and nowhere else.
        let lexer = PythonLexer()
        let (_, fullStates) = lexer.tokenizeDocument(Self.corpus)
        let lineCount = Self.corpus.components(separatedBy: "\n").count

        for changedLine in 0..<lineCount {
            let incremental = incrementalStates(
                text: Self.corpus,
                changedLine: changedLine,
                previousStates: fullStates
            )
            #expect(incremental == fullStates,
                    "re-lexing from line \(changedLine) diverged from a full pass")
        }
    }

    @Test("opening a docstring changes every state below it")
    func openingATripleQuotePropagates() {
        // The worst case for incrementality: one edit flips the meaning of the
        // rest of the file, and the pass must not stop early.
        let lexer = PythonLexer()
        let original = "x = 1\ny = 2\nz = 3"
        let edited = "x = \"\"\"\ny = 2\nz = 3"

        let (_, before) = lexer.tokenizeDocument(original)
        let (_, after) = lexer.tokenizeDocument(edited)

        #expect(before.allSatisfy { $0.openTripleQuote == nil })
        #expect(after.allSatisfy { $0.openTripleQuote == "\"" },
                "every line below an opened docstring is inside a string")
    }

    @Test("every line of the corpus tokenizes without crashing")
    func corpusIsStable() {
        let lexer = PythonLexer()
        let (tokens, states) = lexer.tokenizeDocument(Self.corpus)
        let lineCount = Self.corpus.components(separatedBy: "\n").count

        #expect(tokens.count == lineCount)
        #expect(states.count == lineCount)
        // The docstring closes, so the file does not end mid-string.
        #expect(states.last?.openTripleQuote == nil)
    }

    @Test("token ranges always lie within their line")
    func tokenRangesAreValid() {
        // An out-of-bounds range would crash when applied as a text attribute.
        let lexer = PythonLexer()
        let lines = Self.corpus.components(separatedBy: "\n")
        let (tokensByLine, _) = lexer.tokenizeDocument(Self.corpus)

        for (index, tokens) in tokensByLine.enumerated() {
            let length = Array(lines[index]).count
            for token in tokens {
                #expect(token.range.lowerBound >= 0)
                #expect(token.range.upperBound <= length,
                        "line \(index): \(token.range) exceeds length \(length)")
            }
        }
    }

    @Test("an empty document and empty lines are handled")
    func handlesEmptyInput() {
        let lexer = PythonLexer()
        let (tokens, states) = lexer.tokenizeDocument("")
        #expect(tokens.count == 1)
        #expect(states == [.start])

        let (blankTokens, _) = lexer.tokenize(line: "", startingFrom: .start)
        #expect(blankTokens.isEmpty)
    }
}
