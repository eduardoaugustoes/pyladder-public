import Foundation
import Testing

@testable import PyLadderKit

/// The RECALL verbs, decoded from the shapes the sidecar actually sends.
///
/// These assert the *decode*, not the round trip — `SidecarClientTests` owns the
/// live-process test. What can go wrong here is silent: a key renamed on one
/// side of the wire decodes to a default and the screen renders an empty card
/// rather than failing, which is how a wrong `problem_id` shipped in APPLY
/// (`ApplySessionTests.swift:53-56`).
///
/// The payloads below are copied from a real sidecar reply, not invented.
@Suite("RECALL decodes what the sidecar sends")
struct RecallClientTests {
    /// A `recall_next` reply, verbatim from `pyladderd`.
    private static let cardJSON = """
        {
          "card_key": "backup/rpo-definition",
          "deck": "backup",
          "shape": "name",
          "front": "What does RPO bound?",
          "options": ["Data loss", "Downtime", "Cost"],
          "blank": null,
          "tags": ["rpo", "objectives"]
        }
        """

    @Test("a three-way card carries its programs, and an older card none")
    func threeWayCardDecodes() throws {
        let json = """
            {"card_key": "php-b13/tw", "deck": "php-b13", "shape": "three-way",
             "front": "What does each print?", "options": [], "blank": null, "tags": [],
             "runs": [{"field": "python", "label": "Python", "code": "print(1 == '1')"},
                      {"field": "php", "label": "PHP", "code": "var_dump(1 == '1');"},
                      {"field": "hack", "label": "Hack", "code": "<<__EntryPoint>>"}]}
            """
        let card = try JSONDecoder().decode(RecallCard.self, from: Data(json.utf8))
        #expect(card.isThreeWay)
        #expect(card.runs.map(\.field) == ["python", "php", "hack"])
        #expect(card.runs[1].code == "var_dump(1 == '1');")

        let older = try JSONDecoder().decode(RecallCard.self, from: Data(Self.cardJSON.utf8))
        #expect(older.runs == [] && !older.isThreeWay)
    }

    @Test("a three-way reveal carries what each program printed and each verdict")
    func threeWayRevealDecodes() throws {
        let json = """
            {"card_key": "php-b13/tw", "back": "b", "why": [], "answer": null, "note": null,
             "results": {"python": "False", "php": "bool(true)", "hack": "bool(false)"},
             "field_correct": {"python": true, "php": false, "hack": true}}
            """
        let reveal = try JSONDecoder().decode(RecallReveal.self, from: Data(json.utf8))
        #expect(reveal.results == ["python": "False", "php": "bool(true)", "hack": "bool(false)"])
        #expect(reveal.fieldCorrect == ["python": true, "php": false, "hack": true])
    }

    @Test("a card carries the prompt and its options")
    func cardDecodes() throws {
        let card = try JSONDecoder().decode(RecallCard.self, from: Data(Self.cardJSON.utf8))

        #expect(card.cardKey == "backup/rpo-definition")
        #expect(card.deck == "backup")
        #expect(card.shape == "name")
        #expect(card.front == "What does RPO bound?")
        #expect(card.options == ["Data loss", "Downtime", "Cost"])
        #expect(card.tags == ["rpo", "objectives"])
    }

    /// The type must not be able to *store* the answer.
    ///
    /// The sidecar withholds `back`, `why` and `answer` from `recall_next`
    /// (proven there over all 133 cards). This is the app-side half: if
    /// `RecallCard` had a `back` property, a handler change that started
    /// sending it would populate a field some view could then render.
    ///
    /// **What this does not catch, measured rather than assumed.** `Mirror`
    /// reflects stored properties only, so adding `var back: String? { nil }`
    /// passes this test — confirmed by mutation. That is an acceptable hole:
    /// a computed property cannot carry data off the wire, which is the leak
    /// being guarded. What it does catch is the one that can — a stored field
    /// added to receive a newly-sent key.
    @Test("a card has no stored field able to hold the answer")
    func cardCannotCarryAnAnswer() throws {
        let card = try JSONDecoder().decode(RecallCard.self, from: Data(Self.cardJSON.utf8))
        let stored = Mirror(reflecting: card).children.compactMap(\.label)

        for forbidden in ["back", "why", "answer", "correctIndex"] {
            #expect(!stored.contains(forbidden), "RecallCard can store \(forbidden)")
        }
    }

    /// The decoder must ignore an answer the sidecar should never have sent.
    ///
    /// Defence in depth, and the half the `Mirror` check cannot give: feed the
    /// decoder a payload carrying `back` and `answer`, and assert they land
    /// nowhere. This fails the moment someone adds a stored property to receive
    /// them, whatever it is named, because the round trip would then keep them.
    @Test("an answer smuggled into the payload is dropped on decode")
    func smuggledAnswerIsDropped() throws {
        let leaky = """
            {"card_key": "backup/x", "deck": "backup", "shape": "name",
             "front": "What does RPO bound?", "options": ["Data loss"],
             "blank": null, "tags": [],
             "back": "The maximum data loss, in time.", "answer": 0,
             "why": ["because"]}
            """

        let card = try JSONDecoder().decode(RecallCard.self, from: Data(leaky.utf8))
        let reencoded = String(
            data: try JSONEncoder().encode(card), encoding: .utf8
        ) ?? ""

        #expect(!reencoded.contains("The maximum data loss"))
        #expect(!reencoded.contains("because"))
        #expect(!reencoded.contains("\"answer\""))
    }

    @Test("a cloze card's blank survives, and a missing one is nil")
    func blankIsOptional() throws {
        let withBlank = """
            {"card_key": "backup/x", "deck": "backup", "shape": "cloze",
             "front": "___ bounds data loss.", "options": [], "blank": "RPO", "tags": []}
            """
        let card = try JSONDecoder().decode(RecallCard.self, from: Data(withBlank.utf8))
        #expect(card.blank == "RPO")

        let noBlank = try JSONDecoder().decode(RecallCard.self, from: Data(Self.cardJSON.utf8))
        #expect(noBlank.blank == nil)
    }

    @Test("a reveal carries the withheld half")
    func revealDecodes() throws {
        let json = """
            {"card_key": "backup/rpo-definition",
             "back": "The maximum data loss, in time.",
             "why": ["RPO is about data.", "RTO is about time to serve."],
             "answer": 0, "note": null}
            """

        let reveal = try JSONDecoder().decode(RecallReveal.self, from: Data(json.utf8))

        #expect(reveal.cardKey == "backup/rpo-definition")
        #expect(reveal.back == "The maximum data loss, in time.")
        #expect(reveal.why.count == 2)
        #expect(reveal.answer == 0)
    }

    @Test("a deck summary carries its due count and tag coverage")
    func deckDecodes() throws {
        let json = """
            {"deck": "backup", "title": "Backup and Recovery", "cards": 133,
             "due": 12, "tags": {"rpo": 8, "rto": 5}, "tag_due": {"rpo": 3, "rto": 0},
             "sources": ["docs/x.md"]}
            """

        let deck = try JSONDecoder().decode(RecallDeckSummary.self, from: Data(json.utf8))

        #expect(deck.deck == "backup")
        #expect(deck.title == "Backup and Recovery")
        #expect(deck.cards == 133)
        #expect(deck.due == 12)
        #expect(deck.tags["rpo"] == 8)
    }

    /// How much each tag OWES, which is what the drill button acts on.
    ///
    /// A finished tag must decode as 0, not as a missing key. Both would render
    /// as "no work" while meaning different things to anything that iterates,
    /// and the sidecar deliberately sends the zero.
    @Test("a deck summary carries how much each tag owes, zeros included")
    func tagDueDecodes() throws {
        let json = """
            {"deck": "backup", "title": "Backup and Recovery", "cards": 133,
             "due": 12, "tags": {"rpo": 8, "rto": 5}, "tag_due": {"rpo": 3, "rto": 0},
             "sources": []}
            """

        let deck = try JSONDecoder().decode(RecallDeckSummary.self, from: Data(json.utf8))

        #expect(deck.tagDue["rpo"] == 3)
        #expect(deck.tagDue["rto"] == 0, "a finished tag must be zero, not absent")
    }

    /// Ordering the lens by what is owed, weakest first.
    ///
    /// The list is 35 tags long; unsorted it is an alphabet, and the learner
    /// has to read all of it to find where the work is.
    @Test("tags sort by what they owe, then by name")
    func tagsSortByDebt() throws {
        let deck = RecallDeckSummary(
            deck: "backup", title: "Backup", cards: 10, due: 4,
            tags: ["alpha": 3, "beta": 4, "gamma": 3],
            tagDue: ["alpha": 1, "beta": 3, "gamma": 1],
            sources: []
        )

        #expect(deck.tagsByDebt.map(\.tag) == ["beta", "alpha", "gamma"])
    }

    /// An empty queue is a fact, not a failure.
    ///
    /// The sidecar returns `card: null` when nothing is due, deliberately rather
    /// than erroring, so "you are caught up" stays distinguishable from "the
    /// deck is broken". The app must decode that rather than throw.
    @Test("nothing due decodes as an absent card, not an error")
    func emptyQueueDecodes() throws {
        let json = #"{"card": null, "remaining": 0}"#

        let next = try JSONDecoder().decode(RecallNext.self, from: Data(json.utf8))

        #expect(next.card == nil)
        #expect(next.remaining == 0)
    }

    /// Every rating the screen offers must survive the trip as itself.
    ///
    /// `Grade.HARD` and `Grade.EASY` have been accepted on the wire since the
    /// scheduler was written and never sent by any caller —
    /// `TypingSession.swift:256-258` emits only 3 and 1, because a typing drill
    /// is binary. RECALL's self-rating is the first input shape that can use all
    /// four, so each is asserted rather than assumed.
    @Test("all four ratings keep their wire values", arguments: [
        (RecallRating.again, 1), (.hard, 2), (.good, 3), (.easy, 4),
    ])
    func ratingsMapToGrades(rating: RecallRating, grade: Int) {
        #expect(rating.grade == grade)
    }

    /// A `recall_history` reply, shaped as the sidecar builds it in
    /// `_recall_history`.
    @Test("history carries each pick and the per-deck tally")
    func historyDecodes() throws {
        let json = """
            {"answers": [{"card_key": "flow/cycle-vs-lead", "deck": "flow",
                          "front": "Which measure starts when a developer begins work?",
                          "chosen": "Lead time", "right": "Cycle time",
                          "correct": false, "ts": "2026-09-25T10:00:00+00:00"}],
             "decks": [{"deck": "flow", "answered": 4, "correct": 3}]}
            """

        let history = try JSONDecoder().decode(RecallHistory.self, from: Data(json.utf8))

        #expect(history.answers.count == 1)
        #expect(history.answers[0].chosen == "Lead time")
        #expect(history.answers[0].right == "Cycle time")
        #expect(history.answers[0].correct == false)
        #expect(history.decks == [RecallDeckAccuracy(deck: "flow", answered: 4, correct: 3)])
        #expect(history.decks[0].accuracy == 0.75)
    }
}
