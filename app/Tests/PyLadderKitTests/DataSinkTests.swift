import Foundation
import Testing
@testable import PyLadderKit

/// `FileSink` is the sole writer of `pyladder-points.jsonl` and must produce
/// lines the trainer's reader parses. These tests prove the round-trip: a
/// `DataPoint` written by the sink decodes back to the same value, and the
/// on-disk lines carry the contract keys the Python `DataPoint.from_record`
/// keeps (`ts, source, concept, item, metric, value, schema_version`).
@Suite("FileSink — sole writer of the JSONL export pool")
struct DataSinkTests {
    private func temporaryPoolPath() -> String {
        FileManager.default.temporaryDirectory
            .appendingPathComponent("pyladder-sink-\(UUID().uuidString)", isDirectory: true)
            .appendingPathComponent("pyladder-points.jsonl")
            .path
    }

    @Test("round-trips a DataPoint: write then decode yields the same value")
    func roundTrip() throws {
        let path = temporaryPoolPath()
        let sink = FileSink(path: path)
        let point = DataPoint(
            ts: "2026-07-07",
            concept: "assign-number",
            item: "total = 7",
            metric: "corrections",
            value: 3.0
        )

        try sink.write([point])

        let lines = try readLines(path)
        #expect(lines.count == 1)
        let decoded = try JSONDecoder().decode(DataPoint.self, from: Data(lines[0].utf8))
        #expect(decoded == point)
    }

    @Test("each line carries the contract keys and a float value")
    func contractKeys() throws {
        let path = temporaryPoolPath()
        let sink = FileSink(path: path)
        try sink.write([
            DataPoint(ts: "2026-07-07", concept: "c", item: "i", metric: "wpm", value: 42.0)
        ])

        let line = try readLines(path).first ?? ""
        for key in ["ts", "source", "concept", "item", "metric", "value", "schema_version"] {
            #expect(line.contains("\"\(key)\""), "missing key \(key)")
        }
        #expect(line.contains("\"source\":\"pyladder\""))
        #expect(line.contains("\"schema_version\":1"))

        // The line must parse as a JSON object with a numeric `value` — the
        // guarantee the Python reader relies on (`float(kwargs["value"])`).
        let object = try JSONSerialization.jsonObject(with: Data(line.utf8)) as? [String: Any]
        #expect(object?["value"] as? Double == 42.0)
    }

    @Test("appends across writes without truncating the pool")
    func appendsGrowOnly() throws {
        let path = temporaryPoolPath()
        let sink = FileSink(path: path)
        try sink.write([DataPoint(ts: "2026-07-07", concept: "c", item: "i", metric: "wpm", value: 1)])
        try sink.write([DataPoint(ts: "2026-07-08", concept: "c", item: "i", metric: "wpm", value: 2)])

        let lines = try readLines(path)
        #expect(lines.count == 2)
    }

    @Test("an AttemptRecord's five DataPoints all land in the pool")
    func writesAttemptRecordPoints() throws {
        let path = temporaryPoolPath()
        let sink = FileSink(path: path)
        let record = AttemptRecord(
            atomIdentifier: "assign-number",
            prompt: "total = 7",
            keystrokes: [.character("x", at: 0), .character("y", at: 0.2)],
            grade: GradeResult(passed: true),
            ts: "2026-07-07"
        )
        try sink.write(record.dataPoints())

        let lines = try readLines(path)
        #expect(lines.count == record.dataPoints().count)
        let metrics = try lines.map {
            try JSONDecoder().decode(DataPoint.self, from: Data($0.utf8)).metric
        }
        #expect(Set(metrics) == ["wpm", "corrections", "pauses", "seconds", "passed"])
    }

    @Test("writing an empty batch is a no-op and creates no file")
    func emptyBatchNoOp() throws {
        let path = temporaryPoolPath()
        try FileSink(path: path).write([])
        #expect(!FileManager.default.fileExists(atPath: path))
    }

    private func readLines(_ path: String) throws -> [String] {
        try String(contentsOfFile: path, encoding: .utf8)
            .split(separator: "\n", omittingEmptySubsequences: true)
            .map(String.init)
    }
}
