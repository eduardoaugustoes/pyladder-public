import Foundation
import Testing
@testable import PyLadderKit

/// The `TypingSession` brain drives the atom → grade → review → export → advance
/// lifecycle over the `Sidecar` and `DataSink` seams. These tests exercise it
/// HEADLESSLY — a scripted sidecar and an in-memory sink, no Python, no window —
/// which is the whole point of keeping the logic in the package behind protocols
/// (cadence's `ScriptedSessionDriver` convention).
///
/// A fixed clock makes keystroke timing deterministic, so stats and the exported
/// DataPoints are exact.
private let sessionEpoch = Date(timeIntervalSince1970: 1_000_000)

/// A thread-safe advancing clock so the `@Sendable` clock closure can capture a
/// reference and tests can step time deterministically between keystrokes.
private final class MutableClock: @unchecked Sendable {
    private let lock = NSLock()
    private var now: Date
    init(_ start: Date) { self.now = start }
    func advance(_ seconds: Double) { lock.lock(); now.addTimeInterval(seconds); lock.unlock() }
    func read() -> Date { lock.lock(); defer { lock.unlock() }; return now }
}

@MainActor
@Suite("TypingSession — headless atom→grade→advance lifecycle")
struct TypingSessionTests {
    private var epoch: Date { sessionEpoch }

    @Test("loadNext moves from idle to typing with the sidecar's atom")
    func loadNextEntersTyping() async {
        let sidecar = ScriptedSidecar()
        let clock = MutableClock(epoch)
        let session = TypingSession(sidecar: sidecar, sink: MemorySink(), clock: clock.read)

        await session.loadNext(seed: 7)

        guard case .typing(let prompt) = session.phase else {
            Issue.record("expected typing phase, got \(session.phase)")
            return
        }
        #expect(prompt.atomID == 1)
        #expect(prompt.text == "total = 7")
        #expect(prompt.graderType == "parse")
        #expect(prompt.category == "Syntax & Literals")
    }

    @Test("a passing attempt grades, exports its DataPoints, and advances the streak")
    func passingAttemptExportsAndClimbs() async {
        let sidecar = ScriptedSidecar()
        let sink = MemorySink()
        let clock = MutableClock(epoch)
        let session = TypingSession(sidecar: sidecar, sink: sink, clock: clock.read)

        await session.loadNext(seed: 7)
        // Type "total = 7" with advancing time so WPM is nonzero.
        for character in "total = 7" {
            clock.advance(0.1)
            session.record(.character(character))
        }
        // The editor reports its text separately from the keystrokes; submit
        // grades this, so a test that skips it is submitting an empty editor.
        session.setText("total = 7")
        clock.advance(0.1)
        await session.submit()

        guard case .graded(_, let record, let review) = session.phase else {
            Issue.record("expected graded phase, got \(session.phase)")
            return
        }
        #expect(record.grade.passed)
        #expect(review.nextIntervalDays == 3)
        #expect(session.streak == 1)
        #expect(session.attempted == 1)
        #expect(session.bestWordsPerMinute > 0)

        // Every attempt writes exactly its five DataPoints to the pool.
        #expect(sink.written.count == 5)
        #expect(Set(sink.written.map(\.metric)) == ["wpm", "corrections", "pauses", "seconds", "passed"])
        // grade=3 (pass) was sent to review, not the lapse rating.
        #expect(sidecar.lastReviewGrade == 3)
    }

    @Test("the session stamps its language on the DataPoints it exports")
    func sessionLanguagePrefixesDataPoints() async {
        let sink = MemorySink()
        let clock = MutableClock(epoch)
        let session = TypingSession(
            sidecar: ScriptedSidecar(), sink: sink, clock: clock.read, language: "php"
        )

        await session.loadNext(seed: 7)
        session.record(.character("x"))
        session.setText("total = 7")
        clock.advance(0.1)
        await session.submit()

        #expect(sink.written.count == 5)
        #expect(sink.written.allSatisfy { $0.concept == "php/1" })
    }

    @Test("a failing attempt resets the streak and sends the lapse rating")
    func failingAttemptResetsStreak() async {
        let sidecar = ScriptedSidecar(gradePasses: false)
        let clock = MutableClock(epoch)
        let session = TypingSession(sidecar: sidecar, sink: MemorySink(), clock: clock.read)

        await session.loadNext(seed: 1)
        session.record(.character("x"))
        session.setText("x")
        await session.submit()

        guard case .graded(_, let record, _) = session.phase else {
            Issue.record("expected graded phase")
            return
        }
        #expect(!record.grade.passed)
        #expect(session.streak == 0)
        #expect(sidecar.lastReviewGrade == 1)  // lapse rating
    }

    /// An empty editor is not an attempt.
    ///
    /// Three empty attempts reached the live database, each within three
    /// minutes of an entry briefing (A114 on 2026-07-30, A47 on 2026-08-31, A500
    /// on 2026-09-27), all at 0.0 seconds. The briefing's "Start drilling ⌘↵"
    /// shared its shortcut with Submit, and the drill under the card was still
    /// live. Each one was graded a fail and lapsed the atom's schedule. The view
    /// now disables the drill under a briefing; this is the backstop that holds
    /// whatever else ends up sharing ⌘↵.
    @Test("submitting an empty or blank editor grades nothing", arguments: ["", "   "])
    func emptySubmitIsIgnored(text: String) async {
        let sidecar = ScriptedSidecar(gradePasses: false)
        let session = TypingSession(sidecar: sidecar, sink: MemorySink(), clock: MutableClock(epoch).read)
        await session.loadNext(seed: 1)
        for character in text { session.record(.character(character)) }

        await session.submit()

        guard case .typing = session.phase else {
            Issue.record("expected to stay typing, got \(session.phase)")
            return
        }
        #expect(sidecar.lastReviewGrade == nil, "an empty editor lapsed the atom")
        #expect(sidecar.recordedAttempts.isEmpty)
        #expect(session.attempted == 0)
    }

    @Test("advance loads the next atom, and the streak accumulates across passes")
    func advanceAccumulatesStreak() async {
        let sidecar = ScriptedSidecar()
        let clock = MutableClock(epoch)
        let session = TypingSession(sidecar: sidecar, sink: MemorySink(), clock: clock.read)

        for _ in 0..<3 {
            await session.loadNext(seed: 7)
            clock.advance(0.1)
            session.record(.character("a"))
            session.setText("a")
            await session.submit()
        }
        #expect(session.streak == 3)
        #expect(session.attempted == 3)
    }

    @Test("a sidecar failure surfaces as a typed failed phase, never a hang")
    func sidecarFailureSurfaces() async {
        let sidecar = ScriptedSidecar(nextAtomError: .childExited(code: 9))
        let clock = MutableClock(epoch)
        let session = TypingSession(sidecar: sidecar, sink: MemorySink(), clock: clock.read)

        await session.loadNext(seed: 1)

        guard case .failed(let error) = session.phase else {
            Issue.record("expected failed phase, got \(session.phase)")
            return
        }
        #expect(error == .childExited(code: 9))
    }

    @Test("keystroke offsets are measured from the first key, so live WPM is deterministic")
    func deterministicLiveStats() async {
        let sidecar = ScriptedSidecar()
        let clock = MutableClock(epoch)
        let session = TypingSession(sidecar: sidecar, sink: MemorySink(), clock: clock.read)

        await session.loadNext(seed: 7)
        // 'a' at 0.0, 'b' at 0.1, 'c' at 0.2 → seconds = 0.2, 3 chars.
        for character in "abc" {
            session.record(.character(character))
            clock.advance(0.1)
        }
        // Three characters typed — the first at offset 0, the last at ~0.2s.
        #expect(session.liveStats.characterCount == 3)
        #expect(abs(session.liveStats.seconds - 0.2) < 0.0001)
    }

    @Test("retryCurrent re-enters the SAME atom for practice without grading or recording")
    func retryDoesNotCountTowardMemory() async {
        let sidecar = ScriptedSidecar(gradePasses: false)
        let sink = MemorySink()
        let clock = MutableClock(epoch)
        let session = TypingSession(sidecar: sidecar, sink: sink, clock: clock.read)

        await session.loadNext(seed: 1)
        guard case .typing(let original) = session.phase else {
            Issue.record("expected typing phase")
            return
        }
        session.record(.character("x"))
        session.setText("x")
        await session.submit()   // fails → graded, one recorded attempt + exports

        guard case .graded = session.phase else {
            Issue.record("expected graded phase")
            return
        }
        let recordedBefore = sidecar.recordedAttempts.count
        let writtenBefore = sink.written.count
        let reviewsBefore = sidecar.lastReviewGrade

        session.retryCurrent()

        // Back in typing, SAME atom, capture reset — and nothing new persisted.
        guard case .typing(let retried) = session.phase else {
            Issue.record("expected typing phase after retry, got \(session.phase)")
            return
        }
        #expect(retried.atomID == original.atomID)
        #expect(session.currentText.isEmpty)
        #expect(session.liveStats.characterCount == 0)
        #expect(sidecar.recordedAttempts.count == recordedBefore)  // no new attempt
        #expect(sink.written.count == writtenBefore)               // no new export
        #expect(sidecar.lastReviewGrade == reviewsBefore)          // no FSRS review
    }
}

// MARK: - Test doubles

/// A scripted `Sidecar` conformer for headless tests: canned atom + grade +
/// review, records what was asked so assertions can inspect it, and can be told
/// to throw a typed error on `nextAtom`.
private final class ScriptedSidecar: Sidecar, @unchecked Sendable {
    let gradePasses: Bool
    let nextAtomError: SidecarError?
    private(set) var lastReviewGrade: Int?

    init(gradePasses: Bool = true, nextAtomError: SidecarError? = nil) {
        self.gradePasses = gradePasses
        self.nextAtomError = nextAtomError
    }

    func nextAtom(now: Date, seed: Int) async throws -> NextAtom {
        if let nextAtomError { throw nextAtomError }
        return NextAtom(
            atomID: 1, prompt: "total = 7", name: "total", value: .int(7),
            graderType: "parse", category: "Syntax & Literals", seed: seed,
            retrievability: 0.9, isNew: false
        )
    }

    func grade(_ request: GradeRequest) async throws -> GradeResult {
        GradeResult(passed: gradePasses, detail: gradePasses ? "" : "wrong shape")
    }

    func review(_ request: ReviewRequest) async throws -> ReviewResult {
        lastReviewGrade = request.grade
        return ReviewResult(
            nextIntervalDays: 3, isLapse: !gradePasses, stability: 4.0,
            difficulty: 5.0, lastReview: "2026-07-07T00:00:00Z", due: "2026-07-10T00:00:00Z"
        )
    }
    private(set) var recordedAttempts: [RecordAttemptRequest] = []
    func recordAttempt(_ request: RecordAttemptRequest) async throws {
        recordedAttempts.append(request)
    }
    func constellation(now: Date) async throws -> Constellation {
        Constellation(nodes: [], categories: [:])
    }
    func reviewStats(now: Date) async throws -> ReviewStats {
        ReviewStats(totalAtoms: 0, reviewed: 0, dueNow: 0, new: 0, learning: 0,
                    young: 0, mature: 0, averageRetention: 0, targetRetention: 0.9,
                    activity: [])
    }
    func lifetimeStats(now: Date) async throws -> LifetimeStats {
        LifetimeStats(streakDays: 0, longestStreakDays: 0, freezeBudget: 1,
                      activeToday: false, mastered: 0, totalAtoms: 0,
                      bestWordsPerMinute: nil, totalAttempts: 0)
    }
    func atomStats(atomID: Int, now: Date) async throws -> AtomStats {
        AtomStats(atomID: atomID, reps: 0, passes: 0, lapses: 0,
                  bestWordsPerMinute: nil, reviewed: false, daysUntilDue: nil)
    }
    func resetAtom(atomID: Int, now: Date) async throws -> Int { atomID }
    func resetBriefing(conceptKey: String) async throws -> Bool { false }
    func ladder(now: Date) async throws -> [LadderRow] {
        [LadderRow(atomID: 1, ladderOrder: 1, rule: "assign-int", concept: "assignment",
                   tier: "beginner", difficulty: 1, state: .available, daysUntilDue: nil)]
    }
    func pslNextTarget(keyboardLanguage: String) async throws -> PslTarget {
        PslTarget(symbol: ".", target: ".", stageName: "Tier 1")
    }
    func pslRecordDrill(_ request: PslDrillRequest) async throws -> PslVerdict {
        PslVerdict(passedGate: true, adjustedWordsPerMinute: 40, netAccuracy: 1)
    }
    func pslSymbolStats(symbol: String) async throws -> PslSymbolStats {
        PslSymbolStats(symbol: symbol, drills: 0, bestAdjustedWordsPerMinute: 0, mastered: false)
    }
    func pslProgress(now: Date, keyboardLanguage: String) async throws -> PslProgress {
        PslProgress(totalDrills: 0, keysUnlocked: 0, keysAtLevel2: 0, requiredCoverage: 3,
                    focus: nil, nextUp: "", keys: [])
    }
}

/// An in-memory `DataSink` that records everything written, so a headless test
/// can assert the export without touching the filesystem.
private final class MemorySink: DataSink, @unchecked Sendable {
    private(set) var written: [DataPoint] = []
    func write(_ points: [DataPoint]) throws { written.append(contentsOf: points) }
}
