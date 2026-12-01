import Foundation

/// The deterministic live-typing measurements for one attempt. This is the
/// Swift twin of the dict returned by `_dimensions` in `trainer/exercise.py`.
///
/// Field parity with the Python side:
/// - `seconds` ← `seconds`
/// - `characterCount` ← `chars` (net chars: excludes backspaces and newlines)
/// - `backspaceCount` ← `backspaces`
/// - `correctionPercent` ← `corrections_pct`
/// - `wordsPerMinute` ← `wpm`
/// - `thinkingSeconds` ← `thinking_time`
/// - `typingSeconds` ← `typing_time`
/// - `pauses` ← `hesitations`
public struct CaptureStats: Sendable, Equatable, Codable {
    public let seconds: Double
    public let characterCount: Int
    public let backspaceCount: Int
    public let correctionPercent: Int
    public let wordsPerMinute: Double
    public let thinkingSeconds: Double
    public let typingSeconds: Double
    public let pauses: [Pause]

    public init(
        seconds: Double,
        characterCount: Int,
        backspaceCount: Int,
        correctionPercent: Int,
        wordsPerMinute: Double,
        thinkingSeconds: Double,
        typingSeconds: Double,
        pauses: [Pause]
    ) {
        self.seconds = seconds
        self.characterCount = characterCount
        self.backspaceCount = backspaceCount
        self.correctionPercent = correctionPercent
        self.wordsPerMinute = wordsPerMinute
        self.thinkingSeconds = thinkingSeconds
        self.typingSeconds = typingSeconds
        self.pauses = pauses
    }
}
