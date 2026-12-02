import Foundation

/// Colors PHP source, one line at a time.
///
/// **Scope.** Open and close tags, `$variables`, keywords, common builtins,
/// numbers, operators, comments (`//`, `#`, `/* */`) and strings (single,
/// double, backtick, heredoc, nowdoc). Strings are opaque: `"{$user->name}"` is
/// one string literal, for the reason `PythonLexer` gives about f-strings —
/// interpolation nests, and treating it as opaque is never wrong, only
/// incomplete.
///
/// **Variables get their own scope.** The `$` sigil makes a variable lexically
/// certain, which no other identifier is, and the learner this serves comes
/// from Python, where names carry no sigil. A forgotten `$` turns `$total` into
/// a bare constant lookup; giving variables a color of their own makes that
/// slip visible while typing, before any run.
///
/// **Code first.** A document starts in PHP mode, not inline HTML. Typing
/// practice and the sidecar's parser (`language_php_only`) both treat a
/// snippet without `<?php` as code; a lexer that started in HTML would leave
/// every such snippet uncolored. `?>` still switches to HTML until the next
/// `<?php`.
///
/// Lexical only, like `PythonLexer`: no braces, no block structure.
///
/// **Hack.** The `.hack` dialect (`HackLexer`) is the same lexer with Hack's
/// open tag `<?hh` and its extra keywords and types (`vec`, `dict`, `shape`,
/// `inout`, `await`, `arraykey`, …). Hack is taught inside the PHP language,
/// so a Hack atom gets it from `LanguageProfile.editing(graderType:)`.
public struct PhpLexer: LineLexer {

    /// Which language's words the lexer knows.
    public enum Dialect: Sendable {
        case php
        case hack
    }

    public let dialect: Dialect

    public init() { self.dialect = .php }

    public init(dialect: Dialect) { self.dialect = dialect }

    /// What carries from the end of one line into the next. Every construct
    /// that can span lines in PHP is here; everything else is line-local.
    public struct LineState: Equatable, Sendable {
        /// After `?>`: plain text until the next `<?php`.
        public var inHtml: Bool
        /// Inside `/* … */` opened on an earlier line.
        public var inBlockComment: Bool
        /// Inside a quoted string opened on an earlier line: PHP strings run
        /// across newlines, so the closing quote may be lines away.
        public var openQuote: Character?
        /// Inside a heredoc or nowdoc, and the label that closes it.
        public var heredocLabel: String?

        public static let start = LineState()

        public init(
            inHtml: Bool = false,
            inBlockComment: Bool = false,
            openQuote: Character? = nil,
            heredocLabel: String? = nil
        ) {
            self.inHtml = inHtml
            self.inBlockComment = inBlockComment
            self.openQuote = openQuote
            self.heredocLabel = heredocLabel
        }
    }

    public static var initialState: LineState { .start }

    public func tokenize(
        line: String,
        startingFrom state: LineState
    ) -> (tokens: [LexedToken], next: LineState) {
        var tokens: [LexedToken] = []
        let characters = Array(line)
        var state = state
        var index = 0

        // Constructs left open on an earlier line resume first.
        if let label = state.heredocLabel {
            guard let end = heredocCloser(characters, label: label) else {
                if !characters.isEmpty {
                    tokens.append(LexedToken(range: 0..<characters.count, scope: .string))
                }
                return (tokens, state)
            }
            tokens.append(LexedToken(range: 0..<end, scope: .string))
            state.heredocLabel = nil
            index = end
        } else if let quote = state.openQuote {
            let (end, closed) = scanQuoted(characters, from: 0, quote: quote)
            if end > 0 { tokens.append(LexedToken(range: 0..<end, scope: .string)) }
            guard closed else { return (tokens, state) }
            state.openQuote = nil
            index = end
        } else if state.inBlockComment {
            let (end, closed) = scanBlockComment(characters, from: 0)
            if end > 0 { tokens.append(LexedToken(range: 0..<end, scope: .comment)) }
            guard closed else { return (tokens, state) }
            state.inBlockComment = false
            index = end
        }

        while index < characters.count {
            if state.inHtml {
                guard let open = openTag(characters, from: index) else { break }
                tokens.append(LexedToken(range: open, scope: .tag))
                state.inHtml = false
                index = open.upperBound
                continue
            }

            let character = characters[index]

            if character == "?", peek(characters, index + 1) == ">" {
                tokens.append(LexedToken(range: index..<(index + 2), scope: .tag))
                state.inHtml = true
                index += 2
                continue
            }

            if character == "<", peek(characters, index + 1) == "?",
               let open = openTag(characters, from: index), open.lowerBound == index {
                tokens.append(LexedToken(range: open, scope: .tag))
                index = open.upperBound
                continue
            }

            // `#[` opens an attribute (PHP 8), not a comment.
            if character == "#", peek(characters, index + 1) != "[" {
                let end = lineCommentEnd(characters, from: index)
                tokens.append(LexedToken(range: index..<end, scope: .comment))
                index = end
                continue
            }

            if character == "/", peek(characters, index + 1) == "/" {
                let end = lineCommentEnd(characters, from: index)
                tokens.append(LexedToken(range: index..<end, scope: .comment))
                index = end
                continue
            }

            if character == "/", peek(characters, index + 1) == "*" {
                let (end, closed) = scanBlockComment(characters, from: index + 2)
                tokens.append(LexedToken(range: index..<end, scope: .comment))
                if !closed {
                    state.inBlockComment = true
                    return (tokens, state)
                }
                index = end
                continue
            }

            if character == "<", let label = heredocOpener(characters, from: index) {
                tokens.append(LexedToken(range: index..<characters.count, scope: .string))
                state.heredocLabel = label
                return (tokens, state)
            }

            if character == "'" || character == "\"" || character == "`" {
                let (end, closed) = scanQuoted(characters, from: index + 1, quote: character)
                tokens.append(LexedToken(range: index..<end, scope: .string))
                if !closed {
                    state.openQuote = character
                    return (tokens, state)
                }
                index = end
                continue
            }

            if character == "$" {
                var end = index
                while end < characters.count, characters[end] == "$" { end += 1 }
                if end < characters.count, isIdentifierStart(characters[end]) {
                    end = scanIdentifier(characters, from: end)
                    tokens.append(LexedToken(range: index..<end, scope: .variable))
                    index = end
                } else {
                    index += 1
                }
                continue
            }

            if character.isNumber
                || (character == "." && peek(characters, index + 1)?.isNumber == true
                    && !(index > 0 && isIdentifierPart(characters[index - 1]))) {
                let end = scanNumber(characters, from: index)
                tokens.append(LexedToken(range: index..<end, scope: .number))
                index = end
                continue
            }

            if isIdentifierStart(character) {
                let end = scanIdentifier(characters, from: index)
                let word = String(characters[index..<end])
                if let scope = scopeForWord(word, characters: characters, start: index) {
                    tokens.append(LexedToken(range: index..<end, scope: scope))
                }
                index = end
                continue
            }

            if let length = operatorLength(characters, at: index) {
                tokens.append(LexedToken(range: index..<(index + length), scope: .operator))
                index += length
                continue
            }

            index += 1
        }

        return (tokens, state)
    }

    /// Tokenize a whole document, carrying state line to line, returning the
    /// state after each line.
    public func tokenizeDocument(
        _ text: String
    ) -> (lines: [[LexedToken]], states: [LineState]) {
        var allTokens: [[LexedToken]] = []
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

    private func peek(_ characters: [Character], _ index: Int) -> Character? {
        index < characters.count ? characters[index] : nil
    }

    private func matches(_ characters: [Character], at index: Int, _ text: String) -> Bool {
        let wanted = Array(text)
        guard index + wanted.count <= characters.count else { return false }
        return Array(characters[index..<(index + wanted.count)]) == wanted
    }

    /// The next `<?php` or `<?=` (or, in Hack, `<?hh`) at or after `start`.
    private func openTag(_ characters: [Character], from start: Int) -> Range<Int>? {
        var index = start
        while index + 1 < characters.count {
            if characters[index] == "<", characters[index + 1] == "?" {
                if index + 5 <= characters.count,
                   String(characters[(index + 2)..<(index + 5)]).lowercased() == "php" {
                    return index..<(index + 5)
                }
                if dialect == .hack, index + 4 <= characters.count,
                   String(characters[(index + 2)..<(index + 4)]) == "hh" {
                    return index..<(index + 4)
                }
                if peek(characters, index + 2) == "=" { return index..<(index + 3) }
            }
            index += 1
        }
        return nil
    }

    /// A line comment runs to the end of the line, or to a `?>`, which closes
    /// PHP mode even inside a `//` comment.
    private func lineCommentEnd(_ characters: [Character], from start: Int) -> Int {
        var index = start
        while index < characters.count {
            if characters[index] == "?", peek(characters, index + 1) == ">" { return index }
            index += 1
        }
        return characters.count
    }

    private func scanBlockComment(_ characters: [Character], from start: Int) -> (end: Int, closed: Bool) {
        var index = start
        while index + 1 < characters.count {
            if characters[index] == "*", characters[index + 1] == "/" { return (index + 2, true) }
            index += 1
        }
        return (characters.count, false)
    }

    /// Scan a quoted string body from `start` (just past the opening quote, or
    /// the start of a continuation line). A backslash escapes the next
    /// character in every PHP string form, `\'` included.
    private func scanQuoted(_ characters: [Character], from start: Int, quote: Character) -> (end: Int, closed: Bool) {
        var index = start
        while index < characters.count {
            if characters[index] == "\\" {
                index += 2
                continue
            }
            if characters[index] == quote { return (index + 1, true) }
            index += 1
        }
        return (characters.count, false)
    }

    /// The label of a heredoc (`<<<EOT`, `<<<"EOT"`) or nowdoc (`<<<'EOT'`)
    /// opened at `start`. The opener must end its line, as PHP requires; any
    /// other `<<<` is not one.
    private func heredocOpener(_ characters: [Character], from start: Int) -> String? {
        guard matches(characters, at: start, "<<<") else { return nil }
        var index = start + 3
        while index < characters.count, characters[index] == " " || characters[index] == "\t" {
            index += 1
        }
        var quote: Character?
        if let next = peek(characters, index), next == "'" || next == "\"" {
            quote = next
            index += 1
        }
        guard index < characters.count, isIdentifierStart(characters[index]) else { return nil }
        let end = scanIdentifier(characters, from: index)
        let label = String(characters[index..<end])
        index = end
        if let quote {
            guard peek(characters, index) == quote else { return nil }
            index += 1
        }
        let rest = characters[index...]
        guard rest.allSatisfy({ $0 == " " || $0 == "\t" || $0 == "\r" }) else { return nil }
        return label
    }

    /// Where the heredoc closes on this line, or `nil`. Since PHP 7.3 the
    /// closing label may be indented and followed by `;`, `,` or `)`; it only
    /// has to stand alone as a word.
    private func heredocCloser(_ characters: [Character], label: String) -> Int? {
        var index = 0
        while index < characters.count, characters[index] == " " || characters[index] == "\t" {
            index += 1
        }
        guard matches(characters, at: index, label) else { return nil }
        let end = index + label.count
        if let next = peek(characters, end), isIdentifierPart(next) { return nil }
        return end
    }

    private func scanNumber(_ characters: [Character], from start: Int) -> Int {
        var index = start
        while index < characters.count {
            let character = characters[index]
            if character.isHexDigit || character == "_" || character == "."
                || character == "x" || character == "X"
                || character == "b" || character == "B"
                || character == "o" || character == "O" {
                index += 1
                continue
            }
            if (character == "+" || character == "-"), index > start,
               characters[index - 1] == "e" || characters[index - 1] == "E" {
                index += 1
                continue
            }
            break
        }
        return index
    }

    private func isIdentifierStart(_ character: Character) -> Bool {
        character.isLetter || character == "_"
    }

    private func isIdentifierPart(_ character: Character) -> Bool {
        character.isLetter || character.isNumber || character == "_"
    }

    private func scanIdentifier(_ characters: [Character], from start: Int) -> Int {
        var index = start
        while index < characters.count, isIdentifierPart(characters[index]) { index += 1 }
        return index
    }

    /// Which scope a word gets, or `nil` for a plain identifier. PHP keywords
    /// and function names are case-insensitive, so `TRUE` and `Count` match.
    private func scopeForWord(_ word: String, characters: [Character], start: Int) -> ScopeName? {
        // A name after `->`, `?->` or `::` is a member, whatever it spells:
        // `$list->count` is a property, not the builtin.
        if isMemberName(characters: characters, start: start) { return nil }
        let lowered = word.lowercased()
        if Self.keywords.contains(lowered) { return .keyword }
        if dialect == .hack, Self.hackKeywords.contains(lowered) { return .keyword }
        if Self.builtins.contains(lowered) { return .builtin }
        if dialect == .hack, Self.hackBuiltins.contains(lowered) { return .builtin }
        if isDefinitionName(characters: characters, start: start) { return .definitionName }
        return nil
    }

    private func isMemberName(characters: [Character], start: Int) -> Bool {
        var index = start - 1
        while index >= 0, characters[index] == " " { index -= 1 }
        guard index >= 1 else { return false }
        return (characters[index] == ">" && characters[index - 1] == "-")
            || (characters[index] == ":" && characters[index - 1] == ":")
    }

    private func isDefinitionName(characters: [Character], start: Int) -> Bool {
        var index = start - 1
        while index >= 0, characters[index] == " " || characters[index] == "&" { index -= 1 }
        guard index >= 0 else { return false }
        let end = index + 1
        while index >= 0, characters[index].isLetter { index -= 1 }
        let previous = String(characters[(index + 1)..<end]).lowercased()
        return Self.definers.contains(previous)
    }

    /// The operator starting at `index`, longest first, so `===` is never read
    /// as `==` then `=`.
    private func operatorLength(_ characters: [Character], at index: Int) -> Int? {
        for candidate in Self.operators where matches(characters, at: index, candidate) {
            return candidate.count
        }
        return nil
    }

    // MARK: Vocabulary

    /// PHP 8.x reserved words, the soft keyword `enum`, the literals and
    /// `self`/`parent`, lowercased (PHP matches them case-insensitively).
    static let keywords: Set<String> = [
        "abstract", "and", "array", "as", "break", "callable", "case", "catch",
        "class", "clone", "const", "continue", "declare", "default", "die", "do",
        "echo", "else", "elseif", "empty", "enddeclare", "endfor", "endforeach",
        "endif", "endswitch", "endwhile", "enum", "eval", "exit", "extends",
        "final", "finally", "fn", "for", "foreach", "function", "global", "goto",
        "if", "implements", "include", "include_once", "instanceof", "insteadof",
        "interface", "isset", "list", "match", "namespace", "new", "or", "print",
        "private", "protected", "public", "readonly", "require", "require_once",
        "return", "static", "switch", "throw", "trait", "try", "unset", "use",
        "var", "while", "xor", "yield", "true", "false", "null", "self", "parent",
    ]

    /// Scalar and special types, and the functions a P0–P12 learner meets
    /// constantly: worth a glance-level distinction from their own names.
    static let builtins: Set<String> = [
        "int", "float", "string", "bool", "void", "mixed", "never", "iterable",
        "object",
        "strlen", "count", "var_dump", "print_r", "var_export", "printf", "sprintf",
        "implode", "explode", "str_contains", "str_starts_with", "str_ends_with",
        "str_replace", "str_repeat", "substr", "strtolower", "strtoupper", "trim",
        "ucfirst", "strpos", "array_map", "array_filter", "array_reduce",
        "array_keys", "array_values", "array_merge", "array_key_exists",
        "array_push", "array_pop", "array_slice", "array_sum", "in_array",
        "sort", "usort", "ksort", "range", "max", "min", "abs", "round",
        "intdiv", "is_int", "is_string", "is_array", "is_null", "is_bool",
        "is_float", "intval", "strval", "json_encode", "json_decode",
    ]

    /// Hack's words beyond PHP's (docs.hhvm.com, HHVM 6.33): only in `.hack`,
    /// so a PHP function named `shape` stays a plain name.
    static let hackKeywords: Set<String> = [
        "async", "await", "concurrent", "inout", "invariant", "is", "nameof",
        "newtype", "shape", "type", "upcast",
    ]

    /// Hack's types and collection literals.
    static let hackBuiltins: Set<String> = [
        "arraykey", "awaitable", "dict", "dynamic", "keyset", "nonnull",
        "noreturn", "nothing", "num", "this", "tuple", "vec",
    ]

    /// Words whose next name is the thing being defined.
    static let definers: Set<String> = ["function", "class", "interface", "trait", "enum"]

    /// Longest first: the scan takes the first match.
    static let operators: [String] = [
        "<=>", "**=", "...", "<<=", ">>=", "===", "!==", "??=", "?->",
        "->", "=>", "::", "==", "!=", "<>", "<=", ">=", "&&", "||", "??",
        "++", "--", "+=", "-=", "*=", "/=", ".=", "%=", "&=", "|=", "^=",
        "**", "<<", ">>",
        "+", "-", "*", "/", "%", "=", "<", ">", "!", ".", "&", "|", "^", "~",
        "?", ":", "@",
    ]
}

// MARK: - Scope vocabulary

extension ScopeName {
    /// A `$name`: PHP's sigil makes it lexically certain.
    public static let variable = ScopeName("variable")
    public static let `operator` = ScopeName("operator")
    /// `<?php`, `<?=`, `?>`, and Hack's `<?hh`.
    public static let tag = ScopeName("tag")
}

/// PHP highlighting with the same incremental cache Python uses.
public typealias PhpTokenProvider = LineTokenProvider<PhpLexer>

/// The Hack dialect of `PhpLexer`, as a lexer type the token cache can build.
public struct HackLexer: LineLexer {
    private let php = PhpLexer(dialect: .hack)

    public init() {}

    public static var initialState: PhpLexer.LineState { PhpLexer.initialState }

    public func tokenize(
        line: String,
        startingFrom state: PhpLexer.LineState
    ) -> (tokens: [LexedToken], next: PhpLexer.LineState) {
        php.tokenize(line: line, startingFrom: state)
    }
}

/// Hack highlighting, for an atom that hhvm grades.
public typealias HackTokenProvider = LineTokenProvider<HackLexer>
