import Foundation

/// What the Tab key means in a code file: a fixed number of spaces per level.
///
/// PEP 8 is unambiguous for Python — "spaces are the preferred indentation
/// method", four per level — and Python 3 refuses to mix the two, raising
/// `TabError` on a file that indents with both. So a literal tab is not a style
/// preference here; it is a defect the language will reject.
///
/// This is the same call already made for smart quotes and em dashes in the
/// editor: the keystroke that is helpful when writing English produces
/// something invalid when writing code, so the editor produces the correct
/// thing instead. The file only ever receives spaces, which is why nothing
/// downstream needs to warn, lint, or repair — there is no inconsistent state
/// to report.
///
/// A value rather than a set of constants, so each language profile can carry
/// its own. Pure and standalone so the rules are testable without a window, a
/// text view, or a run loop.
public struct IndentationPolicy: Sendable, Equatable {

    /// Spaces per indent level.
    public let width: Int

    public init(width: Int) {
        self.width = width
    }

    /// Four spaces per level — PEP 8's "4 spaces per indentation level".
    public static let fourSpaces = IndentationPolicy(width: 4)

    /// The literal one-level indent.
    public var unit: String { String(repeating: " ", count: width) }

    /// The spaces a Tab press inserts when the caret sits at `column`.
    ///
    /// Tab advances to the next multiple of ``width`` rather than always
    /// inserting four, so pressing it mid-line lands on the indent grid instead
    /// of drifting off it — from column 6, that is 2 spaces, not 4. A caret
    /// already on a stop moves a full level.
    public func spacesForTab(atColumn column: Int) -> String {
        let distance = width - (max(0, column) % width)
        return String(repeating: " ", count: distance)
    }

    /// How many leading spaces `line` has, counting a literal tab as a full
    /// level so a file that already contains tabs still dedents sensibly.
    public func indentWidth(of line: Substring) -> Int {
        var total = 0
        for character in line {
            if character == " " {
                total += 1
            } else if character == "\t" {
                total += width - (total % width)
            } else {
                break
            }
        }
        return total
    }

    /// The number of leading whitespace *characters* in `line` — what a dedent
    /// has to remove, which differs from ``indentWidth(of:)`` when tabs are
    /// present.
    public func leadingWhitespaceCount(of line: Substring) -> Int {
        line.prefix { $0 == " " || $0 == "\t" }.count
    }

    /// Dedent one level: the new leading whitespace for `line`, or `nil` when
    /// the line has no indentation to remove and Shift-Tab should do nothing.
    ///
    /// Snaps to the indent grid rather than always removing four, so a line
    /// sitting at an odd column (6) lands on the stop below it (4), not at 2.
    public func dedented(_ line: Substring) -> String? {
        let current = indentWidth(of: line)
        guard current > 0 else { return nil }
        let remainder = current % width
        let target = remainder == 0 ? current - width : current - remainder
        return String(repeating: " ", count: max(0, target))
    }
}

/// Python's policy under its historical name, so existing callers and tests
/// keep reading the same way.
public enum PythonIndentation {
    public static let policy = IndentationPolicy.fourSpaces
    public static var width: Int { policy.width }
    public static var unit: String { policy.unit }
    public static func spacesForTab(atColumn column: Int) -> String {
        policy.spacesForTab(atColumn: column)
    }
    public static func indentWidth(of line: Substring) -> Int { policy.indentWidth(of: line) }
    public static func leadingWhitespaceCount(of line: Substring) -> Int {
        policy.leadingWhitespaceCount(of: line)
    }
    public static func dedented(_ line: Substring) -> String? { policy.dedented(line) }
}
