import Foundation
import Testing
@testable import PyLadderKit

/// The pool stays one file across languages (spec §5.7): Python points keep
/// the bare atom id, byte for byte as before, and any other language writes
/// `<language>/<atom id>` so its atoms cannot pass for Python's.
@Suite("DataPoint language prefix — Python bare, other languages prefixed")
struct DataPointLanguagePrefixTests {
    private func record(language: String? = nil) -> AttemptRecord {
        let keystrokes: [Keystroke] = [
            .character("a", at: 0.0),
            .character("b", at: 0.1),
            .backspace(at: 2.0),
            .character("c", at: 2.1),
        ]
        guard let language else {
            return AttemptRecord(
                atomIdentifier: "42",
                prompt: "total = 7",
                keystrokes: keystrokes,
                grade: GradeResult(passed: true),
                ts: "2026-07-07"
            )
        }
        return AttemptRecord(
            atomIdentifier: "42",
            prompt: "total = 7",
            keystrokes: keystrokes,
            grade: GradeResult(passed: true),
            ts: "2026-07-07",
            language: language
        )
    }

    private func poolBytes(_ points: [DataPoint]) throws -> String {
        let path = FileManager.default.temporaryDirectory
            .appendingPathComponent("pyladder-golden-\(UUID().uuidString).jsonl").path
        defer { try? FileManager.default.removeItem(atPath: path) }
        try FileSink(path: path).write(points)
        return try String(contentsOfFile: path, encoding: .utf8)
    }

    @Test("a Python attempt writes the same pool bytes as before languages existed")
    func pythonGoldenLine() throws {
        let golden = """
        {"concept":"42","item":"total = 7","metric":"wpm","schema_version":1,"source":"pyladder","ts":"2026-07-07","value":17.1}
        {"concept":"42","item":"total = 7","metric":"corrections","schema_version":1,"source":"pyladder","ts":"2026-07-07","value":1}
        {"concept":"42","item":"total = 7","metric":"pauses","schema_version":1,"source":"pyladder","ts":"2026-07-07","value":1}
        {"concept":"42","item":"total = 7","metric":"seconds","schema_version":1,"source":"pyladder","ts":"2026-07-07","value":2.1}
        {"concept":"42","item":"total = 7","metric":"passed","schema_version":1,"source":"pyladder","ts":"2026-07-07","value":1}

        """
        #expect(try poolBytes(record(language: "python").dataPoints()) == golden)
        #expect(try poolBytes(record().dataPoints()) == golden)
    }

    @Test("a PHP attempt prefixes every point's concept with php/")
    func phpPrefix() {
        let points = record(language: "php").dataPoints()
        #expect(points.count == 5)
        #expect(points.allSatisfy { $0.concept == "php/42" })
    }
}
