import Foundation

/// Colors Python source, one line at a time.
///
/// **Scope, stated honestly.** This colors keywords, comments, numbers,
/// strings (including triple-quoted), builtins, and the names in `def`/`class`
/// definitions. It does **not** color inside f-string replacement fields: an
/// f-string is one string literal, `{...}` and all.
///
/// That limit is deliberate. PEP 701 (Python 3.12+) permits arbitrary nesting of
/// the same quote character and arbitrary depth inside replacement fields —
/// `f"{f"{f"{x}"}"}"` is legal, as is a field containing a dict display, a
/// nested format spec, or a multi-line expression. Lexing that correctly needs a
/// stack of frames rather than a flat per-line state, plus version-dependent
/// rules, and getting it subtly wrong means visibly broken coloring on the most
/// common modern Python idiom. Treating an f-string as opaque is never *wrong*,
/// only incomplete — and it costs a fraction of the code.
///
/// Deliberately lexical only: no INDENT/DEDENT, no block structure. Indentation
/// matters for parsing, not for coloring, and tracking it would be the first
/// step toward writing the parser this design exists to avoid.
public struct PythonLexer: LineLexer {

    public init() {}

    /// What a lexer needs to carry from the end of one line into the next.
    ///
    /// Small by construction, because everything in scope is line-local except
    /// the three things below. That smallness is what makes incremental
    /// re-lexing cheap: re-lex from the changed line until this value matches
    /// what it was before, then stop.
    public struct LineState: Equatable, Sendable {
        /// Inside a triple-quoted string opened on an earlier line, and which
        /// quote character closes it.
        public var openTripleQuote: Character?
        /// The previous line ended inside a string with a trailing backslash,
        /// so the string continues.
        public var pendingEscape: Bool
        /// The previous line ended with a backslash outside a string.
        public var lineContinuation: Bool

        public static let start = LineState(
            openTripleQuote: nil, pendingEscape: false, lineContinuation: false
        )

        public init(
            openTripleQuote: Character? = nil,
            pendingEscape: Bool = false,
            lineContinuation: Bool = false
        ) {
            self.openTripleQuote = openTripleQuote
            self.pendingEscape = pendingEscape
            self.lineContinuation = lineContinuation
        }
    }

    public typealias Token = LexedToken

    public static var initialState: LineState { .start }

    /// Tokens for one line, plus the state the next line starts in.
    public func tokenize(
        line: String,
        startingFrom state: LineState
    ) -> (tokens: [Token], next: LineState) {
        var tokens: [Token] = []
        let characters = Array(line)
        var index = 0
        var state = state

        // A triple-quoted string opened earlier runs until its closer, which may
        // not be on this line at all.
        if let quote = state.openTripleQuote {
            let (end, closed) = scanTripleQuoteBody(
                characters, from: 0, quote: quote, pendingEscape: state.pendingEscape
            )
            if end > 0 {
                tokens.append(Token(range: 0..<end, scope: .string))
            }
            if closed {
                state.openTripleQuote = nil
                state.pendingEscape = false
                index = end
            } else {
                state.pendingEscape = endsWithOddBackslashes(characters, upTo: end)
                return (tokens, state)
            }
        }

        state.lineContinuation = false

        while index < characters.count {
            let character = characters[index]

            if character == "#" {
                tokens.append(Token(range: index..<characters.count, scope: .comment))
                break
            }

            if character == "\"" || character == "'" {
                let (end, newState) = scanString(characters, from: index, quote: character)
                tokens.append(Token(range: index..<end, scope: .string))
                if newState.openTripleQuote != nil {
                    state.openTripleQuote = newState.openTripleQuote
                    state.pendingEscape = newState.pendingEscape
                    return (tokens, state)
                }
                index = end
                continue
            }

            if character.isNumber {
                let end = scanNumber(characters, from: index)
                tokens.append(Token(range: index..<end, scope: .number))
                index = end
                continue
            }

            if character.isLetter || character == "_" {
                let end = scanIdentifier(characters, from: index)
                let word = String(characters[index..<end])
                if let scope = scopeForWord(word, characters: characters, start: index) {
                    tokens.append(Token(range: index..<end, scope: scope))
                }
                index = end
                continue
            }

            if character == "\\", index == characters.count - 1 {
                state.lineContinuation = true
            }
            index += 1
        }

        return (tokens, state)
    }

    /// Tokenize a whole document, carrying state line to line.
    ///
    /// Returns per-line tokens and the state *after* each line, so an
    /// incremental pass can compare states and stop early.
    public func tokenizeDocument(
        _ text: String
    ) -> (lines: [[Token]], states: [LineState]) {
        var allTokens: [[Token]] = []
        var states: [LineState] = []
        var state = LineState.start

        for line in text.components(separatedBy: "\n") {
            let (tokens, next) = tokenize(line: line, startingFrom: state)
            allTokens.append(tokens)
            states.append(next)
            state = next
        }
        return (allTokens, states)
    }

    // MARK: Scanners

    /// Scan a string starting at an opening quote.
    ///
    /// An f-string prefix is not treated specially: the whole literal is one
    /// string, which is exactly the documented limit above.
    private func scanString(
        _ characters: [Character],
        from start: Int,
        quote: Character
    ) -> (end: Int, state: LineState) {
        let isTriple = start + 2 < characters.count
            && characters[start + 1] == quote
            && characters[start + 2] == quote

        if isTriple {
            let bodyStart = start + 3
            let (end, closed) = scanTripleQuoteBody(
                characters, from: bodyStart, quote: quote, pendingEscape: false
            )
            if closed { return (end, LineState.start) }
            return (
                characters.count,
                LineState(
                    openTripleQuote: quote,
                    pendingEscape: endsWithOddBackslashes(characters, upTo: characters.count)
                )
            )
        }

        var index = start + 1
        while index < characters.count {
            if characters[index] == "\\" {
                index += 2   // Skip the escaped character, whatever it is.
                continue
            }
            if characters[index] == quote { return (index + 1, LineState.start) }
            index += 1
        }
        // Unterminated single-quoted string: it ends at the newline, since
        // Python does not continue one across lines without a backslash.
        return (characters.count, LineState.start)
    }

    /// Find where a triple-quoted body ends, if it ends on this line.
    ///
    /// The interior may contain the quote character singly or doubly — only
    /// three in a row close it, which is why `"""he said "hi" """` needs the
    /// run to be counted rather than the first quote taken as the terminator.
    private func scanTripleQuoteBody(
        _ characters: [Character],
        from start: Int,
        quote: Character,
        pendingEscape: Bool
    ) -> (end: Int, closed: Bool) {
        var index = start
        // A backslash at the end of the previous line escapes this line's first
        // character, so it cannot start the closing run.
        if pendingEscape, index < characters.count { index += 1 }

        while index < characters.count {
            if characters[index] == "\\" {
                index += 2
                continue
            }
            if characters[index] == quote,
               index + 2 < characters.count + 1,
               index + 2 <= characters.count - 1,
               characters[index + 1] == quote,
               characters[index + 2] == quote {
                return (index + 3, true)
            }
            index += 1
        }
        return (characters.count, false)
    }

    private func scanNumber(_ characters: [Character], from start: Int) -> Int {
        var index = start
        while index < characters.count {
            let character = characters[index]
            // Underscores are legal digit separators; `.`, `e`, `x`, `b`, `o`
            // and hex digits cover float, exponent, and radix literals.
            if character.isHexDigit || character == "_" || character == "."
                || character == "x" || character == "X"
                || character == "b" || character == "B"
                || character == "o" || character == "O" {
                index += 1
                continue
            }
            // A sign is part of the number only in an exponent.
            if (character == "+" || character == "-"), index > start,
               characters[index - 1] == "e" || characters[index - 1] == "E" {
                index += 1
                continue
            }
            break
        }
        return index
    }

    private func scanIdentifier(_ characters: [Character], from start: Int) -> Int {
        var index = start
        while index < characters.count,
              characters[index].isLetter || characters[index].isNumber
                || characters[index] == "_" {
            index += 1
        }
        return index
    }

    /// Which scope a word gets, or `nil` for a plain identifier.
    private func scopeForWord(
        _ word: String,
        characters: [Character],
        start: Int
    ) -> ScopeName? {
        if Self.keywords.contains(word) { return .keyword }
        if Self.builtins.contains(word) { return .builtin }
        // A name immediately after `def` or `class` is the thing being defined,
        // which is what a reader scans a file for.
        if isDefinitionName(characters: characters, start: start) { return .definitionName }
        return nil
    }

    private func isDefinitionName(characters: [Character], start: Int) -> Bool {
        var index = start - 1
        while index >= 0, characters[index] == " " { index -= 1 }
        guard index >= 0 else { return false }
        let end = index + 1
        while index >= 0, characters[index].isLetter { index -= 1 }
        let previous = String(characters[(index + 1)..<end])
        return previous == "def" || previous == "class"
    }

    private func endsWithOddBackslashes(_ characters: [Character], upTo end: Int) -> Bool {
        var count = 0
        var index = end - 1
        while index >= 0, characters[index] == "\\" {
            count += 1
            index -= 1
        }
        return count % 2 == 1
    }

    // MARK: Vocabulary

    /// Python 3.12 keywords, including soft keywords (`match`, `case`, `type`).
    static let keywords: Set<String> = [
        "False", "None", "True", "and", "as", "assert", "async", "await",
        "break", "class", "continue", "def", "del", "elif", "else", "except",
        "finally", "for", "from", "global", "if", "import", "in", "is",
        "lambda", "nonlocal", "not", "or", "pass", "raise", "return", "try",
        "while", "with", "yield", "match", "case", "type",
    ]

    /// The builtins worth distinguishing — the ones that appear constantly and
    /// whose misspelling is worth noticing at a glance.
    static let builtins: Set<String> = [
        "abs", "all", "any", "bool", "bytes", "callable", "chr", "dict", "dir",
        "divmod", "enumerate", "filter", "float", "format", "frozenset",
        "getattr", "hasattr", "hash", "id", "input", "int", "isinstance",
        "issubclass", "iter", "len", "list", "map", "max", "min", "next",
        "object", "open", "ord", "pow", "print", "range", "repr", "reversed",
        "round", "set", "setattr", "slice", "sorted", "str", "sum", "super",
        "tuple", "type", "vars", "zip", "self", "cls",
    ]
}

// MARK: - Scope vocabulary

extension ScopeName {
    public static let keyword = ScopeName("keyword")
    public static let string = ScopeName("string")
    public static let comment = ScopeName("comment")
    public static let number = ScopeName("number")
    public static let builtin = ScopeName("builtin")
    public static let definitionName = ScopeName("definitionName")
}
