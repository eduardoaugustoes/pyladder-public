import Foundation

/// What you had open, so reopening a project puts you back where you were.
///
/// Stored in `.pyladder/local/` — the git-ignored half of the project's support
/// directory. This is personal and machine-specific: which files *you* had open
/// is not a fact about the project, and committing it would put one person's
/// window state in everybody's checkout.
///
/// Deliberately small. It records what to reopen, not a snapshot of the editor:
/// unsaved text stays in the file it belongs to, and a session that tried to
/// restore buffers would be a second, competing source of truth for the
/// document's contents.
public struct WorkspaceState: Codable, Equatable, Sendable {
    /// Paths relative to the project root, so the state survives the project
    /// being moved or cloned somewhere else.
    public var openFiles: [String]
    /// The file that had focus, if it is still among `openFiles`.
    public var activeFile: String?
    /// Folders the user had expanded in the tree.
    public var expandedFolders: [String]
    /// Whether the chrome was hidden.
    public var isFocusMode: Bool

    public init(
        openFiles: [String] = [],
        activeFile: String? = nil,
        expandedFolders: [String] = [],
        isFocusMode: Bool = false
    ) {
        self.openFiles = openFiles
        self.activeFile = activeFile
        self.expandedFolders = expandedFolders
        self.isFocusMode = isFocusMode
    }

    public var isEmpty: Bool {
        openFiles.isEmpty && expandedFolders.isEmpty && !isFocusMode
    }
}

// MARK: - Storage

extension WorkspaceState {
    private static let fileName = "workspace.json"

    static func file(in paths: ProjectPaths) -> URL {
        paths.localDirectory.appendingPathComponent(fileName)
    }

    /// Read the state for a project.
    ///
    /// A missing or unreadable file is not an error — it means a project that
    /// has not been opened before, which is the normal case exactly once per
    /// project. Never throws: failing to restore a window layout must not stop
    /// someone opening their code.
    public static func load(from paths: ProjectPaths) -> WorkspaceState {
        guard let data = try? Data(contentsOf: file(in: paths)),
              let state = try? JSONDecoder().decode(WorkspaceState.self, from: data)
        else { return WorkspaceState() }
        return state
    }

    /// Write the state, creating `.pyladder/local/` if needed.
    ///
    /// Silent on failure for the same reason: a read-only project directory
    /// should degrade to "does not remember" rather than to an error the user
    /// has to dismiss on every save.
    public func save(to paths: ProjectPaths) {
        try? FileManager.default.createDirectory(
            at: paths.localDirectory, withIntermediateDirectories: true
        )
        // The gitignore is written by `ProjectConfiguration.save`, but state can
        // be the first thing a project ever stores — so it has to be sure the
        // ignore exists too, or someone's window layout lands in a commit.
        if !FileManager.default.fileExists(atPath: paths.gitignoreFile.path) {
            try? Data("local/\n".utf8).write(to: paths.gitignoreFile)
        }

        let encoder = JSONEncoder()
        encoder.outputFormatting = [.prettyPrinted, .sortedKeys]
        guard let data = try? encoder.encode(self) else { return }
        try? data.write(to: Self.file(in: paths), options: .atomic)
    }

    // MARK: Paths

    /// Convert absolute file URLs to project-relative paths, dropping anything
    /// outside the project — an editor should not reopen a file the project no
    /// longer contains.
    public static func relativePaths(_ urls: [URL], root: URL) -> [String] {
        let prefix = root.resolvingSymlinksInPath().path + "/"
        return urls.compactMap { url in
            let path = url.resolvingSymlinksInPath().path
            guard path.hasPrefix(prefix) else { return nil }
            return String(path.dropFirst(prefix.count))
        }
    }

    /// Resolve stored paths back to URLs, skipping any that have since
    /// vanished. A file deleted between sessions should quietly not reopen
    /// rather than raise an error about a file you already know is gone.
    public func resolvedOpenFiles(root: URL) -> [URL] {
        openFiles
            .map { root.appendingPathComponent($0) }
            .filter { FileManager.default.fileExists(atPath: $0.path) }
    }

    public func resolvedActiveFile(root: URL) -> URL? {
        guard let activeFile else { return nil }
        let url = root.appendingPathComponent(activeFile)
        return FileManager.default.fileExists(atPath: url.path) ? url : nil
    }
}
