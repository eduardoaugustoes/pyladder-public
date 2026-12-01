import Foundation
import Testing
@testable import PyLadderProject

/// A throwaway directory tree. A local copy of the helper in `FileTreeTests`,
/// which is file-private there; widening a sibling's visibility for a second
/// suite's convenience makes the first suite's helper part of the target's API
/// without anybody deciding that.
private struct TemporaryTree {
    let root: URL

    init(_ layout: [String]) {
        root = URL(fileURLWithPath: NSTemporaryDirectory())
            .appendingPathComponent("pyladder-runnable-\(UUID().uuidString)")
        try? FileManager.default.createDirectory(at: root, withIntermediateDirectories: true)
        for entry in layout {
            let url = root.appendingPathComponent(entry)
            if entry.hasSuffix("/") {
                try? FileManager.default.createDirectory(
                    at: url, withIntermediateDirectories: true
                )
            } else {
                try? FileManager.default.createDirectory(
                    at: url.deletingLastPathComponent(), withIntermediateDirectories: true
                )
                try? Data("# file\n".utf8).write(to: url)
            }
        }
    }

    func url(_ relative: String) -> URL { root.appendingPathComponent(relative) }

    func cleanUp() { try? FileManager.default.removeItem(at: root) }
}

/// The run dropdown's contents.
///
/// Two properties carry the weight. **The list does not depend on what the
/// learner expanded** — it is a filesystem walk, not a read of the lazy tree
/// (`FileTree.swift:53-56`), because a menu that only lists folders somebody
/// clicked is a menu that silently omits the test they wanted. And **the entry
/// point leads**, so the first item is the one the exercise means.
@Suite("RunnableTargets — every file the Run button could start")
struct RunnableTargetsTests {

    @Test("finds Python files in unexpanded subfolders")
    func walksTheWholeTree() {
        let tree = TemporaryTree(["src/solver.py", "src/deep/helper.py", "main.py"])
        defer { tree.cleanUp() }

        let paths = RunnableTargets().targets(under: tree.root).map(\.relativePath)

        #expect(paths == ["main.py", "src/deep/helper.py", "src/solver.py"])
    }

    @Test("ignores everything that is not Python")
    func skipsNonPython() {
        let tree = TemporaryTree(["README.md", "data/words.txt", "src/main.py"])
        defer { tree.cleanUp() }

        let paths = RunnableTargets().targets(under: tree.root).map(\.relativePath)

        #expect(paths == ["src/main.py"])
    }

    /// The exclusions belong to `FileTreeReader`; this asserts they are
    /// actually reached, since a walk that re-derived its own would drift.
    @Test("build clutter never reaches the menu")
    func honoursTheTreeExclusions() {
        let tree = TemporaryTree([
            "src/main.py",
            "src/__pycache__/main.cpython-312.pyc",
            "src/__pycache__/stale.py",
            ".venv/lib/thing.py",
        ])
        defer { tree.cleanUp() }

        let paths = RunnableTargets().targets(under: tree.root).map(\.relativePath)

        #expect(paths == ["src/main.py"])
    }

    @Test("a test file is marked to run under pytest")
    func marksTests() {
        let tree = TemporaryTree(["src/solver.py", "src/test_solver.py"])
        defer { tree.cleanUp() }

        let targets = RunnableTargets().targets(under: tree.root)

        #expect(
            targets.first { $0.relativePath == "src/test_solver.py" }?.isTests == true
        )
        #expect(targets.first { $0.relativePath == "src/solver.py" }?.isTests == false)
    }

    @Test("the entry point comes first")
    func entryLeads() {
        let tree = TemporaryTree(["src/main.py", "src/aaa.py", "src/test_solver.py"])
        defer { tree.cleanUp() }

        let targets = RunnableTargets().targets(
            under: tree.root, entry: tree.url("src/main.py")
        )

        #expect(targets.first?.relativePath == "src/main.py")
    }

    /// Promoting the entry must move it, not duplicate it. Inserting a copy
    /// would list the exercise's starting file twice, and the second one would
    /// look like a different file with the same name.
    @Test("promoting the entry does not list it twice")
    func entryIsMovedNotCopied() {
        let tree = TemporaryTree(["src/main.py", "src/aaa.py"])
        defer { tree.cleanUp() }

        let paths = RunnableTargets().targets(
            under: tree.root, entry: tree.url("src/main.py")
        ).map(\.relativePath)

        #expect(paths == ["src/main.py", "src/aaa.py"])
    }

    /// An entry naming a file the walk never saw is an authoring mistake, and
    /// the menu should still be usable rather than empty or crashed.
    @Test("an entry outside the tree leaves the order alone")
    func unknownEntryIsIgnored() {
        let tree = TemporaryTree(["src/aaa.py", "src/bbb.py"])
        defer { tree.cleanUp() }

        let paths = RunnableTargets().targets(
            under: tree.root, entry: tree.url("src/gone.py")
        ).map(\.relativePath)

        #expect(paths == ["src/aaa.py", "src/bbb.py"])
    }

    /// Two files with the same name in different folders is normal. Showing
    /// both as "test_main.py" would make the menu unusable, which is the whole
    /// reason targets carry a path rather than a filename.
    @Test("same-named files in different folders stay distinguishable")
    func pathsDisambiguate() {
        let tree = TemporaryTree(["a/test_main.py", "b/test_main.py"])
        defer { tree.cleanUp() }

        let titles = RunnableTargets().targets(under: tree.root).map(\.menuTitle)

        #expect(titles == ["Run Test (a/test_main.py)", "Run Test (b/test_main.py)"])
    }

    @Test("an empty project offers nothing rather than failing")
    func emptyProject() {
        let tree = TemporaryTree(["README.md"])
        defer { tree.cleanUp() }

        #expect(RunnableTargets().targets(under: tree.root).isEmpty)
    }

    /// The depth cap is what stops this hanging if it is ever pointed at a real
    /// repository instead of an exercise.
    @Test("the walk stops at the depth limit")
    func stopsAtTheDepthLimit() {
        let deep = (0..<(RunnableTargets.maximumDepth + 2))
            .map { "d\($0)" }
            .joined(separator: "/")
        let tree = TemporaryTree(["shallow.py", "\(deep)/buried.py"])
        defer { tree.cleanUp() }

        let paths = RunnableTargets().targets(under: tree.root).map(\.relativePath)

        #expect(paths == ["shallow.py"])
    }
}
