import Foundation

/// What the two panes are showing.
///
/// The split has one shape and two meanings. Code pairs a module with its
/// tests; Markdown pairs a document with how it will look. Both put the thing
/// you edit on the left and the thing that tells you whether it is right on the
/// right, which is why one layout serves both rather than needing two screens.
public enum SplitMode: Equatable, Sendable {
    /// Production on the left, its tests on the right.
    case code
    /// Source on the left, rendered preview on the right.
    case markdown
    /// One pane, the whole width. For files that have no counterpart worth
    /// showing — a TOML config, a lockfile, a `.gitignore`.
    case single

    /// Which mode a file belongs in.
    ///
    /// Extension-based: what a file *is* decides how it is shown, so opening
    /// anything never requires a mode to be chosen first.
    ///
    /// Everything opens. A file that is neither Python nor Markdown gets a
    /// plain editor rather than nothing at all — clicking `pyproject.toml` and
    /// having the editor ignore you is worse than showing it unhighlighted.
    public static func mode(for url: URL) -> SplitMode {
        let ext = url.pathExtension.lowercased()
        if Self.markdownExtensions.contains(ext) { return .markdown }
        if ext == "py" { return .code }
        return .single
    }

    /// Extensions treated as Markdown. `.markdown` and `.mdown` are rarer but
    /// cost one array entry each to support.
    static let markdownExtensions: Set<String> = ["md", "markdown", "mdown", "mkd"]
}
