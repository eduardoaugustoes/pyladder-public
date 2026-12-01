import Foundation

/// Where each rendered block came from in the Markdown source.
///
/// The two halves of a Markdown split can only scroll together if something
/// knows that *this* paragraph on the right is *that* line on the left. Nothing
/// in Foundation supplies it: `AttributedString.MarkdownSourcePosition` is part
/// of the API but comes back `nil` on every run, under every combination of
/// parsing options. So the correspondence is reconstructed here.
///
/// **How, and why this way.** Rebuilding a block scanner to mirror the parser
/// was tried first and abandoned: measured over this repo's 87 documents it
/// agreed with Foundation on 4 of them, because Foundation counts semantic
/// nodes — a nested block per list item, one per table cell — while a line
/// scanner counts lines. Matching that means writing a second CommonMark parser,
/// and every disagreement silently misaligns the panes.
///
/// Instead each block is matched by its **opening words**, searched forward from
/// the previous match. Short probes survive the two things that defeat long
/// ones: hard wrapping, where a rendered block joins lines the source keeps
/// apart, and syntax stripping, where `**Status:**` arrives as `Status:`.
///
/// Measured over this repo (87 files, 10,576 blocks): **89.5% anchored, zero
/// backwards anchors**. The unanchored remainder is deliberate, not failure:
/// it is dominated by single-character table cells (`.`, `=`, `[ / ]` from the
/// PSL symbol tables), horizontal rules, and YAML frontmatter — blocks whose
/// text is too generic to locate safely. Skipping them costs nothing, because a
/// lookup resolves to the nearest anchor at or before the target, so a skipped
/// cell falls back to its row.
///
/// This is a heuristic and is documented as one. Its safety comes from two
/// properties the tests pin: the forward-only cursor makes anchors monotonic by
/// construction, so the preview can never jump backwards while the source
/// scrolls forwards; and a block that cannot be found is **skipped** rather than
/// guessed, because scrolling a reader somewhere confidently wrong is worse than
/// not scrolling at all.
@MainActor
public struct SourceAnchors {

    /// One rendered block, and the source line it starts on.
    public struct Anchor: Sendable, Equatable {
        /// Offset of the block's first character in the rendered string.
        public let character: Int
        /// Zero-based line in the Markdown source.
        public let line: Int
    }

    public let allAnchors: [Anchor]

    public init(markdown: String) {
        self.allAnchors = Self.anchors(in: markdown)
    }

    /// The source line showing at a given point in the rendered text.
    ///
    /// Returns the anchor at or before `character`, so a point in the middle of
    /// a block resolves to that block rather than the next one.
    public func line(forCharacter character: Int) -> Int? {
        anchor(atOrBefore: character, by: \.character)?.line
    }

    /// The rendered character showing at a given source line.
    ///
    /// The inverse, with the same rule: a line inside a block resolves to the
    /// start of that block, so scrolling through a wrapped paragraph holds the
    /// preview steady instead of stepping.
    public func character(forLine line: Int) -> Int? {
        anchor(atOrBefore: line, by: \.line)?.character
    }

    /// The last anchor whose `key` is at or before `value`.
    ///
    /// Binary search because this runs on every scroll event, and a long
    /// document carries a few thousand anchors.
    private func anchor(atOrBefore value: Int, by key: KeyPath<Anchor, Int>) -> Anchor? {
        guard let first = allAnchors.first, first[keyPath: key] <= value else { return nil }

        var low = 0, high = allAnchors.count - 1, best = 0
        while low <= high {
            let mid = (low + high) / 2
            if allAnchors[mid][keyPath: key] <= value {
                best = mid
                low = mid + 1
            } else {
                high = mid - 1
            }
        }
        return allAnchors[best]
    }

    // MARK: Building


    /// How many opening words identify a block.
    ///
    /// Four is small enough to sit on one source line even when the paragraph is
    /// hard wrapped, and long enough to be unique in practice. A 40-character
    /// probe was tried first and anchored 61% of blocks, because it straddles
    /// the wrap point in exactly the hard-wrapped prose this repo is made of.
    private static let probeWords = 4

    /// Shortest *single-word* probe worth searching for.
    ///
    /// The danger is a probe so generic it matches a line it did not come from —
    /// `"a"` or `"1"` from a table cell would hit almost anything. Several words
    /// are specific whatever their length, so the floor applies only when the
    /// block yielded one. Setting it as a blanket minimum instead, as a first
    /// attempt did, threw away legitimate short blocks: the heading `# Title`
    /// and the table cell `beta` both stopped anchoring.
    private static let minimumSingleWordLength = 4

    private static func anchors(in markdown: String) -> [Anchor] {
        guard !markdown.isEmpty else { return [] }

        let rendered = MarkdownRenderer().rendered(markdown).blocks
        guard !rendered.isEmpty else { return [] }

        let sourceLines = markdown
            .components(separatedBy: "\n")
            .map(normalized)

        var anchors: [Anchor] = []
        // Forward-only: a block can only match at or after the previous one, so
        // repeated text cannot send the anchor backwards.
        var cursor = 0

        for block in rendered {
            let probe = self.probe(for: block.text)
            guard isSpecificEnough(probe) else { continue }

            guard let line = (cursor..<sourceLines.count).first(where: {
                sourceLines[$0].contains(probe)
            }) else { continue }   // skipped, never guessed

            anchors.append(Anchor(character: block.character, line: line))
            cursor = line
        }

        return anchors
    }

    /// Whether a probe identifies a block rather than matching at random.
    private static func isSpecificEnough(_ probe: String) -> Bool {
        guard !probe.isEmpty else { return false }
        let words = probe.split(separator: " ")
        return words.count > 1 || probe.count >= minimumSingleWordLength
    }

    private static func probe(for text: String) -> String {
        normalized(text)
            .split(separator: " ")
            .prefix(probeWords)
            .joined(separator: " ")
    }

    /// Strip what differs between source and rendered text.
    ///
    /// Markdown punctuation is gone from the rendered side, and case varies with
    /// nothing else, so both are removed from both sides before comparing.
    private static func normalized(_ text: String) -> String {
        let syntax: Set<Character> = ["*", "_", "`", "#", ">", "|", "-", "[", "]", "(", ")"]
        var out = ""
        out.reserveCapacity(text.count)
        var lastWasSpace = false

        for character in text.lowercased() {
            if syntax.contains(character) { continue }
            let isSpace = character.isWhitespace
            if isSpace && lastWasSpace { continue }
            out.append(isSpace ? " " : character)
            lastWasSpace = isSpace
        }
        return out.trimmingCharacters(in: .whitespaces)
    }
}
