import Foundation

/// One measurement exported to the JSONL pool — the seam to intelligence.
///
/// Matches the versioned contract from the design spec:
/// `{ts, source, concept, item, metric, value, schema_version}`, one JSON
/// object per line. Contract invariants enforced here:
/// - `source` is always `"pyladder"` (PyLadder is the sole writer of its pool).
/// - `value` is always encoded as a floating-point JSON number, even for
///   counts (errors → `3.0`), so the Python reader parses a `float`.
/// - `ts` is date-only (`YYYY-MM-DD`), matching the trainer's day-bucketing.
public struct DataPoint: Sendable, Equatable, Codable {
    /// The current JSONL schema version PyLadder writes.
    public static let currentSchemaVersion = 1

    /// The only source value PyLadder ever emits.
    public static let source = "pyladder"

    /// Date-only stamp, `YYYY-MM-DD`.
    public let ts: String
    public let source: String
    public let concept: String
    public let item: String
    public let metric: String
    public let value: Double
    public let schemaVersion: Int

    enum CodingKeys: String, CodingKey {
        case ts
        case source
        case concept
        case item
        case metric
        case value
        case schemaVersion = "schema_version"
    }

    public init(
        ts: String,
        concept: String,
        item: String,
        metric: String,
        value: Double,
        source: String = DataPoint.source,
        schemaVersion: Int = DataPoint.currentSchemaVersion
    ) {
        self.ts = ts
        self.source = source
        self.concept = concept
        self.item = item
        self.metric = metric
        self.value = value
        self.schemaVersion = schemaVersion
    }

    /// Format a date as the contract's day-granularity `ts` string, using the
    /// given calendar's time zone. Defaults to the current calendar.
    public static func timestamp(for date: Date, calendar: Calendar = .current) -> String {
        let components = calendar.dateComponents([.year, .month, .day], from: date)
        return String(
            format: "%04d-%02d-%02d",
            components.year ?? 0,
            components.month ?? 0,
            components.day ?? 0
        )
    }
}
