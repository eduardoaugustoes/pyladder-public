import Foundation
import Testing
@testable import PyLadderDocument

/// Collects watcher callbacks from the watcher's queue for a test to assert on.
private final class ChangeCollector: @unchecked Sendable {
    private let lock = NSLock()
    private var changes: [DirectoryWatcher.Change] = []
    private var rescans: [DirectoryWatcher.RescanRequired] = []

    func record(_ batch: [DirectoryWatcher.Change]) {
        lock.lock(); defer { lock.unlock() }
        changes.append(contentsOf: batch)
    }

    func recordRescan(_ rescan: DirectoryWatcher.RescanRequired) {
        lock.lock(); defer { lock.unlock() }
        rescans.append(rescan)
    }

    var recorded: [DirectoryWatcher.Change] {
        lock.lock(); defer { lock.unlock() }
        return changes
    }

    func reset() {
        lock.lock(); defer { lock.unlock() }
        changes.removeAll()
        rescans.removeAll()
    }

    /// Wait until `predicate` holds, or give up.
    ///
    /// FSEvents is asynchronous by nature — it coalesces over a latency window
    /// and delivers on its own queue — so a test must wait for a *condition*
    /// rather than sleep a fixed time and hope.
    func wait(
        upTo timeout: TimeInterval = 5,
        for predicate: ([DirectoryWatcher.Change]) -> Bool
    ) -> Bool {
        let deadline = Date().addingTimeInterval(timeout)
        while Date() < deadline {
            if predicate(recorded) { return true }
            usleep(20_000)
        }
        return predicate(recorded)
    }
}

@Suite("DirectoryWatcher — survives atomic replace and knows its own writes")
struct DirectoryWatcherTests {

    /// A watched directory, started and cleaned up around a test body.
    ///
    /// `isolation` lets a `@MainActor` test pass its own isolation through, so
    /// the body can touch main-actor state (a real `TextDocument`) without
    /// hopping actors mid-test.
    private func withWatcher(
        isolation: isolated (any Actor)? = #isolation,
        _ body: (URL, ChangeCollector) throws -> Void
    ) rethrows {
        let root = URL(fileURLWithPath: NSTemporaryDirectory())
            .appendingPathComponent("pyladder-watch-\(UUID().uuidString)")
            .resolvingSymlinksInPath()
        try? FileManager.default.createDirectory(at: root, withIntermediateDirectories: true)
        defer { try? FileManager.default.removeItem(at: root) }

        let collector = ChangeCollector()
        let watcher = DirectoryWatcher(
            root: root,
            onChange: { collector.record($0) },
            onRescanRequired: { collector.recordRescan($0) }
        )
        watcher.start()
        defer { watcher.stop() }

        // FSEvents needs a moment to arm before it will report anything.
        usleep(300_000)
        try body(root, collector)
    }

    @Test("an external write is reported and is NOT tagged as ours")
    func externalWriteIsReported() throws {
        try withWatcher { root, collector in
            let file = root.appendingPathComponent("main.py")
            try Data("v0\n".utf8).write(to: file)
            collector.reset()

            // Another process entirely — the case that must never be missed.
            let process = Process()
            process.executableURL = URL(fileURLWithPath: "/bin/sh")
            process.arguments = ["-c", "printf 'external\\n' > \(file.path)"]
            try process.run()
            process.waitUntilExit()

            let sawIt = collector.wait { changes in
                changes.contains { $0.url.lastPathComponent == "main.py" && !$0.isOurOwnWrite }
            }
            #expect(sawIt, "an external write must be reported as external")
        }
    }

    // These two drive the real `TextDocument` save path, which is `@MainActor`,
    // so the tests are too — Swift Testing runs each test on an arbitrary
    // thread, and reaching into main-actor state from one would trap.

    @Test("our own atomic save is reported, and tagged as ours")
    @MainActor
    func ownWriteIsTagged() throws {
        try withWatcher { root, collector in
            let file = root.appendingPathComponent("main.py")
            try Data("v0\n".utf8).write(to: file)
            collector.reset()

            // Save through the real document path, so this exercises exactly
            // what the app does rather than an approximation of it.
            let document = try TextDocument(contentsOf: file)
            document.recordHumanEdit(text: "ours\n")
            _ = try document.save()

            let tagged = collector.wait { changes in
                changes.contains { $0.url.lastPathComponent == "main.py" && $0.isOurOwnWrite }
            }
            #expect(tagged, """
                our own save must carry OwnEvent — this is what stops the editor \
                asking the user to resolve a conflict with themselves
                """)
        }
    }

    @Test("the watcher still reports changes AFTER an atomic replace")
    @MainActor
    func survivesAtomicReplace() throws {
        // The regression this whole design exists for. A descriptor-based
        // watcher goes permanently silent here: the atomic save unlinks the
        // inode it was holding, and every later external edit is invisible —
        // which is how a stale buffer silently overwrites a git checkout.
        try withWatcher { root, collector in
            let file = root.appendingPathComponent("main.py")
            try Data("v0\n".utf8).write(to: file)

            let document = try TextDocument(contentsOf: file)
            document.recordHumanEdit(text: "v1\n")
            _ = try document.save()   // inode changes here

            _ = collector.wait { !$0.isEmpty }
            collector.reset()

            // Now an EXTERNAL change, after the replace.
            let process = Process()
            process.executableURL = URL(fileURLWithPath: "/bin/sh")
            process.arguments = ["-c", "printf 'after-replace\\n' > \(file.path)"]
            try process.run()
            process.waitUntilExit()

            let stillWatching = collector.wait { changes in
                changes.contains { $0.url.lastPathComponent == "main.py" && !$0.isOurOwnWrite }
            }
            #expect(stillWatching, """
                the watcher must still be live after an atomic replace — \
                this is exactly where a per-file descriptor watcher dies
                """)
        }
    }

    @Test("file creation and deletion in the tree are reported")
    func reportsTreeChanges() throws {
        try withWatcher { root, collector in
            let file = root.appendingPathComponent("added.py")
            try Data("x = 1\n".utf8).write(to: file)

            #expect(collector.wait { changes in
                changes.contains { $0.url.lastPathComponent == "added.py" && $0.created }
            }, "a new file must appear in the tree")

            collector.reset()
            try FileManager.default.removeItem(at: file)

            #expect(collector.wait { changes in
                changes.contains { $0.url.lastPathComponent == "added.py" && $0.removed }
            }, "a deleted file must disappear from the tree")
        }
    }

    @Test("a directory change is flagged as a directory")
    func reportsDirectories() throws {
        try withWatcher { root, collector in
            let subdirectory = root.appendingPathComponent("tests")
            try FileManager.default.createDirectory(
                at: subdirectory, withIntermediateDirectories: true
            )

            #expect(collector.wait { changes in
                changes.contains { $0.url.lastPathComponent == "tests" && $0.isDirectory }
            })
        }
    }

    @Test("changes in nested directories are reported")
    func watchesRecursively() throws {
        try withWatcher { root, collector in
            let nested = root.appendingPathComponent("src/pkg")
            try FileManager.default.createDirectory(
                at: nested, withIntermediateDirectories: true
            )
            collector.reset()

            try Data("y = 2\n".utf8).write(to: nested.appendingPathComponent("deep.py"))

            #expect(collector.wait { changes in
                changes.contains { $0.url.lastPathComponent == "deep.py" }
            }, "the whole project tree must be watched, not just its root")
        }
    }

    @Test("stopping the watcher ends delivery")
    func stopEndsDelivery() throws {
        let root = URL(fileURLWithPath: NSTemporaryDirectory())
            .appendingPathComponent("pyladder-watch-\(UUID().uuidString)")
            .resolvingSymlinksInPath()
        try FileManager.default.createDirectory(at: root, withIntermediateDirectories: true)
        defer { try? FileManager.default.removeItem(at: root) }

        let collector = ChangeCollector()
        let watcher = DirectoryWatcher(root: root, onChange: { collector.record($0) })
        watcher.start()
        usleep(300_000)
        watcher.stop()
        collector.reset()

        try Data("z = 3\n".utf8).write(to: root.appendingPathComponent("after-stop.py"))
        usleep(500_000)

        #expect(collector.recorded.isEmpty, "a stopped watcher must deliver nothing")
    }
}

@Suite("DirectoryWatcher — freeing it while events are in flight is safe")
struct DirectoryWatcherTeardownTests {

    /// Frees watchers while a writer keeps events arriving.
    ///
    /// The stream used to hold an unretained pointer to the watcher, so a
    /// callback that fired while `deinit` ran took a strong reference to an
    /// object already being destroyed and the runtime aborted the process
    /// ("deallocated with non-zero retain count"). A crash here fails the
    /// whole run, which is the signal.
    @Test("a watcher freed mid-burst does not crash the process")
    func freeingMidBurstIsSafe() throws {
        let root = FileManager.default.temporaryDirectory
            .appendingPathComponent("watcher-teardown-\(UUID().uuidString)")
        try FileManager.default.createDirectory(at: root, withIntermediateDirectories: true)
        defer { try? FileManager.default.removeItem(at: root) }

        // Keep events arriving the whole time, so callbacks are firing at the
        // moment each watcher is freed.
        let stopWriting = DispatchSemaphore(value: 0)
        let writerDone = DispatchSemaphore(value: 0)
        DispatchQueue(label: "watcher-teardown-writer").async {
            var i = 0
            while stopWriting.wait(timeout: .now()) == .timedOut {
                let file = root.appendingPathComponent("f\(i % 50).txt")
                try? "\(i)".write(to: file, atomically: false, encoding: .utf8)
                i += 1
                usleep(300)
            }
            writerDone.signal()
        }
        defer { stopWriting.signal(); writerDone.wait() }

        for round in 0..<150 {
            var watcher: DirectoryWatcher? = DirectoryWatcher(
                root: root,
                onChange: { _ in usleep(1_000) }
            )
            watcher?.start()
            // Free it somewhere across the first few 50ms delivery windows.
            usleep(UInt32(40_000 + (round * 7_919) % 80_000))
            watcher = nil
        }
    }
}
