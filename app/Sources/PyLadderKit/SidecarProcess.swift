import Foundation

/// Launches a `pyladderd` child. Kept as a small value so tests can inject a
/// launcher pointing at a scripted command instead of the real sidecar, while
/// the whole process/reaping mechanism below is shared.
public struct SidecarLauncher: Sendable {
    /// The executable to run and its arguments (e.g. `uv run pyladderd …`).
    public let executableURL: URL
    public let arguments: [String]
    /// Working directory the child runs in (the sidecar package dir, so
    /// `uv run pyladderd` resolves).
    public let currentDirectory: URL
    /// Environment for the child. `nil` inherits the parent's unchanged; the
    /// real launcher passes an augmented PATH so uv resolves under a GUI launch.
    public let environment: [String: String]?

    public init(
        executableURL: URL,
        arguments: [String],
        currentDirectory: URL,
        environment: [String: String]? = nil
    ) {
        self.executableURL = executableURL
        self.arguments = arguments
        self.currentDirectory = currentDirectory
        self.environment = environment
    }

    /// The real launcher: `uv run pyladderd` in the sidecar directory. The DB
    /// path defaults beside the sidecar so a clone runs with zero setup.
    ///
    /// The sidecar directory is resolved relative to this package by default
    /// (`app/../sidecar`), matching the repo layout, but can be overridden for
    /// a machine where the checkout lives elsewhere.
    public static func pyladderd(
        sidecarDirectory: URL = SidecarLauncher.defaultSidecarDirectory,
        databasePath: String? = nil,
        language: String? = nil
    ) -> SidecarLauncher {
        var arguments = ["run", "pyladderd"]
        if let language {
            arguments += ["--language", language]
        }
        if let databasePath {
            arguments += ["--db", databasePath]
        }
        // A GUI-launched .app does NOT inherit the login shell's PATH, so
        // `/usr/bin/env uv` fails with "uv: No such file or directory" and the
        // child exits before the handshake. Launch uv by its absolute path and
        // hand the child an augmented PATH so its own `uv → python` resolves too.
        return SidecarLauncher(
            executableURL: URL(fileURLWithPath: resolvedUVPath),
            arguments: arguments,
            currentDirectory: sidecarDirectory,
            environment: environmentWithToolchainPath()
        )
    }

    /// Absolute path to `uv`, probed across the standard install locations
    /// (Homebrew arm64/Intel, uv's own installer, Cargo). Falls back to the bare
    /// name so a correctly-set PATH still works.
    static var resolvedUVPath: String {
        let candidates = [
            "/opt/homebrew/bin/uv",           // Homebrew, Apple silicon
            "/usr/local/bin/uv",              // Homebrew, Intel
            "\(NSHomeDirectory())/.local/bin/uv",  // uv standalone installer
            "\(NSHomeDirectory())/.cargo/bin/uv",  // cargo install uv
        ]
        return candidates.first { FileManager.default.isExecutableFile(atPath: $0) } ?? "uv"
    }

    /// The current environment with the common toolchain bin dirs prepended to
    /// PATH, so uv (and the python it spawns) resolve under a GUI launch.
    static func environmentWithToolchainPath() -> [String: String] {
        var environment = ProcessInfo.processInfo.environment
        let toolchainPaths = [
            "/opt/homebrew/bin", "/usr/local/bin",
            "\(NSHomeDirectory())/.local/bin", "\(NSHomeDirectory())/.cargo/bin",
        ]
        let existing = environment["PATH"].map { [$0] } ?? []
        environment["PATH"] = (toolchainPaths + existing).joined(separator: ":")
        return environment
    }

    /// `app/../sidecar` relative to this source file's package root.
    public static var defaultSidecarDirectory: URL {
        // …/app/Sources/PyLadderKit/SidecarProcess.swift → up to …/app → sibling sidecar.
        let thisFile = URL(fileURLWithPath: #filePath)
        let appRoot = thisFile
            .deletingLastPathComponent()  // PyLadderKit
            .deletingLastPathComponent()  // Sources
            .deletingLastPathComponent()  // app
        return appRoot
            .deletingLastPathComponent()  // pyladder
            .appendingPathComponent("sidecar")
    }

    func launch() throws -> SidecarProcess {
        try SidecarProcess(
            executableURL: executableURL,
            arguments: arguments,
            currentDirectory: currentDirectory,
            environment: environment
        )
    }
}

/// A launched sidecar child plus the OS mechanics for talking to it and reaping
/// it. Owns the pipes, exposes stdout as an `AsyncStream<String>` of lines, and
/// guarantees the child dies with — or before — the parent.
///
/// Reaping strategy: the child is put in its OWN process group at spawn and the
/// group leader is signalled on teardown, so any grandchildren `uv`/`python`
/// spawns die too — no orphans. A `terminationHandler` and a process-wide
/// atexit registration make parent death (even an abrupt one) reap the group.
final class SidecarProcess: @unchecked Sendable {
    private let process: Process
    private let stdinPipe = Pipe()
    private let stdoutPipe = Pipe()
    private let stderrPipe = Pipe()

    let lines: AsyncStream<String>
    private let linesContinuation: AsyncStream<String>.Continuation

    private let exitLock = NSLock()
    private var _exitCode: Int32?
    private var exitWaiters: [CheckedContinuation<Void, Never>] = []

    private let pgidBox = PGIDBox()

    init(
        executableURL: URL,
        arguments: [String],
        currentDirectory: URL,
        environment: [String: String]? = nil
    ) throws {
        let process = Process()
        process.executableURL = executableURL
        process.arguments = arguments
        process.currentDirectoryURL = currentDirectory
        if let environment {
            process.environment = environment
        }
        process.standardInput = stdinPipe
        process.standardOutput = stdoutPipe
        process.standardError = stderrPipe

        var stream: AsyncStream<String>!
        let (made, continuation) = AsyncStream<String>.makeStream(bufferingPolicy: .unbounded)
        stream = made
        self.lines = stream
        self.linesContinuation = continuation
        self.process = process

        let pgidBox = self.pgidBox
        // Put the child in its own process group so we can reap the whole tree
        // (uv → python → …). setpgid(0,0) in the child makes it the leader.
        process.setValue(
            true, forKey: "startsNewProcessGroup"
        )

        process.terminationHandler = { [weak self] proc in
            self?.markExited(code: proc.terminationStatus)
        }

        do {
            try process.run()
        } catch {
            linesContinuation.finish()
            throw error
        }

        // Record the process group id (== pid, since it's the leader) so we can
        // SIGKILL the whole group on parent death.
        pgidBox.pgid = process.processIdentifier
        SidecarReaper.shared.register(pgidBox)

        drainStdout()
        drainStderrToParent()
    }

    // MARK: IO

    private func drainStdout() {
        let handle = stdoutPipe.fileHandleForReading
        let continuation = linesContinuation
        // A single background reader owns the pipe; it splits on newlines and
        // yields whole lines, so the client's decoder never sees a partial JSON.
        DispatchQueue.global(qos: .userInitiated).async {
            var buffer = Data()
            while true {
                let chunk = handle.availableData
                if chunk.isEmpty { break }
                buffer.append(chunk)
                while let newline = buffer.firstIndex(of: 0x0A) {
                    let lineData = buffer.subdata(in: buffer.startIndex..<newline)
                    buffer.removeSubrange(buffer.startIndex...newline)
                    if let line = String(data: lineData, encoding: .utf8) {
                        continuation.yield(line)
                    }
                }
            }
            if let line = String(data: buffer, encoding: .utf8),
               !line.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
                continuation.yield(line)
            }
            continuation.finish()
        }
    }

    private func drainStderrToParent() {
        // The sidecar's stderr is diagnostics only. Forward it to the parent's
        // stderr so it's visible in logs but never confused with protocol data.
        let handle = stderrPipe.fileHandleForReading
        DispatchQueue.global(qos: .utility).async {
            while true {
                let chunk = handle.availableData
                if chunk.isEmpty { break }
                FileHandle.standardError.write(chunk)
            }
        }
    }

    func write(line: String) throws {
        guard let data = (line + "\n").data(using: .utf8) else { return }
        try stdinPipe.fileHandleForWriting.write(contentsOf: data)
    }

    func closeStdin() {
        try? stdinPipe.fileHandleForWriting.close()
    }

    // MARK: Exit + reaping

    private func withExitLock<T>(_ body: () -> T) -> T {
        exitLock.lock()
        defer { exitLock.unlock() }
        return body()
    }

    var exitCode: Int32? {
        withExitLock { _exitCode }
    }

    /// True until the child has exited. Lets a caller detect a dead child
    /// synchronously, without waiting for the async exit-handler to clear it.
    var isRunning: Bool {
        withExitLock { _exitCode == nil } && process.isRunning
    }

    var processIdentifier: Int32 {
        process.processIdentifier
    }

    private func markExited(code: Int32) {
        let waiters: [CheckedContinuation<Void, Never>] = withExitLock {
            _exitCode = code
            let pending = exitWaiters
            exitWaiters.removeAll()
            return pending
        }
        SidecarReaper.shared.unregister(pgidBox)
        for waiter in waiters {
            waiter.resume()
        }
        linesContinuation.finish()
    }

    /// Register an exit-waiter continuation, or resume it immediately if the
    /// child already exited. Synchronous so the async caller never touches the
    /// lock directly.
    private func awaitExit(_ continuation: CheckedContinuation<Void, Never>) {
        let alreadyExited = withExitLock { () -> Bool in
            if _exitCode != nil { return true }
            exitWaiters.append(continuation)
            return false
        }
        if alreadyExited {
            continuation.resume()
        }
    }

    /// Await the child's exit, but no longer than `timeout` seconds. Returns
    /// true if it exited in time.
    func waitForExit(timeout: Double) async -> Bool {
        if exitCode != nil { return true }

        return await withTaskGroup(of: Bool.self) { group in
            group.addTask { [weak self] in
                await withCheckedContinuation { continuation in
                    guard let self else { continuation.resume(); return }
                    self.awaitExit(continuation)
                }
                return true
            }
            group.addTask {
                try? await Task.sleep(nanoseconds: UInt64(timeout * 1_000_000_000))
                return false
            }
            let result = await group.next() ?? false
            group.cancelAll()
            return result
        }
    }

    /// SIGKILL the child's entire process group (leader + any grandchildren),
    /// leaving no orphan. Safe to call repeatedly.
    func terminateGroup() {
        pgidBox.kill()
    }
}

/// Boxes a child's process-group id so the reaper can SIGKILL it from a signal
/// context (only async-signal-safe `killpg` touched) without holding the
/// `SidecarProcess`.
final class PGIDBox: @unchecked Sendable {
    /// The process-group id; 0 means "not yet launched / already reaped".
    var pgid: pid_t = 0

    func kill() {
        let target = pgid
        guard target > 0 else { return }
        // Negative pid → the whole group; SIGKILL because it "had its chance".
        killpg(target, SIGKILL)
    }
}

/// Process-wide reaper: tracks every live child's process group and installs a
/// single atexit + signal handler so the parent dying — cleanly or via a
/// terminating signal — SIGKILLs all children. This is the "no orphans on
/// parent death" guarantee the reliability contract owes.
final class SidecarReaper: @unchecked Sendable {
    static let shared = SidecarReaper()

    private let lock = NSLock()
    private var groups: [ObjectIdentifier: PGIDBox] = [:]

    private init() {
        installHandlers()
    }

    func register(_ box: PGIDBox) {
        lock.lock(); groups[ObjectIdentifier(box)] = box; lock.unlock()
    }

    func unregister(_ box: PGIDBox) {
        lock.lock(); groups.removeValue(forKey: ObjectIdentifier(box)); lock.unlock()
    }

    func reapAll() {
        lock.lock()
        let boxes = Array(groups.values)
        lock.unlock()
        for box in boxes {
            box.kill()
        }
    }

    private func installHandlers() {
        atexit {
            SidecarReaper.shared.reapAll()
        }
        // Terminating signals: reap children, then re-raise the default so the
        // parent still dies with the expected status.
        for sig in [SIGINT, SIGTERM, SIGHUP] {
            signal(sig) { received in
                SidecarReaper.shared.reapAll()
                signal(received, SIG_DFL)
                raise(received)
            }
        }
    }
}
