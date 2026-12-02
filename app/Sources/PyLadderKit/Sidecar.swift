import Foundation

/// The swappable-organ seam between the Swift app and the `pyladderd` Python
/// sidecar: a small protocol plus the value types that cross it.
///
/// Mirrors cadence's `SessionDriver` convention — the protocol and every
/// request/result value it names live together in one public file, the
/// protocol stays tiny, and a scripted conformer in the test target lets the
/// dashboard/typing layers be exercised headlessly without spawning Python.
///
/// The three methods are the entire domain surface the sidecar exposes
/// (`next_atom`, `grade`, `review` from the server's `methods` handshake). ALL
/// protocol machinery — process launch, the readiness handshake, id
/// correlation, per-request timeout, crash restart, and orphan reaping — is
/// hidden behind these calls by the concrete `SidecarClient`; a conformer that
/// isn't a real process pays none of it.
public protocol Sidecar: RecallService {
    /// Ask the sidecar for the first unlocked+due atom at `now`, with its
    /// prompt generated deterministically from `seed`.
    func nextAtom(now: Date, seed: Int) async throws -> NextAtom

    /// Grade typed `source` against the atom's matcher spec + `bindings`.
    func grade(_ request: GradeRequest) async throws -> GradeResult

    /// Advance FSRS memory state for an atom and persist it.
    func review(_ request: ReviewRequest) async throws -> ReviewResult

    /// Persist a full graded attempt (source, bindings, timing) to the sidecar's
    /// durable attempts store, and return the structured grade verdict. This is
    /// what makes every attempt inspectable — including which bad character
    /// failed it. Fire-and-observe: the app already grades separately for the
    /// verdict UI; this call is the durable record.
    func recordAttempt(_ request: RecordAttemptRequest) async throws

    /// Fetch the skill constellation at `now` — the atom graph as nodes (with
    /// mastery state, depth, category, stability) plus per-category roll-ups —
    /// for the Progress screen's star-map.
    func constellation(now: Date) async throws -> Constellation

    /// Fetch review statistics at `now` — due count, maturity buckets, retention,
    /// and the day-by-day activity — for the review dashboard.
    func reviewStats(now: Date) async throws -> ReviewStats

    /// Fetch the all-time header read-model at `now` — the daily-practice streak
    /// (with its freeze budget), mastered count, and all-time best WPM. Durable,
    /// cross-session — unlike the per-session meters it replaces.
    func lifetimeStats(now: Date) async throws -> LifetimeStats

    /// Fetch one atom's durable track record at `now` — reps, passes, lapses,
    /// best WPM, and days-until (or overdue-since) its next review.
    func atomStats(atomID: Int, now: Date) async throws -> AtomStats
    func atomComplexity(atomID: Int) async throws -> AtomComplexity?

    /// Fetch the ladder read-model at `now` — every atom in ladder order, banded
    /// by tier, each with its mastery state and next-review timing. The linear
    /// "checklist" complement to the constellation's "map".
    func ladder(now: Date) async throws -> [LadderRow]

    /// Clear an atom's FSRS scheduling state back to never-reviewed, logging the
    /// reset. Undoes a penalty accrued from a since-fixed grader bug; attempts are
    /// kept. Returns the reset atom id.
    func resetAtom(atomID: Int, now: Date) async throws -> Int

    /// Remove an atom's newest attempt AND the review it caused, rebuilding
    /// the schedule from the attempts left. For a slip — a misspelt name —
    /// that should not lapse an atom the learner knows. `apply: false` returns
    /// the same result and writes nothing, so the change can be shown first.
    func undoLastAttempt(atomID: Int, now: Date, apply: Bool) async throws -> UndoResult

    /// Re-arm a concept's entry briefing so it is shown again. Costs no FSRS
    /// progress — it deletes the fired-once event and nothing else. The escape
    /// hatch for a briefing whose content was rewritten after the learner had
    /// already burnt its trigger. Returns true if an event was actually cleared.
    @discardableResult
    func resetBriefing(conceptKey: String) async throws -> Bool

    /// The memory-strength read-model behind the Progress charts: cohort counts,
    /// the stability histogram, the mastery projection, and the per-atom and
    /// per-category drill-downs. The sidecar owns the bucketing and the mastery
    /// threshold — the view renders what it computes and derives neither.
    func stability(now: Date) async throws -> StabilityView

    /// The concept-milestone surface. Pass `atomID` when about to SERVE that atom
    /// — first contact with a concept fires its entry briefing as a side effect,
    /// so the same atom served twice briefs once. Omit it to read state without
    /// firing anything.
    func conceptState(now: Date, atomID: Int?) async throws -> ConceptState

    // MARK: Proprioceptive Symbol Ladder (typing trainer)

    /// Ask which symbol to drill next in the typing ladder — the first symbol
    /// whose mastery gate isn't met, else the weakest already-passed one.
    func pslNextTarget(keyboardLanguage: String) async throws -> PslTarget

    /// Record one completed typing drill (its keystroke stream) and get back the
    /// server-computed verdict: whether it met the gate this run, its adjusted
    /// WPM, and its net accuracy.
    func pslRecordDrill(_ request: PslDrillRequest) async throws -> PslVerdict

    /// Fetch one symbol's typing track record — drill count, best adjusted WPM,
    /// and whether its mastery gate is satisfied — for the confidence bar.
    func pslSymbolStats(symbol: String) async throws -> PslSymbolStats

    /// The whole-ladder "where am I" snapshot for the Progress screen: every
    /// unlocked key's mix-level, its coverage toward the next level, the current
    /// focus, a plain-language "next up" line, and per-partner transition
    /// diagnostics. The sidecar (the scheduler) is the authority — the view
    /// renders this verbatim and computes no levels itself.
    func pslProgress(now: Date, keyboardLanguage: String) async throws -> PslProgress

    // APPLY. Declared here, not only in the extension below: a method that
    // exists solely in a protocol extension is statically dispatched, so a
    // conformer's own implementation is silently ignored and the default runs
    // instead. Declaring it makes the witness table carry it.
    //
    /// The problem to solve: its prompt, the red herrings this attempt shows,
    /// and how long the session runs. The withheld constraints and their assert
    /// ordinals stay in the sidecar — a value the app never receives cannot be
    /// leaked by any view.
    /// Every problem the learner may pick. Read from the curriculum file by the
    /// sidecar, so adding a problem there is enough to make it appear.
    func applyProblems() async throws -> [ApplyProblemSummary]

    // RECALL. Declared in the body for the same reason APPLY's verbs are: a
    // method living only in the extension is statically dispatched, so a
    // conformer's own implementation would be silently ignored.
    //
    /// Every deck, with its due count and coverage by tag.
    func recallDecks() async throws -> [RecallDeckSummary]

    /// The next card owed, withholding everything that answers it.
    /// `card` is nil when nothing is due — a fact, not a failure.
    func recallNext(deck: String?, tag: String?) async throws -> RecallNext

    /// The withheld half, once the learner has committed to an answer.
    /// `typed` is a three-way card's answers by field (E11), graded there.
    func recallReveal(cardKey: String, typed: [String: String]?) async throws -> RecallReveal

    /// Grade a card and reschedule it. `seconds` is how long it took, when known.
    /// `chosen` is the clicked option's index in the card's AUTHORED order;
    /// `typed` is a three-way card's answers by field (E11).
    func recallReview(
        cardKey: String, rating: RecallRating, seconds: Double?, chosen: Int?,
        typed: [String: String]?
    ) async throws -> RecallReviewResult

    /// Every clicked answer, newest first, with accuracy per deck.
    func recallHistory() async throws -> RecallHistory

    // EXERCISES. Declared in the body for the same reason the verbs above are:
    // a method living only in the extension is statically dispatched, so a
    // conformer's own implementation would be silently ignored.
    //
    /// Every authored exercise, for the picker.
    func exercises() async throws -> [ExerciseSummary]

    /// Prepare an exercise's workspace and say where it landed.
    ///
    /// Preparing is a copy, so this is a write, not a read — which is why
    /// listing and opening are two verbs rather than one. `reset` discards the
    /// learner's edits and re-seeds; without it an existing workspace is
    /// returned untouched.
    func exerciseOpen(id: String, reset: Bool) async throws -> ExerciseWorkspace

    func applyProblem(id: String) async throws -> ApplyProblem

    /// Ask the interviewer a question. The answer's `revealedKeys` is the
    /// session's bookkeeping for the ledger, never rendered.
    func applyAsk(sessionID: String, problemID: String, question: String, source: String, offsetSeconds: Double) async throws -> ApplyAnswer

    /// Run the tests. Returns a position and a verdict per check, never a
    /// reason — the assert source *is* the constraint the learner is meant to
    /// discover by asking.
    func applyRun(sessionID: String, problemID: String, source: String, offsetSeconds: Double) async throws -> ApplyRun

    /// Try one expression against the learner's own code. Runs no hidden check.
    func applyScratch(
        problemID: String, source: String, expression: String
    ) async throws -> ApplyScratch

    /// End the session, handing over the ledger for scoring.
    func applySubmit(_ ledger: ApplyLedger) async throws -> ApplyVerdict

    /// Every stored session, newest first. The history picker's source.
    func applySessions() async throws -> [ApplySessionSummary]

    /// One stored session, rescored from its ledger.
    func applySession(_ sessionID: String) async throws -> ApplyVerdict
}

/// The symbol the typing trainer wants drilled next, and the ladder stage it
/// belongs to (for the drill screen's header).
public struct PslTarget: Sendable, Equatable {
    public let symbol: String
    public let target: String
    public let stageName: String
    /// "symbol" (single-key drill) or "bigram" (two-key transition, Stage 5).
    public let kind: String
    /// The exact motor instruction for a single symbol — e.g. "right-ring".
    /// Empty for a bigram (it's a roll of two fingers, hinted differently).
    public let finger: String
    /// Whether the symbol needs a shift (held by the OPPOSITE-hand pinky).
    public let needsShift: Bool
    /// The full layout-aware motor cue — finger + reach direction/distance +
    /// shift-hand, generated by the sidecar for the detected keyboard layout.
    /// The professional instruction the drill displays.
    public let motorCue: String
    /// The spoken name of the glyph ("underscore"), so the drill can NAME its
    /// target rather than make the learner read it off a key cap — `_` and `-`
    /// are near-identical at a glance.
    public let symbolName: String
    /// The physical layout the cue was generated for ("ansi" / "iso").
    public let layout: String
    /// The mix level (1 = isolated; ≥2 = mixed with level-1 peers).
    public let level: Int
    /// The active set of glyphs this row draws from (for a mix; [symbol] for a single).
    public let active: [String]
    public var isBigram: Bool { kind == "bigram" }
    public var isMix: Bool { kind == "mix" }
    public init(
        symbol: String,
        target: String,
        stageName: String,
        kind: String = "symbol",
        finger: String = "",
        needsShift: Bool = false,
        motorCue: String = "",
        symbolName: String = "",
        layout: String = "ansi",
        level: Int = 1,
        active: [String] = []
    ) {
        self.symbol = symbol
        self.target = target
        self.stageName = stageName
        self.kind = kind
        self.finger = finger
        self.needsShift = needsShift
        self.motorCue = motorCue
        self.symbolName = symbolName
        self.layout = layout
        self.level = level
        self.active = active.isEmpty ? [symbol] : active
    }
}

/// One completed drill to persist. `keystrokes` is the captured stream; `target`
/// is the exact expected text (the repeated glyph for a symbol drill), so
/// accuracy is measured per character.
public struct PslDrillRequest: Sendable, Equatable {
    public let drillID: String
    public let timestamp: Date
    public let symbol: String
    public let target: String
    public let keystrokes: [Keystroke]
    /// The mix level and active set this row was drilled at — so the sidecar can
    /// attribute per-partner coverage for the mix-level gate.
    public let level: Int
    public let active: [String]
    public init(
        drillID: String, timestamp: Date, symbol: String, target: String,
        keystrokes: [Keystroke], level: Int = 1, active: [String] = []
    ) {
        self.drillID = drillID
        self.timestamp = timestamp
        self.symbol = symbol
        self.target = target
        self.keystrokes = keystrokes
        self.level = level
        self.active = active
    }
}

/// The server's verdict on a drill: did it meet the gate this run, and the two
/// headline numbers. `adjustedWordsPerMinute` = raw WPM x accuracy.
public struct PslVerdict: Sendable, Equatable {
    public let passedGate: Bool
    public let adjustedWordsPerMinute: Double
    public let netAccuracy: Double
    public init(passedGate: Bool, adjustedWordsPerMinute: Double, netAccuracy: Double) {
        self.passedGate = passedGate
        self.adjustedWordsPerMinute = adjustedWordsPerMinute
        self.netAccuracy = netAccuracy
    }
}

/// One symbol's typing track record — drives the per-symbol confidence bar.
public struct PslSymbolStats: Sendable, Equatable {
    public let symbol: String
    public let drills: Int
    public let bestAdjustedWordsPerMinute: Double
    public let mastered: Bool
    public init(symbol: String, drills: Int, bestAdjustedWordsPerMinute: Double, mastered: Bool) {
        self.symbol = symbol
        self.drills = drills
        self.bestAdjustedWordsPerMinute = bestAdjustedWordsPerMinute
        self.mastered = mastered
    }
}

/// The whole typing ladder's status — what Typing → Progress renders. All
/// level/coverage numbers are computed by the sidecar scheduler; this is a dumb
/// carrier. `focus` is the key the trainer will drill next (may be a not-yet-
/// unlocked key); `nextUp` is the server-authored one-liner explaining it.
public struct PslProgress: Sendable, Equatable {
    public let totalDrills: Int
    public let keysUnlocked: Int
    public let keysAtLevel2: Int
    public let requiredCoverage: Int
    public let focus: String?
    public let nextUp: String
    public let keys: [PslKeyProgress]
    public init(
        totalDrills: Int, keysUnlocked: Int, keysAtLevel2: Int,
        requiredCoverage: Int, focus: String?, nextUp: String,
        keys: [PslKeyProgress]
    ) {
        self.totalDrills = totalDrills
        self.keysUnlocked = keysUnlocked
        self.keysAtLevel2 = keysAtLevel2
        self.requiredCoverage = requiredCoverage
        self.focus = focus
        self.nextUp = nextUp
        self.keys = keys
    }
}

/// One key's rung on the mix ladder. `coverage` is `[have, need]` distinct clean
/// partners toward the next level; `coveredPartners`/`neededPartners` name them;
/// `transitions` is the per-partner diagnostic (which reach is still slow).
public struct PslKeyProgress: Sendable, Equatable, Identifiable {
    public var id: String { glyph }
    public let glyph: String
    public let level: Int
    public let unlocked: Bool
    /// True while the key is actively gathering coverage toward the NEXT level
    /// (its coverage bar shows labelled target reaches). False when it just
    /// reached its current level and hasn't drilled the next yet — the bar then
    /// shows the partners it CLEARED to get here, as a completed achievement.
    public let climbing: Bool
    public let drills: Int
    public let bestWordsPerMinute: Double
    public let recentAccuracy: Double
    public let coveredPartners: [String]
    public let neededPartners: [String]
    public let coverage: [Int]
    public let transitions: [PslTransition]
    public var coverageHave: Int { coverage.first ?? 0 }
    public var coverageNeed: Int { coverage.count > 1 ? coverage[1] : 0 }
    public init(
        glyph: String, level: Int, unlocked: Bool, climbing: Bool = true, drills: Int,
        bestWordsPerMinute: Double, recentAccuracy: Double,
        coveredPartners: [String], neededPartners: [String],
        coverage: [Int], transitions: [PslTransition]
    ) {
        self.glyph = glyph
        self.level = level
        self.unlocked = unlocked
        self.climbing = climbing
        self.drills = drills
        self.bestWordsPerMinute = bestWordsPerMinute
        self.recentAccuracy = recentAccuracy
        self.coveredPartners = coveredPartners
        self.neededPartners = neededPartners
        self.coverage = coverage
        self.transitions = transitions
    }
}

/// One key→partner reach in a mix, with its best fluency numbers and whether the
/// pairing has been cleared cleanly. `reactionMilliseconds` is the fastest
/// inbound latency onto the focus key; nil when no clean-enough sample exists.
public struct PslTransition: Sendable, Equatable, Identifiable {
    public var id: String { partner }
    public let partner: String
    public let clean: Bool
    /// The sidecar's own verdict that this reach is too slow (its reaction time
    /// exceeds the scheduler's gate). Server-computed so the view never hardcodes
    /// the retunable threshold.
    public let slow: Bool
    public let bestWordsPerMinute: Double
    public let reactionMilliseconds: Double?
    public let accuracy: Double
    public let attempts: Int
    public init(
        partner: String, clean: Bool, slow: Bool = false, bestWordsPerMinute: Double,
        reactionMilliseconds: Double?, accuracy: Double, attempts: Int
    ) {
        self.partner = partner
        self.clean = clean
        self.slow = slow
        self.bestWordsPerMinute = bestWordsPerMinute
        self.reactionMilliseconds = reactionMilliseconds
        self.accuracy = accuracy
        self.attempts = attempts
    }
}

/// One rung of the ladder — the linear, tier-banded progress checklist. `state`
/// reuses the constellation's mastery vocabulary; `daysUntilDue` is the legible
/// memory signal (positive = ahead, negative = overdue, nil = never reviewed).
public struct LadderRow: Sendable, Identifiable, Equatable {
    public let atomID: Int
    public let ladderOrder: Int
    public let rule: String
    public let concept: String
    public let tier: String
    public let difficulty: Int
    public let state: ConstellationNode.State
    public let daysUntilDue: Double?

    /// Which concept BRIEFING owns this atom — distinct from `concept` above,
    /// which is the atom's free-text category label. `nil` means no concept
    /// covers it, which is true of a third of the ladder and worth seeing.
    public let conceptKey: String?
    public let conceptTitle: String?
    /// Whether that briefing has already fired. Once it has, the screen never
    /// shows again — so a rewritten briefing needs this reset to be read.
    public let briefingSeen: Bool

    public var id: Int { atomID }

    public init(
        atomID: Int, ladderOrder: Int, rule: String, concept: String,
        tier: String, difficulty: Int, state: ConstellationNode.State,
        daysUntilDue: Double?,
        conceptKey: String? = nil, conceptTitle: String? = nil,
        briefingSeen: Bool = false
    ) {
        self.atomID = atomID
        self.ladderOrder = ladderOrder
        self.rule = rule
        self.concept = concept
        self.tier = tier
        self.difficulty = difficulty
        self.state = state
        self.daysUntilDue = daysUntilDue
        self.conceptKey = conceptKey
        self.conceptTitle = conceptTitle
        self.briefingSeen = briefingSeen
    }
}

/// The all-time header numbers — persisted across sessions, so they reflect real
/// multi-day progress rather than the current launch. The streak tolerates up to
/// `freezeBudget` missed days (earned partly by mastered atoms — durable memory
/// can afford skipped days); `activeToday` says whether today already counts.
///
/// `freezesLeft` and `frozenDays` are what make the number explainable. The
/// budget alone cannot: a run that has already spent every freeze still reports
/// the full budget, so a learner reading "6" beside a calendar with four holes in
/// it has no way to tell which holes the streak bridged. Both come from the same
/// backward walk that sets `streakDays`, so the header and the calendar cannot
/// disagree about which days were held.
public struct LifetimeStats: Sendable, Equatable {
    public let streakDays: Int
    public let longestStreakDays: Int
    public let freezeBudget: Int
    /// Of `freezeBudget`, how many the CURRENT run has not spent.
    public let freezesLeft: Int
    /// ISO-8601 days (`YYYY-MM-DD`) the current run bridged, newest first.
    public let frozenDays: [String]
    public let activeToday: Bool
    public let mastered: Int
    public let totalAtoms: Int
    public let bestWordsPerMinute: Double?
    public let totalAttempts: Int

    public init(
        streakDays: Int, longestStreakDays: Int, freezeBudget: Int,
        freezesLeft: Int = 0, frozenDays: [String] = [],
        activeToday: Bool, mastered: Int, totalAtoms: Int,
        bestWordsPerMinute: Double?, totalAttempts: Int
    ) {
        self.streakDays = streakDays
        self.longestStreakDays = longestStreakDays
        self.freezeBudget = freezeBudget
        self.freezesLeft = freezesLeft
        self.frozenDays = frozenDays
        self.activeToday = activeToday
        self.mastered = mastered
        self.totalAtoms = totalAtoms
        self.bestWordsPerMinute = bestWordsPerMinute
        self.totalAttempts = totalAttempts
    }
}

/// The cost of an atom's reference solution, per case, shown after the attempt.
public struct AtomComplexity: Sendable, Equatable {
    public struct Size: Sendable, Equatable { public let letter: String; public let meaning: String }
    /// One case: which input (`when`) gives which bound.
    public struct Case: Sendable, Equatable { public let name: String; public let bound: String; public let when: String }
    public struct Alternative: Sendable, Equatable {
        public let approach: String; public let note: String
        public let time: [Case]; public let space: [Case]
        /// The case named worst -- never just the last one, which may be amortized.
        public var worstTime: String? { time.first { $0.name == "worst" }?.bound }
        public var worstSpace: String? { space.first { $0.name == "worst" }?.bound }
    }
    public let sizes: [Size]
    /// Empty when the atom computes nothing ("n/a").
    public let time: [Case]
    public let space: [Case]
    public let why: String
    public let alternatives: [Alternative]

    static let caseOrder = ["best", "average", "worst", "amortized"]

    static func cases(_ json: JSONValue) -> [Case] {
        guard case .object(let raw) = json else { return [] }
        return caseOrder.compactMap { name in
            guard let entry = raw[name], let bound = entry["bound"].stringValue,
                  let when = entry["when"].stringValue else { return nil }
            return Case(name: name, bound: bound, when: when)
        }
    }

    /// nil for JSON null or a malformed field: an atom not yet backfilled
    /// simply shows no complexity block.
    init?(json: JSONValue) {
        guard let why = json["why"].stringValue, case .object(let rawSizes) = json["sizes"] else { return nil }
        self.why = why
        self.time = Self.cases(json["time"])
        self.space = Self.cases(json["space"])
        let reading = time.last { $0.name == "worst" }?.bound ?? ""
        self.sizes = rawSizes
            .compactMap { key, value in value.stringValue.map { Size(letter: key, meaning: $0) } }
            .sorted {
                (reading.range(of: $0.letter)?.lowerBound ?? reading.endIndex)
                    < (reading.range(of: $1.letter)?.lowerBound ?? reading.endIndex)
            }
        self.alternatives = (json["alternatives"].arrayValue ?? []).compactMap { alt in
            guard let approach = alt["approach"].stringValue, let note = alt["note"].stringValue else { return nil }
            return Alternative(approach: approach, note: note,
                               time: Self.cases(alt["time"]), space: Self.cases(alt["space"]))
        }
    }
}

/// One atom's track record — the per-atom history card. `daysUntilDue` is the one
/// legible memory signal (positive = review ahead, negative = overdue, nil =
/// never reviewed); raw FSRS stability/retrievability stay under the hood.
public struct AtomStats: Sendable, Equatable {
    public let atomID: Int
    public let reps: Int
    public let passes: Int
    public let lapses: Int
    public let bestWordsPerMinute: Double?
    public let reviewed: Bool
    public let daysUntilDue: Double?

    public init(
        atomID: Int, reps: Int, passes: Int, lapses: Int,
        bestWordsPerMinute: Double?, reviewed: Bool, daysUntilDue: Double?
    ) {
        self.atomID = atomID
        self.reps = reps
        self.passes = passes
        self.lapses = lapses
        self.bestWordsPerMinute = bestWordsPerMinute
        self.reviewed = reviewed
        self.daysUntilDue = daysUntilDue
    }
}

/// One day's practice, for the activity heatmap.
public struct DayActivity: Sendable, Identifiable, Equatable {
    public let date: String
    public let attempts: Int
    public let passed: Int
    public var id: String { date }
    public init(date: String, attempts: Int, passed: Int) {
        self.date = date; self.attempts = attempts; self.passed = passed
    }
}

/// The review dashboard's numbers: how much is fading, how durable, how active.
public struct ReviewStats: Sendable, Equatable {
    public let totalAtoms: Int
    public let reviewed: Int
    public let dueNow: Int
    public let new: Int
    public let learning: Int
    public let young: Int
    public let mature: Int
    public let averageRetention: Double
    public let targetRetention: Double
    public let activity: [DayActivity]

    public init(
        totalAtoms: Int, reviewed: Int, dueNow: Int, new: Int, learning: Int,
        young: Int, mature: Int, averageRetention: Double, targetRetention: Double,
        activity: [DayActivity]
    ) {
        self.totalAtoms = totalAtoms; self.reviewed = reviewed; self.dueNow = dueNow
        self.new = new; self.learning = learning; self.young = young; self.mature = mature
        self.averageRetention = averageRetention; self.targetRetention = targetRetention
        self.activity = activity
    }
}

/// One atom as a star in the constellation: where it sits (depth × category),
/// how it's doing (state), and how brightly it burns (stability → glow).
public struct ConstellationNode: Sendable, Identifiable, Equatable {
    public enum State: String, Sendable {
        case locked, available
        case inProgress = "in-progress"
        case learning, mastered, decaying
    }

    public let atomID: Int
    public let rule: String
    public let category: String
    public let difficulty: Int
    public let depth: Int
    public let state: State
    public let stability: Double
    public let prerequisites: [Int]

    public var id: Int { atomID }

    public init(
        atomID: Int, rule: String, category: String, difficulty: Int,
        depth: Int, state: State, stability: Double, prerequisites: [Int]
    ) {
        self.atomID = atomID
        self.rule = rule
        self.category = category
        self.difficulty = difficulty
        self.depth = depth
        self.state = state
        self.stability = stability
        self.prerequisites = prerequisites
    }
}

/// The whole star-map: every node, plus the per-category counts the section
/// headers roll up into progress bars.
public struct Constellation: Sendable, Equatable {
    public let nodes: [ConstellationNode]
    public let categories: [String: [String: Int]]

    public init(nodes: [ConstellationNode], categories: [String: [String: Int]]) {
        self.nodes = nodes
        self.categories = categories
    }
}

/// One attempt to persist: the atom, exactly what was typed, the concrete
/// bindings it had to match, and the timing facets for analytics.
public struct RecordAttemptRequest: Sendable {
    public let atomID: Int
    public let source: String
    public let bindings: [String: AtomValue]
    public let ts: String
    public let wordsPerMinute: Double
    public let corrections: Int
    public let pauses: Int
    public let seconds: Double

    public init(atomID: Int, source: String, bindings: [String: AtomValue],
                ts: String, wordsPerMinute: Double, corrections: Int,
                pauses: Int, seconds: Double) {
        self.atomID = atomID
        self.source = source
        self.bindings = bindings
        self.ts = ts
        self.wordsPerMinute = wordsPerMinute
        self.corrections = corrections
        self.pauses = pauses
        self.seconds = seconds
    }
}

/// A due atom with its freshly generated concrete prompt, as returned by the
/// sidecar's `next_atom`. `value` is a candidate answer value the prompt was
/// built around; it stays a JSON scalar (`AtomValue`) because the pools mix
/// ints, floats, strings, and bools.
public struct NextAtom: Sendable, Equatable {
    public let atomID: Int
    public let prompt: String
    public let name: String
    public let value: AtomValue
    public let graderType: String
    /// The atom's category -- what the Progress screen calls its topic.
    public let category: String
    public let seed: Int
    public let retrievability: Double
    /// True only when this atom has never been reviewed. Sent explicitly by the
    /// server because it is orthogonal to `retrievability` — a just-reviewed atom
    /// also sits at retrievability 1.0, so newness cannot be inferred from it.
    public let isNew: Bool

    public init(
        atomID: Int,
        prompt: String,
        name: String,
        value: AtomValue,
        graderType: String,
        category: String = "",
        seed: Int,
        retrievability: Double,
        isNew: Bool
    ) {
        self.atomID = atomID
        self.prompt = prompt
        self.name = name
        self.value = value
        self.graderType = graderType
        self.category = category
        self.seed = seed
        self.retrievability = retrievability
        self.isNew = isNew
    }
}

/// A request to grade one typed attempt. Mirrors the server's `grade` params:
/// the atom being drilled, the source the user typed, and the concrete
/// `bindings` the prompt was assembled with (so the grader knows what value the
/// answer should carry).
public struct GradeRequest: Sendable, Equatable {
    public let atomID: Int
    public let source: String
    public let bindings: [String: AtomValue]

    public init(atomID: Int, source: String, bindings: [String: AtomValue]) {
        self.atomID = atomID
        self.source = source
        self.bindings = bindings
    }
}

/// A request to record a review outcome and advance the atom's FSRS state.
/// `grade` is the FSRS rating (1 = again/lapse … 4 = easy); `reviewDate` is
/// when the review happened.
public struct ReviewRequest: Sendable, Equatable {
    public let atomID: Int
    public let grade: Int
    public let reviewDate: Date

    public init(atomID: Int, grade: Int, reviewDate: Date) {
        self.atomID = atomID
        self.grade = grade
        self.reviewDate = reviewDate
    }
}

/// The FSRS outcome the sidecar returns from `review`: the scheduled next
/// interval, whether this was a lapse, and the advanced memory state.
public struct ReviewResult: Sendable, Equatable {
    public let nextIntervalDays: Int
    public let isLapse: Bool
    public let stability: Double
    public let difficulty: Double
    /// ISO-8601 timestamps the Python scheduler emits for the memory state.
    public let lastReview: String
    public let due: String

    public init(
        nextIntervalDays: Int,
        isLapse: Bool,
        stability: Double,
        difficulty: Double,
        lastReview: String,
        due: String
    ) {
        self.nextIntervalDays = nextIntervalDays
        self.isLapse = isLapse
        self.stability = stability
        self.difficulty = difficulty
        self.lastReview = lastReview
        self.due = due
    }
}

extension Sidecar {
    /// Unlike the APPLY defaults above, this returns nil rather than trapping:
    /// an atom without complexity is a valid state (the backfill is gradual),
    /// and the preview doubles render the verdict card that asks for it.
    public func atomComplexity(atomID: Int) async throws -> AtomComplexity? { nil }

    /// APPLY's four verbs, defaulted so the flat protocol does not force every
    /// existing double to grow four stubs it never calls. `Sidecar` is one flat
    /// protocol — the real client and both preview doubles conform to all of it
    /// — so a new verb without a default is a compile error in every scripted
    /// conformer in the test suite.
    ///
    /// The defaults trap rather than return empty: a session that reached one of
    /// these against a double that never scripted it is a test asserting nothing,
    /// and should say so loudly instead of quietly passing.
    public func applyProblems() async throws -> [ApplyProblemSummary] {
        fatalError("applyProblems is not implemented by this Sidecar")
    }

    public func applyProblem(id: String) async throws -> ApplyProblem {
        fatalError("applyProblem is not implemented by this Sidecar")
    }

    public func applyAsk(sessionID: String, problemID: String, question: String, source: String, offsetSeconds: Double) async throws -> ApplyAnswer {
        fatalError("applyAsk is not implemented by this Sidecar")
    }

    public func applyRun(sessionID: String, problemID: String, source: String, offsetSeconds: Double) async throws -> ApplyRun {
        fatalError("applyRun is not implemented by this Sidecar")
    }

    public func applyScratch(
        problemID: String, source: String, expression: String
    ) async throws -> ApplyScratch {
        fatalError("applyScratch is not implemented by this Sidecar")
    }

    public func applySubmit(_ ledger: ApplyLedger) async throws -> ApplyVerdict {
        fatalError("applySubmit is not implemented by this Sidecar")
    }

    /// Empty, not fatal — unlike every other default in this extension.
    ///
    /// History is a read-only query that no preview or test double exercises,
    /// and the screen renders "No sessions yet." for an empty list, which is
    /// the truth for a double that stores nothing. Trapping instead would make
    /// merely *opening* Results crash any harness using a stub.
    public func applySessions() async throws -> [ApplySessionSummary] { [] }

    public func applySession(_ sessionID: String) async throws -> ApplyVerdict {
        fatalError("applySession is not implemented by this Sidecar")
    }

    /// Preview and test doubles conform to `Sidecar` to exercise the drill loop,
    /// which has nothing to do with memory strength. Defaulting to an empty view
    /// keeps every one of them from carrying a stub it does not use; the real
    /// client overrides this, and a chart fed the empty view renders "no data"
    /// rather than a wrong number.
    public func stability(now: Date) async throws -> StabilityView { .empty }

    /// Preview and test doubles drill without milestones; the real client
    /// overrides this, and an empty state renders no card at all.
    public func conceptState(now: Date, atomID: Int?) async throws -> ConceptState { .empty }

    /// Empty, not fatal — the `applySessions` case exactly.
    ///
    /// This is what the Decks screen calls on entering RECALL, before the
    /// learner has done anything. An empty list is the honest answer for a
    /// double that holds no decks, and trapping would crash any harness merely
    /// *opening* the screen.
    public func recallDecks() async throws -> [RecallDeckSummary] { [] }

    /// The three below trap rather than return empty, for the reason the APPLY
    /// verbs do: a session that reached one of these against a double that
    /// never scripted it is a test asserting nothing, and should say so loudly.
    /// Unlike `recallDecks`, none of them runs from merely opening a screen.
    public func recallNext(deck: String?, tag: String?) async throws -> RecallNext {
        fatalError("recallNext is not implemented by this Sidecar")
    }

    public func recallReveal(cardKey: String, typed: [String: String]?) async throws -> RecallReveal {
        fatalError("recallReveal is not implemented by this Sidecar")
    }

    public func recallReview(
        cardKey: String, rating: RecallRating, seconds: Double?, chosen: Int?,
        typed: [String: String]?
    ) async throws -> RecallReviewResult {
        fatalError("recallReview is not implemented by this Sidecar")
    }

    /// Traps, like the RECALL verbs above: only an explicit menu action reaches
    /// it, so a double that never scripted it is a test asserting nothing.
    public func undoLastAttempt(atomID: Int, now: Date, apply: Bool) async throws -> UndoResult {
        fatalError("undoLastAttempt is not implemented by this Sidecar")
    }

    /// Empty, not fatal — `recallDecks` exactly: the Progress lens calls it on
    /// opening, before the learner has done anything.
    public func recallHistory() async throws -> RecallHistory { .empty }

    /// Empty, not fatal — `recallDecks` exactly. The picker calls this on
    /// entering EXERCISES, before the learner has done anything, so trapping
    /// would crash any harness merely *opening* the screen.
    public func exercises() async throws -> [ExerciseSummary] { [] }

    /// Traps, because nothing calls it from merely opening a screen: reaching
    /// it against a double that never scripted it is a test asserting nothing.
    public func exerciseOpen(id: String, reset: Bool) async throws -> ExerciseWorkspace {
        fatalError("exerciseOpen is not implemented by this Sidecar")
    }
}

/// The mastery threshold, in days of FSRS stability. Mirrors
/// `MATURE_STABILITY_DAYS` in the sidecar, which stays the authority — this
/// exists so a view can render *progress toward* the line without a round trip.
public let masteryStabilityDays: Double = 21

/// How far a stability sits toward mastery, 0…1, on a LOG scale.
///
/// Stability grows multiplicatively — each successful review multiplies it — so
/// a linear share lies about the work left: 2 → 21 days takes several reviews
/// but reads as "10% done", while 19.9 → 21 takes one and reads as nearly full.
/// The sidecar scales the Progress screen's bars this way; this is the same
/// curve, so the verdict and the charts always agree.
public func masteryProgress(stability: Double) -> Double {
    guard stability > 0 else { return 0 }
    if stability >= masteryStabilityDays { return 1 }
    return min(log1p(stability) / log1p(masteryStabilityDays), 1)
}

/// The memory-strength snapshot behind the Progress charts. Every number here is
/// computed by the sidecar; this is a dumb carrier so the charts can never
/// disagree with the mastered count in the header above them.
public struct StabilityView: Sendable, Equatable {
    public let totalAtoms: Int
    public let reviewed: Int
    public let cohorts: StabilityCohorts
    public let histogram: [StabilityBucket]
    /// The replayed past, oldest first, ending at today (`dayOffset == 0`).
    public let history: [StabilityProjectionPoint]
    /// The forecast, starting at today — so `history.last` and `projection.first`
    /// are the same point and the two draw as one continuous line.
    public let projection: [StabilityProjectionPoint]
    public let atoms: [StabilityAtomRow]
    public let categories: [StabilityCategoryCell]
    public init(
        totalAtoms: Int, reviewed: Int, cohorts: StabilityCohorts,
        histogram: [StabilityBucket], history: [StabilityProjectionPoint] = [],
        projection: [StabilityProjectionPoint],
        atoms: [StabilityAtomRow], categories: [StabilityCategoryCell]
    ) {
        self.totalAtoms = totalAtoms
        self.reviewed = reviewed
        self.cohorts = cohorts
        self.histogram = histogram
        self.history = history
        self.projection = projection
        self.atoms = atoms
        self.categories = categories
    }

    /// Nothing reviewed yet — what a chart renders before any data exists.
    public static let empty = StabilityView(
        totalAtoms: 0, reviewed: 0,
        cohorts: StabilityCohorts(mastered: 0, almost: 0, building: 0, fresh: 0),
        histogram: [], projection: [], atoms: [], categories: []
    )
}

/// The headline bands. `almost` is the cohort within one successful review of
/// mastery — the number that explains a "stuck" mastered count.
public struct StabilityCohorts: Sendable, Equatable {
    public let mastered: Int
    public let almost: Int
    public let building: Int
    public let fresh: Int
    public init(mastered: Int, almost: Int, building: Int, fresh: Int) {
        self.mastered = mastered
        self.almost = almost
        self.building = building
        self.fresh = fresh
    }
}

/// One histogram bar. Buckets are anchored so the mastery threshold falls on a
/// boundary — `mastered` is therefore true for the whole bar or none of it, and
/// no bar ever mixes almost-mastered atoms with mastered ones.
public struct StabilityBucket: Sendable, Equatable, Identifiable {
    public var id: Int { startDay }
    public let startDay: Int
    public let endDay: Int
    public let count: Int
    public let mastered: Bool
    public init(startDay: Int, endDay: Int, count: Int, mastered: Bool) {
        self.startDay = startDay
        self.endDay = endDay
        self.count = count
        self.mastered = mastered
    }
}

/// One point on the mastery curve. `dayOffset` is signed and relative to today:
/// negative is replayed history, 0 is now, positive is forecast.
public struct StabilityProjectionPoint: Sendable, Equatable, Identifiable {
    public var id: Int { dayOffset }
    public let dayOffset: Int
    public let mastered: Int
    public init(dayOffset: Int, mastered: Int) {
        self.dayOffset = dayOffset
        self.mastered = mastered
    }
}

/// One atom's memory strength. `progress` is LOG-scaled toward mastery, because
/// stability grows multiplicatively — on a linear bar, equal widths would mean
/// wildly different amounts of remaining work.
public struct StabilityAtomRow: Sendable, Equatable, Identifiable {
    public var id: Int { atomID }
    public let atomID: Int
    public let rule: String
    public let category: String
    public let stability: Double
    public let progress: Double
    public let mastered: Bool
    public let daysUntilDue: Double
    /// False for an atom with no memory state — listed so a topic can show what
    /// is still coming, but carrying no measurement. Charts filter these out.
    public let reviewed: Bool
    public init(
        atomID: Int, rule: String, category: String, stability: Double,
        progress: Double, mastered: Bool, daysUntilDue: Double, reviewed: Bool = true
    ) {
        self.atomID = atomID
        self.rule = rule
        self.category = category
        self.stability = stability
        self.progress = progress
        self.mastered = mastered
        self.daysUntilDue = daysUntilDue
        self.reviewed = reviewed
    }
}

/// Three nested counts for one topic: `mastered ⊆ reviewed ⊆ total`. EVERY
/// category is present, including untouched ones — with `total` as the
/// denominator a "0 of 23" row reports coverage rather than false weakness.
public struct StabilityCategoryCell: Sendable, Equatable, Identifiable {
    public var id: String { category }
    public let category: String
    public let reviewed: Int
    public let mastered: Int
    public let total: Int
    public init(category: String, reviewed: Int, mastered: Int, total: Int) {
        self.category = category
        self.reviewed = reviewed
        self.mastered = mastered
        self.total = total
    }
}

/// A JSON scalar from an atom's name/value pools. The pools mix types (a value
/// might be `7`, `3.14`, `"hello"`, or `true`), so we carry the scalar without
/// flattening it to a string — the sidecar echoes exact values into `bindings`.
public enum AtomValue: Sendable, Equatable, Hashable {
    case int(Int)
    case double(Double)
    case string(String)
    case bool(Bool)
    case null
}

extension AtomValue: Codable {
    public init(from decoder: Decoder) throws {
        let container = try decoder.singleValueContainer()
        if container.decodeNil() {
            self = .null
        } else if let value = try? container.decode(Bool.self) {
            self = .bool(value)
        } else if let value = try? container.decode(Int.self) {
            self = .int(value)
        } else if let value = try? container.decode(Double.self) {
            self = .double(value)
        } else if let value = try? container.decode(String.self) {
            self = .string(value)
        } else {
            throw DecodingError.dataCorruptedError(
                in: container,
                debugDescription: "unsupported atom value scalar"
            )
        }
    }

    public func encode(to encoder: Encoder) throws {
        var container = encoder.singleValueContainer()
        switch self {
        case .int(let value): try container.encode(value)
        case .double(let value): try container.encode(value)
        case .string(let value): try container.encode(value)
        case .bool(let value): try container.encode(value)
        case .null: try container.encodeNil()
        }
    }
}

/// The single typed error every `Sidecar` failure surfaces as. The reliability
/// contract's whole point is that a caller gets one of these, deterministically
/// and within the timeout — it NEVER hangs and never leaks a lower-level throw.
public enum SidecarError: Error, Sendable, Equatable {
    /// The sidecar could not be launched (spawn failed, `uv`/`pyladderd`
    /// missing). Carries the underlying reason.
    case launchFailed(String)

    /// The startup readiness handshake never arrived, or the child died before
    /// sending it.
    case handshakeFailed(String)

    /// The child announced a protocol version this client does not speak. The
    /// client refuses to start rather than desync mid-grade.
    case protocolMismatch(expected: Int, actual: Int)

    /// A request outlived its per-request deadline. The waiter was removed
    /// first, so any late reply is treated as an orphan, not a wrong resolve.
    case timedOut(method: String, seconds: Double)

    /// The child exited (crash or clean) with in-flight requests. Every pending
    /// caller is failed with this immediately rather than left hanging.
    case childExited(code: Int32?)

    /// The sidecar returned a typed error response (`ok:false`). `type` is the
    /// server's stable slug (`unknown_atom`, `invalid_params`, …).
    case sidecarRejected(type: String, message: String)

    /// A response could not be decoded into the expected result shape.
    case malformedResponse(String)
}

/// What undoing an atom's last attempt removes, and the schedule it leaves.
public struct UndoResult: Sendable, Equatable {
    public let atomID: Int
    /// When the removed attempt was made, as the sidecar logged it.
    public let undoneTimestamp: String
    public let passed: Bool
    public let attemptsLeft: Int
    /// Nil when no attempt is left: the atom is new again.
    public let stability: Double?
    public let difficulty: Double?
    public let due: String?

    public init(
        atomID: Int, undoneTimestamp: String, passed: Bool, attemptsLeft: Int,
        stability: Double?, difficulty: Double?, due: String?
    ) {
        self.atomID = atomID
        self.undoneTimestamp = undoneTimestamp
        self.passed = passed
        self.attemptsLeft = attemptsLeft
        self.stability = stability
        self.difficulty = difficulty
        self.due = due
    }

    /// One sentence for the confirmation dialog: what goes, and what is left.
    /// Times are cut from the sidecar's ISO strings rather than reformatted, so
    /// the dialog shows exactly the timestamp the log holds.
    public var summary: String {
        let when = undoneTimestamp.prefix(16).replacingOccurrences(of: "T", with: " ")
        let removed = "Removes the \(passed ? "pass" : "fail") from \(when)."
        guard let stability else {
            return removed + " No attempt is left, so the atom is new again."
        }
        let days = String(format: "%.1f", stability)
        let dueDay = due.map { ", due \($0.prefix(10))" } ?? ""
        return removed + " The schedule goes back to stability \(days) days\(dueDay)."
    }
}
