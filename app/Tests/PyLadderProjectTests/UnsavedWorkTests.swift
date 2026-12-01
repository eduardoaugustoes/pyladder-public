import Foundation
import Testing
@testable import PyLadderDocument
@testable import PyLadderProject

/// N6 — the app must not lose work at quit.
///
/// The alert itself is AppKit and cannot be driven headlessly, so what is tested
/// here is the decision the alert is asked about: which documents are dirty, and
/// whether saving them all actually succeeds. Those are the parts that can be
/// wrong in a way that loses data; the dialog is presentation.
@Suite("Unsaved work is never lost silently (N6)")
@MainActor
struct UnsavedWorkTests {

    private struct Workspace {
        let root: URL

        init(_ files: [String: String]) {
            root = URL(fileURLWithPath: NSTemporaryDirectory())
                .appendingPathComponent("pyladder-quit-\(UUID().uuidString)")
                .resolvingSymlinksInPath()
            try? FileManager.default.createDirectory(
                at: root, withIntermediateDirectories: true
            )
            for (name, contents) in files {
                try? Data(contents.utf8).write(to: root.appendingPathComponent(name))
            }
        }

        func url(_ name: String) -> URL { root.appendingPathComponent(name) }
        func cleanUp() { try? FileManager.default.removeItem(at: root) }
    }

    @Test("a clean session has nothing to warn about")
    func cleanSessionCanQuit() {
        let workspace = Workspace(["a.py": "x = 1\n"])
        defer { workspace.cleanUp() }

        let session = ProjectSession()
        session.open(workspace.root)
        session.openDocument(at: workspace.url("a.py"))

        #expect(!session.hasUnsavedChanges)
    }

    @Test("an edited document makes the session dirty")
    func editedSessionBlocksQuit() {
        let workspace = Workspace(["a.py": "x = 1\n"])
        defer { workspace.cleanUp() }

        let session = ProjectSession()
        session.open(workspace.root)
        let document = session.openDocument(at: workspace.url("a.py"))
        document?.recordHumanEdit(text: "x = 2\n")

        #expect(session.hasUnsavedChanges)
    }

    @Test("saving everything clears the block and reaches disk")
    func savingAllClearsTheBlock() throws {
        let workspace = Workspace(["a.py": "x = 1\n", "b.py": "y = 1\n"])
        defer { workspace.cleanUp() }

        let session = ProjectSession()
        session.open(workspace.root)
        let first = session.openDocument(at: workspace.url("a.py"))
        let second = session.openDocument(at: workspace.url("b.py"))
        first?.recordHumanEdit(text: "x = 2\n")
        second?.recordHumanEdit(text: "y = 2\n")

        for document in session.openDocuments {
            _ = try document.save()
        }

        #expect(!session.hasUnsavedChanges)
        #expect(try String(contentsOf: workspace.url("a.py"), encoding: .utf8) == "x = 2\n")
        #expect(try String(contentsOf: workspace.url("b.py"), encoding: .utf8) == "y = 2\n")
    }

    @Test("a save blocked by an external change reports a conflict, not success")
    func conflictingSaveIsNotSuccess() throws {
        // Quitting on a conflicting save would discard exactly the work the
        // user just asked to keep, so the conflict must be visible to whoever
        // decides whether to proceed.
        let workspace = Workspace(["a.py": "original\n"])
        defer { workspace.cleanUp() }

        let session = ProjectSession()
        session.open(workspace.root)
        let document = try #require(session.openDocument(at: workspace.url("a.py")))
        document.recordHumanEdit(text: "mine\n")

        // Something else rewrites the file while it was open.
        try Data("theirs\n".utf8).write(to: workspace.url("a.py"))

        #expect(try document.save() == .conflict)
        #expect(document.isDirty, "the buffer must stay dirty when the save is refused")
        #expect(try String(contentsOf: workspace.url("a.py"), encoding: .utf8) == "theirs\n",
                "and their content must survive")
    }

    @Test("a save that cannot be written reports rather than silently failing")
    func unwritableSaveThrows() throws {
        let workspace = Workspace([:])
        defer { workspace.cleanUp() }

        // A document whose parent directory has gone — a branch switch, a
        // rename. Ten minutes of typing behind a silent failure is the worst
        // outcome this design can produce.
        let document = TextDocument(
            newFileAt: workspace.url("vanished/a.py")
        )
        document.recordHumanEdit(text: "x = 1\n")

        #expect(throws: TextDocument.SaveError.parentDirectoryMissing) {
            _ = try document.save()
        }
        #expect(document.isDirty, "the work stays in the buffer")
    }

    @Test("only dirty documents are counted")
    func countsOnlyDirtyDocuments() {
        let workspace = Workspace(["a.py": "1\n", "b.py": "2\n", "c.py": "3\n"])
        defer { workspace.cleanUp() }

        let session = ProjectSession()
        session.open(workspace.root)
        for name in ["a.py", "b.py", "c.py"] {
            session.openDocument(at: workspace.url(name))
        }
        session.openDocuments[1].recordHumanEdit(text: "changed\n")

        #expect(session.openDocuments.filter(\.isDirty).count == 1)
    }
}
