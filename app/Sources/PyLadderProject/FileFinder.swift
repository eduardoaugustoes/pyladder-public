import Foundation

/// Finds a project's files by typing part of their name.
///
/// The point is to make the file tree optional. Reaching for the mouse breaks
/// the loop this editor is built around, so switching files has to be something
/// the hands already on the keyboard can do — which in turn is what lets focus
/// mode hide the tree entirely rather than shrinking it.
///
/// Matching is subsequence-based, the behaviour every editor's quick-open has
/// trained people to expect: `tsem` finds `test_semantics.py` because those
/// letters appear in order, not because they are adjacent.
public struct FileFinder: Sendable {

    /// One candidate, with enough detail to rank it and draw it.
    public struct Match: Identifiable, Equatable, Sendable {
        public var id: String { url.path }

        public let url: URL
        public let name: String
        /// Path relative to the project root, shown so two files with the same
        /// name are distinguishable — which in a Python project they routinely
        /// are, `__init__.py` most of all.
        public let relativePath: String
        /// Higher is better.
        let score: Int
        /// Which characters of `name` matched, for highlighting them.
        public let matchedIndices: [Int]
    }

    private let root: URL
    private let exclusions: [String]

    public init(root: URL, exclusions: [String] = ProjectConfiguration.defaultExclusions) {
        self.root = root.resolvingSymlinksInPath()
        self.exclusions = exclusions
    }

    /// Every file the finder will consider.
    ///
    /// Walked once and cached by the caller: a project's file list changes far
    /// less often than the query does, and re-walking on every keystroke would
    /// make typing feel like waiting.
    public func indexFiles() -> [URL] {
        var found: [URL] = []
        let manager = FileManager.default

        guard let enumerator = manager.enumerator(
            at: root,
            includingPropertiesForKeys: [.isDirectoryKey],
            options: [.skipsHiddenFiles]
        ) else { return [] }

        for case let url as URL in enumerator {
            let name = url.lastPathComponent

            if isExcluded(name) {
                // Prune the whole subtree rather than filtering its files one
                // by one — descending into node_modules is the difference
                // between instant and unusable.
                enumerator.skipDescendants()
                continue
            }
            let isDirectory = (try? url.resourceValues(forKeys: [.isDirectoryKey]))?
                .isDirectory ?? false
            if !isDirectory && isOpenable(name) {
                found.append(url)
            }
        }
        return found
    }

    /// Rank files against a query, best first.
    ///
    /// An empty query returns everything, so opening the finder shows the
    /// project rather than a blank list waiting to be earned.
    public func match(_ query: String, in files: [URL], limit: Int = 50) -> [Match] {
        let trimmed = query.trimmingCharacters(in: .whitespaces)

        let matches: [Match] = files.compactMap { url in
            let name = url.lastPathComponent
            let relative = relativePath(of: url)

            guard !trimmed.isEmpty else {
                return Match(
                    url: url, name: name, relativePath: relative,
                    score: 0, matchedIndices: []
                )
            }

            // Try the name first: people search for what a file is called, and
            // a hit there should always outrank one buried in a directory name.
            if let hit = subsequenceMatch(query: trimmed, in: name) {
                return Match(
                    url: url, name: name, relativePath: relative,
                    score: hit.score + 1_000, matchedIndices: hit.indices
                )
            }
            // Then the path, so `task/sem` works.
            if let hit = subsequenceMatch(query: trimmed, in: relative) {
                return Match(
                    url: url, name: name, relativePath: relative,
                    score: hit.score, matchedIndices: []
                )
            }
            return nil
        }

        return Array(
            matches.sorted { left, right in
                if left.score != right.score { return left.score > right.score }
                // Stable and predictable when scores tie: shorter names first,
                // then alphabetical.
                if left.name.count != right.name.count {
                    return left.name.count < right.name.count
                }
                return left.name < right.name
            }.prefix(limit)
        )
    }

    // MARK: Matching

    /// Whether `query`'s characters appear in order within `candidate`.
    ///
    /// Scores reward the things that make a match feel intentional: characters
    /// that land consecutively, and characters at the start of a word. That is
    /// why `tsem` puts `test_semantics.py` above `these_matter.py` even though
    /// both technically contain the letters.
    private func subsequenceMatch(
        query: String,
        in candidate: String
    ) -> (score: Int, indices: [Int])? {
        let queryCharacters = Array(query.lowercased())
        let candidateCharacters = Array(candidate.lowercased())
        guard !queryCharacters.isEmpty,
              queryCharacters.count <= candidateCharacters.count else { return nil }

        // Find the BEST alignment, not the leftmost one.
        //
        // Taking the first character that matches is the obvious approach and
        // it ranks badly: for `tsem`, greedy grabs the `s` in `te-s-t` and
        // never reaches the one after the underscore, so `thesemantics.py`
        // outscored `test_semantics.py` — the letters were adjacent by luck
        // rather than aligned to word starts.
        //
        // Done by dynamic programming rather than by searching the alignments.
        // The recursive version was written first and hangs: `aaaaaaaa` against
        // forty `a`s is C(40,8) ≈ 76 million paths, and a finder that stalls
        // while you type is worse than one that ranks imperfectly. This is the
        // same answer in O(query × candidate).
        let queryCount = queryCharacters.count
        let candidateCount = candidateCharacters.count

        /// Best score ending with query character `q` placed at candidate `c`,
        /// and where the previous one sat, so the path can be walked back.
        var bestScore = [[Int?]](
            repeating: [Int?](repeating: nil, count: candidateCount), count: queryCount
        )
        var cameFrom = [[Int]](
            repeating: [Int](repeating: -1, count: candidateCount), count: queryCount
        )

        for queryIndex in 0..<queryCount {
            for position in 0..<candidateCount
            where candidateCharacters[position] == queryCharacters[queryIndex] {
                var positional = 0
                if position == 0 { positional += 10 }
                if position > 0,
                   ["_", "-", "/", ".", " "]
                    .contains(String(candidateCharacters[position - 1])) {
                    positional += 8
                }

                if queryIndex == 0 {
                    bestScore[0][position] = positional
                    continue
                }
                // Best predecessor: any earlier position that matched the
                // previous query character.
                for previous in 0..<position {
                    guard let earlier = bestScore[queryIndex - 1][previous] else { continue }
                    let adjacency = (previous == position - 1) ? 5 : 0
                    let total = earlier + positional + adjacency
                    if bestScore[queryIndex][position].map({ total > $0 }) ?? true {
                        bestScore[queryIndex][position] = total
                        cameFrom[queryIndex][position] = previous
                    }
                }
            }
        }

        // The best finishing position for the last query character.
        var endPosition = -1
        var finalScore = Int.min
        for position in 0..<candidateCount {
            if let score = bestScore[queryCount - 1][position], score > finalScore {
                finalScore = score
                endPosition = position
            }
        }
        guard endPosition >= 0 else { return nil }

        var indices = [Int](repeating: 0, count: queryCount)
        var position = endPosition
        for queryIndex in stride(from: queryCount - 1, through: 0, by: -1) {
            indices[queryIndex] = position
            position = cameFrom[queryIndex][position]
        }

        // A short candidate that matched beats a long one that happened to
        // contain the same letters.
        return (finalScore + max(0, 30 - candidateCount), indices)
    }

    private func relativePath(of url: URL) -> String {
        let path = url.resolvingSymlinksInPath().path
        let prefix = root.path + "/"
        return path.hasPrefix(prefix) ? String(path.dropFirst(prefix.count)) : path
    }

    private func isExcluded(_ name: String) -> Bool {
        if name.hasPrefix(".") { return true }
        return exclusions.contains { pattern in
            let bare = pattern.hasPrefix("**/") ? String(pattern.dropFirst(3)) : pattern
            if bare == name { return true }
            return bare.hasPrefix("*") && name.hasSuffix(String(bare.dropFirst()))
        }
    }

    /// Files this editor can show. Anything else would open to nothing useful.
    private func isOpenable(_ name: String) -> Bool {
        let ext = (name as NSString).pathExtension.lowercased()
        return ext == "py" || SplitMode.markdownExtensions.contains(ext)
    }
}
