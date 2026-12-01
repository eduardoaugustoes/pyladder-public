import Foundation

/// The brief for an authored exercise, pinned beside the editor.
///
/// **Why this is not a fourth `SplitMode`.** `openPair` reassigns `splitMode`
/// from the clicked file's extension on every open
/// (`ProjectSession.swift:403`), so a mode holding the instructions would be
/// replaced the first time the learner opened a Python file — the brief would
/// disappear exactly when they started working. The instructions are
/// **orthogonal** to the split: a column that stays while the panes beside it
/// change, which is also what browser-based coding pads do.
///
/// **Read-only, and a snapshot.** Unlike the Markdown split — which renders the
/// live `TextDocument` so the preview cannot drift from what is being typed
/// (`ProjectsScreen.swift:303-305`) — the brief is not being edited. Loading the
/// text once means it costs nothing to keep on screen, and there is no second
/// buffer that could disagree with the file.
public struct ExerciseInstructions: Equatable, Sendable {
    /// The file the text came from. Kept so the pane can name its source and a
    /// caller can reload without being told the path again.
    public let url: URL
    /// The Markdown, as read.
    public let markdown: String

    public init(url: URL, markdown: String) {
        self.url = url
        self.markdown = markdown
    }

    /// Read the brief, or `nil` if it cannot be read.
    ///
    /// A missing file is not an error worth surfacing here: `load_exercise`
    /// already refuses to load an exercise whose `instructions` names a file
    /// that does not exist (`exercises.py:119-124`), so by the time this runs
    /// the only way to fail is a workspace damaged after it was prepared. The
    /// pane hides, the editor still works, and the learner is not handed a
    /// dialog about a file they never chose.
    public static func load(from url: URL) -> ExerciseInstructions? {
        guard let markdown = try? String(contentsOf: url, encoding: .utf8) else {
            return nil
        }
        return ExerciseInstructions(url: url, markdown: markdown)
    }

    /// What the pane header shows — the filename, not the whole path. The
    /// learner opened one exercise; where its README sits on disk is noise.
    public var title: String { url.lastPathComponent }
}
