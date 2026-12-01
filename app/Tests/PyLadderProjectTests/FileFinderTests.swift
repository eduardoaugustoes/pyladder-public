import Foundation
import Testing
@testable import PyLadderProject

private struct Layout {
    let root: URL

    init(_ files: [String]) {
        root = URL(fileURLWithPath: NSTemporaryDirectory())
            .appendingPathComponent("pyladder-finder-\(UUID().uuidString)")
            .resolvingSymlinksInPath()
        for file in files {
            let url = root.appendingPathComponent(file)
            try? FileManager.default.createDirectory(
                at: url.deletingLastPathComponent(), withIntermediateDirectories: true
            )
            try? Data("# x\n".utf8).write(to: url)
        }
    }

    func cleanUp() { try? FileManager.default.removeItem(at: root) }
}

@Suite("FileFinder — switching files without the mouse")
struct FileFinderTests {

    @Test("only files this editor can open are indexed")
    func indexesOpenableFiles() {
        let layout = Layout([
            "main.py", "README.md", "data.csv", "image.png", "uv.lock",
        ])
        defer { layout.cleanUp() }

        let names = Set(FileFinder(root: layout.root).indexFiles()
            .map(\.lastPathComponent))

        #expect(names == ["main.py", "README.md"])
    }

    @Test("excluded directories are pruned, not walked")
    func prunesExcludedTrees() {
        // Descending into node_modules is the difference between instant and
        // unusable.
        let layout = Layout([
            "main.py",
            "node_modules/pkg/thing.py",
            "__pycache__/cached.py",
            ".venv/lib/site.py",
        ])
        defer { layout.cleanUp() }

        let names = FileFinder(root: layout.root).indexFiles().map(\.lastPathComponent)

        #expect(names == ["main.py"])
    }

    @Test("letters in order find a file, without being adjacent")
    func matchesSubsequences() {
        let layout = Layout(["tests/task/test_semantics.py", "main.py"])
        defer { layout.cleanUp() }
        let finder = FileFinder(root: layout.root)
        let files = finder.indexFiles()

        // What every quick-open has trained people to expect.
        let matches = finder.match("tsem", in: files)

        #expect(matches.first?.name == "test_semantics.py")
    }

    @Test("a name match outranks a path match")
    func prefersNameMatches() {
        // People search for what a file is called; a hit in a directory name
        // should never bury one in the filename.
        let layout = Layout(["semantics/other.py", "task/semantics.py"])
        defer { layout.cleanUp() }
        let finder = FileFinder(root: layout.root)

        let matches = finder.match("semantics", in: finder.indexFiles())

        #expect(matches.first?.name == "semantics.py")
    }

    @Test("word starts score higher than letters buried mid-word")
    func prefersWordBoundaries() {
        let layout = Layout(["test_semantics.py", "thesemantics.py"])
        defer { layout.cleanUp() }
        let finder = FileFinder(root: layout.root)

        let matches = finder.match("tsem", in: finder.indexFiles())

        #expect(matches.first?.name == "test_semantics.py",
                "a match on word starts should feel more intentional")
    }

    @Test("a path fragment finds the file")
    func matchesOnPath() {
        let layout = Layout(["bestofn/task/semantics.py", "other/thing.py"])
        defer { layout.cleanUp() }
        let finder = FileFinder(root: layout.root)

        let matches = finder.match("task/sem", in: finder.indexFiles())

        #expect(matches.first?.name == "semantics.py")
    }

    @Test("an empty query shows the project rather than nothing")
    func emptyQueryReturnsEverything() {
        // Opening the finder should show the project, not a blank list waiting
        // to be earned.
        let layout = Layout(["a.py", "b.py", "c.py"])
        defer { layout.cleanUp() }
        let finder = FileFinder(root: layout.root)

        #expect(finder.match("", in: finder.indexFiles()).count == 3)
    }

    @Test("a query that matches nothing returns nothing")
    func noMatchesIsEmpty() {
        let layout = Layout(["main.py"])
        defer { layout.cleanUp() }
        let finder = FileFinder(root: layout.root)

        #expect(finder.match("zzzz", in: finder.indexFiles()).isEmpty)
    }

    @Test("matching is case-insensitive")
    func ignoresCase() {
        let layout = Layout(["README.md"])
        defer { layout.cleanUp() }
        let finder = FileFinder(root: layout.root)

        #expect(finder.match("readme", in: finder.indexFiles()).count == 1)
        #expect(finder.match("RDM", in: finder.indexFiles()).count == 1)
    }

    @Test("same-named files are told apart by their path")
    func disambiguatesByPath() {
        // Python projects are full of these.
        let layout = Layout(["pkg/__init__.py", "pkg/sub/__init__.py"])
        defer { layout.cleanUp() }
        let finder = FileFinder(root: layout.root)

        let matches = finder.match("init", in: finder.indexFiles())

        #expect(matches.count == 2)
        #expect(Set(matches.map(\.relativePath)).count == 2,
                "each must show where it lives")
    }

    @Test("results are capped")
    func capsResults() {
        let layout = Layout((0..<80).map { "file_\($0).py" })
        defer { layout.cleanUp() }
        let finder = FileFinder(root: layout.root)

        #expect(finder.match("file", in: finder.indexFiles(), limit: 20).count == 20)
    }

    @Test("a pathological name does not hang the finder")
    func handlesPathologicalInput() {
        // The first version searched every alignment recursively and hung here:
        // eight `a`s against forty is C(40,8) ≈ 76 million paths, and a finder
        // that stalls while you type is worse than one that ranks imperfectly.
        // Dynamic programming gives the same answer in O(query × candidate).
        let layout = Layout([
            String(repeating: "a", count: 40) + ".py",
            String(repeating: "ab", count: 30) + ".py",
        ])
        defer { layout.cleanUp() }
        let finder = FileFinder(root: layout.root)
        let files = finder.indexFiles()

        let started = Date()
        let matches = finder.match("aaaaaaaaaa", in: files)
        let elapsed = Date().timeIntervalSince(started)

        #expect(!matches.isEmpty)
        #expect(elapsed < 1.0, "took \(elapsed)s — the finder must stay interactive")
    }

    @Test("matched characters are reported so they can be highlighted")
    func reportsMatchedIndices() {
        let layout = Layout(["semantics.py"])
        defer { layout.cleanUp() }
        let finder = FileFinder(root: layout.root)

        let match = finder.match("sem", in: finder.indexFiles()).first

        #expect(match?.matchedIndices == [0, 1, 2])
    }
}

// Public copy: this suite reads a project that exists only on the original
// author's Mac, so it is skipped (not faked) when that folder is absent.
private let llmLab = FileManager.default.homeDirectoryForCurrentUser
    .appendingPathComponent("llm-lab")

@Suite("FileFinder — against this machine's real projects",
       .enabled(if: FileManager.default.fileExists(atPath: llmLab.path),
                "needs ~/llm-lab, a project on the original author's machine"))
struct FileFinderRealProjectTests {

    @Test("finds a known file in llm-lab by a few letters")
    func findsRealFile() throws {
        let root = llmLab

        let finder = FileFinder(root: root)
        let files = finder.indexFiles()
        #expect(!files.isEmpty)

        // The exact lookup the user would type to reach the file in the
        // screenshot that prompted this feature.
        let matches = finder.match("tsem", in: files)
        #expect(matches.contains { $0.name == "test_semantics.py" },
                "expected test_semantics.py, got \(matches.prefix(3).map(\.name))")
    }
}

@Suite("The finder sees a project the moment it is open")
@MainActor
struct FinderAfterOpenTests {

    @Test("indexing a freshly opened project finds every file")
    func indexesAfterOpen() {
        // The bug this pins: ⌘P listed one file on a real project. The index
        // was built from `.onChange(of: session.root)`, which fires partway
        // through `open()` — before the configuration is read — and a wrong
        // index is not an empty one, so the "only if empty" guard never let it
        // be rebuilt.
        let root = URL(fileURLWithPath: NSTemporaryDirectory())
            .appendingPathComponent("finder-open-\(UUID().uuidString)")
            .resolvingSymlinksInPath()
        for path in ["bestofn/task/semantics.py",
                     "tests/task/test_semantics.py",
                     "README.md"] {
            let url = root.appendingPathComponent(path)
            try? FileManager.default.createDirectory(
                at: url.deletingLastPathComponent(), withIntermediateDirectories: true
            )
            try? Data("x = 1\n".utf8).write(to: url)
        }
        defer { try? FileManager.default.removeItem(at: root) }

        let session = ProjectSession()
        session.open(root)

        // Exactly what the palette does when it opens.
        let finder = FileFinder(
            root: session.root!,
            exclusions: session.configuration.effectiveExclusions
        )
        let files = finder.indexFiles()

        #expect(files.count == 3, "found \(files.map(\.lastPathComponent))")
        #expect(finder.match("test", in: files).contains { $0.name == "test_semantics.py" },
                "typing `test` must reach the test file")
    }

    @Test("a project with no configuration indexes the same as one with defaults")
    func configurationTimingDoesNotChangeTheIndex() {
        // The index must not depend on whether the config had loaded yet.
        let root = URL(fileURLWithPath: NSTemporaryDirectory())
            .appendingPathComponent("finder-cfg-\(UUID().uuidString)")
            .resolvingSymlinksInPath()
        let source = root.appendingPathComponent("pkg/mod.py")
        try? FileManager.default.createDirectory(
            at: source.deletingLastPathComponent(), withIntermediateDirectories: true
        )
        try? Data("x = 1\n".utf8).write(to: source)
        defer { try? FileManager.default.removeItem(at: root) }

        let beforeConfig = FileFinder(root: root).indexFiles()
        let withDefaults = FileFinder(
            root: root, exclusions: ProjectConfiguration().effectiveExclusions
        ).indexFiles()

        #expect(beforeConfig.count == withDefaults.count)
    }
}
