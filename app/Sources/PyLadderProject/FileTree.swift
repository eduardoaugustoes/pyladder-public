import Foundation

/// One entry in the project's file tree.
public struct FileNode: Identifiable, Equatable, Sendable {
    public var id: String { url.path }

    public let url: URL
    public let name: String
    public let isDirectory: Bool
    /// Children, for a directory that has been expanded. `nil` means "not read
    /// yet" — distinct from an empty array, which means "read, and empty".
    /// Collapsing the two would make an unopened folder look like an empty one.
    public var children: [FileNode]?

    public init(url: URL, name: String, isDirectory: Bool, children: [FileNode]? = nil) {
        self.url = url
        self.name = name
        self.isDirectory = isDirectory
        self.children = children
    }

    /// Python source. Used to decide the default action for a double-click.
    public var isPythonFile: Bool { url.pathExtension == "py" }

    /// Markdown, which opens beside its rendered form rather than beside tests.
    public var isMarkdownFile: Bool {
        SplitMode.markdownExtensions.contains(url.pathExtension.lowercased())
    }

    /// A file this editor will open.
    ///
    /// Everything except a directory. Python gets its tests beside it, Markdown
    /// gets a preview, and anything else gets a plain single pane — clicking a
    /// file and having the editor ignore you is worse than showing it without
    /// highlighting. Binary content is refused later, by the document layer,
    /// which is the only place that can actually tell.
    public var isOpenable: Bool { !isDirectory }

    /// Looks like tests, so the context menu can offer "Run tests" instead of
    /// "Run file". Guessing wrong costs a menu label, never correctness —
    /// pytest itself does the real discovery.
    public var looksLikeTests: Bool {
        if isDirectory { return name == "tests" || name == "test" }
        guard isPythonFile else { return false }
        let stem = url.deletingPathExtension().lastPathComponent
        return stem.hasPrefix("test_") || stem.hasSuffix("_test")
    }
}

/// Reads a project's directory structure into a tree.
///
/// **Lazy by directory.** Only the level being looked at is read; a folder's
/// children are loaded when it is expanded. Reading a large repository eagerly
/// would stall the UI on open and hold thousands of entries nobody asked to see
/// (N14) — and the common case is that you open a project to work on two files.
public struct FileTreeReader: Sendable {
    private let exclusions: [String]

    public init(exclusions: [String] = ProjectConfiguration.defaultExclusions) {
        self.exclusions = exclusions
    }

    /// The immediate children of a directory: folders first, then files, each
    /// alphabetically — the ordering every file browser uses, because it makes
    /// a folder findable by name rather than by luck.
    public func children(of directory: URL) -> [FileNode] {
        let contents = (try? FileManager.default.contentsOfDirectory(
            at: directory,
            includingPropertiesForKeys: [.isDirectoryKey],
            options: [.skipsSubdirectoryDescendants]
        )) ?? []

        let nodes = contents.compactMap { url -> FileNode? in
            let name = url.lastPathComponent
            // Read the flag first: whether a dot-name is hidden depends on
            // whether it is a directory, and the value is prefetched above so
            // this costs nothing extra.
            let isDirectory = (try? url.resourceValues(forKeys: [.isDirectoryKey]))?
                .isDirectory ?? false
            guard !isExcluded(name: name, isDirectory: isDirectory) else { return nil }
            return FileNode(url: url, name: name, isDirectory: isDirectory)
        }

        return nodes.sorted { left, right in
            if left.isDirectory != right.isDirectory { return left.isDirectory }
            return left.name.localizedStandardCompare(right.name) == .orderedAscending
        }
    }

    /// The project root with its first level already read.
    public func root(at url: URL) -> FileNode {
        let root = url.resolvingSymlinksInPath()
        return FileNode(
            url: root,
            name: root.lastPathComponent,
            isDirectory: true,
            children: children(of: root)
        )
    }

    /// Whether a name is hidden by the project's exclusions.
    ///
    /// Matches on the **name**, not the full path, so patterns are compared
    /// against what they were written for. `**/__pycache__` is understood as
    /// "any directory called `__pycache__`", which is what people mean when
    /// they write it — a full glob engine would be more precise and less
    /// predictable.
    private func isExcluded(name: String, isDirectory: Bool) -> Bool {
        for pattern in exclusions {
            let bare = pattern.hasPrefix("**/")
                ? String(pattern.dropFirst(3))
                : pattern
            if bare == name { return true }
            // A leading `*` is the only wildcard worth supporting here; it is
            // how extension patterns like `*.egg-info` are written.
            if bare.hasPrefix("*"), name.hasSuffix(String(bare.dropFirst())) {
                return true
            }
        }
        // Dot-directories stay hidden — `.git`, `.venv`, `.pytest_cache` are
        // machinery, and walking them is what makes a tree unusable.
        //
        // Dot-FILES do not. `.gitignore`, `.python-version`, `.env.example`,
        // `.pre-commit-config.yaml` are things you edit, and a code editor that
        // hides them is applying a Finder convention where it does not belong.
        // Only PyLadder's own directory is hidden by name, because it is ours
        // rather than part of the source.
        if name == ".pyladder" { return true }
        return isDirectory && name.hasPrefix(".")
    }
}
