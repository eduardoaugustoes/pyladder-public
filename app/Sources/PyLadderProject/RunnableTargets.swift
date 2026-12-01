import Foundation

/// Every file in a project that the Run button could start, as a menu.
///
/// **Why a discovered list rather than "run what is focused".** The Projects
/// screen runs the active document, which is right when you are writing the
/// file you are about to run. An authored exercise is the opposite case: the
/// learner is reading `solver.py` and wants to run `test_solver.py` without
/// first opening it. Browser coding pads put that list in a dropdown, and the list is the
/// feature — not the running, which `RunSession` already does.
///
/// **It walks the filesystem rather than the tree.** `FileTreeReader` is lazy by
/// design, so a folder nobody expanded has no children in memory
/// (`FileTree.swift:53-56`) — a menu built from the tree would list whatever
/// the learner happened to click. The walk reuses `FileTreeReader.children(of:)`
/// so the same exclusions apply: `__pycache__` and `.venv` stay out of the menu
/// for the same reason they stay out of the sidebar.
public struct RunnableTargets: Sendable {
    /// One entry in the menu.
    public struct Target: Identifiable, Equatable, Sendable {
        public var id: URL { url }
        public let url: URL
        /// Where the file sits, relative to the project root — `src/solver.py`,
        /// not `solver.py`. Two files called `test_main.py` in different folders
        /// are a normal thing to have, and a menu listing both as "test_main.py"
        /// would be a menu you cannot use.
        public let relativePath: String
        /// Whether to run it under pytest. Guessing wrong costs a menu label
        /// and an invocation mode, never correctness — the same bet
        /// `FileNode.looksLikeTests` already makes (`FileTree.swift:41-43`).
        public let isTests: Bool

        public init(url: URL, relativePath: String, isTests: Bool) {
            self.url = url
            self.relativePath = relativePath
            self.isTests = isTests
        }

        /// What the menu shows: `Run Test (src/test_solver.py)`, mirroring the
        /// wording common in browser coding pads.
        public var menuTitle: String {
            "\(isTests ? "Run Test" : "Run Main") (\(relativePath))"
        }
    }

    /// How deep the walk goes. An exercise is a handful of folders; the limit
    /// exists so that pointing this at a real repository by mistake cannot hang
    /// the UI enumerating `node_modules`.
    public static let maximumDepth = 6

    private let reader: FileTreeReader

    public init(reader: FileTreeReader = FileTreeReader()) {
        self.reader = reader
    }

    /// Every runnable Python file under `root`, entry point first.
    ///
    /// `entry` is the manifest's starting file. It leads the list because it is
    /// what the exercise wants run first, and a dropdown whose first item is the
    /// obvious one does not need to be read before it is used. Everything else
    /// follows in path order, which is stable between launches.
    public func targets(under root: URL, entry: URL? = nil) -> [Target] {
        let base = root.resolvingSymlinksInPath()
        var found: [Target] = []
        collect(from: base, base: base, depth: 0, into: &found)

        found.sort { $0.relativePath < $1.relativePath }
        // Compared by resolved path, not by URL: the entry comes from a
        // manifest and the targets from the reader, and on macOS those two
        // spell the same file differently whenever a symlink is in the way.
        guard let entry = entry?.resolvingSymlinksInPath().path,
              let index = found.firstIndex(
                  where: { $0.url.resolvingSymlinksInPath().path == entry }
              )
        else { return found }
        // Moved rather than inserted: the entry is already in the walk, and
        // prepending a copy would list it twice.
        let target = found.remove(at: index)
        return [target] + found
    }

    private func collect(
        from directory: URL, base: URL, depth: Int, into found: inout [Target]
    ) {
        guard depth < Self.maximumDepth else { return }
        for node in reader.children(of: directory) {
            if node.isDirectory {
                collect(from: node.url, base: base, depth: depth + 1, into: &found)
            } else if node.isPythonFile {
                found.append(
                    Target(
                        url: node.url,
                        relativePath: Self.relativePath(of: node.url, under: base),
                        isTests: node.looksLikeTests
                    )
                )
            }
        }
    }

    /// The path below `base`, or the bare filename when the URL is not under it.
    ///
    /// **Both sides are resolved first**, because on macOS they routinely
    /// disagree about the same file: `/tmp` and `/var` are symlinks into
    /// `/private`, so a root the caller resolved and a child `FileTreeReader`
    /// returned unresolved share no common prefix at all. Without this every
    /// path silently degraded to a bare filename — which still looks like a
    /// working menu, and is exactly the bug the same-name test exists to catch.
    ///
    /// String-prefix rather than `URL` arithmetic: `URL.relativePath` answers a
    /// different question (it reports the path as written, which for an
    /// absolute URL is the whole thing).
    static func relativePath(of url: URL, under base: URL) -> String {
        let resolved = url.resolvingSymlinksInPath().path
        let root = base.resolvingSymlinksInPath().path
        let prefix = root.hasSuffix("/") ? root : root + "/"
        guard resolved.hasPrefix(prefix) else { return url.lastPathComponent }
        return String(resolved.dropFirst(prefix.count))
    }
}
