import Foundation
import Testing
@testable import PyLadderProject

private struct TemporaryWorkspace {
    let root: URL

    init(_ files: [String: String] = [:]) {
        root = URL(fileURLWithPath: NSTemporaryDirectory())
            .appendingPathComponent("pyladder-session-\(UUID().uuidString)")
        try? FileManager.default.createDirectory(at: root, withIntermediateDirectories: true)
        for (path, contents) in files {
            let url = root.appendingPathComponent(path)
            try? FileManager.default.createDirectory(
                at: url.deletingLastPathComponent(), withIntermediateDirectories: true
            )
            try? Data(contents.utf8).write(to: url)
        }
    }

    func url(_ path: String) -> URL { root.appendingPathComponent(path) }
    func cleanUp() { try? FileManager.default.removeItem(at: root) }
}

@Suite("ProjectSession — the workspace's headless brain")
@MainActor
struct ProjectSessionTests {

    @Test("opening a folder with no configuration works and writes nothing")
    func opensUnconfiguredFolder() {
        let workspace = TemporaryWorkspace(["main.py": "print('hi')\n"])
        defer { workspace.cleanUp() }

        let session = ProjectSession()
        session.open(workspace.root)

        #expect(session.root != nil)
        #expect(session.tree?.children?.contains { $0.name == "main.py" } == true)
        #expect(session.problems.isEmpty)
        #expect(!FileManager.default.fileExists(
            atPath: workspace.url(".pyladder").path
        ), "opening must not write to the user's project")
    }

    @Test("a malformed configuration is surfaced, not swallowed")
    func malformedConfigurationBecomesAProblem() throws {
        let workspace = TemporaryWorkspace()
        defer { workspace.cleanUp() }
        try FileManager.default.createDirectory(
            at: workspace.url(".pyladder"), withIntermediateDirectories: true
        )
        try Data("{ broken".utf8).write(to: workspace.url(".pyladder/project.json"))

        let session = ProjectSession()
        session.open(workspace.root)

        // The project still opens — a bad config must not lock you out of your
        // own code — but the failure is visible rather than silent.
        #expect(session.root != nil)
        #expect(session.problems.count == 1)
    }

    @Test("opening the same file twice focuses the existing tab")
    func doesNotOpenTheSameFileTwice() {
        // Two buffers over one file would each be able to overwrite the other.
        let workspace = TemporaryWorkspace(["main.py": "x = 1\n"])
        defer { workspace.cleanUp() }

        let session = ProjectSession()
        session.open(workspace.root)
        let first = session.openDocument(at: workspace.url("main.py"))
        let second = session.openDocument(at: workspace.url("main.py"))

        #expect(session.openDocuments.count == 1)
        #expect(first === second)
    }

    @Test("a file that cannot be decoded is reported, not opened")
    func undecodableFileBecomesAProblem() throws {
        let workspace = TemporaryWorkspace()
        defer { workspace.cleanUp() }
        try Data([0x61, 0xFF, 0xFE]).write(to: workspace.url("binary.py"))

        let session = ProjectSession()
        session.open(workspace.root)
        let document = session.openDocument(at: workspace.url("binary.py"))

        #expect(document == nil)
        #expect(session.openDocuments.isEmpty)
        #expect(session.problems.count == 1)
    }

    @Test("closing a tab with unsaved work is refused unless told to discard")
    func refusesToDiscardUnsavedWork() {
        let workspace = TemporaryWorkspace(["main.py": "x = 1\n"])
        defer { workspace.cleanUp() }

        let session = ProjectSession()
        session.open(workspace.root)
        let document = session.openDocument(at: workspace.url("main.py"))
        document?.recordHumanEdit(text: "x = 2\n")

        #expect(session.closeWouldDiscardChanges(at: 0))
        #expect(!session.closeDocument(at: 0), "must not silently discard")
        #expect(session.openDocuments.count == 1)

        // Only an explicit decision closes it.
        #expect(session.closeDocument(at: 0, discardingChanges: true))
        #expect(session.openDocuments.isEmpty)
    }

    @Test("unsaved work anywhere blocks quitting")
    func reportsUnsavedChanges() {
        let workspace = TemporaryWorkspace(["a.py": "1\n", "b.py": "2\n"])
        defer { workspace.cleanUp() }

        let session = ProjectSession()
        session.open(workspace.root)
        session.openDocument(at: workspace.url("a.py"))
        let b = session.openDocument(at: workspace.url("b.py"))

        #expect(!session.hasUnsavedChanges)
        b?.recordHumanEdit(text: "changed\n")
        #expect(session.hasUnsavedChanges, "a dirty tab must block termination (N6)")
    }

    @Test("closing a tab keeps the selection meaningful")
    func selectionSurvivesClosing() {
        let workspace = TemporaryWorkspace(["a.py": "1\n", "b.py": "2\n", "c.py": "3\n"])
        defer { workspace.cleanUp() }

        let session = ProjectSession()
        session.open(workspace.root)
        for name in ["a.py", "b.py", "c.py"] {
            session.openDocument(at: workspace.url(name))
        }
        #expect(session.activeIndex == 2)

        // Closing a tab to the left shifts the active one down with it.
        session.selectDocument(at: 2)
        _ = session.closeDocument(at: 0)
        #expect(session.activeIndex == 1)
        #expect(session.activeDocument?.url.lastPathComponent == "c.py")

        // Closing the last remaining tab clears the selection entirely.
        _ = session.closeDocument(at: 0)
        _ = session.closeDocument(at: 0)
        #expect(session.activeIndex == nil)
        #expect(session.activeDocument == nil)
    }

    @Test("opening another project closes the previous project's tabs")
    func switchingProjectsClosesTabs() {
        let first = TemporaryWorkspace(["a.py": "1\n"])
        let second = TemporaryWorkspace(["b.py": "2\n"])
        defer { first.cleanUp(); second.cleanUp() }

        let session = ProjectSession()
        session.open(first.root)
        session.openDocument(at: first.url("a.py"))
        #expect(session.openDocuments.count == 1)

        // Tabs belong to a project, not to the window.
        session.open(second.root)
        #expect(session.openDocuments.isEmpty)
        #expect(session.activeIndex == nil)
    }

    @Test("an interpreter is proposed and every alternative stays visible")
    func proposesInterpreterWithoutHidingAlternatives() {
        let workspace = TemporaryWorkspace()
        defer { workspace.cleanUp() }
        let python = workspace.url(".venv/bin/python3")
        try? FileManager.default.createDirectory(
            at: python.deletingLastPathComponent(), withIntermediateDirectories: true
        )
        FileManager.default.createFile(
            atPath: python.path, contents: Data("#!/bin/sh\n".utf8),
            attributes: [.posixPermissions: 0o755]
        )

        let session = ProjectSession()
        session.open(workspace.root)

        #expect(session.selectedInterpreter?.kind == .venv)
        #expect(session.interpreterCandidates.count > 1,
                "alternatives must remain listed, so the choice is inspectable (N15)")
    }

    @Test("choosing an interpreter inside the project stores a portable path")
    func remembersInterpreterRelatively() throws {
        let workspace = TemporaryWorkspace()
        defer { workspace.cleanUp() }
        let python = workspace.url(".venv/bin/python3")
        try FileManager.default.createDirectory(
            at: python.deletingLastPathComponent(), withIntermediateDirectories: true
        )
        FileManager.default.createFile(
            atPath: python.path, contents: Data("#!/bin/sh\n".utf8),
            attributes: [.posixPermissions: 0o755]
        )

        let session = ProjectSession()
        session.open(workspace.root)
        let venv = try #require(session.interpreterCandidates.first { $0.kind == .venv })
        try session.selectInterpreter(venv)

        // Absolute would be wrong for everyone but its author once committed.
        #expect(session.configuration.interpreter?.path == ".venv/bin/python3")
        let reloaded = try ProjectConfiguration.load(
            from: ProjectPaths(root: workspace.root)
        )
        #expect(reloaded.interpreter?.path == ".venv/bin/python3")
    }

    // MARK: The TDD pair

    @Test("opening a production file opens its test beside it")
    func openingProductionOpensItsTest() {
        let workspace = TemporaryWorkspace([
            "src/pkg/calculator.py": "def add(a, b):\n    return a + b\n",
            "tests/test_calculator.py": "def test_add():\n    assert True\n",
        ])
        defer { workspace.cleanUp() }

        let session = ProjectSession()
        session.open(workspace.root)
        session.openPair(for: workspace.url("src/pkg/calculator.py"))

        #expect(session.productionDocument?.url.lastPathComponent == "calculator.py")
        #expect(session.testDocument?.url.lastPathComponent == "test_calculator.py")
        #expect(session.missingCounterpart == nil)
        #expect(session.openDocuments.count == 2)
    }

    @Test("opening a test file opens its subject beside it")
    func openingTestOpensItsSubject() {
        let workspace = TemporaryWorkspace([
            "src/pkg/calculator.py": "def add(a, b):\n    return a + b\n",
            "tests/test_calculator.py": "def test_add():\n    assert True\n",
        ])
        defer { workspace.cleanUp() }

        let session = ProjectSession()
        session.open(workspace.root)
        session.openPair(for: workspace.url("tests/test_calculator.py"))

        // Each file lands in the pane its ROLE dictates, not the pane decided
        // by which one was clicked — so the test is always on the same side.
        #expect(session.testDocument?.url.lastPathComponent == "test_calculator.py")
        #expect(session.productionDocument?.url.lastPathComponent == "calculator.py")
    }

    @Test("the file that was asked for keeps focus")
    func focusStaysOnTheRequestedFile() {
        let workspace = TemporaryWorkspace([
            "src/pkg/thing.py": "x = 1\n",
            "tests/test_thing.py": "def test_x():\n    pass\n",
        ])
        defer { workspace.cleanUp() }

        let session = ProjectSession()
        session.open(workspace.root)
        session.openPair(for: workspace.url("tests/test_thing.py"))

        // Opening the counterpart is help, not a change of subject.
        #expect(session.activeDocument?.url.lastPathComponent == "test_thing.py")
    }

    @Test("a missing test still opens the split, offering to create one")
    func missingCounterpartIsOffered() {
        // The answer to "there are no tests for this" should be one click, not
        // a detour through the filesystem.
        let workspace = TemporaryWorkspace(["src/pkg/newthing.py": "x = 1\n"])
        defer { workspace.cleanUp() }

        let session = ProjectSession()
        session.open(workspace.root)
        session.openPair(for: workspace.url("src/pkg/newthing.py"))

        #expect(session.productionDocument != nil)
        #expect(session.testDocument == nil)
        let missing = session.missingCounterpart
        #expect(missing?.role == .test)
        #expect(missing?.url.lastPathComponent == "test_newthing.py")
    }

    @Test("creating the missing test opens it, already failing")
    func createsMissingCounterpart() throws {
        let workspace = TemporaryWorkspace(["src/pkg/newthing.py": "x = 1\n"])
        defer { workspace.cleanUp() }

        let session = ProjectSession()
        session.open(workspace.root)
        session.openPair(for: workspace.url("src/pkg/newthing.py"))
        let created = session.createMissingCounterpart()

        #expect(created != nil)
        #expect(session.testDocument === created)
        #expect(session.missingCounterpart == nil)
        // A red test is the first step of the loop already taken.
        #expect(created?.text.contains("assert False") == true)
        // And it is focused, because that is where the next keystroke goes.
        #expect(session.activeDocument === created)
    }

    @Test("the new test appears in the file tree without reopening the project")
    func createdCounterpartAppearsInTree() {
        let workspace = TemporaryWorkspace(["src/pkg/newthing.py": "x = 1\n"])
        defer { workspace.cleanUp() }

        let session = ProjectSession()
        session.open(workspace.root)
        session.openPair(for: workspace.url("src/pkg/newthing.py"))
        _ = session.createMissingCounterpart()

        #expect(session.tree?.children?.contains { $0.name == "tests" } == true)
    }

    @Test("closing a tab clears the pane it was showing in")
    func closingClearsItsPane() {
        // Otherwise the split would render a buffer that no tab refers to.
        let workspace = TemporaryWorkspace([
            "src/pkg/thing.py": "x = 1\n",
            "tests/test_thing.py": "def test_x():\n    pass\n",
        ])
        defer { workspace.cleanUp() }

        let session = ProjectSession()
        session.open(workspace.root)
        session.openPair(for: workspace.url("src/pkg/thing.py"))
        #expect(session.testDocument != nil)

        let testIndex = try? #require(
            session.openDocuments.firstIndex { $0.url.lastPathComponent == "test_thing.py" }
        )
        _ = session.closeDocument(at: testIndex ?? 0)

        #expect(session.testDocument == nil)
        #expect(session.productionDocument != nil, "the other pane is untouched")
    }

    @Test("switching projects clears the pair")
    func switchingProjectsClearsThePair() {
        let first = TemporaryWorkspace(["src/pkg/a.py": "1\n"])
        let second = TemporaryWorkspace(["src/pkg/b.py": "2\n"])
        defer { first.cleanUp(); second.cleanUp() }

        let session = ProjectSession()
        session.open(first.root)
        session.openPair(for: first.url("src/pkg/a.py"))
        #expect(session.productionDocument != nil)

        session.open(second.root)
        #expect(session.productionDocument == nil)
        #expect(session.testDocument == nil)
        #expect(session.missingCounterpart == nil)
    }

    @Test("closing the project clears everything")
    func closeResets() {
        let workspace = TemporaryWorkspace(["a.py": "1\n"])
        defer { workspace.cleanUp() }

        let session = ProjectSession()
        session.open(workspace.root)
        session.openDocument(at: workspace.url("a.py"))
        session.close()

        #expect(session.root == nil)
        #expect(session.tree == nil)
        #expect(session.openDocuments.isEmpty)
        #expect(session.selectedInterpreter == nil)
    }
}
