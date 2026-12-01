import Foundation

/// Finds the test file that belongs to a production file, and vice versa.
///
/// This exists to automate a loop the user already runs by hand: write a
/// failing test on one side, make it pass on the other, run pytest. Doing that
/// in a single editor means never having to go and find the counterpart — open
/// either file and the other appears beside it.
///
/// **Conventions are guessed, then verified against disk.** Python has no single
/// rule for where tests live, so this proposes candidates in the order projects
/// actually use them and returns the first that exists. Only when nothing exists
/// does it fall back to proposing a path to create.
public struct TestPairing: Sendable {

    /// Which side of the pair a file is on.
    public enum Role: Equatable, Sendable {
        case production
        case test
    }

    /// The result of looking for a file's counterpart.
    public struct Pair: Equatable, Sendable {
        public let file: URL
        public let role: Role
        /// The counterpart, if it exists on disk.
        public let counterpart: URL?
        /// Where the counterpart *would* go. Offered for creation when
        /// `counterpart` is nil — always a concrete path, never a guess the
        /// user has to complete.
        public let proposedCounterpart: URL

        public var counterpartExists: Bool { counterpart != nil }
    }

    private let projectRoot: URL

    public init(projectRoot: URL) {
        self.projectRoot = projectRoot.resolvingSymlinksInPath()
    }

    /// Whether a file is a test, by the naming conventions pytest itself
    /// collects: `test_*.py` and `*_test.py`.
    public static func role(of url: URL) -> Role {
        let stem = url.deletingPathExtension().lastPathComponent
        return stem.hasPrefix("test_") || stem.hasSuffix("_test") ? .test : .production
    }

    /// Find a file's counterpart, or propose where to create one.
    public func pair(for url: URL) -> Pair {
        let file = url.resolvingSymlinksInPath()
        let role = Self.role(of: file)
        let candidates = role == .production
            ? testCandidates(forProduction: file)
            : productionCandidates(forTest: file)

        let existing = candidates.first {
            FileManager.default.fileExists(atPath: $0.path)
        }

        return Pair(
            file: file,
            role: role,
            // Resolved, so a path built by appending compares equal to the same
            // path built by enumerating a directory. On macOS the temp
            // directory is reached as both /var/… and /private/var/…, and
            // comparing the unresolved forms silently fails.
            counterpart: existing?.resolvingSymlinksInPath(),
            // The first candidate is the most conventional, so it is the one to
            // create when none exists.
            proposedCounterpart: candidates.first ?? file
        )
    }

    /// Where a production file's tests might live, most conventional first.
    ///
    /// The flattened layout comes first because it is what real projects use:
    /// `src/mypackage/grader.py` is tested by `tests/test_grader.py`, not
    /// `tests/src/mypackage/test_grader.py`. Verified against this repository's
    /// own sidecar, which has exactly that shape.
    private func testCandidates(forProduction url: URL) -> [URL] {
        let stem = url.deletingPathExtension().lastPathComponent
        let relative = relativeComponents(of: url)

        var candidates: [URL] = []

        // tests/test_<name>.py — the flattened layout.
        candidates.append(
            projectRoot.appendingPathComponent("tests/test_\(stem).py")
        )

        // tests/<mirrored dirs>/test_<name>.py — for projects that mirror the
        // package tree under tests/.
        //
        // Both `src/` and the package directory itself are dropped, because
        // neither appears in the test's path: `bestofn/task/semantics.py` is
        // tested by `tests/task/test_semantics.py`, not
        // `tests/bestofn/task/…`. Every prefix is tried rather than guessed,
        // since which of them a project uses is exactly what varies.
        let directories = Array(relative.dropLast())
        for dropped in 0...max(directories.count, 0) where dropped <= directories.count {
            let mirrored = Array(directories.dropFirst(dropped))
            let path = (["tests"] + mirrored + ["test_\(stem).py"])
                .joined(separator: "/")
            candidates.append(projectRoot.appendingPathComponent(path))
        }

        // test/ singular — less common, but real.
        candidates.append(projectRoot.appendingPathComponent("test/test_\(stem).py"))

        // Beside the file — the layout small projects and Go-influenced ones use.
        let directory = url.deletingLastPathComponent()
        candidates.append(directory.appendingPathComponent("test_\(stem).py"))
        candidates.append(directory.appendingPathComponent("\(stem)_test.py"))

        return candidates
    }

    /// Where a test file's subject might live.
    ///
    /// Harder than the forward direction: `tests/test_grader.py` gives the name
    /// `grader` but no package path, so every plausible source root is tried.
    /// A test named for something that is not a module — `test_integration.py`,
    /// or this repo's `test_all_atoms_gradeable.py` — simply finds nothing,
    /// which is the honest answer.
    private func productionCandidates(forTest url: URL) -> [URL] {
        let stem = url.deletingPathExtension().lastPathComponent
        let name = stem.hasPrefix("test_")
            ? String(stem.dropFirst("test_".count))
            : String(stem.dropLast("_test".count))

        var candidates: [URL] = []

        // The test's own path below `tests/` — `tests/task/test_x.py` gives
        // `task/x.py`. This is the sub-path the source shares; what it does not
        // give is which package that sub-path sits inside.
        var relative = relativeComponents(of: url).dropLast()
        if relative.first == "tests" || relative.first == "test" {
            relative = relative.dropFirst()
        }
        let subPath = Array(relative)

        // Try that sub-path inside every plausible package root.
        //
        // A test names its subject but never its package, so the package has to
        // be found rather than assumed. Only `src/` was tried at first, which
        // failed on the very first real project it met: `llm-lab` keeps its
        // package at the root as `bestofn/`, so `tests/task/test_semantics.py`
        // reported "no source" while `bestofn/task/semantics.py` sat visible in
        // the file tree beside it.
        for packageRoot in packageRoots() {
            let path = (subPath + ["\(name).py"]).joined(separator: "/")
            candidates.append(packageRoot.appendingPathComponent(path))
        }

        // The sub-path relative to the project root, for a project whose
        // sources are not under a package directory at all.
        if !subPath.isEmpty {
            candidates.append(projectRoot.appendingPathComponent(
                (subPath + ["\(name).py"]).joined(separator: "/")
            ))
        }

        // Flat layouts, and a test sitting beside its own source.
        candidates.append(projectRoot.appendingPathComponent("\(name).py"))
        candidates.append(url.deletingLastPathComponent()
            .appendingPathComponent("\(name).py"))

        return candidates
    }

    /// Directories a package's modules might live under, nearest convention
    /// first: `src/`'s children, then the project's own top-level directories.
    ///
    /// Test and tooling directories are skipped — a source file is not going to
    /// be found inside `tests/`, and offering it would be noise.
    private func packageRoots() -> [URL] {
        var roots: [URL] = []
        let manager = FileManager.default

        let sourceDirectory = projectRoot.appendingPathComponent("src")
        if let packages = try? manager.contentsOfDirectory(
            at: sourceDirectory, includingPropertiesForKeys: [.isDirectoryKey]
        ) {
            roots.append(contentsOf: packages.filter(isDirectory))
        }

        if let entries = try? manager.contentsOfDirectory(
            at: projectRoot, includingPropertiesForKeys: [.isDirectoryKey]
        ) {
            roots.append(contentsOf: entries.filter { entry in
                isDirectory(entry) && !Self.nonPackageDirectories.contains(
                    entry.lastPathComponent
                ) && !entry.lastPathComponent.hasPrefix(".")
            })
        }
        return roots
    }

    private func isDirectory(_ url: URL) -> Bool {
        (try? url.resourceValues(forKeys: [.isDirectoryKey]))?.isDirectory ?? false
    }

    /// Directories that never contain the module a test is written against.
    private static let nonPackageDirectories: Set<String> = [
        "tests", "test", "docs", "doc", "build", "dist", "node_modules",
        "venv", "env", "scripts", "examples", "notebooks",
    ]

    private func relativeComponents(of url: URL) -> [String] {
        let path = url.resolvingSymlinksInPath().path
        let rootPath = projectRoot.path + "/"
        guard path.hasPrefix(rootPath) else { return [] }
        return String(path.dropFirst(rootPath.count)).components(separatedBy: "/")
    }
}

// MARK: - Creating a missing counterpart

extension TestPairing {

    /// Seed content for a newly created counterpart.
    ///
    /// A test file starts with a failing test rather than an empty buffer: an
    /// empty file is a blank page, while a red test is the first step of the
    /// loop already taken. The import is a guess — the module may not be
    /// importable by that name — but it is the guess that is right most often,
    /// and it is one line to fix when wrong.
    public static func seedContent(for url: URL, role: Role, subject: URL?) -> String {
        switch role {
        case .test:
            let module = subject?.deletingPathExtension().lastPathComponent ?? "module"
            return """
                from \(module) import *


                def test_\(module):
                    assert False, "write the test first"

                """
        case .production:
            return ""
        }
    }

    /// Create a counterpart file, including any directories it needs.
    ///
    /// Refuses to overwrite: this is called to fill a gap, and a file already
    /// there means the gap was filled by someone else.
    @discardableResult
    public func createCounterpart(for pair: Pair) throws -> URL {
        let target = pair.proposedCounterpart
        guard !FileManager.default.fileExists(atPath: target.path) else {
            return target
        }

        try FileManager.default.createDirectory(
            at: target.deletingLastPathComponent(), withIntermediateDirectories: true
        )

        let counterpartRole: Role = pair.role == .production ? .test : .production
        let content = Self.seedContent(
            for: target,
            role: counterpartRole,
            subject: pair.role == .production ? pair.file : nil
        )
        try Data(content.utf8).write(to: target, options: .atomic)
        return target
    }
}
