import Foundation

/// A concept milestone — the content shown when the learner enters a new idea or
/// finishes one.
///
/// Every string here is authored in `curriculum/concepts.json` and passed through
/// verbatim. The app composes no copy: a wording change is a content edit, not a
/// release.
public struct ConceptMilestone: Sendable, Equatable, Identifiable {
    public var id: String { "\(key)-\(kind)" }
    public let key: String
    public let title: String
    /// `entry` (first contact with the idea) or `mastery` (every atom durable).
    public let kind: String
    public let headline: String
    /// Entry only: why this concept exists and what it buys you.
    public let why: String
    /// Mastery only: what the learner can now do.
    public let earned: String
    public let sections: [ConceptSection]
    public let questions: [ConceptQuestion]
    public let unlocks: [String]
    public let sourceLabel: String
    public let sourceURL: String
    /// Entry only, and only in a language taught to a Python programmer: the
    /// closest Python idea and its trap, shown once in the briefing (spec §6).
    public let pythonContrast: PythonContrast?
    /// Entry only, for a Hack concept: the closest PHP idea and its trap (E16).
    public let phpContrast: PhpContrast?

    public var isEntry: Bool { kind == "entry" }

    public init(
        key: String, title: String, kind: String, headline: String,
        why: String = "", earned: String = "",
        sections: [ConceptSection] = [], questions: [ConceptQuestion] = [],
        unlocks: [String] = [], sourceLabel: String = "", sourceURL: String = "",
        pythonContrast: PythonContrast? = nil,
        phpContrast: PhpContrast? = nil
    ) {
        self.key = key
        self.title = title
        self.kind = kind
        self.headline = headline
        self.why = why
        self.earned = earned
        self.sections = sections
        self.questions = questions
        self.unlocks = unlocks
        self.sourceLabel = sourceLabel
        self.sourceURL = sourceURL
        self.pythonContrast = pythonContrast
        self.phpContrast = phpContrast
    }
}

/// The "In Python" block of an entry briefing: what the learner already knows,
/// and the false friend it hides.
public struct PythonContrast: Sendable, Equatable {
    public static let heading = "🐍 In Python"
    public static let falseFriendLabel = "False friend"
    /// The closest Python idea.
    public let python: String
    /// What the Python habit gets wrong here.
    public let falseFriend: String
    public init(python: String, falseFriend: String) {
        self.python = python
        self.falseFriend = falseFriend
    }
}

/// The "In PHP" block of a Hack concept's entry briefing (engine item E16).
public struct PhpContrast: Sendable, Equatable {
    public static let heading = "🐘 In PHP"
    /// The closest PHP idea.
    public let php: String
    /// What the PHP habit gets wrong here.
    public let falseFriend: String
    public init(php: String, falseFriend: String) {
        self.php = php
        self.falseFriend = falseFriend
    }
}

/// One teaching beat of a briefing: a claim, and the code that shows it.
public struct ConceptSection: Sendable, Equatable, Identifiable {
    public var id: String { heading }
    public let heading: String
    public let body: String
    public let code: String
    public init(heading: String, body: String, code: String = "") {
        self.heading = heading
        self.body = body
        self.code = code
    }
}

/// A check question. `why` carries one explanation PER option, so a wrong pick
/// teaches rather than just reporting failure.
public struct ConceptQuestion: Sendable, Equatable, Identifiable {
    public var id: String { question }
    public let question: String
    public let options: [String]
    public let answer: Int
    public let why: [String]
    public init(question: String, options: [String], answer: Int, why: [String]) {
        self.question = question
        self.options = options
        self.answer = answer
        self.why = why
    }
}

/// One concept's standing: how much of it is mastered, and which milestones have
/// already fired.
public struct ConceptProgress: Sendable, Equatable, Identifiable {
    public var id: String { key }
    public let key: String
    public let title: String
    /// Atoms past the 21-day line. This alone gates the award.
    public let mastered: Int
    /// Atoms reviewed at least once, at any stability. Always >= `mastered`.
    ///
    /// Reported separately because mastery moves far slower than work does: an
    /// atom passed today sits near two days of stability and needs weeks of
    /// spaced reviews to mature. A learner who has met four of six atoms is
    /// making real progress that `mastered` alone renders as zero.
    public let started: Int
    public let total: Int
    public let entrySeen: Bool
    public let awarded: Bool
    /// The atoms in this concept — so a caller can ask which concept an atom
    /// belongs to without duplicating the membership rules.
    public let atoms: [Int]
    public var fraction: Double { total == 0 ? 0 : Double(mastered) / Double(total) }
    public init(
        key: String, title: String, mastered: Int, started: Int = 0, total: Int,
        entrySeen: Bool, awarded: Bool, atoms: [Int] = []
    ) {
        self.key = key
        self.title = title
        self.mastered = mastered
        self.started = max(started, mastered)
        self.total = total
        self.entrySeen = entrySeen
        self.awarded = awarded
        self.atoms = atoms
    }
}

/// What an algorithm draws together, and how much of it the learner already owns.
///
/// Present only when there is something GENUINELY earned to name: the sidecar
/// returns nothing when no concept behind this atom is fully mastered. Praise
/// for something unearned teaches the learner that praise is noise, so silence
/// is the honest default.
public struct ConceptSynthesis: Sendable, Equatable {
    /// The interview name for what this atom is — "two-pointer", "frontier-queue".
    public let pattern: String
    /// Concepts fully mastered, by title. Never empty when this value exists.
    public let owned: [String]
    /// Concepts partly mastered — mentioned as progress, never as credit.
    public let building: [String]
    /// The composed claim, authored server-side so the app invents no praise.
    public let sentence: String
    /// The distinguishing structures, after the ubiquitous ones are dropped.
    public let structures: [String]
    public init(
        pattern: String, owned: [String], building: [String],
        sentence: String, structures: [String]
    ) {
        self.pattern = pattern
        self.owned = owned
        self.building = building
        self.sentence = sentence
        self.structures = structures
    }
}

/// The whole milestone surface, fetched in one round trip so the drill screen
/// knows before it renders whether an atom opens new territory.
public struct ConceptState: Sendable, Equatable {
    /// Non-nil only when the atom just served is first contact with its concept.
    public let entry: ConceptMilestone?
    /// Briefing-only concepts (no atoms) this atom's concept leans on, fired
    /// now and shown before `entry`. Usually empty.
    public let briefings: [ConceptMilestone]
    /// The predict card an F, N or X concept serves before its first atom
    /// (engine item E13), shown after `entry`. Nil for most atoms.
    public let preRead: RecallCard?
    /// Non-nil only when this atom composes concepts the learner has mastered.
    public let synthesis: ConceptSynthesis?
    /// Awards that became due on this call — usually empty.
    public let awards: [ConceptMilestone]
    public let concepts: [ConceptProgress]
    public init(
        entry: ConceptMilestone? = nil,
        briefings: [ConceptMilestone] = [],
        preRead: RecallCard? = nil,
        synthesis: ConceptSynthesis? = nil,
        awards: [ConceptMilestone] = [],
        concepts: [ConceptProgress] = []
    ) {
        self.entry = entry
        self.briefings = briefings
        self.preRead = preRead
        self.synthesis = synthesis
        self.awards = awards
        self.concepts = concepts
    }

    public static let empty = ConceptState()
}
