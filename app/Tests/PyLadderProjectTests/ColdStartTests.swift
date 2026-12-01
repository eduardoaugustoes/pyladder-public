import Foundation
import Testing
@testable import PyLadderProject
@testable import PyLadderDocument

/// A project that has never seen PyLadder, walked end to end.
///
/// Everything here is covered in pieces elsewhere. This exists because the
/// pieces being individually right does not mean a first run works — and the
/// first run is the only one a new project ever gets.
@Suite("Opening a project for the very first time", .serialized)
@MainActor
struct ColdStartTests {

    private func makeUntouchedProject() -> URL {
        let root = URL(fileURLWithPath: NSTemporaryDirectory())
            .appendingPathComponent("cold-\(UUID().uuidString)")
            .resolvingSymlinksInPath()
        let source = root.appendingPathComponent("src/calc/arithmetic.py")
        try? FileManager.default.createDirectory(
            at: source.deletingLastPathComponent(), withIntermediateDirectories: true
        )
        try? Data("def add(a, b):\n    return 0\n".utf8).write(to: source)
        try? Data("# Notes\n\nA **markdown** file.\n".utf8)
            .write(to: root.appendingPathComponent("README.md"))
        return root
    }

    @Test("a folder with no configuration opens, and none is written")
    func opensWithoutCeremony() {
        // A tool that demands setup before it will show you your own code is a
        // tool you stop opening.
        let root = makeUntouchedProject()
        defer { try? FileManager.default.removeItem(at: root) }

        let session = ProjectSession()
        session.open(root)

        #expect(session.root != nil)
        #expect(session.tree != nil)
        #expect(!FileManager.default.fileExists(
            atPath: root.appendingPathComponent(".pyladder").path
        ), "opening must not write to the user's project")
    }

    @Test("an interpreter is proposed with its alternatives still visible")
    func proposesAnInterpreter() {
        let root = makeUntouchedProject()
        defer { try? FileManager.default.removeItem(at: root) }

        let session = ProjectSession()
        session.open(root)

        #expect(session.selectedInterpreter != nil, "a project must be runnable at once")
        #expect(session.interpreterCandidates.count > 1,
                "the choice stays inspectable (N15)")
        #expect(session.selectedInterpreter?.origin.isEmpty == false,
                "and every candidate says where it came from")
    }

    @Test("the TDD loop is reachable from a project with no tests at all")
    func offersAndCreatesTests() throws {
        let root = makeUntouchedProject()
        defer { try? FileManager.default.removeItem(at: root) }

        let session = ProjectSession()
        session.open(root)
        session.openPair(for: root.appendingPathComponent("src/calc/arithmetic.py"))

        #expect(session.productionDocument != nil)
        #expect(session.missingCounterpart?.url.lastPathComponent == "test_arithmetic.py",
                "the offer names the conventional path")

        let created = try #require(session.createMissingCounterpart())
        #expect(created.text.contains("assert False"), "a created test starts red")
        #expect(session.tree?.children?.contains { $0.name == "tests" } == true,
                "and the new folder appears without reopening the project")
    }

    @Test("markdown opens beside a preview rather than looking for tests")
    func markdownTakesItsOwnShape() {
        let root = makeUntouchedProject()
        defer { try? FileManager.default.removeItem(at: root) }

        let session = ProjectSession()
        session.open(root)
        session.openPair(for: root.appendingPathComponent("README.md"))

        #expect(session.splitMode == .markdown)
        #expect(session.missingCounterpart == nil, "it pairs with its own rendering")
    }

    @Test("reopening the project finds the test that was created")
    func stateSurvivesReopening() throws {
        let root = makeUntouchedProject()
        defer { try? FileManager.default.removeItem(at: root) }
        let module = root.appendingPathComponent("src/calc/arithmetic.py")

        let first = ProjectSession()
        first.open(root)
        first.openPair(for: module)
        _ = first.createMissingCounterpart()

        // A fresh session, as if the app had been relaunched.
        let second = ProjectSession()
        second.open(root)
        second.openPair(for: module)

        #expect(second.testDocument?.url.lastPathComponent == "test_arithmetic.py")
        #expect(second.missingCounterpart == nil, "it exists now, so nothing to offer")
        // Recents deliberately excludes temp directories, so a fixture is not
        // listed — that guard is what stopped test runs from crowding real
        // projects out of the user's list.
    }

    @Test("the file switcher reaches every file from a few letters")
    func fileSwitcherWorksImmediately() {
        // Focus mode hides the tree, so this is the only way to a file. If it
        // did not work on a fresh project, the mode would be a dead end.
        let root = makeUntouchedProject()
        defer { try? FileManager.default.removeItem(at: root) }

        let finder = FileFinder(root: root)
        let files = finder.indexFiles()

        #expect(files.count >= 2)
        #expect(finder.match("arith", in: files).first?.name == "arithmetic.py")
        #expect(finder.match("readme", in: files).first?.name == "README.md")
    }
}
