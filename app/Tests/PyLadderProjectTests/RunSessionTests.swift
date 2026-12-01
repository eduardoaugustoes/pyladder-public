import Foundation
import Testing
@testable import PyLadderProject

/// A real Python interpreter to run against, or `nil` on a machine without one.
///
/// These tests spawn actual processes: the behaviours that matter — streaming,
/// killing a whole process tree, capturing a non-zero exit — are properties of
/// the operating system, and a mock would only prove the mock agrees with
/// itself.
private var systemPython: URL? {
    for path in ["/opt/homebrew/bin/python3", "/usr/bin/python3", "/usr/local/bin/python3"] {
        if FileManager.default.isExecutableFile(atPath: path) {
            return URL(fileURLWithPath: path)
        }
    }
    return nil
}

private struct TemporaryScript {
    let directory: URL

    init() {
        directory = URL(fileURLWithPath: NSTemporaryDirectory())
            .appendingPathComponent("pyladder-run-\(UUID().uuidString)")
        try? FileManager.default.createDirectory(
            at: directory, withIntermediateDirectories: true
        )
    }

    func write(_ name: String, _ source: String) -> URL {
        let url = directory.appendingPathComponent(name)
        try? Data(source.utf8).write(to: url)
        return url
    }

    func cleanUp() { try? FileManager.default.removeItem(at: directory) }
}

/// Wait for a condition, polling the main actor.
@MainActor
private func waitUntil(
    timeout: TimeInterval = 15,
    _ condition: () -> Bool
) async -> Bool {
    let deadline = Date().addingTimeInterval(timeout)
    while Date() < deadline {
        if condition() { return true }
        try? await Task.sleep(for: .milliseconds(40))
    }
    return condition()
}

@Suite("RunSession — runs real processes and can always stop them")
@MainActor
struct RunSessionTests {

    @Test("a script's output is captured and the exit code reported")
    func capturesOutputAndExitCode() async throws {
        let python = try #require(systemPython, "no system python3 on this machine")
        let script = TemporaryScript()
        defer { script.cleanUp() }
        let file = script.write("hello.py", "print('hello from python')\n")

        let session = RunSession()
        session.run(file: file, interpreter: python, workingDirectory: script.directory)

        #expect(await waitUntil { session.state == .finished(exitCode: 0) })
        #expect(session.output.contains { $0.text.contains("hello from python") })
    }

    @Test("stderr is captured and marked, interleaved with stdout")
    func capturesStderrSeparately() async throws {
        let python = try #require(systemPython)
        let script = TemporaryScript()
        defer { script.cleanUp() }
        let file = script.write("err.py", """
            import sys
            print('to stdout')
            print('to stderr', file=sys.stderr)
            """)

        let session = RunSession()
        session.run(file: file, interpreter: python, workingDirectory: script.directory)

        #expect(await waitUntil { session.state == .finished(exitCode: 0) })
        #expect(session.output.contains { $0.text.contains("to stdout") && !$0.isError })
        #expect(session.output.contains { $0.text.contains("to stderr") && $0.isError })
    }

    @Test("a failing script reports its non-zero exit code")
    func reportsFailureExitCode() async throws {
        let python = try #require(systemPython)
        let script = TemporaryScript()
        defer { script.cleanUp() }
        let file = script.write("boom.py", "raise SystemExit(3)\n")

        let session = RunSession()
        session.run(file: file, interpreter: python, workingDirectory: script.directory)

        #expect(await waitUntil { session.state == .finished(exitCode: 3) })
    }

    @Test("output streams as it is produced, not only at exit")
    func streamsWhileRunning() async throws {
        // Python buffers stdout when it is a pipe, so without PYTHONUNBUFFERED
        // a long run shows nothing until it finishes — the difference between
        // watching progress and staring at an empty pane.
        let python = try #require(systemPython)
        let script = TemporaryScript()
        defer { script.cleanUp() }
        let file = script.write("slow.py", """
            import time
            for i in range(5):
                print(f'line {i}')
                time.sleep(0.4)
            """)

        let session = RunSession()
        session.run(file: file, interpreter: python, workingDirectory: script.directory)

        // Output must appear well before the ~2s script completes.
        let sawEarlyOutput = await waitUntil(timeout: 1.5) { !session.output.isEmpty }
        #expect(sawEarlyOutput, "output must stream, not arrive in one lump at exit")
        #expect(session.state.isRunning, "and the run should still be going")

        session.stop()
    }

    @Test("stopping a run actually terminates it")
    func stopTerminatesTheProcess() async throws {
        // An editor that can start a process it cannot stop is a trap.
        let python = try #require(systemPython)
        let script = TemporaryScript()
        defer { script.cleanUp() }
        let file = script.write("forever.py", """
            import time
            print('started', flush=True)
            while True:
                time.sleep(0.1)
            """)

        let session = RunSession()
        session.run(file: file, interpreter: python, workingDirectory: script.directory)
        #expect(await waitUntil { !session.output.isEmpty })
        #expect(session.state.isRunning)

        session.stop()
        #expect(!session.state.isRunning)
    }

    @Test("starting a second run replaces the first")
    func oneRunAtATime() async throws {
        let python = try #require(systemPython)
        let script = TemporaryScript()
        defer { script.cleanUp() }
        let slow = script.write("slow.py", "import time\ntime.sleep(30)\n")
        let quick = script.write("quick.py", "print('second run')\n")

        let session = RunSession()
        session.run(file: slow, interpreter: python, workingDirectory: script.directory)
        #expect(session.state.isRunning)

        session.run(file: quick, interpreter: python, workingDirectory: script.directory)
        #expect(await waitUntil { session.state == .finished(exitCode: 0) })
        #expect(session.output.contains { $0.text.contains("second run") })
    }

    @Test("a missing interpreter fails visibly rather than silently")
    func missingInterpreterIsReported() async {
        let script = TemporaryScript()
        defer { script.cleanUp() }
        let file = script.write("x.py", "print(1)\n")

        let session = RunSession()
        session.run(
            file: file,
            interpreter: URL(fileURLWithPath: "/nonexistent/python3"),
            workingDirectory: script.directory
        )

        if case .failedToStart = session.state {} else {
            Issue.record("expected failedToStart, got \(session.state)")
        }
    }

    @Test("output is capped so a runaway script cannot exhaust memory")
    func capsOutput() async throws {
        let python = try #require(systemPython)
        let script = TemporaryScript()
        defer { script.cleanUp() }
        let file = script.write("flood.py", """
            for i in range(\(RunSession.maximumOutputLines + 500)):
                print(f'line {i}')
            """)

        let session = RunSession()
        session.run(file: file, interpreter: python, workingDirectory: script.directory)

        #expect(await waitUntil(timeout: 30) { session.state == .finished(exitCode: 0) })
        #expect(session.output.count <= RunSession.maximumOutputLines,
                "an unbounded buffer is a memory leak with a friendly face (N14)")
        // The cap drops the OLDEST lines, so the newest output — where a
        // traceback lives — is what survives.
        #expect(session.output.last?.text.contains("line") == true)
    }

    @Test("pytest runs through the same machinery")
    func runsPytest() async throws {
        let python = try #require(systemPython)
        let script = TemporaryScript()
        defer { script.cleanUp() }
        _ = script.write("test_sample.py", """
            def test_passes():
                assert 1 + 1 == 2
            """)

        let session = RunSession()
        session.runTests(
            target: nil, interpreter: python, workingDirectory: script.directory
        )

        // pytest may not be installed on the system interpreter; either way the
        // run must complete and report, never hang.
        let finished = await waitUntil(timeout: 30) {
            if case .finished = session.state { return true }
            if case .failedToStart = session.state { return true }
            return false
        }
        #expect(finished, "a test run must always reach a terminal state")
    }
}
