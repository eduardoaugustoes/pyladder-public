import SwiftUI

/// PyLadderEditor — an independent, encapsulated code-editor component.
///
/// This file IS the module's interface: everything a caller must know to use the
/// editor correctly. Callers configure it with one value (``EditorConfiguration``)
/// and receive events (``EditorEvent``); they never reach into the text view,
/// keystroke capture, or highlighting. That one-way "config in, events out" shape
/// is what makes the editor uncorruptable — there is no way for a caller to push
/// text or intercept keys, the two mistakes that broke the previous editor.
///
/// The implementation (hidden) is three doer-siblings over the text:
///   • TextSurface  — owns text, cursor, selection, IME (correct editing)
///   • EditObserver — passively emits edit + timing events (analytics)
///   • Highlighter  — decorates text via a TokenProvider seam (stubbed at v1)
/// and one property fed to Highlighter: ``EditorLanguage`` (Python now; others later).

// MARK: - Config in

/// The language whose grammar drives highlighting. A *property* consumed by the
/// highlighter, not a behavior — adding a language is new data, not new editor code.
public enum EditorLanguage: String, Sendable, CaseIterable {
    case none
    case python
    case php
    /// Hack, taught inside the PHP language: PHP's lexer with Hack's words.
    case hack
    // typescript, swift, … land here as data (a grammar/highlights file), with no
    // change to the editor's interface or its editing/capture code.

    /// A fresh highlighter source for this grammar. A new instance per editor,
    /// because a provider caches lexer state for exactly one document.
    public func makeTokenProvider() -> TokenProvider {
        switch self {
        case .none: NullTokenProvider()
        case .python: PythonTokenProvider()
        case .php: PhpTokenProvider()
        case .hack: HackTokenProvider()
        }
    }
}

/// Everything needed to stand up an editor instance. One value; sensible defaults.
public struct EditorConfiguration: Sendable {
    /// Grammar for syntax highlighting. `.none` = plain text.
    public var language: EditorLanguage
    /// Seed / reset content shown when the editor (re)loads.
    public var initialText: String
    /// Observe per-keystroke timing for analytics (wpm/pauses)? Editing works either way.
    public var captureTiming: Bool
    /// Apply syntax highlighting? (No-op until a TokenProvider is wired at v2.)
    public var highlighting: Bool
    /// Continue an over-long line on the next row (`true`) or keep it on one row
    /// and scroll sideways to reach it (`false`).
    public var wrapsLines: Bool

    public init(
        language: EditorLanguage = .none,
        initialText: String = "",
        captureTiming: Bool = true,
        highlighting: Bool = true,
        wrapsLines: Bool = true
    ) {
        self.language = language
        self.initialText = initialText
        self.captureTiming = captureTiming
        self.highlighting = highlighting
        self.wrapsLines = wrapsLines
    }

    /// A Python editor seeded with `initial`.
    public static func python(initial: String = "") -> EditorConfiguration {
        EditorConfiguration(language: .python, initialText: initial)
    }
}

// MARK: - Events out

/// One observed edit — derived from what the text view *did*, never from an
/// intercepted keystroke. Accented composition (São → ã) collapses to a single
/// `.insert` of one Character; a deletion is `.delete`; Return is `.newline`.
public struct EditorEdit: Sendable, Equatable {
    public enum Kind: Sendable, Equatable {
        case insert(String)   // the committed character(s)
        case delete           // one grapheme removed
        case newline
    }
    public let kind: Kind
    /// Seconds since the attempt began — the timeline analytics uses.
    public let offsetSeconds: Double

    /// Which line the edit landed on, 1-based, or nil when unknown.
    ///
    /// Read from the text storage at the moment the edit committed, so it is
    /// observed rather than inferred. G5's line-region rule needs *where* an
    /// edit happened, not just when: an edit counts as a reveal's consequence
    /// only if it touches the lines that constraint governs, and with no
    /// position that half of the rule can never fire.
    public let line: Int?

    public init(kind: Kind, offsetSeconds: Double, line: Int? = nil) {
        self.kind = kind
        self.offsetSeconds = offsetSeconds
        self.line = line
    }
}

/// What the editor tells the outside world. The caller reacts; it never reaches in.
public enum EditorEvent: Sendable {
    /// The current full text — the single source of truth for what was typed.
    case textChanged(String)
    /// One observed edit with timing (only emitted when `captureTiming` is on).
    case edit(EditorEdit)
    /// The user asked to submit from inside the editor (⌘↵).
    case submitted
}
