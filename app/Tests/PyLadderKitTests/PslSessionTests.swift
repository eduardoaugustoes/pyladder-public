import Foundation
import Testing

@testable import PyLadderKit

private final class PslClock: @unchecked Sendable {
    private let lock = NSLock()
    private var now: Date
    init(_ start: Date) { self.now = start }
    func advance(_ seconds: Double) { lock.lock(); now.addTimeInterval(seconds); lock.unlock() }
    var callable: @Sendable () -> Date { { self.lock.lock(); defer { self.lock.unlock() }; return self.now } }
}

/// A scripted Sidecar that only implements the PSL surface meaningfully; the
/// rest trap if touched (this test never exercises them).
private final class ScriptedPslSidecar: Sidecar, @unchecked Sendable {
    let target: PslTarget
    let verdict: PslVerdict
    let stats: PslSymbolStats
    private(set) var recordedDrill: PslDrillRequest?

    init(
        target: PslTarget = PslTarget(symbol: ".", target: ".", stageName: "Tier 1"),
        verdict: PslVerdict = PslVerdict(passedGate: true, adjustedWordsPerMinute: 42, netAccuracy: 1),
        stats: PslSymbolStats = PslSymbolStats(symbol: ".", drills: 3, bestAdjustedWordsPerMinute: 40, mastered: false)
    ) {
        self.target = target
        self.verdict = verdict
        self.stats = stats
    }

    func pslNextTarget(keyboardLanguage: String) async throws -> PslTarget { target }
    func pslRecordDrill(_ request: PslDrillRequest) async throws -> PslVerdict {
        recordedDrill = request
        return verdict
    }
    func pslSymbolStats(symbol: String) async throws -> PslSymbolStats { stats }
    func pslProgress(now: Date, keyboardLanguage: String) async throws -> PslProgress {
        PslProgress(totalDrills: 0, keysUnlocked: 0, keysAtLevel2: 0, requiredCoverage: 3,
                    focus: nil, nextUp: "", keys: [])
    }

    // Unused surface — the PSL session never calls these.
    func nextAtom(now: Date, seed: Int) async throws -> NextAtom { fatalError("unused") }
    func grade(_ request: GradeRequest) async throws -> GradeResult { fatalError("unused") }
    func review(_ request: ReviewRequest) async throws -> ReviewResult { fatalError("unused") }
    func recordAttempt(_ request: RecordAttemptRequest) async throws {}
    func constellation(now: Date) async throws -> Constellation { Constellation(nodes: [], categories: [:]) }
    func reviewStats(now: Date) async throws -> ReviewStats { fatalError("unused") }
    func lifetimeStats(now: Date) async throws -> LifetimeStats { fatalError("unused") }
    func atomStats(atomID: Int, now: Date) async throws -> AtomStats { fatalError("unused") }
    func ladder(now: Date) async throws -> [LadderRow] { [] }
    func resetAtom(atomID: Int, now: Date) async throws -> Int { atomID }
    func resetBriefing(conceptKey: String) async throws -> Bool { false }
}

@Suite("PslSession")
struct PslSessionTests {
    private var epoch: Date { Date(timeIntervalSince1970: 1_780_000_000) }

    @Test("start loads the next target and enters drilling")
    @MainActor func startLoads() async {
        let sidecar = ScriptedPslSidecar(target: PslTarget(symbol: ".", target: "....", stageName: "Tier 1"))
        let session = PslSession(sidecar: sidecar, clock: PslClock(epoch).callable)
        await session.start()
        guard case .drilling(let t) = session.phase else {
            Issue.record("expected drilling, got \(session.phase)")
            return
        }
        #expect(t.symbol == ".")
        #expect(session.targetText == "....")
        #expect(session.cursor == 0)
    }

    @Test("a correct key advances the caret; typing the whole row auto-finishes")
    @MainActor func typingWholeRowFinishes() async {
        let clock = PslClock(epoch)
        let sidecar = ScriptedPslSidecar(
            target: PslTarget(symbol: ".", target: "...", stageName: "Tier 1"),
            verdict: PslVerdict(passedGate: true, adjustedWordsPerMinute: 42, netAccuracy: 1)
        )
        let session = PslSession(sidecar: sidecar, clock: clock.callable)
        await session.start()
        clock.advance(0.1); session.typeKey(".")
        #expect(session.cursor == 1)
        clock.advance(0.1); session.typeKey(".")
        clock.advance(0.1); session.typeKey(".")   // completes the 3-char row → auto-finish
        // Await the auto-finish rather than sleeping past it. The sleep this
        // replaces made the suite fail roughly one run in three.
        await session.settle()
        guard case .graded(let v) = session.phase else {
            Issue.record("expected graded after full row, got \(session.phase)")
            return
        }
        #expect(v.passedGate)
        #expect(sidecar.recordedDrill?.keystrokes.count == 3)
        #expect(sidecar.recordedDrill?.symbol == ".")
    }

    @Test("a wrong key flags red and does not advance; backspace steps back")
    @MainActor func wrongKeyAndBackspace() async {
        let sidecar = ScriptedPslSidecar(target: PslTarget(symbol: ".", target: "...", stageName: "Tier 1"))
        let session = PslSession(sidecar: sidecar, clock: PslClock(epoch).callable)
        await session.start()
        session.typeKey("x")            // wrong
        #expect(session.cursor == 0)
        #expect(session.lastKeyWrong == true)
        #expect(session.liveAccuracy < 1.0)
        session.typeKey(".")            // correct → advances, clears flag
        #expect(session.cursor == 1)
        #expect(session.lastKeyWrong == false)
        session.deleteKey()             // backspace steps caret back
        #expect(session.cursor == 0)
    }

    @Test("typeKey is a no-op before drilling starts")
    @MainActor func typeNoOpWhenIdle() async {
        let session = PslSession(sidecar: ScriptedPslSidecar(), clock: PslClock(epoch).callable)
        session.typeKey(".")
        #expect(session.phase == .idle)
        #expect(session.cursor == 0)
    }

    @Test("a sidecar failure surfaces as .failed, never hangs")
    @MainActor func failureSurfaces() async {
        let session = PslSession(sidecar: ThrowingPslSidecar(), clock: PslClock(epoch).callable)
        await session.start()
        guard case .failed = session.phase else {
            Issue.record("expected failed, got \(session.phase)")
            return
        }
    }
}

/// Sidecar whose PSL entry point throws, to prove the session degrades to
/// `.failed` rather than hanging.
private final class ThrowingPslSidecar: Sidecar, @unchecked Sendable {
    func pslNextTarget(keyboardLanguage: String) async throws -> PslTarget { throw SidecarError.launchFailed("boom") }
    func pslRecordDrill(_ request: PslDrillRequest) async throws -> PslVerdict { fatalError("unused") }
    func pslSymbolStats(symbol: String) async throws -> PslSymbolStats { fatalError("unused") }
    func pslProgress(now: Date, keyboardLanguage: String) async throws -> PslProgress { fatalError("unused") }
    func nextAtom(now: Date, seed: Int) async throws -> NextAtom { fatalError("unused") }
    func grade(_ request: GradeRequest) async throws -> GradeResult { fatalError("unused") }
    func review(_ request: ReviewRequest) async throws -> ReviewResult { fatalError("unused") }
    func recordAttempt(_ request: RecordAttemptRequest) async throws {}
    func constellation(now: Date) async throws -> Constellation { Constellation(nodes: [], categories: [:]) }
    func reviewStats(now: Date) async throws -> ReviewStats { fatalError("unused") }
    func lifetimeStats(now: Date) async throws -> LifetimeStats { fatalError("unused") }
    func atomStats(atomID: Int, now: Date) async throws -> AtomStats { fatalError("unused") }
    func ladder(now: Date) async throws -> [LadderRow] { [] }
    func resetAtom(atomID: Int, now: Date) async throws -> Int { atomID }
    func resetBriefing(conceptKey: String) async throws -> Bool { false }
}
