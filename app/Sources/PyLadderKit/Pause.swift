import Foundation

/// A hesitation: a gap between two consecutive keystrokes that met or exceeded
/// the pause threshold. Mirrors the Python trainer's "hesitation" record
/// (`{"after", "before", "pause"}` in `trainer/exercise.py`).
public struct Pause: Sendable, Equatable, Codable {
    /// The wire symbol of the keystroke immediately before the gap.
    public let afterSymbol: String
    /// The wire symbol of the keystroke immediately after the gap.
    public let beforeSymbol: String
    /// Gap duration in seconds.
    public let seconds: Double

    public init(afterSymbol: String, beforeSymbol: String, seconds: Double) {
        self.afterSymbol = afterSymbol
        self.beforeSymbol = beforeSymbol
        self.seconds = seconds
    }
}
