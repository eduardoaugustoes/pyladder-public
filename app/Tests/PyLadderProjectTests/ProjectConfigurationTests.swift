import Foundation
import Testing
@testable import PyLadderProject

private struct TemporaryProject {
    let root: URL

    init() {
        root = URL(fileURLWithPath: NSTemporaryDirectory())
            .appendingPathComponent("pyladder-project-\(UUID().uuidString)")
        try? FileManager.default.createDirectory(at: root, withIntermediateDirectories: true)
    }

    var paths: ProjectPaths { ProjectPaths(root: root) }
    func cleanUp() { try? FileManager.default.removeItem(at: root) }

    @discardableResult
    func makeExecutable(_ relativePath: String) -> URL {
        let url = root.appendingPathComponent(relativePath)
        try? FileManager.default.createDirectory(
            at: url.deletingLastPathComponent(), withIntermediateDirectories: true
        )
        FileManager.default.createFile(
            atPath: url.path, contents: Data("#!/bin/sh\n".utf8),
            attributes: [.posixPermissions: 0o755]
        )
        return url
    }
}

@Suite("ProjectConfiguration — a folder opens with no setup at all")
struct ProjectConfigurationTests {

    @Test("a folder with no .pyladder directory loads defaults, writing nothing")
    func missingConfigurationIsNormal() throws {
        let project = TemporaryProject()
        defer { project.cleanUp() }

        // The first-open case. Demanding a setup step here is how a tool stops
        // being the one you reach for.
        let configuration = try ProjectConfiguration.load(from: project.paths)

        #expect(configuration == ProjectConfiguration())
        #expect(!FileManager.default.fileExists(atPath: project.paths.supportDirectory.path),
                "loading must not create anything on disk")
    }

    @Test("a saved configuration round-trips")
    func roundTrips() throws {
        let project = TemporaryProject()
        defer { project.cleanUp() }

        let original = ProjectConfiguration(
            name: "my-service",
            interpreter: .init(kind: .venv, path: ".venv/bin/python3"),
            entrypoints: [.init(label: "API", file: "src/main.py")],
            exclude: ["**/build"]
        )
        try original.save(to: project.paths)

        #expect(try ProjectConfiguration.load(from: project.paths) == original)
    }

    @Test("saving creates the local directory and ignores it from git")
    func savingSetsUpTheIgnoredLocalDirectory() throws {
        let project = TemporaryProject()
        defer { project.cleanUp() }

        try ProjectConfiguration(name: "x").save(to: project.paths)

        #expect(FileManager.default.fileExists(atPath: project.paths.localDirectory.path))
        // Ignoring our own state without editing the user's .gitignore — that
        // file is theirs, and writing to it would be presumptuous.
        let ignore = try String(contentsOf: project.paths.gitignoreFile, encoding: .utf8)
        #expect(ignore.contains("local/"))
        #expect(!FileManager.default.fileExists(
            atPath: project.root.appendingPathComponent(".gitignore").path
        ), "the project's own .gitignore must not be created or touched")
    }

    @Test("a malformed configuration is reported, never silently replaced")
    func malformedConfigurationIsAnError() throws {
        let project = TemporaryProject()
        defer { project.cleanUp() }
        try FileManager.default.createDirectory(
            at: project.paths.supportDirectory, withIntermediateDirectories: true
        )
        try Data("{ this is not json".utf8).write(to: project.paths.configurationFile)

        // Falling back to defaults would overwrite a hand-edited file on the
        // next save, losing whatever the user was trying to express.
        #expect(throws: ProjectConfigurationError.self) {
            _ = try ProjectConfiguration.load(from: project.paths)
        }
    }

    @Test("an explicit empty exclude list survives, meaning 'hide nothing'")
    func emptyExclusionsAreDistinctFromAbsent() throws {
        let project = TemporaryProject()
        defer { project.cleanUp() }

        // Absent means "use the defaults"; empty means "I want to see
        // everything". Collapsing the two would silently override a real choice.
        try ProjectConfiguration(exclude: []).save(to: project.paths)
        let loaded = try ProjectConfiguration.load(from: project.paths)

        #expect(loaded.exclude == [])
        #expect(loaded.effectiveExclusions.isEmpty)
        #expect(ProjectConfiguration().effectiveExclusions
            == ProjectConfiguration.defaultExclusions)
    }

    @Test("the written file is stable, so committing it does not churn")
    func writesStableJSON() throws {
        let project = TemporaryProject()
        defer { project.cleanUp() }

        let configuration = ProjectConfiguration(
            name: "svc",
            interpreter: .init(kind: .venv, path: ".venv/bin/python3")
        )
        try configuration.save(to: project.paths)
        let first = try Data(contentsOf: project.paths.configurationFile)
        try configuration.save(to: project.paths)
        let second = try Data(contentsOf: project.paths.configurationFile)

        // Unsorted keys would rewrite this committed file on every save and
        // produce a diff even when nothing changed.
        #expect(first == second)
        let text = String(decoding: first, as: UTF8.self)
        #expect(text.hasSuffix("\n"), "a committed file should end with a newline")
    }
}

@Suite("InterpreterDiscovery — proposes, never silently selects (N15)")
struct InterpreterDiscoveryTests {

    @Test("a project venv outranks the system interpreter")
    func venvComesFirst() {
        let project = TemporaryProject()
        defer { project.cleanUp() }
        project.makeExecutable(".venv/bin/python3")

        let candidates = InterpreterDiscovery().candidates(for: project.root)

        #expect(candidates.first?.kind == .venv)
        #expect(candidates.first?.origin == "project .venv")
        // The system Python is still offered — discovery lists options, it does
        // not narrow them to one.
        #expect(candidates.count > 1, "alternatives must remain visible")
    }

    @Test("an explicitly configured interpreter outranks everything discovered")
    func configuredWins() {
        let project = TemporaryProject()
        defer { project.cleanUp() }
        project.makeExecutable(".venv/bin/python3")
        project.makeExecutable("custom/bin/python3")

        let candidates = InterpreterDiscovery().candidates(
            for: project.root,
            configured: .init(kind: .explicit, path: "custom/bin/python3")
        )

        #expect(candidates.first?.kind == .explicit)
        #expect(candidates.first?.url.path.hasSuffix("custom/bin/python3") == true)
    }

    @Test("a configured path that no longer exists is skipped, not fatal")
    func staleConfigurationFallsBack() {
        // A venv gets deleted or a machine changes; the project must still open.
        let project = TemporaryProject()
        defer { project.cleanUp() }
        project.makeExecutable(".venv/bin/python3")

        let candidates = InterpreterDiscovery().candidates(
            for: project.root,
            configured: .init(kind: .explicit, path: "gone/bin/python3")
        )

        #expect(candidates.first?.kind == .venv)
        #expect(!candidates.contains { $0.kind == .explicit })
    }

    @Test("venv is found under any of its common directory names")
    func recognizesCommonVenvNames() {
        for name in [".venv", "venv", ".env", "env"] {
            let project = TemporaryProject()
            defer { project.cleanUp() }
            project.makeExecutable("\(name)/bin/python3")

            let candidates = InterpreterDiscovery().candidates(for: project.root)
            #expect(candidates.first?.kind == .venv, "\(name) should be recognized")
        }
    }

    @Test("a venv with only `python` (no python3) is still found")
    func fallsBackToUnsuffixedPython() {
        let project = TemporaryProject()
        defer { project.cleanUp() }
        project.makeExecutable(".venv/bin/python")

        #expect(InterpreterDiscovery().candidates(for: project.root).first?.kind == .venv)
    }

    @Test("a non-executable file is not an interpreter")
    func ignoresNonExecutables() {
        let project = TemporaryProject()
        defer { project.cleanUp() }
        let path = project.root.appendingPathComponent(".venv/bin/python3")
        try? FileManager.default.createDirectory(
            at: path.deletingLastPathComponent(), withIntermediateDirectories: true
        )
        try? Data("not executable".utf8).write(to: path)

        let candidates = InterpreterDiscovery().candidates(for: project.root)
        #expect(!candidates.contains { $0.kind == .venv })
    }

    @Test("the same binary reached two ways is listed once")
    func deduplicatesByResolvedPath() {
        let project = TemporaryProject()
        defer { project.cleanUp() }
        project.makeExecutable(".venv/bin/python3")

        let candidates = InterpreterDiscovery().candidates(
            for: project.root,
            configured: .init(kind: .explicit, path: ".venv/bin/python3")
        )

        let venvEntries = candidates.filter { $0.url.path.contains(".venv") }
        #expect(venvEntries.count == 1, "one binary, one entry")
        #expect(venvEntries.first?.kind == .explicit, "the better explanation wins")
    }

    @Test("every candidate explains where it came from")
    func candidatesAreLegible() {
        let project = TemporaryProject()
        defer { project.cleanUp() }
        project.makeExecutable(".venv/bin/python3")

        // A silent choice is what makes a wrong interpreter cost an hour. Every
        // option must be able to say what it is.
        for candidate in InterpreterDiscovery().candidates(for: project.root) {
            #expect(!candidate.origin.isEmpty)
        }
    }

    // MARK: pyenv

    /// A pyenv installation with the given versions present.
    private func makePyenv(versions: [String]) -> URL {
        let root = URL(fileURLWithPath: NSTemporaryDirectory())
            .appendingPathComponent("pyenv-\(UUID().uuidString)")
        for version in versions {
            let binary = root.appendingPathComponent("\(version)/bin/python3")
            try? FileManager.default.createDirectory(
                at: binary.deletingLastPathComponent(), withIntermediateDirectories: true
            )
            FileManager.default.createFile(
                atPath: binary.path, contents: Data("#!/bin/sh\n".utf8),
                attributes: [.posixPermissions: 0o755]
            )
        }
        return root
    }

    @Test(".python-version naming a prefix resolves to an installed patch release")
    func pyenvResolvesVersionPrefixes() throws {
        // The real case this repository's own sidecar exposed: `.python-version`
        // says `3.12`, but what is installed is `3.12.8`. Requiring an exact
        // directory name finds nothing at all for most real projects.
        let project = TemporaryProject()
        defer { project.cleanUp() }
        let pyenv = makePyenv(versions: ["2.7.18", "3.10.12", "3.12.1", "3.12.8"])
        defer { try? FileManager.default.removeItem(at: pyenv) }
        try Data("3.12\n".utf8).write(
            to: project.root.appendingPathComponent(".python-version")
        )

        let candidates = InterpreterDiscovery(pyenvVersionsDirectory: pyenv)
            .candidates(for: project.root)
        let resolved = candidates.first { $0.kind == .pyenv }

        #expect(resolved?.url.path.contains("3.12.8") == true,
                "the newest matching patch release should win, as pyenv itself does")
        #expect(resolved?.origin == "pyenv 3.12.8 (for 3.12)",
                "a resolved version must say what it resolved, not hide the decision")
    }

    @Test("an exactly-installed .python-version is used as written")
    func pyenvUsesExactMatch() throws {
        let project = TemporaryProject()
        defer { project.cleanUp() }
        let pyenv = makePyenv(versions: ["3.12.8"])
        defer { try? FileManager.default.removeItem(at: pyenv) }
        try Data("3.12.8".utf8).write(
            to: project.root.appendingPathComponent(".python-version")
        )

        let resolved = InterpreterDiscovery(pyenvVersionsDirectory: pyenv)
            .candidates(for: project.root).first { $0.kind == .pyenv }

        #expect(resolved?.origin == "pyenv 3.12.8")
    }

    @Test("a .python-version with nothing installed to satisfy it is skipped")
    func pyenvWithoutAMatchIsSilent() throws {
        // The sidecar's actual state: it asks for 3.14, which is not installed.
        // Proposing a path that does not exist would be worse than proposing
        // nothing, so discovery stays quiet and the system Python remains.
        let project = TemporaryProject()
        defer { project.cleanUp() }
        let pyenv = makePyenv(versions: ["3.10.12"])
        defer { try? FileManager.default.removeItem(at: pyenv) }
        try Data("3.14\n".utf8).write(
            to: project.root.appendingPathComponent(".python-version")
        )

        let candidates = InterpreterDiscovery(pyenvVersionsDirectory: pyenv)
            .candidates(for: project.root)

        #expect(!candidates.contains { $0.kind == .pyenv })
        #expect(!candidates.isEmpty, "a system interpreter must still be offered")
    }

    @Test("a project venv still outranks a valid pyenv version")
    func venvBeatsPyenv() throws {
        let project = TemporaryProject()
        defer { project.cleanUp() }
        project.makeExecutable(".venv/bin/python3")
        let pyenv = makePyenv(versions: ["3.12.8"])
        defer { try? FileManager.default.removeItem(at: pyenv) }
        try Data("3.12.8".utf8).write(
            to: project.root.appendingPathComponent(".python-version")
        )

        let candidates = InterpreterDiscovery(pyenvVersionsDirectory: pyenv)
            .candidates(for: project.root)

        #expect(candidates.first?.kind == .venv,
                "an environment beside the code is nearly always the right answer")
        #expect(candidates.contains { $0.kind == .pyenv }, "but pyenv stays visible")
    }
}
