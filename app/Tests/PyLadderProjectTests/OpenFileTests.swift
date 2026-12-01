import Foundation
import Testing
@testable import PyLadderProject

private struct TemporaryTree {
    let root: URL

    init(_ files: [String: String] = [:], directories: [String] = []) {
        root = URL(fileURLWithPath: NSTemporaryDirectory())
            .appendingPathComponent("pyladder-openfile-\(UUID().uuidString)")
        try? FileManager.default.createDirectory(at: root, withIntermediateDirectories: true)
        for directory in directories {
            try? FileManager.default.createDirectory(
                at: root.appendingPathComponent(directory), withIntermediateDirectories: true
            )
        }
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

@Suite("Opening a file from Finder — which project does it belong to?")
struct ProjectRootTests {

    @Test("a file under a .pyladder project opens that project, not its own folder")
    func nearestPyLadderMarkerWins() {
        let tree = TemporaryTree(["src/pkg/mod.py": "x = 1"], directories: [".pyladder"])
        defer { tree.cleanUp() }
        #expect(ProjectRoot.locate(for: tree.url("src/pkg/mod.py")).path == tree.root.resolvingSymlinksInPath().path)
    }

    @Test("a git checkout without .pyladder is still one project")
    func gitMarkerCounts() {
        let tree = TemporaryTree(["docs/README.md": "# hi"], directories: [".git"])
        defer { tree.cleanUp() }
        #expect(ProjectRoot.locate(for: tree.url("docs/README.md")).path == tree.root.resolvingSymlinksInPath().path)
    }

    @Test("the innermost marker wins when projects nest")
    func innermostMarkerWins() {
        let tree = TemporaryTree(["inner/a.py": ""], directories: [".git", "inner/.pyladder"])
        defer { tree.cleanUp() }
        #expect(ProjectRoot.locate(for: tree.url("inner/a.py")).path == tree.url("inner").resolvingSymlinksInPath().path)
    }

    @Test("a loose file with no marker above it uses its own folder")
    func looseFileUsesParent() {
        let tree = TemporaryTree(["notes/todo.md": "- [ ]"])
        defer { tree.cleanUp() }
        // Bounded by the temp tree so the search never climbs into the real home directory,
        // where a stray .git would make this test depend on the machine.
        #expect(ProjectRoot.locate(for: tree.url("notes/todo.md"), stoppingAt: tree.root).path
                == tree.url("notes").resolvingSymlinksInPath().path)
    }
}

@Suite("ProjectSession.openFile — Finder hands us a file, not a folder")
@MainActor
struct OpenFileSessionTests {

    @Test("with no project open, the file's project is opened and the file becomes the active tab")
    func opensProjectThenFile() {
        let tree = TemporaryTree(["src/mod.py": "x = 1"], directories: [".pyladder"])
        defer { tree.cleanUp() }
        let session = ProjectSession()

        session.openFile(tree.url("src/mod.py"))

        #expect(session.root?.path == tree.root.resolvingSymlinksInPath().path)
        #expect(session.activeDocument?.url.resolvingSymlinksInPath() == tree.url("src/mod.py").resolvingSymlinksInPath())
        #expect(session.productionDocument === session.activeDocument)
    }

    @Test("a Markdown file lands in the preview split, as a tree click would")
    func markdownOpensInPreviewMode() {
        let tree = TemporaryTree(["README.md": "# hi"], directories: [".pyladder"])
        defer { tree.cleanUp() }
        let session = ProjectSession()

        session.openFile(tree.url("README.md"))

        #expect(session.markdownDocument?.url.lastPathComponent == "README.md")
    }

    @Test("a file inside the current project just becomes a tab; the project is not reopened")
    func fileInsideCurrentProjectKeepsTabs() {
        let tree = TemporaryTree(["a.py": "", "b.py": ""], directories: [".pyladder"])
        defer { tree.cleanUp() }
        let session = ProjectSession()
        session.open(tree.root)
        session.openDocument(at: tree.url("a.py"))

        session.openFile(tree.url("b.py"))

        #expect(session.openDocuments.count == 2)
        #expect(session.activeDocument?.url.lastPathComponent == "b.py")
    }

    @Test("a file from another project switches projects")
    func fileOutsideCurrentProjectSwitches() {
        let first = TemporaryTree(["a.py": ""], directories: [".pyladder"])
        let second = TemporaryTree(["b.py": ""], directories: [".pyladder"])
        defer { first.cleanUp(); second.cleanUp() }
        let session = ProjectSession()
        session.open(first.root)
        session.openDocument(at: first.url("a.py"))

        session.openFile(second.url("b.py"))

        #expect(session.root?.path == second.root.resolvingSymlinksInPath().path)
        #expect(session.openDocuments.map(\.url.lastPathComponent) == ["b.py"])
    }
}

@Suite("OpenFileRequests — the queue between the app delegate and the workspace")
@MainActor
struct OpenFileRequestsTests {

    @Test("files received before the workspace exists are kept until drained")
    func keepsUntilDrained() {
        let requests = OpenFileRequests()
        let a = URL(fileURLWithPath: "/tmp/a.py")
        let b = URL(fileURLWithPath: "/tmp/b.md")

        requests.receive([a])
        requests.receive([b])

        #expect(requests.pending == [a, b])
        #expect(requests.drain() == [a, b])
        #expect(requests.pending.isEmpty)
        #expect(requests.drain().isEmpty)
    }
}
