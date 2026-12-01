import Foundation
import Testing
@testable import PyLadderProject

/// The palette's selection arithmetic, kept out of the view so it can be
/// tested without a window.
///
/// The view owns two pieces of state — a query and a highlighted index — and
/// the ways they interact are where an off-by-one becomes "Return opened the
/// wrong file", which is the one outcome a file switcher must never produce.
private struct PaletteSelection {
    var index = 0
    var count = 0

    mutating func move(by delta: Int) {
        guard count > 0 else { return }
        index = min(max(index + delta, 0), count - 1)
    }

    /// A new query re-ranks the list, so the highlight returns to the best
    /// match — anything else means Return opens whatever happened to sit at
    /// the old position.
    mutating func queryChanged(newCount: Int) {
        count = newCount
        index = 0
    }
}

@Suite("The file palette's selection never points at the wrong file")
struct PaletteSelectionTests {

    @Test("arrowing stays inside the list")
    func clampsToBounds() {
        var selection = PaletteSelection(index: 0, count: 3)

        selection.move(by: -1)
        #expect(selection.index == 0, "up from the top stays at the top")

        selection.move(by: 5)
        #expect(selection.index == 2, "down past the end stops at the end")
    }

    @Test("arrowing an empty list does nothing")
    func handlesEmptyList() {
        var selection = PaletteSelection(index: 0, count: 0)
        selection.move(by: 1)
        #expect(selection.index == 0)
    }

    @Test("typing resets the highlight to the best match")
    func resetsOnQueryChange() {
        // Without this, arrowing down and then typing leaves the highlight on
        // a row that now holds a different file — and Return opens it.
        var selection = PaletteSelection(index: 0, count: 10)
        selection.move(by: 4)
        #expect(selection.index == 4)

        selection.queryChanged(newCount: 3)
        #expect(selection.index == 0)
    }

    @Test("a shrinking result list cannot strand the highlight past the end")
    func staysValidWhenResultsShrink() {
        var selection = PaletteSelection(index: 0, count: 20)
        selection.move(by: 15)

        selection.queryChanged(newCount: 2)

        #expect(selection.index < 2, "the highlight must address a row that exists")
    }
}

@Suite("Focus mode is only meaningful with a project open")
@MainActor
struct FocusModeTests {

    private func makeWorkspace() -> URL {
        let root = URL(fileURLWithPath: NSTemporaryDirectory())
            .appendingPathComponent("pyladder-focus-\(UUID().uuidString)")
            .resolvingSymlinksInPath()
        try? FileManager.default.createDirectory(at: root, withIntermediateDirectories: true)
        for name in ["main.py", "tests/test_main.py", "README.md"] {
            let url = root.appendingPathComponent(name)
            try? FileManager.default.createDirectory(
                at: url.deletingLastPathComponent(), withIntermediateDirectories: true
            )
            try? Data("x = 1\n".utf8).write(to: url)
        }
        return root
    }

    @Test("the finder indexes a project's openable files")
    func indexesForThePalette() {
        // Focus mode hides the tree, so the palette is the only way to reach a
        // file. If the index is empty the mode is a dead end.
        let root = makeWorkspace()
        defer { try? FileManager.default.removeItem(at: root) }

        let files = FileFinder(root: root).indexFiles()

        #expect(files.count == 3)
        #expect(Set(files.map(\.lastPathComponent))
            == ["main.py", "test_main.py", "README.md"])
    }

    @Test("opening from the palette pairs the file, as the tree would")
    func paletteOpensThePair() {
        // The palette must not be a second, inconsistent way to open things.
        let root = makeWorkspace()
        defer { try? FileManager.default.removeItem(at: root) }

        let session = ProjectSession()
        session.open(root)
        let finder = FileFinder(root: root)
        let match = finder.match("main", in: finder.indexFiles()).first

        session.openPair(for: match!.url)

        #expect(session.productionDocument?.url.lastPathComponent == "main.py")
        #expect(session.testDocument?.url.lastPathComponent == "test_main.py",
                "the palette opens a pair, exactly as clicking the tree does")
    }

    @Test("the palette reaches a Markdown file too")
    func paletteOpensMarkdown() {
        let root = makeWorkspace()
        defer { try? FileManager.default.removeItem(at: root) }

        let session = ProjectSession()
        session.open(root)
        let finder = FileFinder(root: root)
        let match = finder.match("readme", in: finder.indexFiles()).first

        session.openPair(for: match!.url)

        #expect(session.splitMode == .markdown)
    }

    @Test("the index honours the project's own exclusions")
    func respectsConfiguredExclusions() {
        let root = makeWorkspace()
        defer { try? FileManager.default.removeItem(at: root) }
        let generated = root.appendingPathComponent("build/generated.py")
        try? FileManager.default.createDirectory(
            at: generated.deletingLastPathComponent(), withIntermediateDirectories: true
        )
        try? Data("x = 1\n".utf8).write(to: generated)

        let files = FileFinder(root: root, exclusions: ["**/build"]).indexFiles()

        #expect(!files.contains { $0.lastPathComponent == "generated.py" })
    }
}
