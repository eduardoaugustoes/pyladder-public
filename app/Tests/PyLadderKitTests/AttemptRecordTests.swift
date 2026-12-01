import Foundation
import Testing
@testable import PyLadderKit

@Suite("AttemptRecord — owns prompt + stats + grade + derived DataPoints")
struct AttemptRecordTests {
    private func sampleKeystrokes() -> [Keystroke] {
        // 'a'(0), 'b'(0.1), <bs>(2.0), 'c'(2.1)
        [
            .character("a", at: 0.0),
            .character("b", at: 0.1),
            .backspace(at: 2.0),
            .character("c", at: 2.1),
        ]
    }

    @Test("derives stats and typed text from keystrokes via the engine")
    func derivesFromKeystrokes() {
        let record = AttemptRecord(
            atomIdentifier: "assign-number",
            prompt: "total = 7",
            keystrokes: sampleKeystrokes(),
            grade: GradeResult(passed: true),
            ts: "2026-07-07"
        )
        #expect(record.typedText == "ac")
        #expect(record.stats.backspaceCount == 1)
        #expect(record.stats.wordsPerMinute == 17.1)
    }

    @Test("dataPoints carry the contract: source, schema version, float values, date ts")
    func dataPointsContract() {
        let record = AttemptRecord(
            atomIdentifier: "assign-number",
            prompt: "total = 7",
            keystrokes: sampleKeystrokes(),
            grade: GradeResult(passed: true),
            ts: "2026-07-07"
        )
        let points = record.dataPoints()
        #expect(!points.isEmpty)
        for point in points {
            #expect(point.source == "pyladder")
            #expect(point.schemaVersion == DataPoint.currentSchemaVersion)
            #expect(point.concept == "assign-number")
            #expect(point.item == "total = 7")
            #expect(point.ts == "2026-07-07")
        }
    }

    @Test("corrections DataPoint exports the backspace count as a float")
    func correctionsMetric() {
        let record = AttemptRecord(
            atomIdentifier: "assign-number",
            prompt: "total = 7",
            keystrokes: sampleKeystrokes(),
            grade: GradeResult(passed: false, detail: "wrong shape"),
            ts: "2026-07-07"
        )
        let corrections = record.dataPoints().first { $0.metric == "corrections" }
        #expect(corrections?.value == 1.0)
        let passed = record.dataPoints().first { $0.metric == "passed" }
        #expect(passed?.value == 0.0)
    }

    @Test("DataPoint encodes value as a JSON floating-point number and schema_version key")
    func jsonEncoding() throws {
        let point = DataPoint(
            ts: "2026-07-07",
            concept: "assign-number",
            item: "total = 7",
            metric: "corrections",
            value: 3.0
        )
        let data = try JSONEncoder().encode(point)
        let json = String(decoding: data, as: UTF8.self)
        #expect(json.contains("\"schema_version\":1"))
        #expect(json.contains("\"source\":\"pyladder\""))
        // `value` is a Double in the Swift model, so a round-trip decode must
        // yield a Double even for a count. (The Python-visible float encoding
        // is asserted by the cross-language round-trip test, a later task.)
        let decoded = try JSONDecoder().decode(DataPoint.self, from: data)
        #expect(decoded.value == 3.0)
        #expect(type(of: decoded.value) == Double.self)
    }

    @Test("timestamp formats a date as day-granularity YYYY-MM-DD")
    func timestampFormat() {
        var calendar = Calendar(identifier: .gregorian)
        calendar.timeZone = TimeZone(identifier: "UTC")!
        let components = DateComponents(
            calendar: calendar, year: 2026, month: 7, day: 7, hour: 14, minute: 30
        )
        let date = calendar.date(from: components)!
        #expect(DataPoint.timestamp(for: date, calendar: calendar) == "2026-07-07")
    }
}
