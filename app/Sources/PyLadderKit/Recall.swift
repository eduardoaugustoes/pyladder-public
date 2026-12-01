import Foundation

/// A card as the learner sees it: the prompt, and nothing that answers it.
///
/// The missing properties are the design. `back`, `why` and the correct index
/// have no home on this type, so no view can render them however it is written
/// — the same reasoning that keeps APPLY's withheld constraints off the wire
/// (`Sidecar.swift:109-113`): a value the app never receives cannot be leaked.
///
/// The sidecar proves the other half, that it never sends them, over every card
/// in every deck (`sidecar/tests/test_recall_reveal.py`). This is the app-side
/// half: even if that guarantee broke, there is nothing here to decode into.
public struct RecallCard: Codable, Sendable, Equatable, Identifiable {
    public let cardKey: String
    public let deck: String
    /// `name`, `distinction`, `cloze` or `steer` — the card's question form.
    public let shape: String
    public let front: String
    /// Present for multiple-choice shapes; the correct index is NOT sent.
    public let options: [String]
    /// A cloze card's missing term, when the shape has one.
    public let blank: String?
    public let tags: [String]

    public var id: String { cardKey }

    private enum CodingKeys: String, CodingKey {
        case cardKey = "card_key"
        case deck, shape, front, options, blank, tags
    }
}

/// The half `recallNext` withheld, released once the learner has committed.
public struct RecallReveal: Codable, Sendable, Equatable {
    public let cardKey: String
    public let back: String
    public let why: [String]
    /// Which option was correct, for the shapes that offer options.
    public let answer: Int?
    public let note: String?

    private enum CodingKeys: String, CodingKey {
        case cardKey = "card_key"
        case back, why, answer, note
    }
}

/// One deck, with enough to choose it: how much it holds and how much is owed.
public struct RecallDeckSummary: Codable, Sendable, Equatable, Identifiable {
    public let deck: String
    public let title: String
    public let cards: Int
    public let due: Int
    /// Cards per tag. Sums to more than `cards` — a card may carry several.
    public let tags: [String: Int]
    /// Cards DUE per tag — how much each one owes right now.
    ///
    /// Separate from `tags` because they answer different questions, and the
    /// actionable one is this: a tag with twenty cards and nothing due needs no
    /// attention today. A finished tag arrives as 0 rather than absent, so
    /// "nothing owed" and "no such tag" stay distinguishable.
    public let tagDue: [String: Int]
    public let sources: [String]

    public var id: String { deck }

    /// Tags ordered by what they owe, heaviest first, ties broken by name.
    ///
    /// The backup deck carries 35 tags. Unsorted, the lens is an alphabet and
    /// the learner has to read all of it to find where the work is; sorted this
    /// way the top row is always the answer to "what should I do now".
    public var tagsByDebt: [(tag: String, cards: Int, due: Int)] {
        tags.map { (tag: $0.key, cards: $0.value, due: tagDue[$0.key] ?? 0) }
            .sorted { ($0.due, $1.tag) > ($1.due, $0.tag) }
    }

    private enum CodingKeys: String, CodingKey {
        case tagDue = "tag_due"
        case deck, title, cards, due, tags, sources
    }
}

/// The next card, or the fact that there isn't one.
///
/// `card` is optional because an empty queue is a normal state the sidecar
/// reports rather than an error — "you are caught up" and "the deck is broken"
/// must not arrive looking the same.
public struct RecallNext: Codable, Sendable, Equatable {
    public let card: RecallCard?
    public let remaining: Int
    /// When the card was scheduled for. Nil for a card never reviewed.
    public let due: String?
    /// The first key of the sidecar's queue order (`recall/selection.py`):
    /// lowest first, 1.0 for a card never reviewed. `RecallRouter` merges
    /// several languages' heads by it. Nil when `card` is nil.
    public let retrievability: Double?

    public init(card: RecallCard?, remaining: Int, due: String? = nil, retrievability: Double? = nil) {
        self.card = card
        self.remaining = remaining
        self.due = due
        self.retrievability = retrievability
    }
}

/// What the learner says about their own recall, once the answer is in view.
///
/// Four ratings, mapping to the FSRS grades the scheduler already accepts
/// (`scheduler.py:45-51`). Two of them have never been sent by this app:
/// `TypingSession.swift:256-258` emits only pass→3 / fail→1 because a typing
/// drill is binary, and its comment calls hard/easy "a later refinement".
/// Self-rating is that refinement — the one place RECALL uses machinery that
/// already exists rather than adding any.
public enum RecallRating: String, Sendable, CaseIterable, Equatable {
    case again
    case hard
    case good
    case easy

    /// The wire value. Matches `Grade` in the sidecar's scheduler.
    public var grade: Int {
        switch self {
        case .again: 1
        case .hard: 2
        case .good: 3
        case .easy: 4
        }
    }

    /// What the button says.
    public var label: String {
        switch self {
        case .again: "Again"
        case .hard: "Hard"
        case .good: "Good"
        case .easy: "Easy"
        }
    }
}

/// What a graded review produced: the new schedule, and whether it was a lapse.
public struct RecallReviewResult: Codable, Sendable, Equatable {
    public let cardKey: String
    public let nextIntervalDays: Int
    public let isLapse: Bool
    public let due: String?
    /// Whether the clicked option was right. Nil when nothing was clicked.
    public let correct: Bool?

    private enum CodingKeys: String, CodingKey {
        case cardKey = "card_key"
        case nextIntervalDays = "next_interval_days"
        case isLapse = "is_lapse"
        case due, correct
    }
}

/// Every option the learner has clicked, and how often it was right.
///
/// Only cards answered by a click appear. A card answered by self-rating alone
/// was never right or wrong, so it has no place in an accuracy figure.
public struct RecallHistory: Codable, Sendable, Equatable {
    /// Newest first.
    public let answers: [RecallAnswer]
    public let decks: [RecallDeckAccuracy]

    public static let empty = RecallHistory(answers: [], decks: [])
}

/// One click: what was asked, what was picked, what was right.
public struct RecallAnswer: Codable, Sendable, Equatable, Identifiable {
    public let cardKey: String
    public let deck: String
    public let front: String
    /// The option text as clicked. Text, not an index, so an edited card
    /// cannot change what the history says was picked.
    public let chosen: String
    /// The option the card marks correct today. Nil if the card is gone.
    public let right: String?
    public let correct: Bool
    public let ts: String

    public var id: String { "\(cardKey)@\(ts)" }

    private enum CodingKeys: String, CodingKey {
        case cardKey = "card_key"
        case deck, front, chosen, right, correct, ts
    }
}

/// How one deck is going: answers given, and how many were right.
public struct RecallDeckAccuracy: Codable, Sendable, Equatable, Identifiable {
    public let deck: String
    public let answered: Int
    public let correct: Int

    public var id: String { deck }

    /// Share of clicked answers that were right. Nil before the first one, so
    /// "no answers yet" does not read as 0%.
    public var accuracy: Double? {
        answered == 0 ? nil : Double(correct) / Double(answered)
    }
}
