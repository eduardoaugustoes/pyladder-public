import Foundation
import Testing

@testable import PyLadderKit

/// A clock the test drives. `ApplySession` never reads `Date()` itself, so a
/// countdown is reproducible rather than dependent on how long the suite took.
private final class ApplyClock: @unchecked Sendable {
    private let lock = NSLock()
    private var now: Date
    init(_ start: Date) { self.now = start }
    func advance(_ seconds: Double) { lock.lock(); now.addTimeInterval(seconds); lock.unlock() }
    var callable: @Sendable () -> Date {
        { self.lock.lock(); defer { self.lock.unlock() }; return self.now }
    }
}

/// A scripted Sidecar covering only the APPLY surface. Everything else traps,
/// which is how a test proves the session touched nothing it should not.
private final class ScriptedApplySidecar: Sidecar, @unchecked Sendable {
    let problem: ApplyProblem
    var answers: [String: ApplyAnswer]
    var runResults: [ApplyRunResult]
    private(set) var recordedLedger: ApplyLedger?
    private(set) var runCount = 0

    let verdict: ApplyVerdict
    /// What a scratch expression comes back with. A stored property so a test
    /// can script it, rather than every stub inventing its own.
    var scratchValue: String = "0"
    /// What a run reports as printed output.
    let runOutput: String

    init(
        problem: ApplyProblem = .fixture,
        answers: [String: ApplyAnswer] = [:],
        runResults: [ApplyRunResult] = [],
        runOutput: String = "",
        verdict: ApplyVerdict = ApplyVerdict(
            composite: 0, band: "Below bar", provisional: true, undefinedAxes: []
        )
    ) {
        self.problem = problem
        self.answers = answers
        self.runResults = runResults
        self.runOutput = runOutput
        self.verdict = verdict
    }

    func applyProblem(id: String) async throws -> ApplyProblem { problem }

    // The problem ids this mock was actually handed. Recorded because a mock
    // that ignores its arguments is what let the session ship sending no
    // `problem_id` at all: the server rejected every ask and every run, and
    // nothing on either side of the wire could see it.
    private(set) var askedProblemIDs: [String] = []
    private(set) var ranProblemIDs: [String] = []
    /// The elapsed times each call carried. Recorded because a mock that drops
    /// its arguments is how `t=0.0` shipped unnoticed in the first place.
    private(set) var askOffsets: [Double] = []
    private(set) var runOffsets: [Double] = []

    func applyAsk(sessionID: String, problemID: String, question: String, source: String, offsetSeconds: Double) async throws -> ApplyAnswer {
        askedProblemIDs.append(problemID)
        askOffsets.append(offsetSeconds)
        return answers[question] ?? ApplyAnswer(text: "That is not something I can tell you.", revealedKeys: [])
    }

    func applyRun(sessionID: String, problemID: String, source: String, offsetSeconds: Double) async throws -> ApplyRun {
        ranProblemIDs.append(problemID)
        runOffsets.append(offsetSeconds)
        runCount += 1
        return ApplyRun(results: runResults, output: runOutput)
    }

    func applyScratch(
        problemID: String, source: String, expression: String
    ) async throws -> ApplyScratch {
        ApplyScratch(expression: expression, value: scratchValue)
    }

    func applySubmit(_ ledger: ApplyLedger) async throws -> ApplyVerdict {
        recordedLedger = ledger
        return verdict
    }

    // Unused surface — the APPLY session never calls these.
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
    func pslNextTarget(keyboardLanguage: String) async throws -> PslTarget { fatalError("unused") }
    func pslRecordDrill(_ request: PslDrillRequest) async throws -> PslVerdict { fatalError("unused") }
    func pslSymbolStats(symbol: String) async throws -> PslSymbolStats { fatalError("unused") }
    func pslProgress(now: Date, keyboardLanguage: String) async throws -> PslProgress { fatalError("unused") }
}

extension ApplyProblem {
    fileprivate static var fixture: ApplyProblem {
        ApplyProblem(
            id: "longest-unique-substring",
            prompt: "Return the length of the longest substring with no repeats.",
            redHerrings: ["case_sensitivity", "whitespace_handling"],
            durationSeconds: 900
        )
    }
}

@Suite("ApplySession")
struct ApplySessionTests {
    private var epoch: Date { Date(timeIntervalSince1970: 1_780_000_000) }

    // Generic, not `Sidecar`: several APPLY methods have protocol *extension*
    // defaults that `fatalError`, so an existential parameter dispatches to
    // those instead of the stub's own overrides. A generic keeps the concrete
    // type, and the witness.
    @MainActor private func session<S: Sidecar>(
        _ sidecar: S,
        clock: ApplyClock
    ) -> ApplySession {
        ApplySession(sidecar: sidecar, problemID: "longest-unique-substring", clock: clock.callable)
    }

    // MARK: - The loop

    @Test("start loads the problem and opens in clarifying")
    @MainActor func startClarifies() async {
        let sidecar = ScriptedApplySidecar()
        let session = session(sidecar, clock: ApplyClock(epoch))
        await session.start()
        #expect(session.phase == .clarifying)
        #expect(session.prompt == ApplyProblem.fixture.prompt)
    }

    @Test("asking a question records it and shows the answer")
    @MainActor func askRecords() async {
        let sidecar = ScriptedApplySidecar(answers: [
            "Can the input be empty?": ApplyAnswer(text: "Yes, it can.", revealedKeys: ["empty_input"])
        ])
        let session = session(sidecar, clock: ApplyClock(epoch))
        await session.start()
        await session.ask("Can the input be empty?")
        #expect(session.exchanges.count == 1)
        #expect(session.exchanges[0].question == "Can the input be empty?")
        #expect(session.exchanges[0].answer == "Yes, it can.")
    }

    @Test("the question is on screen while the judge is still deciding")
    @MainActor func askShowsQuestionBeforeAnswer() async {
        // The judge is a subprocess taking seconds. Appending the exchange only
        // once it replied left the learner staring at a cleared field with no
        // record of what they had typed -- which read as a swallowed question.
        let gate = AsyncGate()
        let sidecar = GatedApplySidecar(gate: gate, answer: "Yes, it can.")
        let session = session(sidecar, clock: ApplyClock(epoch))
        await session.start()

        let asking = Task { await session.ask("Can the input be empty?") }
        await gate.waitUntilEntered()

        #expect(session.exchanges.count == 1, "the question appears at once")
        #expect(session.exchanges[0].question == "Can the input be empty?")
        #expect(session.exchanges[0].answer == nil, "no answer yet")
        #expect(session.exchanges[0].isPending)

        await gate.release()
        _ = await asking.value

        #expect(session.exchanges.count == 1, "the reply fills in, it does not add a row")
        #expect(session.exchanges[0].answer == "Yes, it can.")
        #expect(!session.exchanges[0].isPending)
    }

    @Test("a question that never reaches the interviewer is still kept on screen")
    @MainActor func askKeepsQuestionOnTransportFailure() async {
        // Before this, the catch returned without appending anything: the words
        // were gone and only a red banner remained.
        let sidecar = UnreachableJudgeSidecar()
        let session = session(sidecar, clock: ApplyClock(epoch))
        await session.start()
        await session.ask("Can the input be empty?")

        #expect(session.exchanges.count == 1)
        #expect(session.exchanges[0].question == "Can the input be empty?")
        #expect(session.exchanges[0].answer != nil, "it resolves to the failure, not to nothing")
        #expect(session.failure != nil)
        #expect(session.askedCount == 0, "an unreachable judge does not spend a question")
    }

    @Test("a scratch expression is not recorded as a run")
    @MainActor func scratchIsNotARun() async {
        // A5's recovery window and the thrash measure both count runs. Scoring
        // exploration as churn would penalise the exact behaviour trying inputs
        // exists to encourage.
        let sidecar = ScriptedApplySidecar()
        let session = session(sidecar, clock: ApplyClock(epoch))
        await session.start()
        session.beginCoding()
        await session.run(source: "def f(s): return 0")

        for _ in 0..<3 {
            await session.tryExpression("f([1])", source: "def f(s): return 0")
        }

        #expect(session.runCount == 1, "a scratch call was counted as a run")
        #expect(sidecar.runCount == 1)
        #expect(session.scratches.count == 3)
    }

    @Test("what the code printed reaches the session")
    @MainActor func runCarriesOutput() async {
        let sidecar = ScriptedApplySidecar(runOutput: "i= 2\ni= 3\n")
        let session = session(sidecar, clock: ApplyClock(epoch))
        await session.start()
        session.beginCoding()
        await session.run(source: "x")
        #expect(session.output == "i= 2\ni= 3\n")
    }

    @Test("an empty expression is not sent")
    @MainActor func emptyScratchIsIgnored() async {
        let sidecar = ScriptedApplySidecar()
        let session = session(sidecar, clock: ApplyClock(epoch))
        await session.start()
        await session.tryExpression("   ", source: "x")
        #expect(session.scratches.isEmpty)
    }

    @Test("the session's own clock reaches the sidecar")
    @MainActor func timestampsCrossTheWire() async {
        // Every ledger row stored t=0.0 because the client never sent one and
        // the server defaulted it. A session that cannot say WHEN anything
        // happened cannot be read back as a timeline, and every axis that
        // measures ordering silently scored against zeros.
        let clock = ApplyClock(epoch)
        let sidecar = ScriptedApplySidecar()
        let session = session(sidecar, clock: clock)
        await session.start()
        session.beginCoding()

        clock.advance(42)
        await session.run(source: "x")
        clock.advance(18)
        await session.ask("anything?")

        #expect(sidecar.runOffsets == [42], "the run carried no elapsed time")
        #expect(sidecar.askOffsets == [60], "the question carried no elapsed time")
    }

    @Test("moving to code leaves clarifying")
    @MainActor func codeAdvances() async {
        let sidecar = ScriptedApplySidecar()
        let session = session(sidecar, clock: ApplyClock(epoch))
        await session.start()
        session.beginCoding()
        #expect(session.phase == .coding)
    }

    @Test("a run with every check passing moves to ready")
    @MainActor func runAllPass() async {
        let sidecar = ScriptedApplySidecar(runResults: [
            ApplyRunResult(ordinal: 0, passed: true),
            ApplyRunResult(ordinal: 1, passed: true),
        ])
        let session = session(sidecar, clock: ApplyClock(epoch))
        await session.start()
        session.beginCoding()
        await session.run(source: "def f(s): return 0")
        #expect(session.phase == .ready)
        #expect(session.failedCount == 0)
    }

    // MARK: - The reopen transition

    @Test("a failing run reopens clarifying — a failure means ambiguity remains")
    @MainActor func failureReopens() async {
        let sidecar = ScriptedApplySidecar(runResults: [
            ApplyRunResult(ordinal: 0, passed: true),
            ApplyRunResult(ordinal: 1, passed: false),
            ApplyRunResult(ordinal: 2, passed: false),
        ])
        let session = session(sidecar, clock: ApplyClock(epoch))
        await session.start()
        session.beginCoding()
        await session.run(source: "def f(s): return 0")
        #expect(session.phase == .clarifying)
    }

    @Test("a failing run says how many checks failed and nothing about which")
    @MainActor func failureCountsWithoutNaming() async {
        let sidecar = ScriptedApplySidecar(runResults: [
            ApplyRunResult(ordinal: 0, passed: true),
            ApplyRunResult(ordinal: 1, passed: false),
            ApplyRunResult(ordinal: 2, passed: false),
        ])
        let session = session(sidecar, clock: ApplyClock(epoch))
        await session.start()
        session.beginCoding()
        await session.run(source: "def f(s): return 0")
        #expect(session.failedCount == 2)
    }

    /// The leak-discipline criterion, as a constraint on the VIEW MODEL.
    ///
    /// `PyLadderApp` has no test target, so no assertion can reach a view. This
    /// is strictly stronger anyway: a value the view model never exposes cannot
    /// be drawn by any future view either, whereas asserting that today's view
    /// omits it says nothing about tomorrow's.
    @Test("the session exposes no way to render what a failing check tested")
    @MainActor func noConstraintIsReachable() async {
        let sidecar = ScriptedApplySidecar(runResults: [
            ApplyRunResult(ordinal: 0, passed: false)
        ])
        let session = session(sidecar, clock: ApplyClock(epoch))
        await session.start()
        session.beginCoding()
        await session.run(source: "def f(s): return 0")

        let mirror = Mirror(reflecting: session)
        let names = mirror.children.compactMap(\.label)
        #expect(!names.contains { $0.lowercased().contains("assert") })
        #expect(!names.contains { $0.lowercased().contains("constraint") })
        #expect(!names.contains { $0.lowercased().contains("withheld") })
    }

    @Test("reopening keeps the answers already given")
    @MainActor func reopenKeepsHistory() async {
        let sidecar = ScriptedApplySidecar(
            answers: ["Can it be empty?": ApplyAnswer(text: "Yes.", revealedKeys: ["empty_input"])],
            runResults: [ApplyRunResult(ordinal: 0, passed: false)]
        )
        let session = session(sidecar, clock: ApplyClock(epoch))
        await session.start()
        await session.ask("Can it be empty?")
        session.beginCoding()
        await session.run(source: "x")
        #expect(session.phase == .clarifying)
        #expect(session.exchanges.count == 1, "reopening must not erase what was already learned")
    }

    @Test("the source survives a reopen")
    @MainActor func reopenKeepsSource() async {
        let sidecar = ScriptedApplySidecar(runResults: [ApplyRunResult(ordinal: 0, passed: false)])
        let session = session(sidecar, clock: ApplyClock(epoch))
        await session.start()
        session.beginCoding()
        await session.run(source: "def f(s):\n    return 0")
        #expect(session.source == "def f(s):\n    return 0", "a reopen must not discard the work")
    }

    // MARK: - The timer

    /// B3: net-new and display-only. The ledger stores wall-clock timestamps,
    /// never remaining time, so a countdown is a rendering transform over the
    /// injected clock and idle stays derivable offline from the timestamps.
    @Test("the timer counts down from the injected clock")
    @MainActor func timerCountsDown() async {
        let clock = ApplyClock(epoch)
        let session = session(ScriptedApplySidecar(), clock: clock)
        await session.start()
        #expect(session.remainingSeconds == 900)
        clock.advance(60)
        #expect(session.remainingSeconds == 840)
    }

    /// The bug the installed app showed: a fresh session read 0:00.
    ///
    /// `remainingSeconds` is computed over `duration` and `startedAt`, both
    /// private. `@Observable` tracks reads of *stored* properties, so a view
    /// that read the computed value before `start()` ran registered no
    /// dependency on either field — it saw the pre-start default (0) and was
    /// never told to re-render when `start()` set them.
    ///
    /// Exposing the duration as stored state is what makes the strip observe it.
    @Test("the duration is readable as stored state once the session starts")
    @MainActor func durationIsObservable() async {
        let session = session(ScriptedApplySidecar(), clock: ApplyClock(epoch))
        #expect(session.durationSeconds == 0, "nothing is known before start")
        await session.start()
        #expect(session.durationSeconds == 900)
    }

    @Test("a fresh session shows the full duration, not zero")
    @MainActor func freshSessionShowsFullDuration() async {
        let session = session(ScriptedApplySidecar(), clock: ApplyClock(epoch))
        await session.start()
        #expect(session.remainingSeconds == 900)
    }

    @Test("the timer floors at zero rather than going negative")
    @MainActor func timerFloors() async {
        let clock = ApplyClock(epoch)
        let session = session(ScriptedApplySidecar(), clock: clock)
        await session.start()
        clock.advance(5_000)
        #expect(session.remainingSeconds == 0)
    }

    @Test("the timer keeps running across a reopen")
    @MainActor func timerIgnoresPhase() async {
        let clock = ApplyClock(epoch)
        let sidecar = ScriptedApplySidecar(runResults: [ApplyRunResult(ordinal: 0, passed: false)])
        let session = session(sidecar, clock: clock)
        await session.start()
        clock.advance(100)
        session.beginCoding()
        await session.run(source: "x")
        clock.advance(100)
        #expect(session.remainingSeconds == 700, "the clock is the session's, not the phase's")
    }

    @Test("a finished session stops counting down")
    @MainActor func timerFreezesAtSubmit() async {
        let clock = ApplyClock(epoch)
        let sidecar = ScriptedApplySidecar()
        let session = session(sidecar, clock: clock)
        await session.start()
        session.beginCoding()
        clock.advance(200)
        await session.submit()

        let atSubmit = session.remainingSeconds
        #expect(atSubmit == 700)

        // The strip is driven by a TimelineView that keeps ticking after the
        // session ends; the countdown must not move with it.
        clock.advance(300)
        #expect(session.remainingSeconds == 700,
                "the countdown ran on past the end, disagreeing with the banner")
        #expect(session.remainingSeconds(at: clock.callable().addingTimeInterval(9_999)) == 700)
    }

    @Test("the frozen clock reports the time that was left, not zero")
    @MainActor func timerKeepsTheRemainderItEndedWith() async {
        let clock = ApplyClock(epoch)
        let session = session(ScriptedApplySidecar(), clock: clock)
        await session.start()
        session.beginCoding()
        clock.advance(63)
        await session.submit()
        // Submitted with 14:57 to spare — the strip should say so.
        #expect(session.remainingSeconds == 837)
    }

    // MARK: - Disclosure discipline

    /// The ratified fork: disclosure happens at the end of the whole session,
    /// never mid-session. Kluger & DeNisi (1996) — mid-task evaluative feedback
    /// measurably decreases performance, and a live score also leaks that a
    /// constraint exists.
    @Test("no score is exposed before submit")
    @MainActor func noLiveScore() async {
        let sidecar = ScriptedApplySidecar(runResults: [ApplyRunResult(ordinal: 0, passed: false)])
        let session = session(sidecar, clock: ApplyClock(epoch))
        await session.start()
        #expect(session.verdict == nil)
        session.beginCoding()
        await session.run(source: "x")
        #expect(session.verdict == nil, "a mid-session score is the thing this trains against")
    }

    @Test("the live strip counts conduct, not correctness")
    @MainActor func liveStripCountsConduct() async {
        let sidecar = ScriptedApplySidecar(
            answers: ["Can it be empty?": ApplyAnswer(text: "Yes.", revealedKeys: [])],
            runResults: [ApplyRunResult(ordinal: 0, passed: false)]
        )
        let session = session(sidecar, clock: ApplyClock(epoch))
        await session.start()
        await session.ask("Can it be empty?")
        session.beginCoding()
        await session.run(source: "x")
        #expect(session.askedCount == 1)
        #expect(session.runCount == 1)
    }

    // MARK: - Submit

    @Test("submitting hands the sidecar a ledger of what happened")
    @MainActor func submitRecordsLedger() async {
        let clock = ApplyClock(epoch)
        let sidecar = ScriptedApplySidecar(
            answers: ["Can it be empty?": ApplyAnswer(text: "Yes.", revealedKeys: ["empty_input"])],
            runResults: [ApplyRunResult(ordinal: 0, passed: true)]
        )
        let session = session(sidecar, clock: clock)
        await session.start()
        clock.advance(10)
        await session.ask("Can it be empty?")
        session.beginCoding()
        clock.advance(30)
        await session.run(source: "def f(s): return 0")
        await session.submit()

        let ledger = sidecar.recordedLedger
        #expect(ledger?.questions.count == 1)
        #expect(ledger?.runs.count == 1)
        #expect(session.phase == .finished)
    }

    @Test("the ledger stores wall-clock timestamps, not remaining time")
    @MainActor func ledgerStoresTimestamps() async {
        let clock = ApplyClock(epoch)
        let sidecar = ScriptedApplySidecar(
            answers: ["Can it be empty?": ApplyAnswer(text: "Yes.", revealedKeys: [])]
        )
        let session = session(sidecar, clock: clock)
        await session.start()
        clock.advance(45)
        await session.ask("Can it be empty?")
        await session.submit()

        // 45 seconds after the session began — the elapsed offset, so idle can
        // be derived offline from consecutive events no matter what the
        // countdown displayed.
        #expect(sidecar.recordedLedger?.questions.first?.t == 45)
    }

    // MARK: - Determinism

    /// Trap S4, asserted rather than avoided. `PslSession` fires
    /// `Task { await self.finish() }` from a synchronous method, so its tests
    /// sleep 50ms and fail roughly one run in three. Every state change here is
    /// reachable by awaiting the call that caused it.
    @Test("every transition completes before its call returns")
    @MainActor func noDetachedWork() async {
        let sidecar = ScriptedApplySidecar(runResults: [ApplyRunResult(ordinal: 0, passed: true)])
        let session = session(sidecar, clock: ApplyClock(epoch))

        // No sleeps anywhere in this suite. If any transition were detached,
        // one of these assertions would be racing rather than reading.
        await session.start()
        #expect(session.phase == .clarifying)
        session.beginCoding()
        #expect(session.phase == .coding)
        await session.run(source: "x")
        #expect(session.phase == .ready)
        await session.submit()
        #expect(session.phase == .finished)
    }

    @Test("the session drives no Python and opens no window")
    @MainActor func noProcessNoWindow() async {
        // The scripted conformer is the only collaborator; SidecarProcess is
        // never constructed and nothing here touches AppKit. If ApplySession
        // reached for either, this suite would not compile in PyLadderKit,
        // which does not link the app target.
        let sidecar = ScriptedApplySidecar()
        let session = session(sidecar, clock: ApplyClock(epoch))
        await session.start()
        #expect(sidecar.runCount == 0)
    }

    /// The session must tell the sidecar *which* problem it is asking about.
    ///
    /// `session_id` alone is not enough: the server resolves the withheld set
    /// from `problem_id` and rejects the call without it. Shipping without this
    /// meant every question and every run failed silently.
    @Test("every ask and run names the problem it belongs to")
    @MainActor func callsNameTheirProblem() async throws {
        let sidecar = ScriptedApplySidecar(runResults: [ApplyRunResult(ordinal: 0, passed: true)])
        let session = ApplySession(sidecar: sidecar, problemID: "longest-unique-substring")
        await session.start()
        await session.ask("Can it be empty?")
        session.beginCoding()
        await session.run(source: "def f(s): return 0")

        #expect(sidecar.askedProblemIDs == ["longest-unique-substring"])
        #expect(sidecar.ranProblemIDs == ["longest-unique-substring"])
    }

    /// A broken wire must be visible, not silent.
    ///
    /// Every sidecar call was `try?`, so a failing call left the session
    /// looking idle: the question vanished, the run never counted, and the
    /// learner had no way to tell a broken sidecar from a question the
    /// interviewer declined to answer.
    @Test("a failed call is reported rather than swallowed")
    @MainActor func failuresAreVisible() async throws {
        let sidecar = FailingApplySidecar()
        let session = ApplySession(sidecar: sidecar, problemID: "p1")
        await session.start()
        #expect(session.failure != nil, "a failed start says nothing at all")
    }
}

/// Lets a test observe the session mid-ask.
///
/// `applyAsk` parks until the test releases it, which is the only way to assert
/// what the transcript shows *while* the judge is still deciding -- the window
/// the learner actually complained about.
private actor AsyncGate {
    private var entered = false
    private var enteredWaiters: [CheckedContinuation<Void, Never>] = []
    private var releaseWaiters: [CheckedContinuation<Void, Never>] = []
    private var released = false

    func enter() async {
        entered = true
        for waiter in enteredWaiters { waiter.resume() }
        enteredWaiters = []
        if released { return }
        await withCheckedContinuation { releaseWaiters.append($0) }
    }

    func waitUntilEntered() async {
        if entered { return }
        await withCheckedContinuation { enteredWaiters.append($0) }
    }

    func release() {
        released = true
        for waiter in releaseWaiters { waiter.resume() }
        releaseWaiters = []
    }
}

private final class GatedApplySidecar: Sidecar, @unchecked Sendable {
    let gate: AsyncGate
    let answer: String

    init(gate: AsyncGate, answer: String) {
        self.gate = gate
        self.answer = answer
    }

    func applyProblem(id: String) async throws -> ApplyProblem { .fixture }

    func applyAsk(sessionID: String, problemID: String, question: String, source: String, offsetSeconds: Double) async throws -> ApplyAnswer {
        await gate.enter()
        return ApplyAnswer(text: answer, revealedKeys: [])
    }

    func applyRun(sessionID: String, problemID: String, source: String, offsetSeconds: Double) async throws -> ApplyRun { ApplyRun(results: []) }
    func applyScratch(
        problemID: String, source: String, expression: String
    ) async throws -> ApplyScratch {
        ApplyScratch(expression: expression, value: "0")
    }

    func applySubmit(_ ledger: ApplyLedger) async throws -> ApplyVerdict {
        ApplyVerdict(composite: 0, band: "Below bar", provisional: true, undefinedAxes: [])
    }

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
    func pslNextTarget(keyboardLanguage: String) async throws -> PslTarget { fatalError("unused") }
    func pslRecordDrill(_ request: PslDrillRequest) async throws -> PslVerdict { fatalError("unused") }
    func pslSymbolStats(symbol: String) async throws -> PslSymbolStats { fatalError("unused") }
    func pslProgress(now: Date, keyboardLanguage: String) async throws -> PslProgress { fatalError("unused") }
}

/// Starts fine, but every question dies in transit.
///
/// Separate from `FailingApplySidecar`, which cannot `start()` at all: the
/// dropped-question bug only exists in a session that is already running.
private final class UnreachableJudgeSidecar: Sidecar, @unchecked Sendable {
    struct Boom: Error {}

    func applyProblem(id: String) async throws -> ApplyProblem { .fixture }
    func applyAsk(sessionID: String, problemID: String, question: String, source: String, offsetSeconds: Double) async throws -> ApplyAnswer { throw Boom() }
    func applyRun(sessionID: String, problemID: String, source: String, offsetSeconds: Double) async throws -> ApplyRun { ApplyRun(results: []) }
    func applyScratch(
        problemID: String, source: String, expression: String
    ) async throws -> ApplyScratch {
        ApplyScratch(expression: expression, value: "0")
    }

    func applySubmit(_ ledger: ApplyLedger) async throws -> ApplyVerdict {
        ApplyVerdict(composite: 0, band: "Below bar", provisional: true, undefinedAxes: [])
    }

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
    func pslNextTarget(keyboardLanguage: String) async throws -> PslTarget { fatalError("unused") }
    func pslRecordDrill(_ request: PslDrillRequest) async throws -> PslVerdict { fatalError("unused") }
    func pslSymbolStats(symbol: String) async throws -> PslSymbolStats { fatalError("unused") }
    func pslProgress(now: Date, keyboardLanguage: String) async throws -> PslProgress { fatalError("unused") }
}

/// Fails every APPLY call, to prove the session reports rather than swallows.
private final class FailingApplySidecar: Sidecar, @unchecked Sendable {
    struct Boom: Error {}

    func applyProblem(id: String) async throws -> ApplyProblem { throw Boom() }
    func applyAsk(sessionID: String, problemID: String, question: String, source: String, offsetSeconds: Double) async throws -> ApplyAnswer { throw Boom() }
    func applyRun(sessionID: String, problemID: String, source: String, offsetSeconds: Double) async throws -> ApplyRun { throw Boom() }
    func applyScratch(
        problemID: String, source: String, expression: String
    ) async throws -> ApplyScratch {
        ApplyScratch(expression: expression, value: "0")
    }

    func applySubmit(_ ledger: ApplyLedger) async throws -> ApplyVerdict { throw Boom() }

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
    func pslNextTarget(keyboardLanguage: String) async throws -> PslTarget { fatalError("unused") }
    func pslRecordDrill(_ request: PslDrillRequest) async throws -> PslVerdict { fatalError("unused") }
    func pslSymbolStats(symbol: String) async throws -> PslSymbolStats { fatalError("unused") }
    func pslProgress(now: Date, keyboardLanguage: String) async throws -> PslProgress { fatalError("unused") }
}

/// The three Swift leaves of the ledger-provenance plan: the edit stream the
/// sidecar cannot see (C1), the silence after a reveal (C2), and the verdict
/// finally reaching the learner (D1).
///
/// D1 is the one that makes the rest observable. Every other leaf in the plan
/// makes the *stored* ledger truthful; if the verdict never reaches the screen,
/// none of it is visible and the next hand-run session teaches nothing — which
/// is exactly how the session that started this work was lost.
@Suite("APPLY records what only the app can see")
struct ApplyProvenanceTests {
    @Test("the verdict the sidecar returned reaches the session")
    @MainActor func verdictIsCarriedBack() async {
        let sidecar = ScriptedApplySidecar(
            verdict: ApplyVerdict(
                composite: 0.42, band: "Developing",
                provisional: true, undefinedAxes: ["A5"]
            )
        )
        let session = ApplySession(sidecar: sidecar, problemID: "p1")
        await session.start()
        await session.submit()

        let verdict = session.verdict
        #expect(verdict?.band == "Developing")
        #expect(verdict?.provisional == true)
        // Named, not merely flagged: "provisional" alone cannot be acted on —
        // a learner cannot tell whether they coded blind or the problem had no
        // critical constraints to find.
        #expect(verdict?.undefinedAxes == ["A5"])
    }

    @Test("no verdict exists before the session is submitted")
    @MainActor func noVerdictMidSession() async {
        let sidecar = ScriptedApplySidecar(
            verdict: ApplyVerdict(composite: 1.0, band: "Strong",
                                  provisional: false, undefinedAxes: [])
        )
        let session = ApplySession(sidecar: sidecar, problemID: "p1")
        await session.start()
        await session.ask("anything?")
        // Kluger & DeNisi: mid-task evaluative feedback measurably decreases
        // performance. The verdict is not merely hidden by the view — it does
        // not exist on the model until the session ends.
        #expect(session.verdict == nil)
    }

    @Test("edits are recorded with their size and the session's own clock")
    @MainActor func editsAreRecorded() async {
        let clock = ApplyClock(Date(timeIntervalSince1970: 1_000))
        let sidecar = ScriptedApplySidecar()
        let session = ApplySession(
            sidecar: sidecar, problemID: "p1", clock: clock.callable
        )
        await session.start()
        session.beginCoding()

        clock.advance(10)
        session.recordEdit(netChars: 3)
        clock.advance(5)
        session.recordEdit(netChars: -1)

        #expect(session.edits.map { $0.netChars } == [3, -1])
        // Timestamped by the session, never by the editor. `EditorEdit`'s
        // `offsetSeconds` is rebased to editor *attach*, which in APPLY happens
        // when coding begins — so it lags the session's zero by the whole
        // clarifying phase, and is not injectable for tests either way.
        #expect(session.edits.map { $0.t } == [10, 15])
    }

    @Test("the ledger carries the edits it observed")
    @MainActor func editsReachTheLedger() async {
        let sidecar = ScriptedApplySidecar()
        let session = ApplySession(sidecar: sidecar, problemID: "p1")
        await session.start()
        session.beginCoding()
        session.recordEdit(netChars: 5)
        await session.submit()

        #expect(sidecar.recordedLedger?.edits.count == 1)
    }

    @Test("an edit carries where it landed and what was typed")
    @MainActor func editsCarryPositionAndKey() async {
        let sidecar = ScriptedApplySidecar()
        let session = ApplySession(sidecar: sidecar, problemID: "p1")
        await session.start()
        session.beginCoding()
        session.recordEdit(netChars: 1, line: 17, key: "R")
        session.recordEdit(netChars: -1, line: 17)          // a delete types nothing
        await session.submit()

        let edits = sidecar.recordedLedger?.edits ?? []
        #expect(edits.map(\.line) == [17, 17])
        #expect(edits.map(\.key) == ["R", nil])
    }

    @Test("the wire carries the line as a set and omits key for a delete")
    @MainActor func wireShapeCarriesLinesAndKey() async {
        let sidecar = ScriptedApplySidecar()
        let session = ApplySession(sidecar: sidecar, problemID: "p1")
        await session.start()
        session.beginCoding()
        session.recordEdit(netChars: 1, line: 4, key: "x")
        session.recordEdit(netChars: -1, line: 4)
        session.recordEdit(netChars: 1)                     // no position observed
        await session.submit()

        guard case .object(let root)? = sidecar.recordedLedger?.jsonValue,
              case .array(let wire)? = root["edits"] else {
            Issue.record("ledger did not serialise an edits array")
            return
        }
        func field(_ i: Int, _ name: String) -> JSONValue? {
            guard case .object(let o) = wire[i] else { return nil }
            return o[name]
        }
        // `lines` is a one-element set, and stays empty when position is unknown
        // — the sidecar's parser requires the key either way.
        #expect(field(0, "lines") == .array([.int(4)]))
        #expect(field(2, "lines") == .array([]))
        // A delete omits `key` rather than sending null: "not a keystroke" and
        // "a keystroke we failed to capture" must stay distinguishable.
        #expect(field(0, "key") == .string("x"))
        #expect(field(1, "key") == nil)
    }

    @Test("idle is the silence after a reveal, not the time spent coding")
    @MainActor func idleMeasuresSilence() async {
        let clock = ApplyClock(Date(timeIntervalSince1970: 1_000))
        let sidecar = ScriptedApplySidecar(
            answers: ["what?": ApplyAnswer(text: "...", revealedKeys: ["k1"])]
        )
        let session = ApplySession(
            sidecar: sidecar, problemID: "p1", clock: clock.callable
        )
        await session.start()

        clock.advance(10)
        await session.ask("what?")          // reveal at t=10
        clock.advance(90)
        session.beginCoding()
        session.recordEdit(netChars: 4)     // activity at t=100
        clock.advance(200)
        await session.submit()              // submit at t=300

        // 90, not 290: thinking is not stalling (§3.5). Measuring reveal->submit
        // would charge the learner for every second spent writing the code the
        // reveal prompted, which inverts the term's meaning.
        #expect(session.idleAfterLastReveal == 90)
    }

    @Test("a session with no reveal reports no idle to penalise")
    @MainActor func idleWithoutReveal() async {
        let sidecar = ScriptedApplySidecar()
        let session = ApplySession(sidecar: sidecar, problemID: "p1")
        await session.start()
        await session.submit()
        #expect(session.idleAfterLastReveal == 0)
    }
}
