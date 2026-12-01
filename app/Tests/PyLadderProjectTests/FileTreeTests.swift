import Foundation
import Testing
@testable import PyLadderProject

private struct TemporaryTree {
    let root: URL

    init(_ layout: [String]) {
        root = URL(fileURLWithPath: NSTemporaryDirectory())
            .appendingPathComponent("pyladder-tree-\(UUID().uuidString)")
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

    func cleanUp() { try? FileManager.default.removeItem(at: root) }
}

@Suite("FileTreeReader — shows the project, not its clutter")
struct FileTreeReaderTests {

    @Test("directories come before files, each alphabetically")
    func ordersDirectoriesFirst() {
        let tree = TemporaryTree(["zebra.py", "alpha.py", "src/", "tests/"])
        defer { tree.cleanUp() }

        let names = FileTreeReader().children(of: tree.root).map(\.name)

        #expect(names == ["src", "tests", "alpha.py", "zebra.py"])
    }

    @Test("build clutter is hidden")
    func hidesClutter() {
        let tree = TemporaryTree([
            "main.py", "__pycache__/", ".venv/", "node_modules/",
            ".pytest_cache/", "mypkg.egg-info/",
        ])
        defer { tree.cleanUp() }

        let names = FileTreeReader().children(of: tree.root).map(\.name)

        #expect(names == ["main.py"], "found unexpected entries: \(names)")
    }

    @Test("our own .pyladder directory is not shown as project source")
    func hidesOwnSupportDirectory() {
        let tree = TemporaryTree(["main.py", ".pyladder/"])
        defer { tree.cleanUp() }

        #expect(!FileTreeReader().children(of: tree.root).contains { $0.name == ".pyladder" })
    }

    @Test("dot-FILES are shown; dot-DIRECTORIES are not")
    func showsDotFilesButNotDotDirectories() {
        // .gitignore and .python-version are files you edit. Hiding them
        // applies a Finder convention where it does not belong. Dot-
        // directories stay hidden because walking .git and .venv is what makes
        // a tree unusable.
        let tree = TemporaryTree([".gitignore", ".python-version", ".git/", ".venv/"])
        defer { tree.cleanUp() }

        let names = FileTreeReader().children(of: tree.root).map(\.name)

        #expect(names.contains(".gitignore"))
        #expect(names.contains(".python-version"))
        #expect(!names.contains(".git"))
        #expect(!names.contains(".venv"))
    }

    @Test("an explicit empty exclusion list shows build directories")
    func emptyExclusionsShowBuildDirectories() {
        let tree = TemporaryTree(["main.py", "__pycache__/"])
        defer { tree.cleanUp() }

        let names = FileTreeReader(exclusions: []).children(of: tree.root).map(\.name)

        #expect(names.contains("__pycache__"), "an explicit empty list means show them")
    }

    @Test("reading is lazy: children are nil until a directory is expanded")
    func readsOneLevelAtATime() {
        // Reading a large repository eagerly would stall on open and hold
        // thousands of entries nobody asked to see.
        let tree = TemporaryTree(["src/deep/nested/file.py", "main.py"])
        defer { tree.cleanUp() }

        let root = FileTreeReader().root(at: tree.root)
        let src = root.children?.first { $0.name == "src" }

        #expect(root.children != nil, "the root's first level is read")
        #expect(src?.children == nil, "but a folder stays unread until expanded")

        let expanded = FileTreeReader().children(of: src!.url)
        #expect(expanded.map(\.name) == ["deep"])
    }

    @Test("nil children means unread, empty means genuinely empty")
    func distinguishesUnreadFromEmpty() {
        // Collapsing these would make an unopened folder look empty, and the
        // user would believe their code was missing.
        let tree = TemporaryTree(["empty/"])
        defer { tree.cleanUp() }

        let root = FileTreeReader().root(at: tree.root)
        let empty = root.children?.first { $0.name == "empty" }

        #expect(empty?.children == nil)
        #expect(FileTreeReader().children(of: empty!.url).isEmpty)
    }

    @Test("Python files are recognized")
    func recognizesPythonFiles() {
        let tree = TemporaryTree(["main.py", "README.md"])
        defer { tree.cleanUp() }

        let children = FileTreeReader().children(of: tree.root)

        #expect(children.first { $0.name == "main.py" }?.isPythonFile == true)
        #expect(children.first { $0.name == "README.md" }?.isPythonFile == false)
    }

    @Test("test files and folders are recognized for the context menu")
    func recognizesTests() {
        let tree = TemporaryTree([
            "tests/", "test_thing.py", "thing_test.py", "main.py", "contest.py",
        ])
        defer { tree.cleanUp() }

        let children = FileTreeReader().children(of: tree.root)
        func node(_ name: String) -> FileNode? { children.first { $0.name == name } }

        #expect(node("tests")?.looksLikeTests == true)
        #expect(node("test_thing.py")?.looksLikeTests == true)
        #expect(node("thing_test.py")?.looksLikeTests == true)
        #expect(node("main.py")?.looksLikeTests == false)
        // Only a label is at stake, but "contest" is not a test.
        #expect(node("contest.py")?.looksLikeTests == false)
    }

    @Test("an unreadable directory yields nothing rather than throwing")
    func unreadableDirectoryIsEmpty() {
        // A permission-denied folder must not take down the tree.
        let missing = URL(fileURLWithPath: "/nonexistent-\(UUID().uuidString)")
        #expect(FileTreeReader().children(of: missing).isEmpty)
    }
}
