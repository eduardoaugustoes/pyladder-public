import Foundation
import Testing
@testable import PyLadderProject

/// The project reacting to changes made outside the editor.
///
/// Driven with real files and a real watcher, because the whole point is
/// behaviour the app cannot observe on its own — a `git checkout`, another
/// editor, a file appearing while a folder is expanded.
@Suite("A project notices changes made outside it", .serialized)
@MainActor
struct WatchedProjectTests {

    /// Change a file the way another program would.
    ///
    /// This has to be a separate process. FSEvents' `MarkSelf` tags events by
    /// PROCESS, so a write from inside the test is flagged "our own" and
    /// correctly ignored — the same filter that stops a save presenting itself
    /// as an external change. Writing in-process here tested nothing.
    private func externally(_ command: String) {
        let process = Process()
        process.executableURL = URL(fileURLWithPath: "/bin/sh")
        process.arguments = ["-c", command]
        try? process.run()
        process.waitUntilExit()
    }

    private func makeProject(_ files: [String: String] = [:]) -> URL {
        let root = URL(fileURLWithPath: NSTemporaryDirectory())
            .appendingPathComponent("watched-\(UUID().uuidString)")
            .resolvingSymlinksInPath()
        try? FileManager.default.createDirectory(at: root, withIntermediateDirectories: true)
        for (name, contents) in files {
            let url = root.appendingPathComponent(name)
            try? FileManager.default.createDirectory(
                at: url.deletingLastPathComponent(), withIntermediateDirectories: true
            )
            try? Data(contents.utf8).write(to: url)
        }
        return root
    }

    /// Wait for a condition the watcher will eventually satisfy.
    ///
    /// FSEvents coalesces over a latency window and delivers on its own queue,
    /// so a test must wait for the outcome rather than sleep and hope.
    private func eventually(
        timeout: TimeInterval = 8,
        _ condition: () -> Bool
    ) async -> Bool {
        let deadline = Date().addingTimeInterval(timeout)
        while Date() < deadline {
            if condition() { return true }
            // `Task.yield()` as well as sleeping: the watcher delivers by
            // hopping onto the main actor, and a test that only sleeps holds
            // the actor for the whole timeout, so the hop never gets a turn and
            // the condition can never become true.
            await Task.yield()
            try? await Task.sleep(for: .milliseconds(50))
        }
        return condition()
    }

    @Test("a file created on disk appears in the tree")
    func noticesNewFiles() async {
        // The gap this closes: the tree was a snapshot from whenever the
        // project opened, so a git checkout or another editor left it showing
        // files that were gone and hiding files that existed.
        let root = makeProject(["main.py": "x = 1\n"])
        defer { try? FileManager.default.removeItem(at: root) }

        let session = ProjectSession()
        session.open(root)
        #expect(session.tree?.children?.contains { $0.name == "added.py" } != true)

        externally("printf 'y = 2\\n' > '\(root.path)/added.py'")

        #expect(await eventually {
            session.tree?.children?.contains { $0.name == "added.py" } == true
        }, "a new file must appear without reopening the project")
    }

    @Test("a file deleted on disk disappears from the tree")
    func noticesDeletions() async {
        let root = makeProject(["main.py": "x = 1\n", "doomed.py": "y = 2\n"])
        defer { try? FileManager.default.removeItem(at: root) }

        let session = ProjectSession()
        session.open(root)
        #expect(session.tree?.children?.contains { $0.name == "doomed.py" } == true)

        externally("rm '\(root.path)/doomed.py'")

        #expect(await eventually {
            session.tree?.children?.contains { $0.name == "doomed.py" } != true
        })
    }

    @Test("a clean open document reloads when its file changes")
    func reloadsCleanDocuments() async {
        // Nothing to lose, so refusing to reload would leave the editor showing
        // text that no longer exists anywhere.
        let root = makeProject(["main.py": "original\n"])
        defer { try? FileManager.default.removeItem(at: root) }

        let session = ProjectSession()
        session.open(root)
        let document = session.openDocument(at: root.appendingPathComponent("main.py"))
        #expect(document?.text == "original\n")

        externally("printf 'changed elsewhere\\n' > '\(root.path)/main.py'")

        #expect(await eventually { document?.text == "changed elsewhere\n" },
                "a clean buffer must follow the file")
    }

    @Test("a dirty document is never silently replaced")
    func neverClobbersUnsavedWork() async {
        // The invariant that matters most (N4): unsaved work is a decision only
        // the human can make.
        let root = makeProject(["main.py": "original\n"])
        defer { try? FileManager.default.removeItem(at: root) }

        let session = ProjectSession()
        session.open(root)
        let document = session.openDocument(at: root.appendingPathComponent("main.py"))
        document?.recordHumanEdit(text: "my unsaved work\n")

        externally("printf 'their version\\n' > '\(root.path)/main.py'")

        // Surfaced as a problem rather than resolved.
        _ = await eventually { !session.problems.isEmpty }

        #expect(document?.text == "my unsaved work\n",
                "the buffer must not be replaced")
        #expect(session.externallyChanged.contains { $0.lastPathComponent == "main.py" })
    }

    @Test("our own save is not reported as an external change")
    func ownWritesAreNotConflicts() async throws {
        // Without this, every save would ask the user to resolve a conflict
        // with themselves.
        let root = makeProject(["main.py": "original\n"])
        defer { try? FileManager.default.removeItem(at: root) }

        let session = ProjectSession()
        session.open(root)
        let document = try #require(
            session.openDocument(at: root.appendingPathComponent("main.py"))
        )
        document.recordHumanEdit(text: "mine\n")
        _ = try document.save()

        // Give the watcher time to deliver the event our own save produced.
        try? await Task.sleep(for: .milliseconds(600))

        #expect(session.problems.isEmpty, "our own write must not raise a conflict")
        #expect(session.externallyChanged.isEmpty)
        #expect(document.text == "mine\n")
    }

    @Test("closing the project stops watching it")
    func stopsWatchingOnClose() async {
        let root = makeProject(["main.py": "x = 1\n"])
        defer { try? FileManager.default.removeItem(at: root) }

        let session = ProjectSession()
        session.open(root)
        session.close()

        externally("printf 'z = 3\\n' > '\(root.path)/after-close.py'")
        try? await Task.sleep(for: .milliseconds(500))

        #expect(session.tree == nil, "a closed project has no tree to refresh")
    }
}
