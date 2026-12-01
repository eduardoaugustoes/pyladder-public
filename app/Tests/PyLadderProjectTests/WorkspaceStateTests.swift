import Foundation
import Testing
@testable import PyLadderProject

@Suite("Reopening a project puts you back where you were", .serialized)
@MainActor
struct WorkspaceStateTests {

    private func makeProject() -> URL {
        let root = URL(fileURLWithPath: NSTemporaryDirectory())
            .appendingPathComponent("state-\(UUID().uuidString)")
            .resolvingSymlinksInPath()
        for path in ["src/calc/arithmetic.py", "tests/task/test_arithmetic.py",
                     "README.md", "pyproject.toml"] {
            let url = root.appendingPathComponent(path)
            try? FileManager.default.createDirectory(
                at: url.deletingLastPathComponent(), withIntermediateDirectories: true
            )
            try? Data("x = 1\n".utf8).write(to: url)
        }
        return root
    }

    @Test("the files you had open are open again")
    func restoresOpenFiles() {
        let root = makeProject()
        defer { try? FileManager.default.removeItem(at: root) }

        let first = ProjectSession()
        first.open(root)
        first.openDocument(at: root.appendingPathComponent("src/calc/arithmetic.py"))
        first.openDocument(at: root.appendingPathComponent("README.md"))

        let second = ProjectSession()
        second.open(root)

        let names = Set(second.openDocuments.map(\.url.lastPathComponent))
        #expect(names.contains("arithmetic.py"))
        #expect(names.contains("README.md"))
    }

    @Test("state is written to the git-ignored half of .pyladder")
    func writesToLocalOnly() {
        // Which files *you* had open is not a fact about the project, and
        // committing it would put one person's window state in everybody's
        // checkout.
        let root = makeProject()
        defer { try? FileManager.default.removeItem(at: root) }

        let session = ProjectSession()
        session.open(root)
        session.openDocument(at: root.appendingPathComponent("README.md"))

        let paths = ProjectPaths(root: root)
        #expect(FileManager.default.fileExists(
            atPath: paths.localDirectory.appendingPathComponent("workspace.json").path
        ))
        let ignore = try? String(contentsOf: paths.gitignoreFile, encoding: .utf8)
        #expect(ignore?.contains("local/") == true, "and it is ignored")
    }

    @Test("a file deleted between sessions is quietly not reopened")
    func skipsVanishedFiles() {
        // Not an error to explain — the file is simply gone.
        let root = makeProject()
        defer { try? FileManager.default.removeItem(at: root) }

        let first = ProjectSession()
        first.open(root)
        first.openDocument(at: root.appendingPathComponent("README.md"))
        try? FileManager.default.removeItem(at: root.appendingPathComponent("README.md"))

        let second = ProjectSession()
        second.open(root)

        #expect(!second.openDocuments.contains { $0.url.lastPathComponent == "README.md" })
        #expect(second.problems.isEmpty, "a missing file is not a problem to report")
    }

    @Test("expanded folders and focus mode come back")
    func restoresViewState() {
        let root = makeProject()
        defer { try? FileManager.default.removeItem(at: root) }

        let first = ProjectSession()
        first.open(root)
        first.expandedFolders = [root.appendingPathComponent("src")]
        first.isFocusMode = true

        let second = ProjectSession()
        second.open(root)

        #expect(second.expandedFolders.contains(root.appendingPathComponent("src")))
        #expect(second.isFocusMode)
    }

    @Test("a restored folder can produce the children the tree draws")
    func restoredExpansionHasChildrenToShow() {
        // Restoring the *flag* is not restoring the folder. The tree loaded a
        // row's children inside its click handler, so a folder that came back
        // expanded drew a down-chevron with nothing under it: state said open,
        // but no click had ever run to fill it. What matters is that the row's
        // source of children answers for a folder nobody clicked.
        let root = makeProject()
        defer { try? FileManager.default.removeItem(at: root) }

        let first = ProjectSession()
        first.open(root)
        first.expandedFolders = [root.appendingPathComponent("src")]

        let second = ProjectSession()
        second.open(root)

        for folder in second.expandedFolders {
            #expect(!second.children(of: folder).isEmpty,
                    "\(folder.lastPathComponent) is expanded but has nothing to draw")
        }
    }

    @Test("a project opened for the first time restores nothing")
    func firstOpenIsClean() {
        let root = makeProject()
        defer { try? FileManager.default.removeItem(at: root) }

        let session = ProjectSession()
        session.open(root)

        #expect(session.openDocuments.isEmpty)
        #expect(!session.isFocusMode)
    }

    @Test("stored paths are relative, so a moved project still restores")
    func pathsAreRelative() throws {
        let root = makeProject()
        defer { try? FileManager.default.removeItem(at: root) }

        let session = ProjectSession()
        session.open(root)
        session.openDocument(at: root.appendingPathComponent("src/calc/arithmetic.py"))

        // Decoded rather than string-matched: JSONEncoder escapes forward
        // slashes as `\/`, so the raw text never contains the plain path even
        // when the stored value is exactly right.
        let stored = WorkspaceState.load(from: ProjectPaths(root: root))

        #expect(stored.openFiles == ["src/calc/arithmetic.py"])
        #expect(stored.activeFile == "src/calc/arithmetic.py")
        #expect(!stored.openFiles.contains { $0.hasPrefix("/") },
                "an absolute path would not survive the project being moved")
    }
}
