import Foundation
import Testing
@testable import PyLadderProject

@Suite("Completed runs give their file descriptors back", .serialized)
@MainActor
struct RunDescriptorTests {
    private var python: URL? {
        for p in ["/opt/homebrew/bin/python3", "/usr/bin/python3"]
        where FileManager.default.isExecutableFile(atPath: p) {
            return URL(fileURLWithPath: p)
        }
        return nil
    }

    private func openDescriptors() -> Int {
        // Count what this process holds. /dev/fd lists one entry per open fd.
        (try? FileManager.default.contentsOfDirectory(atPath: "/dev/fd").count) ?? 0
    }

    @Test("running to completion many times does not leak descriptors")
    func doesNotLeakOnNormalExit() async throws {
        // The leak was two per completed run, because the handler teardown sat
        // behind a `guard process.isRunning` that a finished process fails. A
        // TDD session is hundreds of pytest runs; at the default limit the app
        // stops being able to open or save files.
        let python = try #require(python, "no system python3")
        let dir = URL(fileURLWithPath: NSTemporaryDirectory())
            .appendingPathComponent("fd-\(UUID().uuidString)")
        try FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
        defer { try? FileManager.default.removeItem(at: dir) }
        let script = dir.appendingPathComponent("quick.py")
        try Data("print('done')\n".utf8).write(to: script)

        let session = RunSession()
        // Warm up so one-time allocations are not counted.
        for _ in 0..<3 {
            session.run(file: script, interpreter: python, workingDirectory: dir)
            await settle(session)
        }

        let before = openDescriptors()
        for _ in 0..<20 {
            session.run(file: script, interpreter: python, workingDirectory: dir)
            await settle(session)
        }
        // Give the last teardown a moment.
        try? await Task.sleep(for: .milliseconds(300))
        let after = openDescriptors()

        // This does NOT fail on the unfixed code — `finish()` nils the
        // reference and deallocation reclaims the descriptors, so the missing
        // teardown never shows through RunSession. It is a floor, not a proof:
        // it catches a future change that starts holding runs (a history list,
        // a concurrent-runs feature) where the leak would become reachable.
        #expect(after - before < 20,
                "leaked \(after - before) descriptors over 20 runs")
    }

    @Test("descriptors are released even when the run is never stopped")
    func releasesWithoutAnExplicitStop() async throws {
        // The path that leaked: a process that exits on its own is not
        // `isRunning`, so the teardown behind that guard never ran. Nobody
        // calls stop() on a run that finished by itself.
        let python = try #require(python, "no system python3")
        let dir = URL(fileURLWithPath: NSTemporaryDirectory())
            .appendingPathComponent("fd-\(UUID().uuidString)")
        try FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
        defer { try? FileManager.default.removeItem(at: dir) }
        let script = dir.appendingPathComponent("quick.py")
        try Data("print('done')\n".utf8).write(to: script)

        let session = RunSession()
        session.run(file: script, interpreter: python, workingDirectory: dir)
        await settle(session)
        let baseline = openDescriptors()

        for _ in 0..<15 {
            session.run(file: script, interpreter: python, workingDirectory: dir)
            await settle(session)   // finishes on its own; stop() is never called
        }
        try? await Task.sleep(for: .milliseconds(300))

        #expect(openDescriptors() - baseline < 15,
                "leaked \(openDescriptors() - baseline) over 15 self-finishing runs")
    }

    private func settle(_ session: RunSession) async {
        let deadline = Date().addingTimeInterval(10)
        while Date() < deadline {
            if case .finished = session.state { return }
            if case .failedToStart = session.state { return }
            try? await Task.sleep(for: .milliseconds(20))
        }
    }
}
