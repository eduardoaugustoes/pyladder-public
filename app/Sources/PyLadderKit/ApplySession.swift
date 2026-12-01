import Foundation

/// One APPLY problem as the session needs it: what to show, and what to hide.
///
/// Deliberately carries no withheld constraints and no assert ordinals. Those
/// live in the sidecar's problem file and never cross the wire, because a value
/// the app never receives cannot be leaked by any view — present or future.
public struct ApplyProblem: Sendable, Equatable {
    public let id: String
    public let prompt: String
    /// The traps this attempt shows, rotated by the sidecar (§4 G6). Shown so
    /// the learner can ask about them and be told they do not matter.
    public let redHerrings: [String]
    public let durationSeconds: Int
    /// What the checks will call. The one thing the prompt is not allowed to
    /// withhold: the constraints are the learner's to discover, the calling
    /// convention is not, and a problem that hides it tests guessing from a
    /// name pool instead of the conduct APPLY trains.
    ///
    /// The prompt already states it — this carries it separately so the editor
    /// can open on the signature rather than making the learner transcribe it.
    public let symbolName: String

    public init(
        id: String,
        prompt: String,
        redHerrings: [String],
        durationSeconds: Int,
        symbolName: String = ""
    ) {
        self.id = id
        self.prompt = prompt
        self.redHerrings = redHerrings
        self.durationSeconds = durationSeconds
        self.symbolName = symbolName
    }
}

/// What the interviewer said back. `revealedKeys` is the session's own
/// bookkeeping, never rendered — it exists so the ledger can record which
/// constraints were surfaced and when.
public struct ApplyAnswer: Sendable, Equatable {
    public let text: String
    public let revealedKeys: [String]
    /// The judge could not run, so the server recorded nothing. Distinct from a
    /// judged "I cannot tell you": an unjudged question must not spend one of
    /// the learner's questions or be scored against a verdict never reached.
    public let judgeUnavailable: Bool

    public init(text: String, revealedKeys: [String], judgeUnavailable: Bool = false) {
        self.text = text
        self.revealedKeys = revealedKeys
        self.judgeUnavailable = judgeUnavailable
    }
}

/// One check's outcome: a position and a verdict, never a reason.
///
/// The assert source *is* the constraint the learner is meant to discover by
/// asking, so this type has nowhere to put it. That is the same shape the
/// sandbox and the grader already enforce — this is the third boundary.
public struct ApplyRunResult: Sendable, Equatable {
    public let ordinal: Int
    public let passed: Bool

    public init(ordinal: Int, passed: Bool) {
        self.ordinal = ordinal
        self.passed = passed
    }
}

/// Why a run produced no check results at all.
///
/// A run that never reached the checks is not a run where every check passed,
/// and reporting zero failures for a SyntaxError told the learner exactly that.
public struct ApplyRunBlocked: Sendable, Equatable {
    /// e.g. "SyntaxError", "IndentationError", "DidNotRun".
    public let kind: String
    public let message: String
    /// 1-indexed, when the failure has a line. Nil when nothing points at one.
    public let line: Int?

    public init(kind: String, message: String, line: Int? = nil) {
        self.kind = kind
        self.message = message
        self.line = line
    }

    /// One line naming the symbol and where it is.
    ///
    /// The line number matters more than the kind: "SyntaxError" alone sends a
    /// learner scanning the whole file, and a problem you cannot locate is a
    /// problem you cannot fix.
    public var summary: String {
        guard let line else { return "\(kind): \(message)" }
        return "\(kind) on line \(line): \(message)"
    }
}

/// What one run produced: per-check verdicts, or the reason there were none.
public struct ApplyRun: Sendable, Equatable {
    public let results: [ApplyRunResult]
    public let blocked: ApplyRunBlocked?
    /// Whatever the submitted code printed. The learner's own text, echoed
    /// back: a real interview lets you run your code and read its output, and
    /// tracing a loop with `print` is how anyone finds out what it is doing.
    public let output: String

    public init(
        results: [ApplyRunResult],
        blocked: ApplyRunBlocked? = nil,
        output: String = ""
    ) {
        self.results = results
        self.blocked = blocked
        self.output = output
    }
}

/// What one scratch expression produced.
///
/// Not a run and not a grade. No hidden check is executed on this path, so
/// nothing here can say whether the code is right -- only what it did.
public struct ApplyScratch: Sendable, Equatable, Identifiable {
    public let id: UUID
    /// What the learner typed.
    public let expression: String
    /// `repr()` of the value, when it returned one.
    public let value: String
    /// The exception it raised. A result, not a malfunction: finding out that
    /// your function raises on `[]` is why you tried it.
    public let error: String
    /// Set when nothing ran at all -- bad syntax in the expression, or a
    /// submission that does not define anything.
    public let unavailable: String
    /// Anything printed while evaluating.
    public let output: String

    public init(
        id: UUID = UUID(),
        expression: String,
        value: String = "",
        error: String = "",
        unavailable: String = "",
        output: String = ""
    ) {
        self.id = id
        self.expression = expression
        self.value = value
        self.error = error
        self.unavailable = unavailable
        self.output = output
    }
}

/// One problem in the picker.
public struct ApplyProblemSummary: Sendable, Equatable, Identifiable {
    public let id: String
    public let title: String
    public let blurb: String
    /// The technique's display name, e.g. "Sliding window".
    public let group: String
    /// Sort key for the technique header. A string so the sidecar owns ordering.
    public let groupKey: String
    /// Which shape within the technique, e.g. "fixed size". May be empty.
    public let variant: String
    /// Reads like a window problem but is not one -- flagged, not reclassified,
    /// because the confusion is the thing worth training against.
    public let windowLike: Bool
    public let difficulty: String
    public let difficultyRank: Int
    public let attempts: Int
    public let solved: Bool

    public init(
        id: String, title: String, blurb: String, group: String, groupKey: String,
        variant: String, windowLike: Bool, difficulty: String, difficultyRank: Int,
        attempts: Int, solved: Bool
    ) {
        self.id = id
        self.title = title
        self.blurb = blurb
        self.group = group
        self.groupKey = groupKey
        self.variant = variant
        self.windowLike = windowLike
        self.difficulty = difficulty
        self.difficultyRank = difficultyRank
        self.attempts = attempts
        self.solved = solved
    }
}

/// One question and the answer it drew.
///
/// The question is recorded the moment it is sent, so `answer` is nil while the
/// judge is still deciding. Appending only on completion is what made a sent
/// question vanish for the seconds the subprocess ran: the field cleared, and
/// nothing on screen remembered what had been typed.
public struct ApplyExchange: Sendable, Equatable, Identifiable {
    public let id: UUID
    public let question: String
    /// nil while the judge is still deciding. Set once, when it answers.
    public var answer: String?
    /// When the question was *sent*. The ledger timestamps the verdict instead;
    /// this one is what a transcript reads back, and a reply belongs under the
    /// question at the time it was asked.
    public let offsetSeconds: Double

    public init(
        id: UUID = UUID(),
        question: String,
        answer: String? = nil,
        offsetSeconds: Double
    ) {
        self.id = id
        self.question = question
        self.answer = answer
        self.offsetSeconds = offsetSeconds
    }

    public var isPending: Bool { answer == nil }
}

/// The session's record of what happened, in the shape the sidecar rescores.
///
/// Times are **elapsed offsets from the session's start**, never remaining
/// time. A countdown is a rendering transform; storing it would make idle
/// impossible to derive offline once the duration changed.
public struct ApplyLedger: Sendable, Equatable {
    public struct Question: Sendable, Equatable {
        public let t: Double
        public let text: String
        public let revealedKeys: [String]
    }

    public struct Run: Sendable, Equatable {
        public let t: Double
        public let results: [ApplyRunResult]
    }

    /// One burst of typing: when it happened, how much the text grew, where it
    /// landed, and what was typed.
    ///
    /// `line` is observed from the text storage at commit time, which is what
    /// G5's line-region rule needs — an edit counts as a reveal's consequence
    /// only if it touches the lines that constraint governs, and a ledger with
    /// no positions can never satisfy that half.
    ///
    /// `key` is the committed grapheme for an insert, "\n" for a newline, and
    /// nil for a delete (nothing was typed — something was removed). Together
    /// with `line` it makes a session replayable rather than merely summarised:
    /// `net_chars` alone says a character arrived, never which one.
    public struct Edit: Sendable, Equatable {
        public let t: Double
        public let netChars: Int
        public let line: Int?
        public let key: String?

        public init(t: Double, netChars: Int, line: Int? = nil, key: String? = nil) {
            self.t = t
            self.netChars = netChars
            self.line = line
            self.key = key
        }
    }

    public let problemID: String
    public let sessionID: String
    public let questions: [Question]
    public let runs: [Run]
    public let edits: [Edit]
    public let submittedAt: Double
    public let idleAfterLastReveal: Double
    public let source: String
}

extension ApplyLedger {
    /// The wire shape the sidecar's rescorer reads.
    ///
    /// Times are elapsed offsets, never remaining time — the countdown is a
    /// rendering transform, and storing it would make idle impossible to derive
    /// offline once a problem's duration changed.
    ///
    /// `withheld` is absent by construction: the app was never told the
    /// constraints, so it cannot send them back. The sidecar joins the ledger
    /// to its own problem file, which is the only place they exist.
    var jsonValue: JSONValue {
        .object([
            "problem_id": .string(problemID),
            "session_id": .string(sessionID),
            "started_at": .string(ISO8601DateFormatter().string(from: Date())),
            // The words, which the app held all session and used to drop here.
            //
            // `matched` and `specificity` stay null and placeholder on purpose:
            // they are the judge's conclusions, the app never ran the judge, and
            // the sidecar overwrites both from its own record at submit. The
            // text is the one part of a question the app legitimately knows,
            // and the sidecar records its own copy of that too — this crosses so
            // a session interrupted before submit still carries its transcript.
            "questions": .array(questions.map { question in
                .object([
                    "t": .double(question.t),
                    "matched": .null,
                    "specificity": .string("named_condition"),
                    "text": .string(question.text),
                ])
            }),
            "reveals": .array(questions.filter { !$0.revealedKeys.isEmpty }.map { question in
                .object([
                    "t": .double(question.t),
                    "text": .string(""),
                    "keys": .array(question.revealedKeys.map(JSONValue.string)),
                ])
            }),
            "runs": .array(runs.map { run in
                .object([
                    "t": .double(run.t),
                    "source_sha": .string(""),
                    "results": .array(run.results.map { result in
                        .object([
                            "ordinal": .int(result.ordinal),
                            "passed": .bool(result.passed),
                        ])
                    }),
                ])
            }),
            "edits": .array(edits.map { edit in
                var fields: [String: JSONValue] = [
                    "t": .double(edit.t),
                    "net_chars": .int(edit.netChars),
                    // G5's line-region rule reads this. A one-element array
                    // rather than a scalar because the field is a *set* of
                    // touched lines on the wire, and a future multi-line edit
                    // widens it without a schema change. Empty stays the
                    // honest encoding of "position unknown".
                    "lines": .array(edit.line.map { [.int($0)] } ?? []),
                ]
                // Absent for a delete, which removed a character rather than
                // typing one. Omitted rather than sent as null so "not a
                // keystroke" and "a keystroke we failed to capture" stay
                // distinguishable on the wire.
                if let key = edit.key {
                    fields["key"] = .string(key)
                }
                return .object(fields)
            }),
            "idle_after_last_reveal": .double(idleAfterLastReveal),
            "submits": .array([.double(submittedAt)]),
        ])
    }
}

/// A mock interview: an underspecified problem, constraints surfaced by asking,
/// and tests that enforce them regardless.
///
/// Three things about the shape are decisions rather than convenience.
///
/// **Nothing is detached.** Every transition completes before the call that
/// caused it returns. `PslSession` fires `Task { await self.finish() }` from a
/// synchronous method, and its tests sleep 50 ms to catch up — failing roughly
/// one run in three. A session whose tests race is a session whose behaviour is
/// unspecified, so this one is awaitable throughout.
///
/// **The clock is injected and read, never scheduled.** There is no repeating
/// timer anywhere in the app, and this does not add the first one: the countdown
/// is `duration - elapsed`, computed on read. A view refreshes it however it
/// likes; the session stays a pure function of the clock, which is what keeps
/// the countdown testable without waiting for real time to pass.
///
/// **No score exists before submit.** Kluger & DeNisi (1996) found mid-task
/// evaluative feedback measurably *decreases* performance, and a live score also
/// leaks that a constraint exists. `verdict` is nil until the session ends.
@MainActor
@Observable
public final class ApplySession {
    public enum Phase: Sendable, Equatable {
        case idle
        case clarifying
        case coding
        /// Every check passed. Not "correct" — correctness is a gate with
        /// weight zero (principle 2); what is graded is the conduct that got here.
        case ready
        case finished
    }

    public private(set) var phase: Phase = .idle
    public private(set) var prompt: String = ""
    public private(set) var redHerrings: [String] = []
    public private(set) var exchanges: [ApplyExchange] = []

    /// How many checks failed on the last run. Never *which* — see `ApplyRunResult`.
    public private(set) var failedCount: Int = 0

    /// Why the last run produced no results, when it produced none.
    ///
    /// Nil after any run that reached the checks. Held separately from
    /// `failedCount` because zero failures and "never ran" are different facts
    /// and the screen must not say the first when it means the second.
    public private(set) var blocked: ApplyRunBlocked?

    /// A question is being judged. The judge is a subprocess taking seconds, so
    /// without this the ask field looks like it swallowed the question.
    public private(set) var isAsking: Bool = false

    /// What the last run printed. Empty when it printed nothing.
    public private(set) var output: String = ""

    /// Expressions tried this session, oldest first. Kept for the session's
    /// life rather than showing only the last: comparing what two inputs
    /// returned is most of what trying inputs is for.
    public private(set) var scratches: [ApplyScratch] = []

    /// A scratch expression is being evaluated.
    public private(set) var isScratching: Bool = false

    /// The learner's code, kept across a reopen. Losing it on a failed run would
    /// punish the failure, which is the opposite of what this trains.
    public private(set) var source: String = ""

    /// Nil until the session ends. See the type's note on Kluger & DeNisi.
    public private(set) var verdict: ApplyVerdict?

    /// The last sidecar call that failed, if one did.
    ///
    /// Every call here was `try?` — which meant a client sending the wrong
    /// params produced a session that silently did nothing: questions vanished,
    /// runs never counted, and the screen gave the learner no way to tell a
    /// broken wire from a badly-phrased question. Swallowing an error is only
    /// acceptable when there is nothing to say; here there always is.
    ///
    /// This is not evaluative feedback and does not breach the no-live-score
    /// rule: it reports that the *machinery* failed, never anything about the
    /// learner's answer.
    public private(set) var failure: String?

    // The live strip counts conduct, not correctness: questions asked and runs
    // taken (ui-ux §4). Three cells, not four — TO FIRST ASK is deferred to v1.1
    // rather than shipped with a threshold nobody has data for.
    public private(set) var askedCount: Int = 0
    public private(set) var runCount: Int = 0

    /// Every burst of typing, in the session's own elapsed time.
    ///
    /// The app is the only party that can see these — the sidecar hears about a
    /// run, never a keystroke — and `thrash`, `t_first_edit` and A2's
    /// consequence window are all computed from them server-side.
    public private(set) var edits: [ApplyLedger.Edit] = []

    /// How long this session runs. Stored and public, not private, because
    /// `@Observable` tracks reads of *stored* properties: a view that only read
    /// the computed `remainingSeconds` registered no dependency on this and was
    /// never re-rendered when `start()` set it — which is exactly how a fresh
    /// session came to display 0:00.
    public private(set) var durationSeconds: Int = 0
    /// The symbol the checks will call, for the editor to open on.
    public private(set) var symbolName: String = ""

    /// When the session began, in the injected clock's terms. Public for the
    /// same observability reason, and because a view driving a countdown needs
    /// it to compute one without asking the session on every tick.
    public private(set) var startedAt: Date?

    /// When the session ended, or nil while it is still running.
    ///
    /// The countdown reads this so a finished session stops counting. Kept as
    /// an instant rather than a `Bool` because the strip must show the time
    /// that was *left at the end*, not zero — a session submitted with six
    /// minutes to spare says so.
    public private(set) var finishedAt: Date?

    /// Seconds left at this instant, floored at zero.
    ///
    /// A transform over the clock, not a stored value (blocker B3: the timer is
    /// display-only, and the ledger stores elapsed offsets so idle stays
    /// derivable offline). Being a transform, it does not change on its own —
    /// a view that wants a *ticking* countdown must re-read it on a schedule of
    /// its own. `remainingSeconds(at:)` exists for exactly that.
    public var remainingSeconds: Int {
        remainingSeconds(at: clock())
    }

    /// Seconds left at a given instant. The seam a view's timer drives.
    ///
    /// A finished session reads its clock at the moment it ended, not at `now`.
    /// The countdown is driven by a `TimelineView` that keeps ticking after
    /// submit, and this function used to be a pure transform over wall-clock
    /// time — so the strip counted on beside a banner saying the session had
    /// ended, and the two disagreed on screen. Freezing here rather than
    /// stopping the view's schedule keeps the seam testable and leaves the
    /// timer correct no matter which view drives it.
    public func remainingSeconds(at now: Date) -> Int {
        guard let start = startedAt else { return durationSeconds }
        let instant = finishedAt ?? now
        return max(0, durationSeconds - Int(instant.timeIntervalSince(start)))
    }

    private let sidecar: any Sidecar
    private let problemID: String
    private let clock: @Sendable () -> Date
    private let sessionID: String

    private var questions: [ApplyLedger.Question] = []
    private var runs: [ApplyLedger.Run] = []

    public init(
        sidecar: any Sidecar,
        problemID: String,
        sessionID: String = UUID().uuidString,
        clock: @escaping @Sendable () -> Date = { Date() }
    ) {
        self.sidecar = sidecar
        self.problemID = problemID
        self.sessionID = sessionID
        self.clock = clock
    }

    public func start() async {
        let problem: ApplyProblem
        do {
            problem = try await sidecar.applyProblem(id: problemID)
        } catch {
            failure = "Could not load the problem: \(error.localizedDescription)"
            return
        }
        failure = nil
        prompt = problem.prompt
        redHerrings = problem.redHerrings
        durationSeconds = problem.durationSeconds
        symbolName = problem.symbolName
        startedAt = clock()
        phase = .clarifying
    }

    /// Ask the interviewer something. Available in any phase before the end:
    /// the mic stays hot, so a question mid-code is as legitimate as one before
    /// it — and pausing to ask is the conduct being trained.
    public func ask(_ question: String) async {
        guard phase != .idle, phase != .finished else { return }
        // One at a time: a second question sent while the first is still being
        // judged would race, and both would be billed.
        guard !isAsking else { return }
        isAsking = true
        defer { isAsking = false }

        // Recorded before the await, not after. The judge is a subprocess that
        // takes seconds; until this existed the learner's own words were gone
        // for all of them, and a transport error dropped them for good.
        let sent = elapsed()
        let pending = ApplyExchange(question: question, offsetSeconds: sent)
        exchanges.append(pending)

        let answer: ApplyAnswer
        do {
            answer = try await sidecar.applyAsk(
                sessionID: sessionID, problemID: problemID, question: question,
                // What is in the editor right now. The judge reads it only to
                // work out what a short question means.
                source: source,
                offsetSeconds: sent
            )
        } catch {
            let message = "The question did not reach the interviewer: \(error.localizedDescription)"
            failure = message
            resolve(pending.id, with: message)
            return
        }
        // An unjudged question is not a question asked badly. The server records
        // nothing when its judge is unavailable, so neither does this: counting
        // it would spend one of the learner's questions on a verdict that was
        // never reached, and score them for it.
        if answer.judgeUnavailable {
            failure = answer.text
            resolve(pending.id, with: answer.text)
            return
        }
        failure = nil
        resolve(pending.id, with: answer.text)
        questions.append(
            ApplyLedger.Question(
                t: elapsed(), text: question, revealedKeys: answer.revealedKeys
            )
        )
        askedCount += 1
    }

    /// Fill in the reply on an exchange already on screen.
    ///
    /// By id rather than by index: `exchanges` is observable and the view reads
    /// it while this runs, so nothing guarantees the pending one is still last.
    private func resolve(_ id: UUID, with answer: String) {
        guard let index = exchanges.firstIndex(where: { $0.id == id }) else { return }
        exchanges[index].answer = answer
    }

    /// Try one expression against the code in the editor.
    ///
    /// Not a run: nothing is added to the ledger, no check executes, and
    /// `runCount` does not move. A5's recovery window and the thrash measure
    /// both count runs, so recording exploration there would penalise exactly
    /// the behaviour this exists to encourage.
    public func tryExpression(_ expression: String, source current: String) async {
        guard phase != .idle, phase != .finished else { return }
        let trimmed = expression.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty, !isScratching else { return }
        isScratching = true
        defer { isScratching = false }

        do {
            let result = try await sidecar.applyScratch(
                problemID: problemID, source: current, expression: trimmed
            )
            scratches.append(result)
        } catch {
            scratches.append(
                ApplyScratch(
                    expression: trimmed,
                    unavailable: "that did not reach the runner: \(error.localizedDescription)"
                )
            )
        }
    }

    /// Note one burst of typing.
    ///
    /// Timestamped here rather than from `EditorEdit.offsetSeconds`, which is
    /// rebased to the editor's *attach* — in APPLY that is when coding begins,
    /// so it lags the session's zero by the whole clarifying phase. The
    /// session's own clock is the ledger's stated contract and is injectable.
    public func recordEdit(netChars: Int, line: Int? = nil, key: String? = nil) {
        guard phase != .idle, phase != .finished else { return }
        edits.append(
            ApplyLedger.Edit(t: elapsed(), netChars: netChars, line: line, key: key)
        )
    }

    /// Seconds between the last constraint surfaced and the next thing done.
    ///
    /// Silence, not elapsed time: measuring reveal->submit would charge the
    /// learner for every second spent writing the code the reveal prompted,
    /// which is the opposite of stalling (§3.5 — "thinking is not stalling").
    public var idleAfterLastReveal: Double {
        guard let reveal = questions.last(where: { !$0.revealedKeys.isEmpty })
        else { return 0 }
        let after = [
            questions.map(\.t).last(where: { $0 > reveal.t }),
            runs.map(\.t).last(where: { $0 > reveal.t }),
            edits.map(\.t).first(where: { $0 > reveal.t }),
        ].compactMap { $0 }.min()
        return (after ?? elapsed()) - reveal.t
    }

    public func beginCoding() {
        guard phase == .clarifying else { return }
        phase = .coding
    }

    /// Run the tests. A failure returns the session to `clarifying`, because a
    /// failing check means an ambiguity is still unresolved — that is the loop
    /// APPLY exists to train, not an error state.
    public func run(source newSource: String) async {
        guard phase == .coding || phase == .ready else { return }
        source = newSource
        let run: ApplyRun
        do {
            run = try await sidecar.applyRun(
                sessionID: sessionID, problemID: problemID, source: newSource,
                offsetSeconds: elapsed()
            )
        } catch {
            failure = "The checks did not run: \(error.localizedDescription)"
            return
        }
        failure = nil
        runCount += 1
        runs.append(ApplyLedger.Run(t: elapsed(), results: run.results))
        blocked = run.blocked
        output = run.output
        failedCount = run.results.filter { !$0.passed }.count
        // A blocked run never reached the checks, so it cannot be "ready":
        // zero results are zero failures, and reporting that as a pass is
        // exactly how a SyntaxError read as "every check passed".
        if run.blocked != nil {
            phase = .clarifying
        } else {
            phase = failedCount == 0 ? .ready : .clarifying
        }
    }

    public func submit() async {
        guard phase != .idle, phase != .finished else { return }
        // Stamped before the await, not after: the round-trip to the sidecar is
        // not the learner's time, and freezing the clock afterwards would bill
        // them for however long the save took.
        finishedAt = clock()
        let ledger = ApplyLedger(
            problemID: problemID,
            sessionID: sessionID,
            questions: questions,
            runs: runs,
            edits: edits,
            // The same instant the countdown froze at, not a second clock read
            // — the strip and the ledger must agree on when this ended.
            submittedAt: finishedAt.map { $0.timeIntervalSince(startedAt ?? $0) } ?? elapsed(),
            idleAfterLastReveal: idleAfterLastReveal,
            source: source
        )
        do {
            verdict = try await sidecar.applySubmit(ledger)
            failure = nil
        } catch {
            // The session still ends — the work is done and re-running it would
            // not help — but a lost ledger is said out loud rather than
            // presented as a completed session with no verdict behind it.
            failure = "The session could not be saved: \(error.localizedDescription)"
        }
        phase = .finished
    }

    private func elapsed() -> Double {
        guard let start = startedAt else { return 0 }
        return clock().timeIntervalSince(start)
    }
}

/// The end-of-session result. Only ever set once the session is over.
/// One withheld constraint, disclosed after the session ends.
///
/// The full disclosure is what makes a finished session teach anything: a
/// verdict naming a band and nothing else tells a learner they did badly and
/// not what they missed.
/// One row in the history list: enough to choose a session by, and no more.
///
/// Deliberately thin. The picker is visible before a problem has been
/// attempted, so it must not carry withheld constraints, reveals or the
/// disclosure — a learner browsing their history would otherwise read the
/// constraints of a problem they have not started. Those arrive from
/// `applySession(_:)` once a row is chosen.
public struct ApplySessionSummary: Sendable, Equatable, Identifiable {
    public var id: String { sessionID }
    public let sessionID: String
    public let problemID: String
    /// Human-readable, falling back to the raw id for a problem since removed.
    public let title: String
    public let startedAt: String
    /// False for a session abandoned without submitting. Listed, never hidden:
    /// a session the learner remembers starting that vanished from its own
    /// history would read as data loss.
    public let finished: Bool
    public let composite: Double
    /// Empty for an unfinished session — there is no band without a submit.
    public let band: String
    public let provisional: Bool
    public let asked: Int
    public let runs: Int
    /// Wall-clock seconds, from the last recorded event.
    public let duration: Double

    public init(
        sessionID: String, problemID: String, title: String, startedAt: String,
        finished: Bool, composite: Double, band: String, provisional: Bool,
        asked: Int, runs: Int, duration: Double
    ) {
        self.sessionID = sessionID
        self.problemID = problemID
        self.title = title
        self.startedAt = startedAt
        self.finished = finished
        self.composite = composite
        self.band = band
        self.provisional = provisional
        self.asked = asked
        self.runs = runs
        self.duration = duration
    }
}

public struct ApplyDisclosure: Sendable, Equatable, Identifiable {
    public var id: String { key }
    public let key: String
    /// The sentence the interviewer would have said, if asked.
    public let reveal: String
    public let critical: Bool
    /// True when a question landed on it during the session.
    public let found: Bool

    public init(key: String, reveal: String, critical: Bool, found: Bool) {
        self.key = key
        self.reveal = reveal
        self.critical = critical
        self.found = found
    }
}

/// One thing that happened during a session.
public struct ApplyTimelineEvent: Sendable, Equatable, Identifiable {
    public let id: UUID
    /// Elapsed seconds from the session's start.
    public let t: Double
    /// "question" or "run".
    public let kind: String
    public let text: String
    /// What a question landed on: a constraint key, "red_herring", or "".
    public let matched: String
    /// The judge's category for a question: "constraint", "prompt", "sweep",
    /// "stuck", "none". Empty for a run.
    public let detail: String
    public let passed: Int
    public let total: Int
    /// A run that never reached the checks. Distinct from 0 of 0 passing.
    public let blocked: Bool

    public init(
        id: UUID = UUID(),
        t: Double,
        kind: String,
        text: String = "",
        matched: String = "",
        detail: String = "",
        passed: Int = 0,
        total: Int = 0,
        blocked: Bool = false
    ) {
        self.id = id
        self.t = t
        self.kind = kind
        self.text = text
        self.matched = matched
        self.detail = detail
        self.passed = passed
        self.total = total
        self.blocked = blocked
    }
}

public struct ApplyVerdict: Sendable, Equatable {
    public let composite: Double
    public let band: String
    public let provisional: Bool
    /// Which axes could not be computed, by name.
    ///
    /// "Provisional" on its own is not actionable: a learner told only that the
    /// session did not count cannot tell whether they coded blind (A3) or the
    /// problem withheld nothing critical (A1). The sidecar has always sent
    /// these; the app simply had nowhere to put them.
    public let undefinedAxes: [String]

    /// Each computed axis's score, keyed by name ("A1", "A2", "A3", "A5"). An
    /// axis that could not be computed is absent here and named in
    /// `undefinedAxes` -- undefined is not zero.
    public let axes: [String: Double]

    /// Every question and run, oldest first.
    public let timeline: [ApplyTimelineEvent]

    /// Why each axis scored what it did, keyed by axis name. A bare 0.00 is
    /// indistinguishable from a bug, and "not scored" reads as something broken
    /// rather than as an axis the session gave nothing to measure.
    public let axisNotes: [String: String]

    /// Which problem this was.
    public let problemID: String

    /// What was withheld, what was found, and what was missed.
    public let disclosure: [ApplyDisclosure]

    public init(
        composite: Double,
        band: String,
        provisional: Bool,
        undefinedAxes: [String] = [],
        axes: [String: Double] = [:],
        timeline: [ApplyTimelineEvent] = [],
        axisNotes: [String: String] = [:],
        problemID: String = "",
        disclosure: [ApplyDisclosure] = []
    ) {
        self.composite = composite
        self.band = band
        self.provisional = provisional
        self.axes = axes
        self.timeline = timeline
        self.axisNotes = axisNotes
        self.problemID = problemID
        self.disclosure = disclosure
        self.undefinedAxes = undefinedAxes
    }
}
