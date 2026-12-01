import Foundation
import Observation

/// Runs a Python file — or a pytest target — and streams its output.
///
/// One run at a time per project: starting another replaces the current one,
/// which is what "Run" means when you are iterating on a script. Concurrent runs
/// are a real feature and not this one.
///
/// **pytest is Run with different arguments.** pytest already knows how to find
/// tests — rootdir resolution, `conftest.py`, and the `pytest.ini` /
/// `pyproject.toml` / `setup.cfg` chain are its job. Reimplementing that would
/// be both redundant and wrong, so a test run is `-m pytest <path>` through this
/// same machinery.
@MainActor
@Observable
public final class RunSession {

    /// What a run is doing. A view switches its whole control strip on this.
    public enum State: Equatable, Sendable {
        case idle
        case running(command: String)
        case finished(exitCode: Int32)
        /// The process could not be started at all — a missing interpreter, a
        /// path that no longer exists.
        case failedToStart(String)

        public var isRunning: Bool {
            if case .running = self { return true }
            return false
        }
    }

    public private(set) var state: State = .idle
    /// Output lines, oldest first, stdout and stderr interleaved as they arrive.
    public private(set) var output: [OutputLine] = []

    public struct OutputLine: Identifiable, Equatable, Sendable {
        public let id = UUID()
        public let text: String
        /// Rendered differently, but kept in one list: interleaving is what
        /// tells you which output belongs to which stage.
        public let isError: Bool
    }

    /// Beyond this, the oldest lines are dropped. An unbounded output buffer is
    /// a memory leak with a friendly face — a script printing in a loop would
    /// grow it forever (N14).
    public static let maximumOutputLines = 10_000

    private var process: RunProcess?

    public init() {}

    // MARK: Starting

    /// Run a Python file.
    public func run(
        file: URL,
        interpreter: URL,
        workingDirectory: URL
    ) {
        start(
            interpreter: interpreter,
            arguments: [file.path],
            workingDirectory: workingDirectory,
            label: "python \(file.lastPathComponent)"
        )
    }

    /// Run pytest against a file, a directory, or the whole project.
    ///
    /// `-m pytest` rather than a `pytest` binary: the module is guaranteed to
    /// belong to the interpreter we chose, whereas a binary on `PATH` may come
    /// from an entirely different environment — the classic "works in my shell"
    /// failure.
    public func runTests(
        target: URL?,
        interpreter: URL,
        workingDirectory: URL
    ) {
        let arguments = ["-m", "pytest"] + (target.map { [$0.path] } ?? [])
        let name = target?.lastPathComponent ?? workingDirectory.lastPathComponent
        start(
            interpreter: interpreter,
            arguments: arguments,
            workingDirectory: workingDirectory,
            label: "pytest \(name)"
        )
    }

    private func start(
        interpreter: URL,
        arguments: [String],
        workingDirectory: URL,
        label: String
    ) {
        stop()
        output.removeAll()
        state = .running(command: label)

        do {
            let process = try RunProcess(
                executableURL: interpreter,
                arguments: arguments,
                workingDirectory: workingDirectory,
                onOutput: { [weak self] text, isError in
                    Task { @MainActor in self?.append(text, isError: isError) }
                },
                onExit: { [weak self] code in
                    Task { @MainActor in self?.finish(exitCode: code) }
                }
            )
            self.process = process
        } catch {
            state = .failedToStart(error.localizedDescription)
        }
    }

    // MARK: Stopping

    /// Terminate the run and everything it spawned.
    ///
    /// An editor that can start a process it cannot stop is a trap: a runaway
    /// script would outlive the window that started it.
    public func stop() {
        process?.terminate()
        process = nil
        if state.isRunning { state = .finished(exitCode: -1) }
    }

    private func append(_ text: String, isError: Bool) {
        output.append(OutputLine(text: text, isError: isError))
        if output.count > Self.maximumOutputLines {
            output.removeFirst(output.count - Self.maximumOutputLines)
        }
    }

    private func finish(exitCode: Int32) {
        guard state.isRunning else { return }
        state = .finished(exitCode: exitCode)
        process = nil
    }
}

// MARK: - The process itself

/// A spawned child whose whole tree dies with it.
///
/// Follows the reaping strategy already proven by the sidecar launcher: the
/// child leads its own process group, so signalling the group kills anything it
/// spawned in turn — `pytest` forking workers, a script starting subprocesses —
/// rather than leaving orphans behind.
final class RunProcess: @unchecked Sendable {
    private let process = Process()
    private let stdoutPipe = Pipe()
    private let stderrPipe = Pipe()
    private let onOutput: @Sendable (String, Bool) -> Void
    private var pipesReleased = false

    init(
        executableURL: URL,
        arguments: [String],
        workingDirectory: URL,
        onOutput: @escaping @Sendable (String, Bool) -> Void,
        onExit: @escaping @Sendable (Int32) -> Void
    ) throws {
        self.onOutput = onOutput

        process.executableURL = executableURL
        process.arguments = arguments
        process.currentDirectoryURL = workingDirectory
        process.standardOutput = stdoutPipe
        process.standardError = stderrPipe
        // Unbuffered, so a script's prints appear as they happen. Python buffers
        // stdout when it is a pipe rather than a terminal, which would otherwise
        // hold a long run's output until it exited — the difference between
        // watching progress and staring at nothing.
        var environment = ProcessInfo.processInfo.environment
        environment["PYTHONUNBUFFERED"] = "1"
        process.environment = environment

        // Own process group, so terminate() reaps the whole tree.
        process.setValue(true, forKey: "startsNewProcessGroup")

        process.terminationHandler = { proc in
            onExit(proc.terminationStatus)
        }

        drain(stdoutPipe, isError: false)
        drain(stderrPipe, isError: true)

        try process.run()
    }

    private func drain(_ pipe: Pipe, isError: Bool) {
        pipe.fileHandleForReading.readabilityHandler = { [onOutput] handle in
            let data = handle.availableData
            guard !data.isEmpty else {
                handle.readabilityHandler = nil
                return
            }
            let text = String(decoding: data, as: UTF8.self)
            for line in text.split(separator: "\n", omittingEmptySubsequences: false)
            where !line.isEmpty {
                onOutput(String(line), isError)
            }
        }
    }

    func terminate() {
        // Signalling only applies to a live process, but the handler teardown
        // must happen either way.
        //
        // A review flagged this as leaking two descriptors per completed run,
        // because the teardown sat behind the `isRunning` guard and a finished
        // process fails it. Probing showed the leak is real *when the object is
        // kept alive* — the readabilityHandler closures hold the pipes past
        // ARC, and thirty held runners leaked 120 descriptors — but not
        // reachable through `RunSession`, which nils its reference in
        // `finish()` and lets deallocation reclaim them. Measured either way at
        // under one descriptor per twenty runs.
        //
        // Kept anyway: releasing explicitly costs nothing, and the guard was
        // load-bearing for a reason nobody wrote down, which is the kind of
        // thing that becomes a leak the moment someone holds a reference.
        if process.isRunning {
            // Signal the GROUP (negative pid), not just the leader, so
            // grandchildren die too. SIGTERM first so the process can clean up.
            kill(-process.processIdentifier, SIGTERM)
        }
        process.terminationHandler = nil
        releasePipes()
    }

    /// Detach the handlers and close the descriptors.
    ///
    /// Idempotent: `terminate()` and `deinit` may both run.
    private func releasePipes() {
        guard !pipesReleased else { return }
        pipesReleased = true
        stdoutPipe.fileHandleForReading.readabilityHandler = nil
        stderrPipe.fileHandleForReading.readabilityHandler = nil
        try? stdoutPipe.fileHandleForReading.close()
        try? stderrPipe.fileHandleForReading.close()
    }

    deinit {
        // A run that was neither stopped nor terminated still has to give its
        // descriptors back.
        releasePipes()
    }
}
