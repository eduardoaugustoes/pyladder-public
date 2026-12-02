import Foundation
import Testing

@testable import PyLadderKit

/// RECALL is shared (spec §5.1, C2): the router shows every language's decks
/// and sends each call to the deck's home.
///
/// Two fake languages mirror the sidecar fixtures `alpha` and `beta`: each
/// holds one deck, and both decks carry the tag `fixture`. Each fake orders
/// its own queue the way `recall/selection.py` does, so the router only has to
/// merge heads.
@Suite("RecallRouting: shared decks reach their home language")
@MainActor
struct RecallRoutingTests {
    struct FakeCard: Sendable {
        let key: String
        let tags: [String]
        /// 1.0 for a card never reviewed, as the sidecar sends it.
        let retrievability: Double
        let due: String?

        var deck: String { String(key.prefix { $0 != "/" }) }
        var id: String { String(key.drop { $0 != "/" }.dropFirst()) }
    }

    /// One language's sidecar. Records every call, so a test can show which
    /// language a call reached.
    final class FakeLanguage: RecallService, @unchecked Sendable {
        let cards: [FakeCard]
        let history: RecallHistory
        private(set) var calls: [String] = []

        init(_ cards: [FakeCard], history: RecallHistory = .empty) {
            self.cards = cards
            self.history = history
        }

        func recallDecks() async throws -> [RecallDeckSummary] {
            calls.append("decks")
            let names = cards.map(\.deck).reduce(into: [String]()) { if !$0.contains($1) { $0.append($1) } }
            return names.map { name in
                let held = cards.filter { $0.deck == name }
                return RecallDeckSummary(
                    deck: name, title: name, cards: held.count, due: held.count,
                    tags: [:], tagDue: [:], sources: []
                )
            }
        }

        func recallNext(deck: String?, tag: String?) async throws -> RecallNext {
            calls.append("next \(deck ?? "-") \(tag ?? "-")")
            let queue = cards
                .filter { deck == nil || $0.deck == deck }
                .filter { tag == nil || $0.tags.contains(tag!) }
                .sorted { ($0.retrievability, $0.tags.joined(separator: "\u{0}"), $0.id)
                    < ($1.retrievability, $1.tags.joined(separator: "\u{0}"), $1.id) }
            guard let head = queue.first else { return RecallNext(card: nil, remaining: 0) }
            return RecallNext(
                card: RecallCard(
                    cardKey: head.key, deck: head.deck, shape: "term", front: head.key,
                    options: [], blank: nil, tags: head.tags
                ),
                remaining: queue.count, due: head.due, retrievability: head.retrievability
            )
        }

        func recallReveal(cardKey: String, typed: [String: String]?) async throws -> RecallReveal {
            calls.append("reveal \(cardKey)")
            return RecallReveal(cardKey: cardKey, back: "back", why: [], answer: nil, note: nil)
        }

        func recallReview(
            cardKey: String, rating: RecallRating, seconds: Double?, chosen: Int?,
            typed: [String: String]?
        ) async throws -> RecallReviewResult {
            calls.append("review \(cardKey)")
            return RecallReviewResult(
                cardKey: cardKey, nextIntervalDays: 1, isLapse: false, due: nil, correct: nil
            )
        }

        func recallHistory() async throws -> RecallHistory {
            calls.append("history")
            return history
        }
    }

    private static func newCard(_ key: String) -> FakeCard {
        FakeCard(key: key, tags: ["fixture"], retrievability: 1.0, due: nil)
    }

    private static func router(_ alpha: FakeLanguage, _ beta: FakeLanguage) -> RecallRouter {
        let languages = ["alpha": alpha, "beta": beta]
        return RecallRouter(languages: ["alpha", "beta"]) { languages[$0]! }
    }

    private static let alphaDeck = [newCard("alpha-deck/alpha-deck-card-1"), newCard("alpha-deck/alpha-deck-card-2")]
    private static let betaDeck = [newCard("beta-deck/beta-deck-card-1"), newCard("beta-deck/beta-deck-card-2")]

    // MARK: decks and history

    @Test("every language's decks show up, in registry order")
    func decksMerge() async throws {
        let router = Self.router(FakeLanguage(Self.alphaDeck), FakeLanguage(Self.betaDeck))

        let decks = try await router.recallDecks()

        #expect(decks.map(\.deck) == ["alpha-deck", "beta-deck"])
    }

    @Test("a deck name held by two languages is refused, not merged")
    func duplicateDeckRefused() async throws {
        let router = Self.router(
            FakeLanguage(Self.alphaDeck), FakeLanguage(Self.betaDeck + [Self.newCard("alpha-deck/twin")])
        )

        await #expect(throws: RecallRouterError.duplicateDeck(deck: "alpha-deck", languages: ["alpha", "beta"])) {
            try await router.recallDecks()
        }
        await #expect(throws: RecallRouterError.duplicateDeck(deck: "alpha-deck", languages: ["alpha", "beta"])) {
            try await router.recallNext(deck: nil, tag: "fixture")
        }
    }

    @Test("history merges every language's answers, newest first")
    func historyMerges() async throws {
        func answer(_ key: String, _ ts: String) -> RecallAnswer {
            RecallAnswer(cardKey: key, deck: String(key.prefix { $0 != "/" }), front: key,
                         chosen: "x", right: "x", correct: true, ts: ts)
        }
        let alpha = FakeLanguage(Self.alphaDeck, history: RecallHistory(
            answers: [answer("alpha-deck/a", "2026-11-30T10:00:00+00:00")],
            decks: [RecallDeckAccuracy(deck: "alpha-deck", answered: 1, correct: 1)]
        ))
        let beta = FakeLanguage(Self.betaDeck, history: RecallHistory(
            answers: [answer("beta-deck/b", "2026-11-30T11:00:00+00:00")],
            decks: [RecallDeckAccuracy(deck: "beta-deck", answered: 1, correct: 1)]
        ))

        let history = try await Self.router(alpha, beta).recallHistory()

        #expect(history.answers.map(\.cardKey) == ["beta-deck/b", "alpha-deck/a"])
        #expect(history.decks.map(\.deck) == ["alpha-deck", "beta-deck"])
    }

    // MARK: routing

    @Test("a deck's next card comes from its home only")
    func nextByDeckGoesHome() async throws {
        let alpha = FakeLanguage(Self.alphaDeck), beta = FakeLanguage(Self.betaDeck)
        let router = Self.router(alpha, beta)

        let next = try await router.recallNext(deck: "beta-deck", tag: nil)

        #expect(next.card?.deck == "beta-deck")
        #expect(!alpha.calls.contains { $0.hasPrefix("next") })
        #expect(beta.calls.contains("next beta-deck -"))
    }

    @Test("reveal and review reach the home of the card's deck")
    func cardKeyRoutesHome() async throws {
        let alpha = FakeLanguage(Self.alphaDeck), beta = FakeLanguage(Self.betaDeck)
        let router = Self.router(alpha, beta)
        let key = "beta-deck/beta-deck-card-1"

        _ = try await router.recallReveal(cardKey: key)
        _ = try await router.recallReview(cardKey: key, rating: .good, seconds: nil, chosen: nil)

        #expect(beta.calls.filter { !$0.hasPrefix("decks") } == ["reveal \(key)", "review \(key)"])
        #expect(alpha.calls.allSatisfy { $0 == "decks" })
    }

    @Test("a card key whose deck no language holds is an error")
    func unknownDeckKey() async throws {
        let router = Self.router(FakeLanguage(Self.alphaDeck), FakeLanguage(Self.betaDeck))

        await #expect(throws: RecallRouterError.unknownDeck("gamma-deck")) {
            try await router.recallReveal(cardKey: "gamma-deck/x")
        }
    }

    // MARK: merged order

    @Test("a shared tag serves the least-retained card across languages, new cards last")
    func mergedOrder() async throws {
        let alpha = FakeLanguage(Self.alphaDeck)
        let beta = FakeLanguage([
            FakeCard(key: "beta-deck/beta-deck-card-1", tags: ["fixture"], retrievability: 0.62,
                     due: "2026-11-20T00:00:00+00:00"),
            Self.newCard("beta-deck/beta-deck-card-2"),
        ])

        let next = try await Self.router(alpha, beta).recallNext(deck: nil, tag: "fixture")

        #expect(next.card?.cardKey == "beta-deck/beta-deck-card-1")
        #expect(next.due == "2026-11-20T00:00:00+00:00")
        #expect(next.remaining == 4)
    }

    /// The sidecar orders by retrievability, not by `due`: a short-interval
    /// card overdue by a day can be weaker than a long-interval card overdue by
    /// ten. The merge follows the sidecar.
    @Test("the merge follows retrievability, not the earliest due date")
    func mergeFollowsRetrievability() async throws {
        let alpha = FakeLanguage([
            FakeCard(key: "alpha-deck/long", tags: ["fixture"], retrievability: 0.85,
                     due: "2026-11-01T00:00:00+00:00"),
        ])
        let beta = FakeLanguage([
            FakeCard(key: "beta-deck/short", tags: ["fixture"], retrievability: 0.70,
                     due: "2026-11-29T00:00:00+00:00"),
        ])

        let next = try await Self.router(alpha, beta).recallNext(deck: nil, tag: "fixture")

        #expect(next.card?.cardKey == "beta-deck/short")
    }

    @Test("equal retrievability falls back to tags, then card id, as the sidecar sorts")
    func tieBreak() async throws {
        let alpha = FakeLanguage([FakeCard(key: "alpha-deck/b", tags: ["fixture", "z"], retrievability: 1.0, due: nil)])
        let beta = FakeLanguage([
            FakeCard(key: "beta-deck/a", tags: ["fixture", "z"], retrievability: 1.0, due: nil),
        ])
        #expect(try await Self.router(alpha, beta).recallNext(deck: nil, tag: nil).card?.cardKey == "beta-deck/a")

        let alphaByTag = FakeLanguage([FakeCard(key: "alpha-deck/z", tags: ["a"], retrievability: 1.0, due: nil)])
        let betaByTag = FakeLanguage([FakeCard(key: "beta-deck/a", tags: ["b"], retrievability: 1.0, due: nil)])
        #expect(try await Self.router(alphaByTag, betaByTag).recallNext(deck: nil, tag: nil).card?.cardKey
            == "alpha-deck/z")
    }

    @Test("a tag no language holds is an empty queue, not an error")
    func unknownTagIsEmpty() async throws {
        let router = Self.router(FakeLanguage(Self.alphaDeck), FakeLanguage(Self.betaDeck))

        let next = try await router.recallNext(deck: nil, tag: "held-by-nobody")

        #expect(next.card == nil)
        #expect(next.remaining == 0)
    }

    // MARK: one language

    @Test("with one language every reply passes through and nothing extra is asked")
    func oneLanguagePassesThrough() async throws {
        let only = FakeLanguage(Self.alphaDeck)
        let router = RecallRouter(languages: ["alpha"]) { _ in only }
        let key = "alpha-deck/alpha-deck-card-1"

        let next = try await router.recallNext(deck: nil, tag: "fixture")
        _ = try await router.recallReveal(cardKey: key)
        _ = try await router.recallReview(cardKey: key, rating: .good, seconds: nil, chosen: nil)

        #expect(next == (try await only.recallNext(deck: nil, tag: "fixture")))
        #expect(only.calls == ["next - fixture", "reveal \(key)", "review \(key)", "next - fixture"])
    }
}
