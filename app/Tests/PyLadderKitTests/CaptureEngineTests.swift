import Testing
@testable import PyLadderKit

@Suite("CaptureEngine — deterministic live-typing stats")
struct CaptureEngineTests {
    private let engine = CaptureEngine()

    @Test("empty sequence yields all-zero stats")
    func emptySequence() {
        let stats = engine.measure([])
        #expect(stats.seconds == 0)
        #expect(stats.characterCount == 0)
        #expect(stats.backspaceCount == 0)
        #expect(stats.correctionPercent == 0)
        #expect(stats.wordsPerMinute == 0)
        #expect(stats.thinkingSeconds == 0)
        #expect(stats.typingSeconds == 0)
        #expect(stats.pauses.isEmpty)
    }

    @Test("a pasted run reports no rate rather than millions of WPM")
    func pastedRunIsUnrated() {
        // 93 characters arriving inside one event-loop tick is a paste. Dividing
        // by that span produced 6363772 WPM, which then won the all-time best
        // forever. Unmeasurable → 0, while the other stats stay honest.
        let keystrokes: [Keystroke] = (0..<93).map {
            .character("x", at: Double($0) * 0.0000018)
        }
        let stats = engine.measure(keystrokes)
        #expect(stats.wordsPerMinute == 0)
        #expect(stats.characterCount == 93)
    }

    @Test("a genuinely fast but human run is still rated")
    func fastHumanRunIsRated() {
        // 6 chars over 0.5s ≈ 144 WPM — fast, but reachable; must not be dropped.
        let keystrokes: [Keystroke] = (0..<6).map {
            .character("x", at: Double($0) * 0.1)
        }
        let stats = engine.measure(keystrokes)
        #expect(stats.wordsPerMinute > 0)
    }

    @Test("clean run: three chars, no pauses, known WPM")
    func cleanRun() {
        // "abc" at 0, 0.2, 0.4 → net_chars 3, seconds 0.4,
        // wpm = (3/5) / (0.4/60) = 90.0
        let keystrokes: [Keystroke] = [
            .character("a", at: 0.0),
            .character("b", at: 0.2),
            .character("c", at: 0.4),
        ]
        let stats = engine.measure(keystrokes)
        #expect(stats.seconds == 0.4)
        #expect(stats.characterCount == 3)
        #expect(stats.backspaceCount == 0)
        #expect(stats.correctionPercent == 0)
        #expect(stats.wordsPerMinute == 90.0)
        #expect(stats.pauses.isEmpty)
        #expect(stats.typingSeconds == 0.4)
        #expect(stats.thinkingSeconds == 0.0)
    }

    @Test("pause + backspace: correction count, one hesitation, known WPM")
    func pauseAndBackspace() {
        // 'a'(0), 'b'(0.1), <bs>(2.0), 'c'(2.1)
        // Parity: char count is the number of non-control events (a, b, c = 3),
        // NOT net text length — the Python `_dimensions` counts keystrokes and
        // does not subtract the backspace. backspaces 1, events 4 → corr% 25.
        // seconds 2.1, wpm = (3/5)/(2.1/60) = 17.142... → 17.1
        // one pause: 1.9s after 'b' before '<bs>'
        // typing 0.2, thinking 1.9
        let keystrokes: [Keystroke] = [
            .character("a", at: 0.0),
            .character("b", at: 0.1),
            .backspace(at: 2.0),
            .character("c", at: 2.1),
        ]
        let stats = engine.measure(keystrokes)
        #expect(stats.seconds == 2.1)
        #expect(stats.characterCount == 3)
        #expect(stats.backspaceCount == 1)
        #expect(stats.correctionPercent == 25)
        #expect(stats.wordsPerMinute == 17.1)
        #expect(stats.pauses.count == 1)
        #expect(stats.pauses[0].afterSymbol == "b")
        #expect(stats.pauses[0].beforeSymbol == "<bs>")
        #expect(stats.pauses[0].seconds == 1.9)
        #expect(stats.typingSeconds == 0.2)
        #expect(stats.thinkingSeconds == 1.9)
    }

    @Test("threshold is inclusive: exactly 1.5s counts as a pause")
    func thresholdInclusive() {
        let keystrokes: [Keystroke] = [
            .character("x", at: 0.0),
            .character("y", at: 1.5),
        ]
        let stats = engine.measure(keystrokes)
        #expect(stats.pauses.count == 1)
        #expect(stats.pauses[0].seconds == 1.5)
        #expect(stats.typingSeconds == 0.0)
        #expect(stats.thinkingSeconds == 1.5)
    }

    @Test("just below threshold is typing, not a pause")
    func justBelowThreshold() {
        let keystrokes: [Keystroke] = [
            .character("x", at: 0.0),
            .character("y", at: 1.4),
        ]
        let stats = engine.measure(keystrokes)
        #expect(stats.pauses.isEmpty)
        // typing_time is reported rounded to 1 decimal (parity: round(_, 1)).
        #expect(stats.typingSeconds == 1.4)
    }

    @Test("newlines are excluded from net character count")
    func newlinesExcludedFromCharCount() {
        let keystrokes: [Keystroke] = [
            .character("a", at: 0.0),
            .newline(at: 0.1),
            .character("b", at: 0.2),
        ]
        let stats = engine.measure(keystrokes)
        #expect(stats.characterCount == 2)
    }

    @Test("reconstructText applies backspaces and newlines")
    func reconstructText() {
        let keystrokes: [Keystroke] = [
            .character("x", at: 0.0),
            .character("y", at: 0.1),
            .backspace(at: 0.2),
            .character("z", at: 0.3),
            .newline(at: 0.4),
            .character("w", at: 0.5),
        ]
        #expect(engine.reconstructText(keystrokes) == "xz\nw")
    }

    @Test("custom pause threshold changes hesitation detection")
    func customThreshold() {
        let strictEngine = CaptureEngine(pauseThresholdSeconds: 0.5)
        let keystrokes: [Keystroke] = [
            .character("a", at: 0.0),
            .character("b", at: 0.6),
        ]
        let stats = strictEngine.measure(keystrokes)
        #expect(stats.pauses.count == 1)
    }
}
