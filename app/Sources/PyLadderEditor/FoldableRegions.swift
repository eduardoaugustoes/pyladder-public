import Foundation

/// A run of lines that can be collapsed to one.
///
/// Folding here is **purely visual**. The text is never altered, never removed,
/// and never re-indexed: a fold changes what is drawn and nothing else. That is
/// the property everything below is built to protect, because the alternative —
/// hiding characters by editing the buffer — means every offset after the fold
/// is wrong, and the next keystroke lands somewhere the user did not click.
public struct FoldableRegion: Equatable, Sendable, Identifiable {
    public var id: Int { startLine }

    /// The line showing the summary when collapsed. Always visible.
    public let startLine: Int
    /// The last line hidden by the fold, inclusive.
    public let endLine: Int
    public let kind: Kind

    public enum Kind: Equatable, Sendable {
        /// A `"""…"""` block. The common case, and the one worth folding: a
        /// long docstring pushes the code it documents off the screen.
        case docstring
        /// Consecutive `#` comments (PHP: `//` and `#`), or a PHP `/* … */`
        /// block.
        case commentBlock
    }

    public init(startLine: Int, endLine: Int, kind: Kind) {
        self.startLine = startLine
        self.endLine = endLine
        self.kind = kind
    }

    /// How many lines disappear when this is collapsed.
    public var hiddenLineCount: Int { endLine - startLine }

    public func contains(line: Int) -> Bool {
        line > startLine && line <= endLine
    }
}

/// Finds the regions of a source file worth collapsing.
///
/// Built from the lexer's own per-line state rather than a second parse: the
/// lexer already knows which lines sit inside a triple-quoted string, so a
/// docstring's extent is data that exists rather than something to re-derive.
/// `FoldableRegionFinder()` reads Python; ``php`` reads PHP.
public struct FoldableRegionFinder: Sendable {
    private enum Grammar: Sendable { case python, php }
    /// Regions shorter than this are not offered. Collapsing two lines into one
    /// summary line saves nothing and puts a control next to every short
    /// comment in the file.
    public static let minimumFoldableLines = 3

    private let lexer = PythonLexer()
    private let grammar: Grammar

    public init() { grammar = .python }

    private init(grammar: Grammar) { self.grammar = grammar }

    /// PHP: runs of `//` / `#` comment lines, and `/* … */` blocks.
    public static let php = FoldableRegionFinder(grammar: .php)

    /// Every foldable region in a document, grouped by kind.
    public func regions(in text: String) -> [FoldableRegion] {
        let lines = text.components(separatedBy: "\n")
        if grammar == .php { return phpRegions(lines: lines, text: text) }
        let (_, states) = lexer.tokenizeDocument(text)

        return docstringRegions(lines: lines, states: states)
            + commentRegions(lines: lines, states: states)
    }

    /// PHP folds: a `/* … */` spanning enough lines, then runs of whole-line
    /// `//` or `#` comments. A line that starts inside a block comment, a
    /// string or a heredoc is never part of a run: `// x` there is text.
    private func phpRegions(lines: [String], text: String) -> [FoldableRegion] {
        let (_, states) = PhpLexer().tokenizeDocument(text)
        let opensInside: (Int) -> Bool = { index in
            guard index > 0 else { return false }
            let state = states[index - 1]
            return state.inBlockComment || state.openQuote != nil
                || state.heredocLabel != nil || state.inHtml
        }

        var regions: [FoldableRegion] = []
        var blockStart: Int?
        for index in states.indices {
            let inside = states[index].inBlockComment
            let wasInside = index > 0 && states[index - 1].inBlockComment
            if inside && !wasInside {
                blockStart = index
            } else if !inside && wasInside, let start = blockStart {
                if index - start >= Self.minimumFoldableLines - 1 {
                    regions.append(FoldableRegion(startLine: start, endLine: index, kind: .commentBlock))
                }
                blockStart = nil
            }
        }
        if let start = blockStart, lines.count - 1 - start >= Self.minimumFoldableLines - 1 {
            regions.append(FoldableRegion(startLine: start, endLine: lines.count - 1, kind: .commentBlock))
        }

        var runStart: Int?
        for index in lines.indices {
            let trimmed = lines[index].trimmingCharacters(in: .whitespaces)
            let isComment = !opensInside(index)
                && (trimmed.hasPrefix("//") || (trimmed.hasPrefix("#") && !trimmed.hasPrefix("#[")))
            if isComment {
                if runStart == nil { runStart = index }
                continue
            }
            if let start = runStart, index - 1 - start >= Self.minimumFoldableLines - 1 {
                regions.append(FoldableRegion(startLine: start, endLine: index - 1, kind: .commentBlock))
            }
            runStart = nil
        }
        if let start = runStart, lines.count - 1 - start >= Self.minimumFoldableLines - 1 {
            regions.append(FoldableRegion(startLine: start, endLine: lines.count - 1, kind: .commentBlock))
        }
        return regions
    }

    /// Triple-quoted blocks that span enough lines to be worth collapsing.
    private func docstringRegions(
        lines: [String],
        states: [PythonLexer.LineState]
    ) -> [FoldableRegion] {
        var regions: [FoldableRegion] = []
        var openedAt: Int?

        for index in states.indices {
            let inString = states[index].openTripleQuote != nil
            let wasInString = index > 0 ? states[index - 1].openTripleQuote != nil : false

            if inString && !wasInString {
                // This line opened a triple quote that is still open at its end.
                openedAt = index
            } else if !inString && wasInString {
                // This line closed it, so the region runs from open to here.
                if let start = openedAt, index - start >= Self.minimumFoldableLines - 1 {
                    regions.append(FoldableRegion(
                        startLine: start, endLine: index, kind: .docstring
                    ))
                }
                openedAt = nil
            }
        }

        // A docstring left open at the end of the file is still foldable; an
        // unterminated one is exactly when hiding the noise helps most.
        if let start = openedAt, lines.count - 1 - start >= Self.minimumFoldableLines - 1 {
            regions.append(FoldableRegion(
                startLine: start, endLine: lines.count - 1, kind: .docstring
            ))
        }
        return regions
    }

    /// Runs of consecutive comment lines.
    ///
    /// Only comments that are the whole line: a trailing `# note` is part of
    /// the code it annotates and folding it would hide the code too.
    private func commentRegions(
        lines: [String],
        states: [PythonLexer.LineState]
    ) -> [FoldableRegion] {
        var regions: [FoldableRegion] = []
        var runStart: Int?

        for (index, line) in lines.enumerated() {
            let insideString = index > 0 && states[index - 1].openTripleQuote != nil
            let isComment = !insideString
                && line.trimmingCharacters(in: .whitespaces).hasPrefix("#")

            if isComment {
                if runStart == nil { runStart = index }
            } else if let start = runStart {
                if index - 1 - start >= Self.minimumFoldableLines - 1 {
                    regions.append(FoldableRegion(
                        startLine: start, endLine: index - 1, kind: .commentBlock
                    ))
                }
                runStart = nil
            }
        }

        if let start = runStart, lines.count - 1 - start >= Self.minimumFoldableLines - 1 {
            regions.append(FoldableRegion(
                startLine: start, endLine: lines.count - 1, kind: .commentBlock
            ))
        }
        return regions
    }
}

extension FoldableRegion {
    /// The module docstring, if this set of regions has one.
    ///
    /// The prose at the top of a file describes the file; the editor folds it on
    /// open so the first screen shows code. Matched on line 0 rather than by
    /// position in the array, because `regions(in:)` groups by kind and is not
    /// in line order.
    ///
    /// Lives here, next to the type it selects from, so the rule can be tested
    /// without a text view.
    public static func fileDocstring(in regions: [FoldableRegion]) -> FoldableRegion? {
        regions.first { $0.kind == .docstring && $0.startLine == 0 }
    }
}

/// Which regions are collapsed right now.
///
/// Kept as a set of **start lines** rather than of ranges, so an edit that
/// moves a region's end does not silently orphan the fold. Folds are dropped
/// when the region they named stops existing, which is the honest response to
/// text changing underneath them.
public struct FoldState: Equatable, Sendable {
    private var collapsedStartLines: Set<Int> = []

    public init() {}

    public func isCollapsed(_ region: FoldableRegion) -> Bool {
        collapsedStartLines.contains(region.startLine)
    }

    public mutating func toggle(_ region: FoldableRegion) {
        if collapsedStartLines.contains(region.startLine) {
            collapsedStartLines.remove(region.startLine)
        } else {
            collapsedStartLines.insert(region.startLine)
        }
    }

    public mutating func collapse(_ region: FoldableRegion) {
        collapsedStartLines.insert(region.startLine)
    }

    public mutating func expand(_ region: FoldableRegion) {
        collapsedStartLines.remove(region.startLine)
    }

    public mutating func expandAll() {
        collapsedStartLines.removeAll()
    }

    /// Forget folds whose region no longer exists.
    ///
    /// After an edit the regions are recomputed; a fold naming a line that is
    /// no longer a region start is stale, and keeping it would hide text the
    /// user never asked to hide.
    public mutating func reconcile(with regions: [FoldableRegion]) {
        let valid = Set(regions.map(\.startLine))
        collapsedStartLines.formIntersection(valid)
    }

    /// Whether a line is hidden by any collapsed region.
    public func hides(line: Int, given regions: [FoldableRegion]) -> Bool {
        regions.contains { isCollapsed($0) && $0.contains(line: line) }
    }

    /// The character ranges hidden by the current folds.
    ///
    /// Returned as ranges into the **unmodified** text, so a caller can hide
    /// them visually while every offset in the document stays exactly where it
    /// was. Nothing here shortens or rewrites the buffer.
    public func hiddenRanges(
        in text: String,
        regions: [FoldableRegion]
    ) -> [NSRange] {
        let lineRanges = Self.lineRanges(in: text)
        var hidden: [NSRange] = []

        for region in regions where isCollapsed(region) {
            guard region.startLine < lineRanges.count,
                  region.endLine < lineRanges.count else { continue }

            // From the end of the summary line to the end of the last folded
            // line — the newline after the summary is kept so the following
            // line still starts where it did.
            let from = NSMaxRange(lineRanges[region.startLine])
            let to = NSMaxRange(lineRanges[region.endLine])
            guard to > from else { continue }
            hidden.append(NSRange(location: from, length: to - from))
        }
        return hidden
    }

    /// UTF-16 ranges of each line, newline excluded.
    ///
    /// A file ending in a newline has no line after it. `components(separatedBy:)`
    /// disagrees — it yields a trailing empty element — and since virtually
    /// every Python file is newline-terminated, taking that literally numbered a
    /// phantom line at the bottom of the gutter on essentially every file, and
    /// let a fold running to EOF claim an `endLine` one past the last real line.
    public static func lineRanges(in text: String) -> [NSRange] {
        var ranges: [NSRange] = []
        var location = 0
        var lines = text.components(separatedBy: "\n")

        // Drop the empty element a trailing newline produces — but not for an
        // empty document, which genuinely has one (empty) line.
        if lines.count > 1, lines.last?.isEmpty == true {
            lines.removeLast()
        }

        for line in lines {
            let length = line.utf16.count
            ranges.append(NSRange(location: location, length: length))
            location += length + 1
        }
        return ranges
    }
}
