import Foundation

/// Records keystrokes with timestamps and computes deterministic live-typing
/// statistics: WPM, pauses over a threshold, and corrections/backspaces.
///
/// This is the Swift twin of the analysis in `trainer/exercise.py`
/// (`record_part` + `_dimensions`). It is pure and deterministic: the same
/// keystroke sequence always yields the same `CaptureStats`, so it is fully
/// unit-testable with fixed synthetic sequences and no wall-clock dependency.
///
/// Timing model (parity with the Python trainer):
/// - `offsetSeconds` on each keystroke is measured from the first keystroke,
///   so the first keystroke is at offset `0`.
/// - `seconds` (total) is the offset of the LAST keystroke — matching Python's
///   `total = events[-1]["t"]`.
/// - A gap between two consecutive keystrokes counts as a pause when it is
///   `>= pauseThresholdSeconds`; those gaps are "thinking", the rest is
///   "typing".
public struct CaptureEngine: Sendable {
    /// Seconds of no keystroke that mark a hesitation. Parity: Python's
    /// `PAUSE_THRESHOLD = 1.5`.
    public static let defaultPauseThresholdSeconds: Double = 1.5

    /// Characters per "word" for WPM. Parity: Python divides net chars by 5.
    private static let charactersPerWord: Double = 5

    /// Shortest span a run must cover before its rate is believable. The world
    /// record is ~220 WPM sustained, so even a 5-char burst needs ~70ms of real
    /// keying; anything under 50ms arrived by paste or programmatic fill, where
    /// the span is a rounding artifact rather than a measurement.
    private static let minimumMeasurableSeconds: Double = 0.05

    public let pauseThresholdSeconds: Double

    public init(pauseThresholdSeconds: Double = CaptureEngine.defaultPauseThresholdSeconds) {
        self.pauseThresholdSeconds = pauseThresholdSeconds
    }

    /// Compute the live-typing statistics for a recorded keystroke sequence.
    ///
    /// The sequence is expected in capture order (nondecreasing offsets). An
    /// empty sequence yields all-zero stats, mirroring the Python guard where
    /// `total = 0` when there are no events.
    public func measure(_ keystrokes: [Keystroke]) -> CaptureStats {
        guard let last = keystrokes.last else {
            return CaptureStats(
                seconds: 0,
                characterCount: 0,
                backspaceCount: 0,
                correctionPercent: 0,
                wordsPerMinute: 0,
                thinkingSeconds: 0,
                typingSeconds: 0,
                pauses: []
            )
        }

        let seconds = last.offsetSeconds
        let characterCount = keystrokes.reduce(into: 0) { count, keystroke in
            if case .character = keystroke.token { count += 1 }
        }
        let backspaceCount = keystrokes.reduce(into: 0) { count, keystroke in
            if case .backspace = keystroke.token { count += 1 }
        }

        var pauses: [Pause] = []
        var typingSeconds: Double = 0
        for (previous, current) in zip(keystrokes, keystrokes.dropFirst()) {
            let delta = current.offsetSeconds - previous.offsetSeconds
            if delta >= pauseThresholdSeconds {
                pauses.append(
                    Pause(
                        afterSymbol: previous.token.symbol,
                        beforeSymbol: current.token.symbol,
                        seconds: (delta * 100).rounded() / 100
                    )
                )
            } else {
                typingSeconds += delta
            }
        }

        let thinkingSeconds = seconds - typingSeconds
        // A burst faster than any human hand is a paste or a programmatic fill,
        // not a run worth timing: the whole row lands inside one event-loop tick,
        // so `seconds` is ~0 and the division explodes into millions of WPM that
        // then poison the all-time best forever. Unmeasurable, not zero-speed —
        // report no rate rather than a fabricated one.
        let measurable = seconds >= Self.minimumMeasurableSeconds
        let wordsPerMinute = measurable
            ? (Double(characterCount) / Self.charactersPerWord) / (seconds / 60)
            : 0

        // Parity: corrections_pct = round(100 * backspaces / max(1, len(events)))
        let eventDenominator = max(1, keystrokes.count)
        let correctionPercent = Int(
            (100 * Double(backspaceCount) / Double(eventDenominator)).rounded()
        )

        return CaptureStats(
            seconds: seconds,
            characterCount: characterCount,
            backspaceCount: backspaceCount,
            correctionPercent: correctionPercent,
            wordsPerMinute: (wordsPerMinute * 10).rounded() / 10,
            thinkingSeconds: (thinkingSeconds * 10).rounded() / 10,
            typingSeconds: (typingSeconds * 10).rounded() / 10,
            pauses: pauses
        )
    }

    /// Reconstruct the typed text from a keystroke sequence, applying
    /// backspaces and newlines. Parity with Python's `text` accumulation in
    /// `record_part`.
    public func reconstructText(_ keystrokes: [Keystroke]) -> String {
        var characters: [Character] = []
        for keystroke in keystrokes {
            switch keystroke.token {
            case .character(let character): characters.append(character)
            case .newline: characters.append("\n")
            case .backspace: if !characters.isEmpty { characters.removeLast() }
            }
        }
        return String(characters)
    }
}
