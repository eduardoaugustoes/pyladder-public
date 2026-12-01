import Foundation

/// A Python interpreter that could run this project.
public struct DiscoveredInterpreter: Equatable, Sendable, Identifiable {
    public var id: String { url.path }

    public let kind: ProjectConfiguration.InterpreterChoice.Kind
    public let url: URL
    /// Where this came from, shown to the user — "project .venv", "system".
    /// Discovery must be *legible*, not merely correct.
    public let origin: String

    public init(
        kind: ProjectConfiguration.InterpreterChoice.Kind,
        url: URL,
        origin: String
    ) {
        self.kind = kind
        self.url = url
        self.origin = origin
    }
}

/// Finds the Python interpreters that could run a project, in preference order.
///
/// **Proposes; never selects.** The ranked list is a recommendation the user can
/// see and override, not a decision made on their behalf. Silently picking an
/// interpreter is how somebody spends an hour debugging a missing import that
/// was really the wrong environment — the failure is invisible precisely because
/// the choice was invisible.
///
/// Deliberately knows nothing about PyLadder's own sidecar. The project's Python
/// and `pyladderd`'s Python are unrelated concerns that happen to share a
/// language, and letting one influence the other would mean a project's broken
/// venv could take down the trainer.
public struct InterpreterDiscovery: Sendable {
    /// `FileManager.default` is reached through a computed property rather than
    /// stored: `FileManager` is not `Sendable`, and holding one would make this
    /// type unusable across isolation domains for no benefit.
    private var fileManager: FileManager { .default }

    /// Where pyenv keeps its installed versions. Injectable so the resolution
    /// rules can be tested against a fixed layout rather than against whatever
    /// happens to be installed on the machine running the tests.
    private let pyenvVersionsDirectory: URL

    public init(pyenvVersionsDirectory: URL? = nil) {
        self.pyenvVersionsDirectory = pyenvVersionsDirectory
            ?? FileManager.default.homeDirectoryForCurrentUser
                .appendingPathComponent(".pyenv/versions")
    }

    /// Every usable interpreter for `root`, best candidate first.
    ///
    /// An explicitly configured interpreter always ranks first — a stated choice
    /// outranks anything inferred. The rest follow how Python projects are
    /// actually laid out: a virtualenv beside the code is nearly always the
    /// right answer, and the system interpreter is the last resort it deserves
    /// to be.
    public func candidates(
        for root: URL,
        configured: ProjectConfiguration.InterpreterChoice? = nil
    ) -> [DiscoveredInterpreter] {
        let root = root.resolvingSymlinksInPath()
        var found: [DiscoveredInterpreter] = []

        if let configured {
            let url = resolve(configured.path, relativeTo: root)
            if isExecutable(url) {
                found.append(DiscoveredInterpreter(
                    kind: .explicit, url: url, origin: "configured"
                ))
            }
        }

        for name in ["\u{2E}venv", "venv", "\u{2E}env", "env"] {
            let candidate = root.appendingPathComponent("\(name)/bin/python3")
            let fallback = root.appendingPathComponent("\(name)/bin/python")
            if isExecutable(candidate) {
                found.append(DiscoveredInterpreter(
                    kind: .venv, url: candidate, origin: "project \(name)"
                ))
            } else if isExecutable(fallback) {
                found.append(DiscoveredInterpreter(
                    kind: .venv, url: fallback, origin: "project \(name)"
                ))
            }
        }

        if let pyenv = pyenvInterpreter(for: root) { found.append(pyenv) }
        found.append(contentsOf: systemInterpreters())

        // Two entries pointing at the same binary are one interpreter; keep the
        // first, which is the better-ranked explanation of where it came from.
        var seen = Set<String>()
        return found.filter { seen.insert($0.url.resolvingSymlinksInPath().path).inserted }
    }

    /// `.python-version` names a version, not a path, so it has to be looked up
    /// in pyenv's own directory. Absent pyenv, the file is meaningless here.
    ///
    /// The name is often a **prefix**: a real `.python-version` saying `3.12`
    /// is satisfied by an installed `3.12.8`, which is how pyenv itself
    /// resolves it. Requiring an exact directory name would silently find
    /// nothing for most real projects — including this repository's own
    /// sidecar, which is what surfaced the bug.
    private func pyenvInterpreter(for root: URL) -> DiscoveredInterpreter? {
        let versionFile = root.appendingPathComponent(".python-version")
        guard let raw = try? String(contentsOf: versionFile, encoding: .utf8) else {
            return nil
        }
        let requested = raw.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !requested.isEmpty else { return nil }

        let versionsDirectory = pyenvVersionsDirectory

        func interpreter(named version: String) -> DiscoveredInterpreter? {
            let candidate = versionsDirectory
                .appendingPathComponent("\(version)/bin/python3")
            guard isExecutable(candidate) else { return nil }
            return DiscoveredInterpreter(
                kind: .pyenv,
                url: candidate,
                // Say what was actually resolved, not just what was asked for —
                // "pyenv 3.12.8 (for 3.12)" explains itself; "pyenv 3.12" hides
                // a decision.
                origin: version == requested
                    ? "pyenv \(version)"
                    : "pyenv \(version) (for \(requested))"
            )
        }

        if let exact = interpreter(named: requested) { return exact }

        // Highest installed version matching the prefix, so `3.12` picks
        // `3.12.8` over `3.12.1` — newest patch is what pyenv would choose.
        let installed = (try? fileManager.contentsOfDirectory(
            atPath: versionsDirectory.path
        )) ?? []
        let matches = installed
            .filter { $0.hasPrefix(requested + ".") }
            .sorted { left, right in
                left.compare(right, options: .numeric) == .orderedAscending
            }
        guard let best = matches.last else { return nil }
        return interpreter(named: best)
    }


    /// The usual install locations, in the order a shell would find them.
    ///
    /// Deliberately does not shell out to `which`: a GUI app launched from
    /// Finder inherits a minimal `PATH` that does not include Homebrew, so
    /// asking the shell would give a different answer than asking from a
    /// terminal — and the difference would look like a bug.
    private func systemInterpreters() -> [DiscoveredInterpreter] {
        let locations = [
            ("/opt/homebrew/bin/python3", "Homebrew"),
            ("/usr/local/bin/python3", "Homebrew (Intel)"),
            ("/usr/bin/python3", "system"),
        ]
        return locations.compactMap { path, origin in
            let url = URL(fileURLWithPath: path)
            guard isExecutable(url) else { return nil }
            return DiscoveredInterpreter(kind: .system, url: url, origin: origin)
        }
    }

    private func resolve(_ path: String, relativeTo root: URL) -> URL {
        path.hasPrefix("/")
            ? URL(fileURLWithPath: path)
            : root.appendingPathComponent(path)
    }

    private func isExecutable(_ url: URL) -> Bool {
        fileManager.isExecutableFile(atPath: url.path)
    }
}
