import AppKit
import PyLadderEditor

/// Everything the editor and typing practice need to know about one language.
///
/// One value per language, so a screen takes a profile instead of hard-coding
/// Python. It carries only editing concerns: what highlights the text, what
/// Tab means, and what folds. Project toolchains and APPLY stay outside it
/// (constraints C11 and C12 of the multi-language plan).
public struct LanguageProfile: Sendable {
    /// Matches the language's id in the registry (`curriculum/languages.json`).
    public let id: String
    /// The grammar the editor dispatches on.
    public let editor: EditorLanguage
    /// A fresh highlighter source. A factory, not an instance, because a
    /// provider caches lexer state for exactly one document.
    public let tokens: @Sendable () -> TokenProvider
    /// What Tab inserts, and how Shift-Tab dedents.
    public let indentation: IndentationPolicy
    /// Which line ranges can fold.
    public let folds: FoldableRegionFinder

    public init(
        id: String,
        editor: EditorLanguage,
        tokens: @escaping @Sendable () -> TokenProvider,
        indentation: IndentationPolicy,
        folds: FoldableRegionFinder
    ) {
        self.id = id
        self.editor = editor
        self.tokens = tokens
        self.indentation = indentation
        self.folds = folds
    }
}

/// The compiled-in profiles.
public enum LanguageProfiles {
    /// Python: the lexer-backed highlighter, Tab as four spaces with tabs
    /// refused, and docstring / comment-run folds.
    public static let python = LanguageProfile(
        id: "python",
        editor: .python,
        tokens: { PythonTokenProvider() },
        indentation: .fourSpaces,
        folds: FoldableRegionFinder()
    )

    /// PHP: the PHP lexer, Tab as four spaces (PSR-12: "Code MUST use an
    /// indent of 4 spaces … and MUST NOT use tabs"), and comment folds. No
    /// dedent rules: braces, not indentation, end a PHP block.
    public static let php = LanguageProfile(
        id: "php",
        editor: .php,
        tokens: { PhpTokenProvider() },
        indentation: .fourSpaces,
        folds: .php
    )

    /// Every compiled profile by id: the languages this build can show.
    public static let compiled: [String: LanguageProfile] = [python.id: python, php.id: php]
}

public extension CodeTextView {
    /// A code view that indents the way `profile`'s language does.
    convenience init(frame: NSRect, textContainer: NSTextContainer?, profile: LanguageProfile) {
        self.init(frame: frame, textContainer: textContainer, indentation: profile.indentation)
    }
}
