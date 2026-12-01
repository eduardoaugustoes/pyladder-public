import Foundation
import Testing
@testable import PyLadderProject

/// Drives the whole TDD loop the workspace exists to support, on real files and
/// a real interpreter: open a module, get its test beside it, write a failing
/// test, watch it fail, make it pass, watch it pass.
///
/// Every piece of that is covered in isolation elsewhere. This exists because
/// the pieces being individually right does not mean the loop closes, and the
/// loop closing is the actual product.
@Suite("The TDD loop, end to end")
@MainActor
struct TDDWorkflowTests {

    private static var python: URL? {
        for path in ["/opt/homebrew/bin/python3", "/usr/bin/python3"] {
            if FileManager.default.isExecutableFile(atPath: path) {
                return URL(fileURLWithPath: path)
            }
        }
        return nil
    }

    /// A project with a module and no tests — the state that starts the loop.
    private func makeProject() -> URL {
        let root = URL(fileURLWithPath: NSTemporaryDirectory())
            .appendingPathComponent("pyladder-tdd-\(UUID().uuidString)")
            .resolvingSymlinksInPath()
        let source = root.appendingPathComponent("src/calc/arithmetic.py")
        try? FileManager.default.createDirectory(
            at: source.deletingLastPathComponent(), withIntermediateDirectories: true
        )
        try? Data("def add(a, b):\n    return 0\n".utf8).write(to: source)
        return root
    }

    @Test("open a module with no tests, create them, go red, then green")
    func completeLoop() async throws {
        let python = try #require(Self.python, "no system python3")
        let root = makeProject()
        defer { try? FileManager.default.removeItem(at: root) }

        let session = ProjectSession()
        session.open(root)

        // 1. Open the module. Its tests do not exist, so the split offers to
        //    create them rather than showing an empty pane.
        session.openPair(for: root.appendingPathComponent("src/calc/arithmetic.py"))
        #expect(session.productionDocument != nil)
        #expect(session.testDocument == nil)
        #expect(session.missingCounterpart?.url.lastPathComponent == "test_arithmetic.py")

        // 2. Create them. The file arrives with a failing test already in it.
        let testDocument = try #require(session.createMissingCounterpart())
        #expect(session.testDocument === testDocument)
        #expect(testDocument.text.contains("assert False"))

        // 3. Write the real failing test — `add` returns 0, so this must fail.
        testDocument.recordHumanEdit(text: """
            import sys
            sys.path.insert(0, "src/calc")
            from arithmetic import add


            def test_add():
                assert add(2, 3) == 5

            """)
        _ = try testDocument.save()

        let run = RunSession()
        run.runTests(target: session.testDocument?.url, interpreter: python,
                     workingDirectory: root)
        let firstRun = await waitForRun(run)

        // Skip rather than pass silently when pytest is absent: a conditional
        // assertion that never runs is a test that proves nothing.
        try #require(!isMissingPytest(run),
                     "pytest not installed for \(python.path)")

        guard case .finished(let firstCode) = firstRun else {
            Issue.record("the first run did not finish: \(firstRun)")
            return
        }
        #expect(firstCode != 0, "a test asserting 5 against a stub returning 0 must fail")
        #expect(run.output.contains { $0.text.contains("FAILED") || $0.text.contains("failed") },
                "and pytest must say so")

        // 4. Make it pass in the production pane.
        let production = try #require(session.productionDocument)
        production.recordHumanEdit(text: "def add(a, b):\n    return a + b\n")
        _ = try production.save()

        // The change reached disk, which is what the next run will read.
        let onDisk = try String(
            contentsOf: root.appendingPathComponent("src/calc/arithmetic.py"),
            encoding: .utf8
        )
        #expect(onDisk.contains("return a + b"))

        run.runTests(target: session.testDocument?.url, interpreter: python,
                     workingDirectory: root)
        let secondRun = await waitForRun(run)

        guard case .finished(let secondCode) = secondRun else {
            Issue.record("the second run did not finish: \(secondRun)")
            return
        }
        // Green. The loop closed: a failing test drove a change that made it pass.
        let transcript = run.output.map(\.text).joined(separator: " | ")
        #expect(secondCode == 0, "the same test must now pass — output: \(transcript)")
    }

    /// Whether the run failed because pytest is not installed, as opposed to
    /// because a test failed. Distinguishing them is what stops a missing
    /// dependency from looking like a passing suite.
    private func isMissingPytest(_ run: RunSession) -> Bool {
        run.output.contains { $0.text.contains("No module named pytest") }
    }

    @Test("editing one pane never disturbs the other")
    func panesAreIndependent() throws {
        let root = makeProject()
        defer { try? FileManager.default.removeItem(at: root) }

        let session = ProjectSession()
        session.open(root)
        session.openPair(for: root.appendingPathComponent("src/calc/arithmetic.py"))
        _ = session.createMissingCounterpart()

        let production = try #require(session.productionDocument)
        let test = try #require(session.testDocument)
        let testTextBefore = test.text

        production.recordHumanEdit(text: "def add(a, b):\n    return a + b\n")

        #expect(test.text == testTextBefore, "the other pane must not move")
        #expect(production.isDirty)
        #expect(!test.isDirty)
    }

    @Test("saving one pane leaves the other's unsaved work alone")
    func savingIsPerPane() throws {
        // Losing the test you just wrote because you saved the production file
        // would be the worst possible bug in a TDD tool.
        let root = makeProject()
        defer { try? FileManager.default.removeItem(at: root) }

        let session = ProjectSession()
        session.open(root)
        session.openPair(for: root.appendingPathComponent("src/calc/arithmetic.py"))
        _ = session.createMissingCounterpart()

        let production = try #require(session.productionDocument)
        let test = try #require(session.testDocument)

        test.recordHumanEdit(text: "def test_new():\n    assert True\n")
        production.recordHumanEdit(text: "def add(a, b):\n    return a + b\n")
        _ = try production.save()

        #expect(!production.isDirty)
        #expect(test.isDirty, "the test's unsaved work must survive")
        #expect(test.text.contains("test_new"))
    }

    @Test("reopening the module finds the test that was created")
    func createdTestIsFoundOnReopen() throws {
        let root = makeProject()
        defer { try? FileManager.default.removeItem(at: root) }

        let session = ProjectSession()
        session.open(root)
        session.openPair(for: root.appendingPathComponent("src/calc/arithmetic.py"))
        _ = session.createMissingCounterpart()

        // A fresh session, as if the app had been relaunched.
        let reopened = ProjectSession()
        reopened.open(root)
        reopened.openPair(for: root.appendingPathComponent("src/calc/arithmetic.py"))

        #expect(reopened.testDocument?.url.lastPathComponent == "test_arithmetic.py")
        #expect(reopened.missingCounterpart == nil, "it exists now, so nothing to offer")
    }

    private func waitForRun(_ run: RunSession) async -> RunSession.State {
        let deadline = Date().addingTimeInterval(30)
        while Date() < deadline {
            switch run.state {
            case .finished, .failedToStart: return run.state
            default: try? await Task.sleep(for: .milliseconds(50))
            }
        }
        return run.state
    }
}
