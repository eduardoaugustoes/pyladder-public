import Foundation
import Testing

@testable import PyLadderKit

/// The review loop: ask, reveal, rate, next.
///
/// Two properties carry the weight. **The answer is not in view state before
/// `reveal()`** — `.asking` holds a card that structurally cannot contain one,
/// so this asserts the phase rather than the type. And **every transition is
/// awaitable**: nothing detached, because `PslSession` fires
/// `Task { await self.finish() }` from a synchronous method and its tests sleep
/// to catch up, failing roughly one run in three (`ApplySession.swift:359-362`).
@Suite("RECALL session drives the review loop")
@MainActor
struct RecallSessionTests {
    /// A scripted sidecar. Records what it was handed, because a double that
    /// ignores its arguments is how APPLY shipped sending no `problem_id` at
    /// all — the server rejected every call and neither side could see it
    /// (`ApplySessionTests.swift:53-56`).
    final class ScriptedSidecar: RecallOnlySidecar, @unchecked Sendable {
        let queue: [RecallNext]
        let reveal: RecallReveal
        private(set) var index = 0
        private(set) var reviewedCards: [String] = []
        private(set) var sentGrades: [Int] = []
        private(set) var sentSeconds: [Double?] = []
        private(set) var sentChoices: [Int?] = []
        private(set) var revealedCards: [String] = []
        private(set) var revealedTyped: [[String: String]?] = []
        private(set) var sentTyped: [[String: String]?] = []

        init(queue: [RecallNext], reveal: RecallReveal = .fixture) {
            self.queue = queue
            self.reveal = reveal
        }

        /// The tags this double was asked for. Recorded because a double that
        /// drops its arguments is how APPLY shipped sending no problem_id at
        /// all — and a drill that silently ignored its tag would look identical
        /// to one that worked.
        private(set) var requestedTags: [String?] = []

        func recallNext(deck: String?, tag: String?) async throws -> RecallNext {
            requestedTags.append(tag)
            defer { index += 1 }
            return index < queue.count ? queue[index] : RecallNext(card: nil, remaining: 0)
        }

        func recallReveal(cardKey: String, typed: [String: String]?) async throws -> RecallReveal {
            revealedCards.append(cardKey)
            revealedTyped.append(typed)
            return reveal
        }

        func recallReview(
            cardKey: String, rating: RecallRating, seconds: Double?, chosen: Int?,
            typed: [String: String]?
        ) async throws -> RecallReviewResult {
            reviewedCards.append(cardKey)
            sentTyped.append(typed)
            sentChoices.append(chosen)
            sentGrades.append(rating.grade)
            sentSeconds.append(seconds)
            return RecallReviewResult(
                cardKey: cardKey, nextIntervalDays: 1, isLapse: rating == .again, due: nil,
                correct: nil
            )
        }
    }

    /// A sidecar that fails every call, for the error path.
    final class BrokenSidecar: RecallOnlySidecar, @unchecked Sendable {
        struct Boom: Error {}
        func recallNext(deck: String?, tag: String?) async throws -> RecallNext { throw Boom() }
    }

    /// Options kept in authored order unless a test says otherwise, so the
    /// tests that are not about shuffling do not depend on a random draw.
    private static func session(
        _ sidecar: Sidecar,
        now: Date = Date(timeIntervalSince1970: 0),
        shuffle: @escaping @Sendable ([Int]) -> [Int] = { $0 }
    ) -> RecallSession {
        RecallSession(recallService: sidecar, clock: { now }, shuffle: shuffle)
    }

    @Test("a fresh session is idle and shows nothing")
    func startsIdle() {
        let session = Self.session(ScriptedSidecar(queue: []))

        #expect(session.phase == .idle)
    }

    @Test("loading a card puts it in view, asking")
    func loadsACard() async {
        let sidecar = ScriptedSidecar(queue: [RecallNext(card: .fixture, remaining: 7)])
        let session = Self.session(sidecar)

        await session.loadNext()

        #expect(session.phase == .asking(.fixture))
        #expect(session.remaining == 7)
    }

    /// The property the whole mode rests on.
    @Test("nothing in view state answers the card before reveal")
    func answerIsNotInViewBeforeReveal() async {
        let sidecar = ScriptedSidecar(queue: [RecallNext(card: .fixture, remaining: 1)])
        let session = Self.session(sidecar)

        await session.loadNext()

        #expect(session.reveal == nil)
        guard case .asking = session.phase else {
            Issue.record("expected .asking, got \(session.phase)")
            return
        }
    }

    @Test("revealing brings back the withheld half")
    func revealsTheAnswer() async {
        let sidecar = ScriptedSidecar(queue: [RecallNext(card: .fixture, remaining: 1)])
        let session = Self.session(sidecar)
        await session.loadNext()

        await session.reveal()

        #expect(session.reveal?.back == RecallReveal.fixture.back)
        #expect(sidecar.revealedCards == [RecallCard.fixture.cardKey])
        guard case .revealed = session.phase else {
            Issue.record("expected .revealed, got \(session.phase)")
            return
        }
    }

    /// Every rating must reach the sidecar as itself.
    ///
    /// `Grade.HARD` and `Grade.EASY` have been accepted by the scheduler since
    /// it was written and never sent — `TypingSession.swift:256-258` emits only
    /// 3 and 1 because a drill is binary. This is the first input shape in the
    /// app's history that can send all four, so each gets an assertion.
    @Test("each rating reaches the sidecar unchanged", arguments: RecallRating.allCases)
    func ratingsReachTheSidecar(rating: RecallRating) async {
        let sidecar = ScriptedSidecar(
            queue: [RecallNext(card: .fixture, remaining: 2), RecallNext(card: .other, remaining: 1)]
        )
        let session = Self.session(sidecar)
        await session.loadNext()
        await session.reveal()

        await session.rate(rating)

        #expect(sidecar.sentGrades == [rating.grade])
        #expect(sidecar.reviewedCards == [RecallCard.fixture.cardKey])
    }

    @Test("rating advances to the next card")
    func ratingAdvances() async {
        let sidecar = ScriptedSidecar(
            queue: [RecallNext(card: .fixture, remaining: 2), RecallNext(card: .other, remaining: 1)]
        )
        let session = Self.session(sidecar)
        await session.loadNext()
        await session.reveal()

        await session.rate(.good)

        #expect(session.phase == .asking(.other))
        #expect(session.reveal == nil, "the previous card's answer is still in view")
    }

    /// An empty queue is a state, not an error.
    @Test("an empty queue finishes rather than failing")
    func emptyQueueFinishes() async {
        let session = Self.session(ScriptedSidecar(queue: [RecallNext(card: nil, remaining: 0)]))

        await session.loadNext()

        #expect(session.phase == .caughtUp)
    }

    @Test("a failing sidecar surfaces the failure instead of hanging")
    func failureIsVisible() async {
        let session = Self.session(BrokenSidecar())

        await session.loadNext()

        guard case .failed = session.phase else {
            Issue.record("expected .failed, got \(session.phase)")
            return
        }
    }

    /// Rating before revealing must not grade the card.
    ///
    /// The learner has not seen the answer, so a grade at that point measures
    /// nothing. Ignoring it keeps a stray keypress from burning a card's
    /// schedule.
    @Test("rating before reveal does nothing")
    func rateBeforeRevealIsIgnored() async {
        let sidecar = ScriptedSidecar(queue: [RecallNext(card: .fixture, remaining: 1)])
        let session = Self.session(sidecar)
        await session.loadNext()

        await session.rate(.good)

        #expect(sidecar.sentGrades.isEmpty)
    }

    /// A session scoped to one tag must ask for that tag.
    ///
    /// The Decks lens drills into a tag by constructing a session with it; if
    /// the session dropped it, the drill would serve the whole deck while
    /// looking exactly like it worked.
    @Test("a tag-scoped session asks the sidecar for that tag")
    func forwardsItsTag() async {
        let sidecar = ScriptedSidecar(queue: [RecallNext(card: .fixture, remaining: 1)])
        let session = RecallSession(
            recallService: sidecar, clock: { Date(timeIntervalSince1970: 0) }, tag: "rpo"
        )

        await session.loadNext()

        #expect(sidecar.requestedTags == ["rpo"])
    }

    /// How long the card took, measured from the clock rather than guessed.
    @Test("the time spent on a card is reported with its grade")
    func reportsSecondsSpent() async {
        let sidecar = ScriptedSidecar(
            queue: [RecallNext(card: .fixture, remaining: 1)]
        )
        let clock = MovableClock(Date(timeIntervalSince1970: 100))
        let session = RecallSession(recallService: sidecar, clock: { clock.now })
        await session.loadNext()
        clock.now = Date(timeIntervalSince1970: 112.5)
        await session.reveal()

        await session.rate(.good)

        #expect(sidecar.sentSeconds == [12.5])
    }
}

/// Clicking an option: the pick is the answer, and it reveals the card.
///
/// The options are shown shuffled, so the position on screen and the position
/// in the authored card differ. The session hands the view the authored index
/// for each row, and sends that index — never the screen position — with the
/// grade. A mix-up here would mark every shuffled answer wrong.
@Suite("RECALL session takes a clicked option as the answer")
@MainActor
struct RecallChoiceTests {
    typealias ScriptedSidecar = RecallSessionTests.ScriptedSidecar

    private static func session(
        _ sidecar: Sidecar, shuffle: @escaping @Sendable ([Int]) -> [Int] = { $0 }
    ) -> RecallSession {
        RecallSession(
            recallService: sidecar, clock: { Date(timeIntervalSince1970: 0) }, shuffle: shuffle
        )
    }

    @Test("options are shown in the order the shuffle gives")
    func optionsAreShuffled() async {
        let sidecar = ScriptedSidecar(queue: [RecallNext(card: .fixture, remaining: 1)])
        let session = Self.session(sidecar, shuffle: { $0.reversed() })

        await session.loadNext()

        #expect(session.order == [1, 0])
    }

    @Test("choosing an option reveals the card and remembers the pick")
    func choosingReveals() async {
        let sidecar = ScriptedSidecar(queue: [RecallNext(card: .fixture, remaining: 1)])
        let session = Self.session(sidecar)
        await session.loadNext()

        await session.choose(1)

        #expect(session.chosen == 1)
        #expect(session.reveal == .fixture)
        #expect(session.phase == .revealed(.fixture))
    }

    @Test("the grade carries the authored index of the pick, not its screen position")
    func sendsTheAuthoredIndex() async {
        let sidecar = ScriptedSidecar(queue: [RecallNext(card: .fixture, remaining: 1)])
        let session = Self.session(sidecar, shuffle: { $0.reversed() })
        await session.loadNext()

        // The first row on screen is authored option 1.
        await session.choose(session.order[0])
        await session.rate(.again)

        #expect(sidecar.sentChoices == [1])
    }

    @Test("a pick cannot be changed once the answer is out")
    func pickIsFinal() async {
        let sidecar = ScriptedSidecar(queue: [RecallNext(card: .fixture, remaining: 1)])
        let session = Self.session(sidecar)
        await session.loadNext()
        await session.choose(1)

        await session.choose(0)

        #expect(session.chosen == 1)
        #expect(sidecar.revealedCards.count == 1)
    }

    @Test("a pick that names no option is ignored")
    func outOfRangePickIsIgnored() async {
        let sidecar = ScriptedSidecar(queue: [RecallNext(card: .fixture, remaining: 1)])
        let session = Self.session(sidecar)
        await session.loadNext()

        await session.choose(5)

        #expect(session.chosen == nil)
        #expect(session.phase == .asking(.fixture))
    }

    @Test("showing the answer without a pick sends no choice")
    func revealWithoutPick() async {
        let sidecar = ScriptedSidecar(queue: [RecallNext(card: .fixture, remaining: 1)])
        let session = Self.session(sidecar)
        await session.loadNext()
        await session.reveal()

        await session.rate(.again)

        #expect(sidecar.sentChoices == [nil])
    }

    @Test("the next card starts with no pick")
    func nextCardStartsClean() async {
        let sidecar = ScriptedSidecar(
            queue: [RecallNext(card: .fixture, remaining: 2), RecallNext(card: .other, remaining: 1)]
        )
        let session = Self.session(sidecar)
        await session.loadNext()
        await session.choose(0)

        await session.rate(.good)

        #expect(session.chosen == nil)
        #expect(session.order == [], "the new card has no options, so no order")
    }

    // Three-way cards (engine item E11): one typed result per program.

    @Test("checking a three-way card sends the typed answers to reveal and review")
    func threeWaySendsTyped() async {
        let sidecar = ScriptedSidecar(queue: [RecallNext(card: .threeWay, remaining: 1)])
        let session = Self.session(sidecar)
        await session.loadNext()
        session.typed = ["python": "False", "php": "bool(true)", "hack": "bool(false)"]

        await session.check()
        session.typed["hack"] = "edited after the check"
        await session.rate(.good)

        let sent = ["python": "False", "php": "bool(true)", "hack": "bool(false)"]
        #expect(sidecar.revealedTyped == [sent])
        #expect(sidecar.sentTyped == [sent], "the review grades what was checked")
    }

    @Test("a three-way card is not checked while a field is blank")
    func threeWayNeedsEveryField() async {
        let sidecar = ScriptedSidecar(queue: [RecallNext(card: .threeWay, remaining: 1)])
        let session = Self.session(sidecar)
        await session.loadNext()
        session.typed = ["python": "False", "php": "  ", "hack": "bool(false)"]

        await session.check()

        #expect(sidecar.revealedCards == [])
        #expect(session.phase == .asking(.threeWay))
    }

    @Test("check does nothing on a card that is not three-way")
    func checkIgnoresOtherCards() async {
        let sidecar = ScriptedSidecar(queue: [RecallNext(card: .fixture, remaining: 1)])
        let session = Self.session(sidecar)
        await session.loadNext()
        session.typed = ["python": "a", "php": "b", "hack": "c"]

        await session.check()

        #expect(sidecar.revealedCards == [])
    }

    @Test("showing a three-way answer without typing sends no answers")
    func threeWayShowAnswerSendsNothing() async {
        let sidecar = ScriptedSidecar(queue: [RecallNext(card: .threeWay, remaining: 1)])
        let session = Self.session(sidecar)
        await session.loadNext()

        await session.reveal()
        await session.rate(.again)

        #expect(sidecar.revealedTyped == [nil])
        #expect(sidecar.sentTyped == [nil])
    }

    @Test("the next card starts with nothing typed")
    func nextCardStartsUntyped() async {
        let sidecar = ScriptedSidecar(
            queue: [RecallNext(card: .threeWay, remaining: 2), RecallNext(card: .other, remaining: 1)]
        )
        let session = Self.session(sidecar)
        await session.loadNext()
        session.typed = ["python": "False", "php": "bool(true)", "hack": "bool(false)"]
        await session.check()

        await session.rate(.good)

        #expect(session.typed == [:])
        #expect(session.checked == nil)
    }

    /// A pre-read (engine item E13) is one card handed over by `concept_state`
    /// before a concept's first atom: asked, answered and rated like any other,
    /// but never followed by a card the RECALL queue would pick.
    @Test("a pre-read asks its one card, reviews it, and ends without pulling another")
    func preReadAsksOneCard() async {
        let sidecar = ScriptedSidecar(queue: [RecallNext(card: .other, remaining: 1)])
        let session = RecallSession(
            recallService: sidecar, preRead: .fixture, clock: { Date(timeIntervalSince1970: 0) },
            shuffle: { $0 }
        )

        #expect(session.phase == .asking(.fixture))
        #expect(session.order == [0, 1])
        await session.loadNext()
        #expect(session.phase == .asking(.fixture))

        await session.choose(0)
        await session.rate(.good)

        #expect(sidecar.revealedCards == ["backup/rpo-definition"])
        #expect(sidecar.reviewedCards == ["backup/rpo-definition"])
        #expect(sidecar.sentChoices == [0])
        #expect(sidecar.requestedTags.isEmpty)
        #expect(session.phase == .caughtUp)
        #expect(session.isPreRead)
    }
}

/// A clock the test moves by hand, mirroring `ApplyClock`
/// (`ApplySessionTests.swift:8-16`). A reference type because the session's
/// clock closure is `@Sendable`, which a captured `var` cannot satisfy.
private final class MovableClock: @unchecked Sendable {
    var now: Date
    init(_ now: Date) { self.now = now }
}

/// The non-RECALL half of `Sidecar`, stubbed once.
///
/// `Sidecar` is one flat protocol, so every double must satisfy all of it. The
/// sibling suites write these stubs out per double
/// (`ApplySessionTests.swift:88-102`); with two doubles in this file that would
/// be the same fifteen lines twice, so they live here. Each traps for the
/// reason the protocol's own defaults do: a RECALL test that reached a CODE or
/// TYPING verb has gone somewhere it should not, and should say so loudly.
protocol RecallOnlySidecar: Sidecar {}

extension RecallOnlySidecar {
    func nextAtom(now: Date, seed: Int) async throws -> NextAtom { fatalError("unused") }
    func grade(_ request: GradeRequest) async throws -> GradeResult { fatalError("unused") }
    func review(_ request: ReviewRequest) async throws -> ReviewResult { fatalError("unused") }
    func recordAttempt(_ request: RecordAttemptRequest) async throws {}
    func constellation(now: Date) async throws -> Constellation {
        Constellation(nodes: [], categories: [:])
    }
    func reviewStats(now: Date) async throws -> ReviewStats { fatalError("unused") }
    func lifetimeStats(now: Date) async throws -> LifetimeStats { fatalError("unused") }
    func atomStats(atomID: Int, now: Date) async throws -> AtomStats { fatalError("unused") }
    func ladder(now: Date) async throws -> [LadderRow] { [] }
    func resetAtom(atomID: Int, now: Date) async throws -> Int { atomID }
    func resetBriefing(conceptKey: String) async throws -> Bool { false }
    func pslNextTarget(keyboardLanguage: String) async throws -> PslTarget { fatalError("unused") }
    func pslRecordDrill(_ request: PslDrillRequest) async throws -> PslVerdict {
        fatalError("unused")
    }
    func pslSymbolStats(symbol: String) async throws -> PslSymbolStats { fatalError("unused") }
    func pslProgress(now: Date, keyboardLanguage: String) async throws -> PslProgress {
        fatalError("unused")
    }
}

extension RecallCard {
    static let fixture = RecallCard(
        cardKey: "backup/rpo-definition",
        deck: "backup",
        shape: "name",
        front: "What does RPO bound?",
        options: ["Data loss", "Downtime"],
        blank: nil,
        tags: ["rpo"]
    )

    static let threeWay = RecallCard(
        cardKey: "php-b13/tw-int-equals-string",
        deck: "php-b13",
        shape: "three-way",
        front: "What does each print?",
        options: [],
        blank: nil,
        tags: ["three-way"],
        runs: [
            RecallRun(field: "python", label: "Python", code: "print(1 == '1')"),
            RecallRun(field: "php", label: "PHP", code: "var_dump(1 == '1');"),
            RecallRun(field: "hack", label: "Hack", code: "<<__EntryPoint>> ..."),
        ]
    )

    static let other = RecallCard(
        cardKey: "backup/rto-definition",
        deck: "backup",
        shape: "name",
        front: "What does RTO bound?",
        options: [],
        blank: nil,
        tags: ["rto"]
    )
}

extension RecallReveal {
    static let fixture = RecallReveal(
        cardKey: "backup/rpo-definition",
        back: "The maximum data loss, in time.",
        why: ["RPO is about data; RTO is about time."],
        answer: 0,
        note: nil
    )
}
