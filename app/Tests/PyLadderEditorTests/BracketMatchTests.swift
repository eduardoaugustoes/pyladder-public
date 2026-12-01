import Foundation
import Testing
@testable import PyLadderEditor

@Suite("Matching the bracket beside the caret")
struct BracketMatchTests {

    /// The line that motivated the feature: nested constructor calls where the
    /// closing parens pile up and counting them by eye is the failure mode.
    private let nested = #"BinOp("+", Const(3), BinOp("*", Const(4), Const(2)))"#

    @Test("the caret after a closing bracket finds the opener it belongs to")
    func closerFindsItsOpener() {
        let text = "f(a)"
        // Caret after the final ')' at offset 3.
        let pair = BracketMatch.pair(caret: 4, in: text)
        #expect(pair?.open == 1)
        #expect(pair?.close == 3)
    }

    @Test("the caret before an opening bracket finds its closer")
    func openerFindsItsCloser() {
        let text = "f(a)"
        let pair = BracketMatch.pair(caret: 1, in: text)
        #expect(pair?.open == 1)
        #expect(pair?.close == 3)
    }

    @Test("nesting is counted, not the nearest bracket taken")
    func nestingIsCounted() {
        // The whole point: the outermost ')' pairs with the FIRST '(' at 5,
        // not with the nearest one to its left.
        let last = nested.utf16.count - 1
        #expect(nested.utf16Character(at: last) == ")")
        // Caret *after* the final ')', which is where it sits having typed it.
        let pair = BracketMatch.pair(caret: last + 1, in: nested)
        #expect(pair?.open == 5)
        #expect(pair?.close == last)
    }

    @Test("an inner call pairs within itself")
    func innerCallPairs() {
        // `Const(2)` — its '(' is the one before the '2'.
        let text = nested
        let open = Array(text.utf16).lastIndex(of: UInt16(UInt8(ascii: "(")))!
        let pair = BracketMatch.pair(caret: open, in: text)
        #expect(pair?.open == open)
        #expect(pair?.close == open + 2)
    }

    @Test("brackets of different kinds do not pair with each other")
    func kindsDoNotCross() {
        // `f([1, 2)` is a syntax error; reporting a match here would hide it.
        let text = "f([1, 2)"
        // Caret after ')' at 7 — its would-be opener is '[', which is wrong.
        #expect(BracketMatch.pair(caret: 8, in: text) == nil)
    }

    @Test("an unmatched bracket reports nothing rather than the wrong partner")
    func unmatchedReportsNothing() {
        #expect(BracketMatch.pair(caret: 2, in: "f(a") == nil)
        #expect(BracketMatch.pair(caret: 1, in: "f(a") == nil)
    }

    @Test("a bracket inside a string is not a bracket")
    func bracketsInStringsAreIgnored() {
        // print("(") — the paren in the literal must not swallow the call's.
        let text = #"print("(")"#
        let literal = NSRange(location: 6, length: 3)   // the "(" literal
        let pair = BracketMatch.pair(caret: 10, in: text, ignoring: [literal])
        #expect(pair?.open == 5)
        #expect(pair?.close == 9)
    }

    @Test("a caret already inside a string ignores the bracket beside it")
    func caretInsideAStringMatchesNothing() {
        let text = #"print("(")"#
        let literal = NSRange(location: 6, length: 3)
        // Caret just after the '(' inside the literal, at 8.
        #expect(BracketMatch.pair(caret: 8, in: text, ignoring: [literal]) == nil)
    }

    @Test("the character before the caret wins over the one after it")
    func beforeTheCaretWins() {
        // `()` with the caret between them: both sides hold a bracket, and the
        // one just typed — the opener at 0 — is the one to answer for.
        let pair = BracketMatch.pair(caret: 1, in: "()")
        #expect(pair?.open == 0)
        #expect(pair?.close == 1)
    }

    @Test("offsets stay in UTF-16 units when the line holds an emoji")
    func offsetsAreUTF16() {
        // "🐍" is one Character but two UTF-16 units; attributes are applied in
        // UTF-16, so an offset computed in Characters would land a unit early
        // and tint the wrong glyph.
        let text = "x = \"🐍\"; f(a)"
        let units = Array(text.utf16)
        let open = units.firstIndex(of: UInt16(UInt8(ascii: "(")))!
        let pair = BracketMatch.pair(caret: open, in: text)
        #expect(pair?.open == open)
        #expect(pair?.close == units.count - 1)
    }

    @Test("no bracket beside the caret means no pair")
    func nothingBesideTheCaret() {
        #expect(BracketMatch.pair(caret: 0, in: "abc") == nil)
        #expect(BracketMatch.pair(caret: 3, in: "abc") == nil)
        #expect(BracketMatch.pair(caret: 0, in: "") == nil)
    }

    @Test("square brackets and braces match too")
    func otherBracketKinds() {
        #expect(BracketMatch.pair(caret: 0, in: "[1, 2]")?.close == 5)
        #expect(BracketMatch.pair(caret: 0, in: "{1: 2}")?.close == 5)
    }
}

private extension String {
    /// The character at a UTF-16 offset, for readable assertions.
    func utf16Character(at offset: Int) -> Character? {
        let units = Array(utf16)
        guard offset < units.count, let scalar = UnicodeScalar(units[offset]) else {
            return nil
        }
        return Character(scalar)
    }
}
