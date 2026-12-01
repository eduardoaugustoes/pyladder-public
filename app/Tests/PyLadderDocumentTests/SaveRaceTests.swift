import Foundation
import Testing
@testable import PyLadderDocument

@Suite("Save under concurrent external writes", .serialized)
@MainActor
struct SaveRaceTests {

    /// Hammer a file from another process while saving it repeatedly.
    ///
    /// The conflict check and the write cannot be made atomic on macOS, so the
    /// guarantee is narrower than "never races": whatever the interleaving, the
    /// file must always be one whole version — ours or theirs — never a blend,
    /// and never truncated.
    @Test("a file is never left partially written under contention")
    func neverPartiallyWritten() async throws {
        let dir = URL(fileURLWithPath: NSTemporaryDirectory())
            .appendingPathComponent("race-\(UUID().uuidString)").resolvingSymlinksInPath()
        try FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
        defer { try? FileManager.default.removeItem(at: dir) }
        let file = dir.appendingPathComponent("contended.py")

        let ours = String(repeating: "OURS\n", count: 500)
        let theirs = String(repeating: "THEIRS\n", count: 500)
        try Data(ours.utf8).write(to: file)

        // Another process rewriting the same file, continuously.
        let writer = Process()
        writer.executableURL = URL(fileURLWithPath: "/bin/sh")
        writer.arguments = ["-c", """
            for i in $(seq 1 60); do
              printf '%s' '\(theirs)' > '\(file.path)'
              sleep 0.01
            done
            """]
        try writer.run()
        defer { if writer.isRunning { writer.terminate() } }

        let document = try TextDocument(contentsOf: file)
        var corrupted: String?

        for _ in 0..<40 {
            document.recordHumanEdit(text: ours)
            _ = try? document.save(force: true)

            let onDisk = try String(contentsOf: file, encoding: .utf8)
            // Every line must belong to ONE version. A mixture means a torn write.
            let hasOurs = onDisk.contains("OURS")
            let hasTheirs = onDisk.contains("THEIRS")
            if hasOurs && hasTheirs { corrupted = "blended content" ; break }
            if !onDisk.isEmpty && onDisk.count % 5 != 0 && onDisk.count % 7 != 0 {
                corrupted = "truncated: \(onDisk.count) bytes"
                break
            }
            try? await Task.sleep(for: .milliseconds(5))
        }
        writer.terminate()

        #expect(corrupted == nil, "atomic replace must keep the file whole — \(corrupted ?? "")")
    }
}
