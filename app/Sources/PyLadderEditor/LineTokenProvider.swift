import Foundation

/// A lexer that colors one line at a time and carries a small state into the
/// next, which is all ``LineTokenProvider`` needs to re-lex incrementally.
public protocol LineLexer: Sendable {
    associatedtype LineState: Equatable & Sendable
    /// The state the first line of a document starts in.
    static var initialState: LineState { get }
    init()
    func tokenize(line: String, startingFrom state: LineState) -> (tokens: [LexedToken], next: LineState)
}

/// A colored span, as Character offsets **within the line**.
public struct LexedToken: Equatable, Sendable {
    public let range: Range<Int>
    public let scope: ScopeName

    public init(range: Range<Int>, scope: ScopeName) {
        self.range = range
        self.scope = scope
    }
}

/// Python highlighting, under the name it had before PHP.
public typealias PythonTokenProvider = LineTokenProvider<PythonLexer>

/// Supplies a line lexer's highlighting to the editor, re-lexing only what changed.
///
/// The naive approach — re-tokenize the whole document on every keystroke — is
/// what the seam originally invited, and it does not survive a real file: a
/// 3000-line module would be fully re-lexed and fully repainted on each
/// character typed, on the main thread, inside `textDidChange`.
///
/// So this caches the lexer's carried state after every line. An edit invalidates
/// from its line onward, and the next pass re-lexes until the carried state
/// matches what it was before — at which point nothing below can have changed,
/// and the pass stops. Typing inside a function re-lexes one line; opening a
/// docstring correctly re-lexes the rest of the file, because there the rest of
/// the file genuinely did change meaning.
public final class LineTokenProvider<Lexer: LineLexer>: TokenProvider, @unchecked Sendable {
    private let lexer = Lexer()

    /// Guards the cache. Token requests arrive on the main thread today, but a
    /// provider is a `Sendable` seam and must not corrupt itself if that changes.
    private let lock = NSLock()

    /// The carried state after each line, and that line's tokens. Parallel
    /// arrays indexed by line number; empty when nothing has been lexed yet.
    private var lineStates: [Lexer.LineState] = []
    private var lineTokens: [[LexedToken]] = []
    /// The text the cache describes, so a mismatched call re-lexes rather than
    /// returning tokens for a document that no longer exists.
    private var cachedText: String = ""
    /// First line whose tokens are known stale. `nil` = the cache is current.
    private var invalidatedLine: Int?

    /// How many lines the last refresh actually re-lexed.
    ///
    /// Exposed so the early-stop can be asserted by counting work rather than
    /// by timing it: a test that compares two sub-millisecond wall clocks is a
    /// test that fails randomly under parallel load, which is worse than no
    /// test at all.
    public private(set) var linesLexedInLastRefresh = 0

    public init() {}

    /// Widen a viewport range by an overscan margin and clamp it into the
    /// document.
    ///
    /// Both ends are clamped, not just the upper one. The viewport lags the
    /// text: measured, replacing a 48,779-character document with a
    /// 6-character one leaves the layout controller still reporting an end
    /// offset of 357. Clamping only the upper bound keeps `addAttributes` safe
    /// but lets the lower bound sit past the end, producing a valid-looking
    /// empty range at an impossible location — at which point highlighting
    /// silently stops rather than crashing, which is harder to notice and no
    /// less wrong.
    ///
    /// Lives here, pure and static, so the arithmetic is testable without a
    /// window.
    public static func clampedRange(
        start: Int,
        end: Int,
        total: Int,
        overscan: Int
    ) -> NSRange {
        let lower = min(max(0, start - overscan), max(0, total))
        let upper = min(max(0, total), max(end + overscan, lower))
        return NSRange(location: lower, length: max(0, upper - lower))
    }

    /// Tell the provider text changed, so the next request re-lexes from there.
    ///
    /// Takes a character offset because that is what the text system reports;
    /// the line is derived here rather than making every caller count newlines.
    public func invalidate(from characterOffset: Int, in text: String) {
        lock.lock()
        defer { lock.unlock() }

        let line = lineNumber(forCharacterOffset: characterOffset, in: text)
        invalidatedLine = min(invalidatedLine ?? line, line)
    }

    /// Everything must be re-lexed — a new document, or a change we cannot
    /// locate.
    public func invalidateAll() {
        lock.lock()
        defer { lock.unlock() }
        invalidatedLine = 0
    }

    /// Tokens for a range of the document, as absolute character offsets.
    ///
    /// Callers should pass the **visible** range: highlighting a line nobody is
    /// looking at costs the same as one they are, and there are far more of them.
    public func tokens(in text: String, range: NSRange) -> [(NSRange, ScopeName)] {
        lock.lock()
        defer { lock.unlock() }

        refreshCache(for: text)

        let lines = text.components(separatedBy: "\n")
        var result: [(NSRange, ScopeName)] = []
        var lineStart = 0

        for (index, line) in lines.enumerated() {
            let lineLength = line.utf16.count
            let lineRange = NSRange(location: lineStart, length: lineLength)

            // Skip lines entirely outside the requested range. `+ 1` accounts
            // for the newline that separates them.
            if NSIntersectionRange(lineRange, range).length > 0
                || NSLocationInRange(lineRange.location, range) {
                if index < lineTokens.count {
                    for token in lineTokens[index] {
                        // Lexer offsets are Character-based within the line;
                        // attributes need UTF-16 offsets into the document, and
                        // the two differ the moment an emoji or accent appears.
                        guard let utf16Range = utf16Range(
                            of: token.range, in: line, lineStart: lineStart
                        ) else { continue }
                        result.append((utf16Range, token.scope))
                    }
                }
            }

            lineStart += lineLength + 1
            if lineStart > NSMaxRange(range) { break }
        }
        return result
    }

    // MARK: Cache

    /// Bring the cache up to date, doing the least work that is correct.
    private func refreshCache(for text: String) {
        let lines = text.components(separatedBy: "\n")

        // A wholly different document, or a first run: everything is stale.
        let structureChanged = lines.count != lineStates.count
        if cachedText.isEmpty || structureChanged {
            invalidatedLine = min(invalidatedLine ?? 0, 0)
        } else if invalidatedLine == nil && text == cachedText {
            return   // Nothing changed; the cache stands.
        }

        let start = min(invalidatedLine ?? 0, max(lines.count - 1, 0))
        let previousStates = lineStates
        let previousLines = structureChanged
            ? []
            : cachedText.components(separatedBy: "\n")

        // The last line whose text actually differs. Re-lexing may not stop
        // before this, however early the carried state happens to converge.
        //
        // This is the subtlety that a property test against a fresh lex caught.
        // An invalidation reports where an edit *began*, which can be well above
        // the line that changed, and the lines in between are often blank — they
        // end in exactly the state they ended in before. Converging on state
        // alone therefore stopped at the first blank line and left the genuinely
        // edited line below still holding its stale tokens: `0` edited to `42`
        // kept a one-character number token.
        let lastChangedLine: Int? = structureChanged
            ? lines.count - 1
            : (start..<lines.count).last { index in
                index >= previousLines.count || previousLines[index] != lines[index]
            }

        if structureChanged {
            lineStates = Array(repeating: Lexer.initialState, count: lines.count)
            lineTokens = Array(repeating: [], count: lines.count)
        }

        var state: Lexer.LineState = start > 0 && start - 1 < previousStates.count
            ? previousStates[start - 1]
            : Lexer.initialState

        linesLexedInLastRefresh = 0

        for index in start..<lines.count {
            let (tokens, next) = lexer.tokenize(line: lines[index], startingFrom: state)
            lineTokens[index] = tokens
            linesLexedInLastRefresh += 1
            let previous = index < previousStates.count ? previousStates[index] : nil
            lineStates[index] = next
            state = next

            // Past every changed line, and ending in the state it ended in
            // before: nothing below can have changed meaning, so stop.
            let pastAllEdits = lastChangedLine.map { index >= $0 } ?? true
            if !structureChanged, pastAllEdits, let previous, next == previous {
                break
            }
        }

        cachedText = text
        invalidatedLine = nil
    }

    // MARK: Offsets

    private func lineNumber(forCharacterOffset offset: Int, in text: String) -> Int {
        guard offset > 0 else { return 0 }
        let utf16 = Array(text.utf16)
        let bounded = min(offset, utf16.count)
        var line = 0
        let newline = UInt16(UInt8(ascii: "\n"))
        for index in 0..<bounded where utf16[index] == newline {
            line += 1
        }
        return line
    }

    /// Convert a Character-based range within a line to a UTF-16 range within
    /// the document.
    ///
    /// The two coincide for ASCII and diverge for anything else — an emoji is
    /// one Character and two UTF-16 units — and applying a Character offset as
    /// a text attribute range would color the wrong span or trap.
    private func utf16Range(
        of characterRange: Range<Int>,
        in line: String,
        lineStart: Int
    ) -> NSRange? {
        let characters = Array(line)
        guard characterRange.lowerBound >= 0,
              characterRange.upperBound <= characters.count else { return nil }

        let prefix = String(characters[0..<characterRange.lowerBound])
        let body = String(characters[characterRange])
        return NSRange(
            location: lineStart + prefix.utf16.count,
            length: body.utf16.count
        )
    }
}
