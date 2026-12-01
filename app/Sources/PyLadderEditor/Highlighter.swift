import AppKit

/// Highlighter — decorates the text with scope colors, as a separate attribute
/// pass, from tokens a ``TokenProvider`` supplies.
///
/// At v1 this is deliberately a no-op: the ``TokenProvider`` seam exists and is
/// wired, but the default provider returns nothing. That is the anti-re-architecture
/// insurance the research called for — turning on Python highlighting later means
/// swapping in a tree-sitter-backed ``TokenProvider``; the editor and capture code
/// never change.
///
/// Highlighting is strictly a *rendering* concern: it only ever calls
/// `addAttributes` over ranges in a `begin/endEditing` pass, never mutates
/// characters and never moves the cursor. It is applied AFTER an edit settles
/// (from the caller's textDidChange), never inline in `didProcessEditing` (which
/// would union ranges and move the insertion point — the very cursor bug).

/// A named syntax scope (e.g. "keyword", "string", "comment"). Language grammars
/// map source ranges to these; the ``Styler`` maps them to colors.
public struct ScopeName: Sendable, Hashable {
    public let rawValue: String
    public init(_ rawValue: String) { self.rawValue = rawValue }
}

/// Produces (range, scope) pairs for a slice of text. The seam where a language
/// grammar plugs in. v1 default: `NullTokenProvider` (returns nothing).
public protocol TokenProvider: Sendable {
    func tokens(in text: String, range: NSRange) -> [(NSRange, ScopeName)]
    /// Text changed from `characterOffset` on; a caching provider drops what
    /// it knew past that point.
    func invalidate(from characterOffset: Int, in text: String)
    /// Forget everything — a new document, or a change that cannot be located.
    func invalidateAll()
}

public extension TokenProvider {
    /// A provider that caches nothing has nothing to drop.
    func invalidate(from characterOffset: Int, in text: String) {}
    func invalidateAll() {}
}

/// v1 provider: no tokens, so no highlighting. Swapping this for a tree-sitter
/// provider is the entire v2 change.
public struct NullTokenProvider: TokenProvider {
    public init() {}
    public func tokens(in text: String, range: NSRange) -> [(NSRange, ScopeName)] { [] }
}

/// Maps scope names to text attributes. A tiny default palette; real themes later.
struct Styler {
    func attributes(for scope: ScopeName) -> [NSAttributedString.Key: Any] {
        switch scope.rawValue {
        case "keyword", "tag": return [.foregroundColor: NSColor.systemPurple]
        case "variable": return [.foregroundColor: NSColor.systemTeal]
        case "string":  return [.foregroundColor: NSColor.systemGreen]
        case "comment": return [.foregroundColor: NSColor.secondaryLabelColor]
        case "number":  return [.foregroundColor: NSColor.systemOrange]
        default:        return [.foregroundColor: NSColor.labelColor]
        }
    }
}

final class Highlighter {
    private let provider: TokenProvider
    private let styler = Styler()

    init(provider: TokenProvider) {
        self.provider = provider
    }

    /// Re-apply highlighting over the whole document as a separate attribute pass.
    /// No-op when the provider yields nothing (v1). Never mutates characters.
    func apply(to storage: NSTextStorage) {
        let full = NSRange(location: 0, length: storage.length)
        let tokens = provider.tokens(in: storage.string, range: full)
        guard !tokens.isEmpty else { return }

        storage.beginEditing()
        // Reset to the base color, then paint each scoped range.
        storage.addAttributes([.foregroundColor: NSColor.labelColor], range: full)
        for (range, scope) in tokens where NSMaxRange(range) <= storage.length {
            storage.addAttributes(styler.attributes(for: scope), range: range)
        }
        storage.endEditing()
    }
}
