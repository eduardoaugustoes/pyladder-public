import Foundation

/// The five RECALL verbs, split out of `Sidecar` so one value can answer them
/// for every language at once (`RecallRouter`). Every `Sidecar` is one.
public protocol RecallService: Sendable {
    func recallDecks() async throws -> [RecallDeckSummary]
    func recallNext(deck: String?, tag: String?) async throws -> RecallNext
    /// `typed` is a three-way card's answers by field (E11); nil otherwise.
    func recallReveal(cardKey: String, typed: [String: String]?) async throws -> RecallReveal
    func recallReview(
        cardKey: String, rating: RecallRating, seconds: Double?, chosen: Int?,
        typed: [String: String]?
    ) async throws -> RecallReviewResult
    func recallHistory() async throws -> RecallHistory
}

extension RecallService {
    /// The reveal of a card answered by a pick or not at all.
    public func recallReveal(cardKey: String) async throws -> RecallReveal {
        try await recallReveal(cardKey: cardKey, typed: nil)
    }

    /// The review of a card answered by a pick or not at all.
    public func recallReview(
        cardKey: String, rating: RecallRating, seconds: Double?, chosen: Int?
    ) async throws -> RecallReviewResult {
        try await recallReview(
            cardKey: cardKey, rating: rating, seconds: seconds, chosen: chosen, typed: nil
        )
    }
}

public enum RecallRouterError: Error, Equatable, CustomStringConvertible {
    /// Two languages hold a deck of the same name, so a call for it has no
    /// single home. Deck names must be unique (spec §5.1);
    /// `sidecar/tools/validate_deck_names.py` names the files.
    case duplicateDeck(deck: String, languages: [String])
    /// No language holds the deck a `card_key` names.
    case unknownDeck(String)

    public var description: String {
        switch self {
        case .duplicateDeck(let deck, let languages):
            "deck \"\(deck)\" exists in \(languages.joined(separator: " and ")); deck names must be unique"
        case .unknownDeck(let deck):
            "no language holds the deck \"\(deck)\""
        }
    }
}

/// RECALL is shared (spec §5.1, C2): every deck from every language shows up
/// whatever language is selected, and each call reaches the deck's home, the
/// language whose sidecar holds the deck and its history.
///
/// - `recallDecks` and `recallHistory` ask every language and merge.
/// - `recallNext(deck:)` goes to the deck's home.
/// - `recallNext(nil, tag)` asks every language and keeps the head the
///   sidecar's own order would pick (`recall/selection.py`): lowest
///   retrievability first, then tags, then card id. New cards have
///   retrievability 1.0, so they come last.
/// - `recallReveal` and `recallReview` go to the home of the deck in the
///   `card_key` prefix (`"<deck>/<id>"`).
///
/// With one language every call reaches that language's sidecar and its reply
/// is passed through unchanged.
@MainActor
public final class RecallRouter: RecallService {
    private let languages: [String]
    private let service: (String) -> any RecallService
    /// Deck name → home language, from the last `recallDecks` fan-out.
    private var homes: [String: String] = [:]

    /// - Parameters:
    ///   - languages: language ids in registry order, which is also the order
    ///     merged lists keep and the last tie-break of `recallNext`.
    ///   - service: the RECALL service of a language.
    public init(languages: [String], service: @escaping (String) -> any RecallService) {
        self.languages = languages
        self.service = service
    }

    public convenience init(languages: [String], pool: SidecarPool) {
        self.init(languages: languages) { pool.client(for: $0) }
    }

    // MARK: fan-out

    /// One call per language, run together, results in registry order.
    private func everyLanguage<T: Sendable>(
        _ body: @escaping @Sendable (any RecallService) async throws -> T
    ) async throws -> [(language: String, value: T)] {
        let services = languages.map { ($0, service($0)) }
        return try await withThrowingTaskGroup(of: (Int, T).self) { group in
            for (index, (_, service)) in services.enumerated() {
                group.addTask { (index, try await body(service)) }
            }
            var values: [Int: T] = [:]
            for try await (index, value) in group { values[index] = value }
            return services.indices.map { (services[$0].0, values[$0]!) }
        }
    }

    public func recallDecks() async throws -> [RecallDeckSummary] {
        let replies = try await everyLanguage { try await $0.recallDecks() }
        if replies.count == 1 { return replies[0].value }
        var found: [String: [String]] = [:]
        for (language, decks) in replies {
            for deck in decks { found[deck.deck, default: []].append(language) }
        }
        // Refused, not merged: a duplicated name would route every call for
        // that deck to whichever language happened to answer last.
        if let (deck, owners) = found.filter({ $0.value.count > 1 }).min(by: { $0.key < $1.key }) {
            throw RecallRouterError.duplicateDeck(deck: deck, languages: owners)
        }
        homes = found.mapValues { $0[0] }
        return replies.flatMap(\.value)
    }

    public func recallHistory() async throws -> RecallHistory {
        let replies = try await everyLanguage { try await $0.recallHistory() }
        if replies.count == 1 { return replies[0].value }
        // Newest first, as each sidecar sends them. The sort is stable, so
        // equal timestamps keep registry order.
        let answers = replies.flatMap(\.value.answers).sorted { $0.ts > $1.ts }
        return RecallHistory(answers: answers, decks: replies.flatMap(\.value.decks))
    }

    // MARK: next

    public func recallNext(deck: String?, tag: String?) async throws -> RecallNext {
        if let deck {
            guard let home = try await home(of: deck) else {
                return RecallNext(card: nil, remaining: 0)
            }
            return try await service(home).recallNext(deck: deck, tag: tag)
        }
        try await ensureHomes()
        let replies = try await everyLanguage { try await $0.recallNext(deck: nil, tag: tag) }
        if replies.count == 1 { return replies[0].value }
        let heads = replies.map(\.value).filter { $0.card != nil }
        let remaining = replies.reduce(0) { $0 + $1.value.remaining }
        guard let first = Self.earliest(heads) else {
            return RecallNext(card: nil, remaining: remaining)
        }
        return RecallNext(
            card: first.card, remaining: remaining,
            due: first.due, retrievability: first.retrievability
        )
    }

    /// The head the sidecar's own sort would pick, had it held every deck:
    /// `(retrievability, tags, id)` ascending (`recall/selection.py`).
    /// `min(by:)` keeps the first of equals, so registry order breaks a tie.
    static func earliest(_ heads: [RecallNext]) -> RecallNext? {
        heads.min { lhs, rhs in
            let left = lhs.retrievability ?? 1.0
            let right = rhs.retrievability ?? 1.0
            if left != right { return left < right }
            let leftTags = lhs.card?.tags ?? [], rightTags = rhs.card?.tags ?? []
            if leftTags != rightTags { return precedes(leftTags, rightTags) }
            return pythonLess(cardID(lhs), cardID(rhs))
        }
    }

    /// Python compares lists element by element, and strings by code point.
    private static func precedes(_ lhs: [String], _ rhs: [String]) -> Bool {
        lhs.lexicographicallyPrecedes(rhs, by: pythonLess)
    }

    private static func pythonLess(_ lhs: String, _ rhs: String) -> Bool {
        lhs.unicodeScalars.lexicographicallyPrecedes(rhs.unicodeScalars) { $0.value < $1.value }
    }

    private static func cardID(_ next: RecallNext) -> String {
        guard let key = next.card?.cardKey, let slash = key.firstIndex(of: "/") else { return "" }
        return String(key[key.index(after: slash)...])
    }

    // MARK: by card key

    public func recallReveal(cardKey: String, typed: [String: String]?) async throws -> RecallReveal {
        try await service(homeOf(cardKey: cardKey)).recallReveal(cardKey: cardKey, typed: typed)
    }

    public func recallReview(
        cardKey: String, rating: RecallRating, seconds: Double?, chosen: Int?,
        typed: [String: String]?
    ) async throws -> RecallReviewResult {
        try await service(homeOf(cardKey: cardKey)).recallReview(
            cardKey: cardKey, rating: rating, seconds: seconds, chosen: chosen, typed: typed
        )
    }

    // MARK: homes

    private func homeOf(cardKey: String) async throws -> String {
        let deck = String(cardKey.prefix { $0 != "/" })
        guard let home = try await home(of: deck) else { throw RecallRouterError.unknownDeck(deck) }
        return home
    }

    /// The deck's home, asking every language again when it is not known yet.
    /// With one language it is that language, asked nothing first.
    private func home(of deck: String) async throws -> String? {
        if languages.count == 1 { return languages[0] }
        if let home = homes[deck] { return home }
        _ = try await recallDecks()
        return homes[deck]
    }

    private func ensureHomes() async throws {
        if languages.count > 1, homes.isEmpty { _ = try await recallDecks() }
    }
}
