import Foundation

/// One authored exercise, as the picker shows it.
///
/// A summary, not the exercise: the files live on disk and the app never needs
/// them in memory. What it needs is enough to render a row and enough to open
/// the thing — which `ExerciseWorkspace` supplies separately, because listing
/// must not prepare a workspace as a side effect of being looked at.
public struct ExerciseSummary: Sendable, Equatable, Identifiable {
    public let id: String
    public let title: String
    public let summary: String
    /// How long the exercise is meant to take. `0` when the author set no
    /// limit — a fact the screen reads, not a magic number it guesses at.
    public let timeLimitSeconds: Int

    public init(id: String, title: String, summary: String, timeLimitSeconds: Int) {
        self.id = id
        self.title = title
        self.summary = summary
        self.timeLimitSeconds = timeLimitSeconds
    }

    /// Whether the author set a limit at all. The session clock is only shown
    /// against a budget that exists.
    public var hasTimeLimit: Bool { timeLimitSeconds > 0 }
}

/// A prepared workspace: where the seeded copy landed, and what to open in it.
///
/// Paths are absolute and come from the sidecar, which is the only side that
/// knows where workspaces live. The app treats the folder as an ordinary
/// project — that is the whole reason exercises are seeded as real directories
/// rather than as a bespoke document format.
public struct ExerciseWorkspace: Sendable, Equatable {
    public let exercise: ExerciseSummary
    /// The folder the learner works in. Their edits live here and survive
    /// reopening; only an explicit reset discards them.
    public let workspace: URL
    /// The brief, pinned beside the editor.
    public let instructions: URL
    /// The file the editor opens on, and the run menu lists first.
    public let entry: URL

    public init(
        exercise: ExerciseSummary, workspace: URL, instructions: URL, entry: URL
    ) {
        self.exercise = exercise
        self.workspace = workspace
        self.instructions = instructions
        self.entry = entry
    }
}
