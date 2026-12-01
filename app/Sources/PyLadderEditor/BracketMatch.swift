import Foundation

/// Finds the bracket that pairs with the one beside the caret.
///
/// A long constructor call — `BinOp("+", Const(3), BinOp("*", Const(4), Const(2)))`
/// — is read by counting parentheses by eye, and miscounting is how a line ends
/// up one bracket short. Showing the partner of whichever bracket the caret
/// touches replaces the counting.
///
/// Pure, and offsets-only: it never sees a text view, so the scanning can be
/// tested without a window and the drawing stays somewhere else.
///
/// Brackets inside strings and comments are not brackets — `print("(")` opens
/// nothing — so the caller passes the ranges the lexer has already identified as
/// literal text and this skips them. That is why this takes `ignoring:` rather
/// than re-scanning for quotes itself: the editor already knows where the
/// strings are.
public enum BracketMatch {

    /// Offsets are UTF-16 units, because that is what text attributes are
    /// applied in. Brackets are ASCII, so comparing code units is exact — and
    /// converting to `Character` first would be wrong, since an emoji is two
    /// units and one Character, which would slide every later offset.
    private typealias Unit = UInt16

    private static let pairs: [Unit: Unit] = [
        unit("("): unit(")"), unit("["): unit("]"), unit("{"): unit("}"),
    ]
    private static let closers: [Unit: Unit] = [
        unit(")"): unit("("), unit("]"): unit("["), unit("}"): unit("{"),
    ]

    private static func unit(_ character: Unicode.Scalar) -> Unit {
        UInt16(character.value)
    }

    /// The two offsets to highlight for a caret at `caret`, or `nil` when the
    /// caret is not beside a bracket or its partner is missing.
    ///
    /// Both sides of the caret are considered, the character *before* it first:
    /// having just typed `)`, the caret sits after it and that is the bracket
    /// the user is asking about.
    public static func pair(
        caret: Int,
        in text: String,
        ignoring: [NSRange] = []
    ) -> (open: Int, close: Int)? {
        let units = Array(text.utf16)
        let skip = IgnoredOffsets(ranges: ignoring)

        for offset in [caret - 1, caret] {
            guard offset >= 0, offset < units.count, !skip.contains(offset) else {
                continue
            }
            let bracket = units[offset]
            if pairs[bracket] != nil,
               let partner = scan(from: offset, forward: true, in: units, skip: skip) {
                return (open: offset, close: partner)
            }
            if closers[bracket] != nil,
               let partner = scan(from: offset, forward: false, in: units, skip: skip) {
                return (open: partner, close: offset)
            }
        }
        return nil
    }

    /// Walk outward from a bracket, keeping a stack, until it is closed.
    ///
    /// A stack rather than a counter, because every kind of bracket crossed on
    /// the way has to close before this one does. Counting only same-kind
    /// brackets would report a match for `f([1, 2)` — the `)` would find the
    /// `(` and skip straight past an unclosed `[` — and Python rejects that
    /// line. Reporting a confident pair for code that will not compile is worse
    /// than reporting nothing, since the mark is what the reader is trusting
    /// instead of counting.
    private static func scan(
        from start: Int,
        forward: Bool,
        in units: [Unit],
        skip: IgnoredOffsets
    ) -> Int? {
        // Scanning backwards the roles swap, so "opening" means whichever
        // direction we are travelling in deepens the nesting: `(` going
        // forward, `)` going back. `opens[unit]` is the bracket that would
        // close it again.
        let opens = forward ? pairs : closers

        var stack: [Unit] = []
        var offset = start
        while offset >= 0 && offset < units.count {
            if !skip.contains(offset) {
                let unit = units[offset]
                if let wanted = opens[unit] {
                    stack.append(wanted)
                } else if let wanted = stack.last, isBracket(unit) {
                    // The innermost open bracket must close before any outer
                    // one does. Anything else means the text is unbalanced, and
                    // there is no honest partner to point at.
                    guard unit == wanted else { return nil }
                    stack.removeLast()
                    if stack.isEmpty { return offset }
                }
            }
            offset += forward ? 1 : -1
        }
        return nil
    }

    private static func isBracket(_ unit: Unit) -> Bool {
        pairs[unit] != nil || closers[unit] != nil
    }
}

/// The offsets covered by ranges the scan must not read.
///
/// A set rather than a linear search per character: a file's string and comment
/// ranges are asked about once per character scanned, and the scan can cross the
/// whole document when a bracket is unmatched.
private struct IgnoredOffsets {
    private let offsets: Set<Int>

    init(ranges: [NSRange]) {
        var all: Set<Int> = []
        for range in ranges {
            all.formUnion(range.location..<NSMaxRange(range))
        }
        offsets = all
    }

    func contains(_ offset: Int) -> Bool { offsets.contains(offset) }
}
