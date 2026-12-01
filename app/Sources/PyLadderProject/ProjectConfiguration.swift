import Foundation

/// What PyLadder remembers about a project, stored in `.pyladder/project.json`.
///
/// **Every field is optional and the file itself is optional.** Opening a folder
/// that has never been opened before must work immediately, with no setup step
/// and no file written — a tool that demands ceremony before it will show you
/// your own code is a tool you stop opening. Configuration is written only when
/// something is actually chosen.
///
/// The file is meant to be **committed**: interpreter kind and entrypoints are
/// facts about the project that a teammate benefits from. Anything personal or
/// machine-specific (open tabs, cursor positions) belongs in `.pyladder/local/`,
/// which is git-ignored — which is why `.pyladder` is a directory rather than a
/// single dotfile.
public struct ProjectConfiguration: Codable, Equatable, Sendable {
    /// Display name. Defaults to the folder name when absent.
    public var name: String?
    /// The Python to run this project with. Absent means "discover it".
    public var interpreter: InterpreterChoice?
    /// Files worth a one-click Run — a service entrypoint, a script.
    public var entrypoints: [Entrypoint]
    /// Directory globs the file tree hides. Absent means the built-in defaults;
    /// an explicit empty array means "hide nothing", which is a real choice and
    /// must survive a round-trip.
    public var exclude: [String]?

    public init(
        name: String? = nil,
        interpreter: InterpreterChoice? = nil,
        entrypoints: [Entrypoint] = [],
        exclude: [String]? = nil
    ) {
        self.name = name
        self.interpreter = interpreter
        self.entrypoints = entrypoints
        self.exclude = exclude
    }

    /// A named file to run.
    public struct Entrypoint: Codable, Equatable, Sendable {
        public var label: String
        /// Relative to the project root. Relative so the file stays valid when
        /// the project is cloned somewhere else — an absolute path would be
        /// wrong for everyone but its author.
        public var file: String

        public init(label: String, file: String) {
            self.label = label
            self.file = file
        }
    }

    /// How the project's interpreter was decided.
    public struct InterpreterChoice: Codable, Equatable, Sendable {
        public enum Kind: String, Codable, Sendable {
            case venv, pyenv, uv, system, explicit
        }
        public var kind: Kind
        /// Relative to the project root when inside it (`.venv/bin/python`),
        /// absolute otherwise. Relative keeps a committed config portable.
        public var path: String

        public init(kind: Kind, path: String) {
            self.kind = kind
            self.path = path
        }
    }

    /// Clutter no one wants in a Python file tree. Used when `exclude` is absent.
    public static let defaultExclusions = [
        "**/__pycache__", "**/.git", "**/.venv", "**/venv",
        "**/node_modules", "**/.mypy_cache", "**/.pytest_cache",
        "**/.ruff_cache", "**/*.egg-info", "**/.DS_Store",
    ]

    /// The exclusions in force — configured, or the defaults.
    public var effectiveExclusions: [String] {
        exclude ?? Self.defaultExclusions
    }
}

// MARK: - Where it lives

/// The layout of a project's `.pyladder` directory.
///
/// A separate type from the configuration because *where things live* changes
/// for different reasons than *what is configured* — and because the
/// committed/ignored split is a rule about the layout, not about any field.
public struct ProjectPaths: Sendable {
    public let root: URL

    public init(root: URL) {
        self.root = root.resolvingSymlinksInPath()
    }

    /// `.pyladder/` — the directory, not a dotfile, so local state has a home.
    public var supportDirectory: URL { root.appendingPathComponent(".pyladder") }
    /// `.pyladder/project.json` — committable.
    public var configurationFile: URL {
        supportDirectory.appendingPathComponent("project.json")
    }
    /// `.pyladder/local/` — git-ignored; personal and machine-specific.
    public var localDirectory: URL {
        supportDirectory.appendingPathComponent("local")
    }
    /// `.pyladder/.gitignore` — makes `local/` ignored without touching the
    /// project's own `.gitignore`, which belongs to the user, not to us.
    public var gitignoreFile: URL {
        supportDirectory.appendingPathComponent(".gitignore")
    }
}

// MARK: - Loading and saving

public enum ProjectConfigurationError: Error, Equatable {
    /// The file exists but is not readable as our JSON. Never silently replaced
    /// with defaults: overwriting a config someone hand-edited loses their work.
    case malformed(String)
}

extension ProjectConfiguration {

    /// Read a project's configuration.
    ///
    /// A missing file is **not an error** — it is the normal state of a folder
    /// being opened for the first time, and yields defaults.
    public static func load(from paths: ProjectPaths) throws -> ProjectConfiguration {
        guard let data = try? Data(contentsOf: paths.configurationFile) else {
            return ProjectConfiguration()
        }
        do {
            return try JSONDecoder().decode(ProjectConfiguration.self, from: data)
        } catch {
            throw ProjectConfigurationError.malformed(error.localizedDescription)
        }
    }

    /// Write the configuration, creating `.pyladder/` and its gitignore.
    ///
    /// Sorted keys and pretty printing are not cosmetic: this file is meant to
    /// be committed, and unstable key order would produce a diff every time it
    /// is written even when nothing changed.
    public func save(to paths: ProjectPaths) throws {
        try FileManager.default.createDirectory(
            at: paths.localDirectory, withIntermediateDirectories: true
        )

        // Ignore our own local state, without editing the user's .gitignore.
        if !FileManager.default.fileExists(atPath: paths.gitignoreFile.path) {
            try Data("local/\n".utf8).write(to: paths.gitignoreFile)
        }

        let encoder = JSONEncoder()
        encoder.outputFormatting = [.prettyPrinted, .sortedKeys]
        var data = try encoder.encode(self)
        data.append(contentsOf: Array("\n".utf8))  // POSIX-friendly
        try data.write(to: paths.configurationFile, options: .atomic)
    }
}
