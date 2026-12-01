import Foundation

/// One completed attempt at an atom, owning everything about it: the prompt,
/// the raw keystrokes, the derived capture stats, and the grade.
///
/// This value type is the structural fix from adversary review: modules
/// transform ONE `AttemptRecord` instead of being carved by pipeline stage
/// (capture → grade → export as separate owners). Because the record owns all
/// facets, deriving the exported `DataPoint`s is a pure method on it — there is
/// no temporal decomposition where stats live in one place and export logic in
/// another.
public struct AttemptRecord: Sendable, Equatable, Codable {
    /// A stable identifier for the atom this attempt drilled (the concept axis
    /// of the exported DataPoint).
    public let atomIdentifier: String
    /// The concrete prompt the user was shown (seeded by the PromptAssembler).
    public let prompt: String
    /// The reconstructed text the user typed.
    public let typedText: String
    /// The raw recorded keystrokes.
    public let keystrokes: [Keystroke]
    /// The deterministic live-typing measurements.
    public let stats: CaptureStats
    /// The sidecar's verdict.
    public let grade: GradeResult
    /// Date-only stamp for exported DataPoints (`YYYY-MM-DD`).
    public let ts: String
    /// The registry id of the language this attempt was typed in.
    public let language: String

    /// Its points keep the bare atom id, as every line written before
    /// languages existed does (spec §5.7).
    public static let bareLanguage = "python"

    public init(
        atomIdentifier: String,
        prompt: String,
        typedText: String,
        keystrokes: [Keystroke],
        stats: CaptureStats,
        grade: GradeResult,
        ts: String,
        language: String = AttemptRecord.bareLanguage
    ) {
        self.atomIdentifier = atomIdentifier
        self.prompt = prompt
        self.typedText = typedText
        self.keystrokes = keystrokes
        self.stats = stats
        self.grade = grade
        self.ts = ts
        self.language = language
    }

    /// Build an attempt record from raw keystrokes, running them through the
    /// capture engine so stats and typed text are derived consistently.
    public init(
        atomIdentifier: String,
        prompt: String,
        keystrokes: [Keystroke],
        grade: GradeResult,
        ts: String,
        language: String = AttemptRecord.bareLanguage,
        engine: CaptureEngine = CaptureEngine()
    ) {
        self.init(
            atomIdentifier: atomIdentifier,
            prompt: prompt,
            typedText: engine.reconstructText(keystrokes),
            keystrokes: keystrokes,
            stats: engine.measure(keystrokes),
            grade: grade,
            ts: ts,
            language: language
        )
    }

    /// The concept axis of the exported points: `<language>/<atom id>`, or the
    /// bare atom id for Python, so the pool stays one file and a PHP atom 7
    /// cannot pass for Python atom 7.
    public var concept: String {
        language == Self.bareLanguage ? atomIdentifier : "\(language)/\(atomIdentifier)"
    }

    /// The DataPoints this attempt contributes to the export pool. One point
    /// per measured metric, all sharing this attempt's `concept` and prompt
    /// (item). Counts are exported as floats per the contract.
    public func dataPoints() -> [DataPoint] {
        func point(_ metric: String, _ value: Double) -> DataPoint {
            DataPoint(
                ts: ts,
                concept: concept,
                item: prompt,
                metric: metric,
                value: value
            )
        }

        return [
            point("wpm", stats.wordsPerMinute),
            point("corrections", Double(stats.backspaceCount)),
            point("pauses", Double(stats.pauses.count)),
            point("seconds", stats.seconds),
            point("passed", grade.passed ? 1.0 : 0.0),
        ]
    }
}
