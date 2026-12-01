import Foundation
import Testing
@testable import PyLadderProject

@Suite("RecentProjects — reopening should not mean browsing the filesystem")
struct RecentProjectsTests {

    /// A private defaults suite, so tests never touch the real list.
    private func makeStore() -> (RecentProjects, String) {
        let suite = "com.pyladder.tests.\(UUID().uuidString)"
        // Tests of this type necessarily use temp directories as stand-in
        // projects, which the app itself refuses.
        return (RecentProjects(suite: suite, allowsTemporaryPaths: true), suite)
    }

    private func makeDirectory() -> URL {
        let url = URL(fileURLWithPath: NSTemporaryDirectory())
            .appendingPathComponent("pyladder-recent-\(UUID().uuidString)")
        try? FileManager.default.createDirectory(at: url, withIntermediateDirectories: true)
        return url
    }

    @Test("a recorded project comes back")
    func recordsAndReads() {
        let (recents, suite) = makeStore()
        defer { UserDefaults().removePersistentDomain(forName: suite) }
        let project = makeDirectory()
        defer { try? FileManager.default.removeItem(at: project) }

        recents.record(project)

        #expect(recents.urls.map(\.lastPathComponent) == [project.lastPathComponent])
    }

    @Test("the most recent comes first")
    func ordersNewestFirst() {
        let (recents, suite) = makeStore()
        defer { UserDefaults().removePersistentDomain(forName: suite) }
        let first = makeDirectory(), second = makeDirectory()
        defer {
            try? FileManager.default.removeItem(at: first)
            try? FileManager.default.removeItem(at: second)
        }

        recents.record(first)
        recents.record(second)

        #expect(recents.urls.first?.lastPathComponent == second.lastPathComponent)
    }

    @Test("reopening moves a project up rather than duplicating it")
    func reopeningReorders() {
        // The list is an ordering, not a log.
        let (recents, suite) = makeStore()
        defer { UserDefaults().removePersistentDomain(forName: suite) }
        let first = makeDirectory(), second = makeDirectory()
        defer {
            try? FileManager.default.removeItem(at: first)
            try? FileManager.default.removeItem(at: second)
        }

        recents.record(first)
        recents.record(second)
        recents.record(first)

        #expect(recents.urls.count == 2)
        #expect(recents.urls.first?.lastPathComponent == first.lastPathComponent)
    }

    @Test("a project that no longer exists disappears from the list")
    func dropsVanishedProjects() {
        // A moved or deleted project should stop being offered the next time
        // you look, rather than lingering until something prunes it.
        let (recents, suite) = makeStore()
        defer { UserDefaults().removePersistentDomain(forName: suite) }
        let project = makeDirectory()

        recents.record(project)
        #expect(recents.urls.count == 1)

        try? FileManager.default.removeItem(at: project)
        #expect(recents.urls.isEmpty)
    }

    @Test("the list is capped")
    func capsTheList() {
        let (recents, suite) = makeStore()
        defer { UserDefaults().removePersistentDomain(forName: suite) }
        var made: [URL] = []
        for _ in 0..<(RecentProjects.limit + 5) {
            let directory = makeDirectory()
            made.append(directory)
            recents.record(directory)
        }
        defer { made.forEach { try? FileManager.default.removeItem(at: $0) } }

        #expect(recents.urls.count == RecentProjects.limit)
    }

    @Test("the store is an explicit domain, not one keyed off the executable")
    func usesAnExplicitDomain() {
        // The bug this exists to prevent: with no bundle identifier — which a
        // SwiftPM executable does not have — UserDefaults.standard keys off the
        // *executable name*. The first version of this wrote recents under
        // `swiftpm-testing-helper` during tests and `PyLadderApp` in the app,
        // so the tests passed against a store the app never read and the list
        // stayed visibly empty on screen.
        #expect(RecentProjects.defaultSuite == "com.eduardoaugustoes.pyladder",
                "must match PyLadder.app's real bundle id")

        // Cross-process visibility is checked in a throwaway suite, not the
        // real one. Writing to the app's own domain and then clearing the key
        // deleted the user's actual recents every time the tests ran — which
        // is exactly the harm this whole guard exists to prevent, committed by
        // the test asserting the guard.
        let suite = "com.pyladder.tests.\(UUID().uuidString)"
        defer { UserDefaults().removePersistentDomain(forName: suite) }

        let project = makeDirectory()
        defer { try? FileManager.default.removeItem(at: project) }

        RecentProjects(suite: suite, allowsTemporaryPaths: true).record(project)

        let asAnotherProcessWouldSeeIt = UserDefaults(suiteName: suite)?
            .stringArray(forKey: "com.pyladder.recentProjects") ?? []
        #expect(asAnotherProcessWouldSeeIt.contains(project.resolvingSymlinksInPath().path),
                "a second process must read what the first wrote")
    }

    @Test("a file is never offered as a project")
    func ignoresNonDirectories() {
        let (recents, suite) = makeStore()
        defer { UserDefaults().removePersistentDomain(forName: suite) }
        let file = URL(fileURLWithPath: NSTemporaryDirectory())
            .appendingPathComponent("not-a-project-\(UUID().uuidString).py")
        try? Data("x = 1\n".utf8).write(to: file)
        defer { try? FileManager.default.removeItem(at: file) }

        recents.record(file)

        #expect(recents.urls.isEmpty, "a project is a folder")
    }
}

@Suite("SplitMode — what a file is decides how it is shown")
struct SplitModeTests {

    @Test("Markdown opens beside a preview")
    func markdownUsesPreviewMode() {
        for name in ["README.md", "notes.markdown", "doc.mdown", "UPPER.MD"] {
            #expect(SplitMode.mode(for: URL(fileURLWithPath: "/p/\(name)")) == .markdown,
                    "\(name) should open in markdown mode")
        }
    }

    @Test("Python opens beside its tests")
    func pythonUsesCodeMode() {
        for name in ["main.py", "test_main.py"] {
            #expect(SplitMode.mode(for: URL(fileURLWithPath: "/p/\(name)")) == .code)
        }
    }

    @Test("anything else opens in a single pane rather than not at all")
    func otherFilesUseSingleMode() {
        // Clicking pyproject.toml and having the editor ignore you is worse
        // than showing it without highlighting.
        for name in ["config.toml", "uv.lock", ".gitignore", "data.csv", "Makefile"] {
            #expect(SplitMode.mode(for: URL(fileURLWithPath: "/p/\(name)")) == .single,
                    "\(name) should still open")
        }
    }
}

@Suite("Opening a Markdown file")
@MainActor
struct MarkdownSessionTests {

    private func makeWorkspace() -> URL {
        let root = URL(fileURLWithPath: NSTemporaryDirectory())
            .appendingPathComponent("pyladder-md-\(UUID().uuidString)")
            .resolvingSymlinksInPath()
        try? FileManager.default.createDirectory(at: root, withIntermediateDirectories: true)
        try? Data("# Title\n\nSome text.\n".utf8)
            .write(to: root.appendingPathComponent("README.md"))
        try? Data("x = 1\n".utf8).write(to: root.appendingPathComponent("main.py"))
        return root
    }

    @Test("a Markdown file fills the source pane and asks for no counterpart")
    func markdownNeedsNoCounterpart() {
        let root = makeWorkspace()
        defer { try? FileManager.default.removeItem(at: root) }

        let session = ProjectSession()
        session.open(root)
        session.openPair(for: root.appendingPathComponent("README.md"))

        #expect(session.splitMode == .markdown)
        #expect(session.markdownDocument?.url.lastPathComponent == "README.md")
        // It pairs with its own rendered form, so there is nothing to create.
        #expect(session.missingCounterpart == nil)
        #expect(session.testDocument == nil)
    }

    @Test("switching from Markdown back to Python restores the pair")
    func switchingBackToCode() {
        let root = makeWorkspace()
        defer { try? FileManager.default.removeItem(at: root) }

        let session = ProjectSession()
        session.open(root)
        session.openPair(for: root.appendingPathComponent("README.md"))
        #expect(session.splitMode == .markdown)

        session.openPair(for: root.appendingPathComponent("main.py"))
        #expect(session.splitMode == .code)
        #expect(session.markdownDocument == nil)
    }

    @Test("opening a test fixture does not pollute the real recents list")
    func openingAFixtureIsNotRecorded() {
        // The inverse of what this used to assert, and the fix for a real bug:
        // every test that opened a project was writing itself into the user's
        // recents, and the ten-item cap then pushed their actual projects out.
        let root = makeWorkspace()
        defer { try? FileManager.default.removeItem(at: root) }

        let session = ProjectSession()
        session.open(root)

        #expect(!session.recentProjects.contains { $0.lastPathComponent
            == root.lastPathComponent }, "a temp fixture is not a project")
    }
}

@Suite("Recents hold real projects, not test fixtures")
struct RecentProjectsHygieneTests {

    private func store() -> (RecentProjects, String) {
        let suite = "com.pyladder.tests.\(UUID().uuidString)"
        // Tests of this type necessarily use temp directories as stand-in
        // projects, which the app itself refuses.
        return (RecentProjects(suite: suite, allowsTemporaryPaths: true), suite)
    }

    @Test("a temporary directory is never recorded")
    func refusesTemporaryDirectories() {
        // Every test that opened a project was writing itself into the real
        // recents list. With a ten-item cap that pushed actual projects out
        // entirely, and since the fixtures were then deleted, the list rendered
        // empty — the feature looked broken while working exactly as written.
        let suite = "com.pyladder.tests.\(UUID().uuidString)"
        // Deliberately NOT allowsTemporaryPaths — this is the guard under test.
        let recents = RecentProjects(suite: suite)
        defer { UserDefaults().removePersistentDomain(forName: suite) }

        let fixture = URL(fileURLWithPath: NSTemporaryDirectory())
            .appendingPathComponent("fixture-\(UUID().uuidString)")
        try? FileManager.default.createDirectory(
            at: fixture, withIntermediateDirectories: true
        )
        defer { try? FileManager.default.removeItem(at: fixture) }

        recents.record(fixture)

        #expect(recents.urls.isEmpty, "a temp directory is not a project")
    }

    // Public copy: ~/llm-lab exists only on the original author's Mac. The
    // test is skipped without it, instead of returning early and passing.
    @Test("a real project is still recorded",
          .enabled(if: FileManager.default.fileExists(
              atPath: FileManager.default.homeDirectoryForCurrentUser
                  .appendingPathComponent("llm-lab").path),
                   "needs ~/llm-lab, a project on the original author's machine"))
    func acceptsRealProjects() {
        // The filter must not be so broad that nothing qualifies.
        let (recents, suite) = store()
        defer { UserDefaults().removePersistentDomain(forName: suite) }

        let real = FileManager.default.homeDirectoryForCurrentUser
            .appendingPathComponent("llm-lab")

        recents.record(real)

        #expect(recents.urls.contains { $0.lastPathComponent == "llm-lab" })
    }

    @Test("stale entries free their slot instead of holding it forever")
    func staleEntriesDoNotConsumeTheCap() {
        // A dead entry used to keep one of the ten slots for good, which is how
        // a handful of fixtures crowded out every real project.
        let (recents, suite) = store()
        defer { UserDefaults().removePersistentDomain(forName: suite) }

        var kept: [URL] = []
        for index in 0..<RecentProjects.limit {
            let directory = URL(fileURLWithPath: NSTemporaryDirectory())
                .appendingPathComponent("real-\(index)-\(UUID().uuidString)")
            try? FileManager.default.createDirectory(
                at: directory, withIntermediateDirectories: true
            )
            kept.append(directory)
        }
        defer { kept.forEach { try? FileManager.default.removeItem(at: $0) } }

        // Written directly, bypassing the temp-directory guard, to simulate
        // entries stored before it existed.
        let defaults = UserDefaults(suiteName: suite)!
        defaults.set(kept.map(\.path), forKey: "com.pyladder.recentProjects")
        kept.forEach { try? FileManager.default.removeItem(at: $0) }

        #expect(recents.urls.isEmpty, "vanished projects must not be listed")
    }
}
