import Foundation

/// One pass through a deck: ask, reveal, rate, next.
///
/// Three decisions about the shape, following the conventions the other
/// sessions arrived at rather than inventing new ones.
///
/// **Nothing is detached.** Every transition completes before the call that
/// caused it returns. `PslSession` fires `Task { await self.finish() }` from a
/// synchronous method and its tests sleep 50 ms to catch up, failing roughly
/// one run in three (`ApplySession.swift:359-362`). A session whose tests race
/// is a session whose behaviour is unspecified.
///
/// **The answer does not exist in view state before `reveal()`.** `.asking`
/// carries a `RecallCard`, which has no field able to hold an answer, and
/// `reveal` stays nil until the learner asks for it. This is the same shape as
/// APPLY's "no score exists before submit" (`ApplySession.swift:371-373`): the
/// view cannot show early what the model does not yet have.
///
/// **The clock is injected and read, never scheduled.** How long a card took is
/// the difference between two reads, so the session stays a pure function of
/// the clock and nothing here starts a timer.
@MainActor
@Observable
public final class RecallSession {
    public enum Phase: Sendable, Equatable {
        case idle
        case loading
        /// A card in front of the learner. Front and options only.
        case asking(RecallCard)
        /// The answer is in hand; awaiting a self-rating.
        case revealed(RecallCard)
        /// Nothing more is due. A state, not an error — "you are caught up" and
        /// "the deck is broken" must not look the same to the screen.
        case caughtUp
        case failed(String)
    }

    public private(set) var phase: Phase = .idle

    /// The withheld half, once asked for. Nil in every other phase — including
    /// immediately after rating, so the next card starts blank.
    public private(set) var reveal: RecallReveal?

    /// The order the options are shown in: position on screen → index in the
    /// authored card. Shuffled per card, so the answer's position teaches
    /// nothing. Empty for a card with no options.
    public private(set) var order: [Int] = []

    /// The option the learner clicked, as an AUTHORED index. Nil until they
    /// click, and nil for a card answered with "show answer".
    public private(set) var chosen: Int?

    /// A three-way card's answers as the learner types them, by field
    /// (`python`, `php`, `hack`; engine item E11). Settable because the view
    /// binds its text fields here; cleared with each new card.
    public var typed: [String: String] = [:]

    /// The typed answers sent with `check()`, fixed from then on: the review
    /// grades what was checked, not whatever the fields hold afterwards.
    public private(set) var checked: [String: String]?

    /// How many cards remain due, including the one in view.
    public private(set) var remaining: Int = 0

    /// A `RecallRouter` in the app, so every language's decks are reachable.
    private let recallService: any RecallService
    private let clock: @Sendable () -> Date
    /// Injected so tests can fix the order; the app uses a real shuffle.
    private let shuffle: @Sendable ([Int]) -> [Int]
    private let deck: String?
    /// Narrow the queue to one tag, which is what the Decks lens drills into.
    public private(set) var tag: String?

    /// When the card in view was first shown, for reporting how long it took.
    private var shownAt: Date?

    /// A pre-read session (engine item E13): one card `concept_state` handed
    /// over before a concept's first atom. It never asks the queue for more.
    public let isPreRead: Bool

    public init(
        recallService: any RecallService,
        clock: @escaping @Sendable () -> Date = { Date() },
        deck: String? = nil,
        tag: String? = nil,
        shuffle: @escaping @Sendable ([Int]) -> [Int] = { $0.shuffled() }
    ) {
        self.recallService = recallService
        self.clock = clock
        self.shuffle = shuffle
        self.deck = deck
        self.tag = tag
        self.isPreRead = false
    }

    /// A session over one pre-read card, asking it at once.
    public init(
        recallService: any RecallService,
        preRead card: RecallCard,
        clock: @escaping @Sendable () -> Date = { Date() },
        shuffle: @escaping @Sendable ([Int]) -> [Int] = { $0.shuffled() }
    ) {
        self.recallService = recallService
        self.clock = clock
        self.shuffle = shuffle
        self.deck = nil
        self.tag = nil
        self.isPreRead = true
        order = shuffle(Array(card.options.indices))
        shownAt = clock()
        remaining = 1
        phase = .asking(card)
    }

    /// Pull the next due card, or settle into `.caughtUp` when none is owed.
    public func loadNext() async {
        // A pre-read's one card is in hand; the queue is not this session's.
        if isPreRead { return }
        phase = .loading
        reveal = nil
        chosen = nil
        typed = [:]
        checked = nil
        order = []
        do {
            let next = try await recallService.recallNext(deck: deck, tag: tag)
            remaining = next.remaining
            if let card = next.card {
                order = shuffle(Array(card.options.indices))
                shownAt = clock()
                phase = .asking(card)
            } else {
                shownAt = nil
                phase = .caughtUp
            }
        } catch {
            phase = .failed(String(describing: error))
        }
    }

    /// Ask for the answer. Only meaningful while a card is being asked.
    public func reveal() async {
        guard case .asking(let card) = phase else { return }
        do {
            reveal = try await recallService.recallReveal(cardKey: card.cardKey)
            phase = .revealed(card)
        } catch {
            phase = .failed(String(describing: error))
        }
    }

    /// Answer by clicking an option, which reveals the card.
    ///
    /// `index` is the AUTHORED index — the view gets it from `order`. Ignored
    /// once the answer is out, so a second click cannot change a pick the
    /// learner has already seen marked.
    public func choose(_ index: Int) async {
        guard case .asking(let card) = phase, card.options.indices.contains(index) else { return }
        chosen = index
        await reveal()
    }

    /// Answer a three-way card with one typed result per program, which
    /// reveals it with each field marked by the sidecar.
    ///
    /// Ignored unless every field has an answer: a blank field is a guess
    /// the learner did not make, and "show answer" is the honest way out.
    public func check() async {
        guard case .asking(let card) = phase, card.isThreeWay else { return }
        let answers = Dictionary(uniqueKeysWithValues: card.runs.map { ($0.field, typed[$0.field] ?? "") })
        guard answers.values.allSatisfy({ !$0.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty })
        else { return }
        do {
            reveal = try await recallService.recallReveal(cardKey: card.cardKey, typed: answers)
            checked = answers
            phase = .revealed(card)
        } catch {
            phase = .failed(String(describing: error))
        }
    }

    /// Grade the card from the learner's own sense of how it went, then advance.
    ///
    /// Ignored unless the answer is in view: a rating given before seeing the
    /// answer measures nothing, and acting on it would let a stray keypress
    /// burn a card's schedule.
    public func rate(_ rating: RecallRating) async {
        guard case .revealed(let card) = phase else { return }
        do {
            _ = try await recallService.recallReview(
                cardKey: card.cardKey,
                rating: rating,
                seconds: shownAt.map { clock().timeIntervalSince($0) },
                chosen: chosen,
                typed: checked
            )
            if isPreRead {
                remaining = 0
                phase = .caughtUp
            } else {
                await loadNext()
            }
        } catch {
            phase = .failed(String(describing: error))
        }
    }
}
