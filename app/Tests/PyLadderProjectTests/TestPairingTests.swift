import Foundation
import Testing
@testable import PyLadderProject

private struct TemporaryLayout {
    let root: URL

    init(_ files: [String]) {
        root = URL(fileURLWithPath: NSTemporaryDirectory())
            .appendingPathComponent("pyladder-pair-\(UUID().uuidString)")
        try? FileManager.default.createDirectory(at: root, withIntermediateDirectories: true)
        for file in files {
            let url = root.appendingPathComponent(file)
            try? FileManager.default.createDirectory(
                at: url.deletingLastPathComponent(), withIntermediateDirectories: true
            )
            try? Data("# \(file)\n".utf8).write(to: url)
        }
    }

    /// Resolved, because macOS reaches the temp directory as both `/var/…` and
    /// `/private/var/…` and the unresolved forms never compare equal.
    func url(_ path: String) -> URL {
        root.appendingPathComponent(path).resolvingSymlinksInPath()
    }
    func cleanUp() { try? FileManager.default.removeItem(at: root) }
}

@Suite("TestPairing — opening one side finds the other")
struct TestPairingTests {

    @Test("a file is classified by the conventions pytest itself collects")
    func classifiesRoles() {
        func role(_ name: String) -> TestPairing.Role {
            TestPairing.role(of: URL(fileURLWithPath: "/p/\(name)"))
        }
        #expect(role("test_grader.py") == .test)
        #expect(role("grader_test.py") == .test)
        #expect(role("grader.py") == .production)
        // "contest" starts with neither prefix nor suffix.
        #expect(role("contest.py") == .production)
    }

    @Test("the flattened layout is found: src/pkg/mod.py -> tests/test_mod.py")
    func findsFlattenedTestLayout() {
        // The shape real projects use, including this repository's own sidecar:
        // the package directory is NOT mirrored under tests/.
        let layout = TemporaryLayout([
            "src/mypackage/grader.py",
            "tests/test_grader.py",
        ])
        defer { layout.cleanUp() }

        let pair = TestPairing(projectRoot: layout.root)
            .pair(for: layout.url("src/mypackage/grader.py"))

        #expect(pair.role == .production)
        #expect(pair.counterpart == layout.url("tests/test_grader.py")
            .resolvingSymlinksInPath())
    }

    @Test("a mirrored layout is found when that is what the project uses")
    func findsMirroredTestLayout() {
        let layout = TemporaryLayout([
            "src/mypackage/api/routes.py",
            "tests/mypackage/api/test_routes.py",
        ])
        defer { layout.cleanUp() }

        let pair = TestPairing(projectRoot: layout.root)
            .pair(for: layout.url("src/mypackage/api/routes.py"))

        #expect(pair.counterpart == layout.url("tests/mypackage/api/test_routes.py")
            .resolvingSymlinksInPath())
    }

    @Test("a test beside its source is found")
    func findsSideBySideTests() {
        let layout = TemporaryLayout(["mypackage/thing.py", "mypackage/test_thing.py"])
        defer { layout.cleanUp() }

        let pair = TestPairing(projectRoot: layout.root)
            .pair(for: layout.url("mypackage/thing.py"))

        #expect(pair.counterpart == layout.url("mypackage/test_thing.py")
            .resolvingSymlinksInPath())
    }

    @Test("the reverse direction works: a test finds its subject under src/")
    func findsProductionFromTest() {
        // Harder: tests/test_grader.py names `grader` but no package path, so
        // every package under src/ has to be tried.
        let layout = TemporaryLayout([
            "src/mypackage/grader.py",
            "tests/test_grader.py",
        ])
        defer { layout.cleanUp() }

        let pair = TestPairing(projectRoot: layout.root)
            .pair(for: layout.url("tests/test_grader.py"))

        #expect(pair.role == .test)
        #expect(pair.counterpart == layout.url("src/mypackage/grader.py")
            .resolvingSymlinksInPath())
    }

    @Test("a `_test.py` suffix is understood in both directions")
    func handlesSuffixConvention() {
        let layout = TemporaryLayout(["thing.py", "thing_test.py"])
        defer { layout.cleanUp() }
        let pairing = TestPairing(projectRoot: layout.root)

        #expect(pairing.pair(for: layout.url("thing.py")).counterpart
            == layout.url("thing_test.py").resolvingSymlinksInPath())
        #expect(pairing.pair(for: layout.url("thing_test.py")).counterpart
            == layout.url("thing.py").resolvingSymlinksInPath())
    }

    @Test("a missing counterpart still yields a concrete path to create")
    func proposesAPathWhenNoneExists() {
        // The split stays open with an offer, rather than a dead end the user
        // has to resolve by hand.
        let layout = TemporaryLayout(["src/mypackage/newthing.py"])
        defer { layout.cleanUp() }

        let pair = TestPairing(projectRoot: layout.root)
            .pair(for: layout.url("src/mypackage/newthing.py"))

        #expect(pair.counterpart == nil)
        #expect(!pair.counterpartExists)
        #expect(pair.proposedCounterpart.path.hasSuffix("tests/test_newthing.py"),
                "the most conventional location is proposed, got \(pair.proposedCounterpart.path)")
    }

    @Test("a package at the project root is found, not just one under src/")
    func findsPackageAtProjectRoot() {
        // The layout that broke this in real use. `llm-lab` keeps its package
        // at the root as `bestofn/`, so tests/task/test_semantics.py reported
        // "no source for this test" while bestofn/task/semantics.py sat
        // visible in the file tree beside it — the pairing only ever looked
        // under src/.
        let layout = TemporaryLayout([
            "bestofn/task/semantics.py",
            "tests/task/test_semantics.py",
            "README.md",
        ])
        defer { layout.cleanUp() }

        let pair = TestPairing(projectRoot: layout.root)
            .pair(for: layout.url("tests/task/test_semantics.py"))

        #expect(pair.counterpart == layout.url("bestofn/task/semantics.py"),
                "expected the root package, got \(String(describing: pair.counterpart))")
    }

    @Test("that layout pairs symmetrically")
    func rootPackagePairsBothWays() {
        let layout = TemporaryLayout([
            "bestofn/task/semantics.py",
            "tests/task/test_semantics.py",
        ])
        defer { layout.cleanUp() }
        let pairing = TestPairing(projectRoot: layout.root)

        let fromSource = pairing.pair(for: layout.url("bestofn/task/semantics.py"))
        #expect(fromSource.counterpart == layout.url("tests/task/test_semantics.py"))
    }

    @Test("a source file is never looked for inside tests/")
    func doesNotProposeSourcesInsideTests() {
        // Every top-level directory is a candidate package root, so the
        // exclusions are what stop `tests/` being offered as one.
        let layout = TemporaryLayout([
            "bestofn/thing.py",
            "tests/test_thing.py",
        ])
        defer { layout.cleanUp() }

        let pair = TestPairing(projectRoot: layout.root)
            .pair(for: layout.url("tests/test_thing.py"))

        #expect(pair.counterpart == layout.url("bestofn/thing.py"))
        #expect(pair.counterpart?.path.contains("/tests/") == false)
    }

    @Test("a test for something that is not a module honestly finds nothing")
    func integrationTestsHaveNoCounterpart() {
        // This repo has test_all_atoms_gradeable.py — named for a behaviour, not
        // a module. Inventing a subject for it would be worse than admitting
        // there isn't one.
        let layout = TemporaryLayout(["tests/test_all_atoms_gradeable.py", "src/pkg/thing.py"])
        defer { layout.cleanUp() }

        let pair = TestPairing(projectRoot: layout.root)
            .pair(for: layout.url("tests/test_all_atoms_gradeable.py"))

        #expect(pair.counterpart == nil)
    }

    @Test("creating a counterpart makes the directories it needs")
    func createsCounterpartWithParents() throws {
        let layout = TemporaryLayout(["src/mypackage/newthing.py"])
        defer { layout.cleanUp() }
        let pairing = TestPairing(projectRoot: layout.root)

        let pair = pairing.pair(for: layout.url("src/mypackage/newthing.py"))
        let created = try pairing.createCounterpart(for: pair)

        #expect(FileManager.default.fileExists(atPath: created.path))
        #expect(created.path.hasSuffix("tests/test_newthing.py"))
    }

    @Test("a created test starts red, not blank")
    func createdTestStartsFailing() throws {
        // An empty file is a blank page; a failing test is the first step of
        // the loop already taken.
        let layout = TemporaryLayout(["src/mypackage/calculator.py"])
        defer { layout.cleanUp() }
        let pairing = TestPairing(projectRoot: layout.root)

        let pair = pairing.pair(for: layout.url("src/mypackage/calculator.py"))
        let created = try pairing.createCounterpart(for: pair)
        let content = try String(contentsOf: created, encoding: .utf8)

        #expect(content.contains("def test_"))
        #expect(content.contains("assert False"), "the first test must fail")
        #expect(content.contains("import"), "and reference its subject")
    }

    @Test("creating never overwrites an existing file")
    func doesNotOverwrite() throws {
        let layout = TemporaryLayout([
            "src/pkg/thing.py",
            "tests/test_thing.py",
        ])
        defer { layout.cleanUp() }
        let original = try String(
            contentsOf: layout.url("tests/test_thing.py"), encoding: .utf8
        )

        let pairing = TestPairing(projectRoot: layout.root)
        let pair = pairing.pair(for: layout.url("src/pkg/thing.py"))
        _ = try pairing.createCounterpart(for: pair)

        #expect(try String(contentsOf: layout.url("tests/test_thing.py"), encoding: .utf8)
            == original, "an existing counterpart must be left alone")
    }

    @Test("pairing is symmetric: each side finds the other")
    func pairingIsSymmetric() {
        let layout = TemporaryLayout([
            "src/mypackage/grader.py",
            "tests/test_grader.py",
        ])
        defer { layout.cleanUp() }
        let pairing = TestPairing(projectRoot: layout.root)

        let fromProduction = pairing.pair(for: layout.url("src/mypackage/grader.py"))
        let fromTest = pairing.pair(for: layout.url("tests/test_grader.py"))

        #expect(fromProduction.counterpart == fromTest.file)
        #expect(fromTest.counterpart == fromProduction.file)
    }
}

@Suite("TestPairing — against this repository's real layout")
struct TestPairingRealLayoutTests {

    /// Derived from this test file's own location rather than hardcoded, so
    /// the suite follows the repository instead of one machine's checkout.
    /// `#filePath` is …/app/Tests/PyLadderProjectTests/TestPairingTests.swift,
    /// so four levels up is the repo root.
    private static let sidecar = URL(fileURLWithPath: #filePath)
        .deletingLastPathComponent()   // PyLadderProjectTests
        .deletingLastPathComponent()   // Tests
        .deletingLastPathComponent()   // app
        .deletingLastPathComponent()   // repo root
        .appendingPathComponent("sidecar")

    private var sidecarExists: Bool {
        FileManager.default.fileExists(atPath: Self.sidecar.path)
    }

    @Test("real production files find their real tests")
    func findsRealCounterparts() throws {
        try #require(sidecarExists, "sidecar not present on this machine")
        let pairing = TestPairing(projectRoot: Self.sidecar)

        // Every one of these pairs exists in the repository today.
        for name in ["grader", "scheduler", "catalog", "concepts", "server"] {
            let production = Self.sidecar
                .appendingPathComponent("src/pyladder_sidecar/\(name).py")
            let pair = pairing.pair(for: production)

            #expect(pair.counterpart?.lastPathComponent == "test_\(name).py",
                    "\(name).py should pair with tests/test_\(name).py")
        }
    }

    @Test("real test files find their real subjects")
    func findsRealSubjects() throws {
        try #require(sidecarExists)
        let pairing = TestPairing(projectRoot: Self.sidecar)

        for name in ["grader", "scheduler", "catalog"] {
            let test = Self.sidecar.appendingPathComponent("tests/test_\(name).py")
            let pair = pairing.pair(for: test)

            #expect(pair.counterpart?.lastPathComponent == "\(name).py",
                    "test_\(name).py should pair back to \(name).py")
        }
    }
}
