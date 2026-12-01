import Foundation

/// The outcome of grading a typed attempt against an atom's rule. The grade
/// itself is computed by the Python sidecar (`parse` / `run` strategies); this
/// value type carries the sidecar's verdict into the app's domain so an
/// `AttemptRecord` can own it and derive DataPoints from it.
public struct GradeResult: Sendable, Equatable, Codable {
    public let passed: Bool
    /// Human-readable detail from the grader (empty on a clean pass).
    public let detail: String
    /// For a syntax failure: the offending source line with a `^` under the
    /// offending character, precomputed by the sidecar. `nil` when the failure
    /// wasn't a parse error, or when the grader couldn't locate a column.
    public let caretView: String?
    /// The Python habit a failed attempt shows (spec §6 step 3). The sidecar
    /// sends it on a failed CODE grade only; `nil` everywhere else.
    public let falseFriend: FalseFriend?

    public init(
        passed: Bool, detail: String = "", caretView: String? = nil,
        falseFriend: FalseFriend? = nil
    ) {
        self.passed = passed
        self.detail = detail
        self.caretView = caretView
        self.falseFriend = falseFriend
    }

    /// The false friend the verdict card shows: only on a failed attempt. A
    /// pass never names a habit, whatever arrived on the wire.
    public var shownFalseFriend: FalseFriend? { passed ? nil : falseFriend }
}

/// A known Python-shaped mistake the failed source matched, authored in the
/// concept's `habits` as `{id, matcher, note}`; the wire carries `{id, note}`,
/// plus `from: "php"` for a PHP habit of a Hack concept (engine item E16).
public struct FalseFriend: Sendable, Equatable, Codable {
    /// The verdict card's label for the note.
    public static let label = "🐍 False friend"
    /// The label for a habit that comes from PHP.
    public static let phpLabel = "🐘 False friend from PHP"
    public let id: String
    public let note: String
    /// `"php"` for a PHP habit; nil for a Python one.
    public let from: String?
    public init(id: String, note: String, from: String? = nil) {
        self.id = id
        self.note = note
        self.from = from
    }

    /// The label the verdict card shows for this habit.
    public var shownLabel: String { from == "php" ? Self.phpLabel : Self.label }
}
