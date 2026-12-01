import AppKit

/// An `NSTextView` that cannot put a tab character into a code file.
///
/// Same principle as the smart-quote and em-dash substitutions already turned
/// off in this editor: the keystroke that is helpful when writing English
/// produces something invalid when writing code. A tab is worse than a
/// nuisance — PEP 8 asks for four spaces, and Python 3 raises `TabError` on a
/// file that mixes the two — so pressing Tab inserts spaces and the file never
/// holds a tab at all.
///
/// How many spaces is the ``IndentationPolicy``'s call, which a language
/// profile supplies; the view only enforces it.
///
/// Nothing here warns or repairs, because there is nothing inconsistent to
/// warn about: the wrong character is never written in the first place. The
/// editor reports what it did once, through ``onIndentSubstitution``, so the
/// rule is learned rather than merely enforced.
public final class CodeTextView: NSTextView {

    /// Called when Tab was turned into spaces, so the UI can say so briefly.
    /// Fires only on a real substitution, never on a dedent.
    public var onIndentSubstitution: (() -> Void)?

    /// What one indent level is in this buffer's language.
    public let indentation: IndentationPolicy

    public init(
        frame: NSRect,
        textContainer: NSTextContainer?,
        indentation: IndentationPolicy
    ) {
        self.indentation = indentation
        super.init(frame: frame, textContainer: textContainer)
    }

    /// Python's four spaces — the policy every buffer had before profiles.
    public override convenience init(frame: NSRect, textContainer: NSTextContainer?) {
        self.init(frame: frame, textContainer: textContainer, indentation: .fourSpaces)
    }

    @available(*, unavailable)
    required init?(coder: NSCoder) {
        fatalError("CodeTextView is built in code, never from a nib.")
    }

    /// Tab: insert spaces up to the next indent stop.
    ///
    /// With a selection spanning lines, indent every touched line — the
    /// behaviour anyone who has indented a block in another editor expects.
    public override func insertTab(_ sender: Any?) {
        let selection = selectedRange()
        if selection.length > 0, spansMultipleLines(selection) {
            shiftSelectedLines(dedent: false)
        } else {
            insertText(
                indentation.spacesForTab(atColumn: column(of: selection.location)),
                replacementRange: selection
            )
        }
        onIndentSubstitution?()
    }

    /// Shift-Tab: remove one indent level.
    public override func insertBacktab(_ sender: Any?) {
        shiftSelectedLines(dedent: true)
    }

    /// Refuse a literal tab from any other route — paste, an agent edit, a
    /// key binding we do not know about. The guarantee is about the file's
    /// bytes, not about one key.
    public override func insertText(_ string: Any, replacementRange: NSRange) {
        guard let text = tabFreeText(from: string) else {
            super.insertText(string, replacementRange: replacementRange)
            return
        }
        super.insertText(text.cleaned, replacementRange: replacementRange)
        if text.didSubstitute { onIndentSubstitution?() }
    }

    /// The incoming text with tabs expanded to spaces, or `nil` when it is not
    /// text we can inspect.
    private func tabFreeText(from string: Any) -> (cleaned: String, didSubstitute: Bool)? {
        let original: String
        if let plain = string as? String {
            original = plain
        } else if let attributed = string as? NSAttributedString {
            original = attributed.string
        } else {
            return nil
        }
        guard original.contains("\t") else { return (original, false) }
        return (
            original.replacingOccurrences(of: "\t", with: indentation.unit),
            true
        )
    }

    // MARK: - Geometry

    /// The caret's column — its distance from the start of its line, which is
    /// what decides how far the next indent stop is.
    private func column(of location: Int) -> Int {
        location - lineStart(before: location)
    }

    /// Index just after the newline preceding `location`.
    private func lineStart(before location: Int) -> Int {
        let text = string as NSString
        guard location > 0 else { return 0 }
        let searched = NSRange(location: 0, length: min(location, text.length))
        let newline = text.rangeOfCharacter(
            from: .newlines, options: .backwards, range: searched
        )
        return newline.location == NSNotFound ? 0 : newline.location + newline.length
    }

    private func spansMultipleLines(_ range: NSRange) -> Bool {
        let text = string as NSString
        let clamped = NSRange(
            location: min(range.location, text.length),
            length: min(range.length, max(0, text.length - range.location))
        )
        return text.rangeOfCharacter(from: .newlines, options: [], range: clamped).location
            != NSNotFound
    }

    // MARK: - Block indent / dedent

    /// Indent or dedent every line the selection touches, as one undoable edit.
    private func shiftSelectedLines(dedent: Bool) {
        let text = string as NSString
        let affected = text.lineRange(for: selectedRange())
        let original = text.substring(with: affected)
        var didSubstitute = false

        let rebuilt = original
            .split(separator: "\n", omittingEmptySubsequences: false)
            .map { line -> String in
                if dedent {
                    guard let indent = indentation.dedented(line) else {
                        return String(line)
                    }
                    let body = line.dropFirst(
                        indentation.leadingWhitespaceCount(of: line)
                    )
                    return indent + body
                }
                // Never indent a blank line: it would leave trailing whitespace
                // on a line the user cannot see.
                guard !line.trimmingCharacters(in: .whitespaces).isEmpty else {
                    return String(line)
                }
                didSubstitute = true
                return indentation.unit + line
            }
            .joined(separator: "\n")

        guard rebuilt != original else { return }
        guard shouldChangeText(in: affected, replacementString: rebuilt) else { return }
        textStorage?.replaceCharacters(in: affected, with: rebuilt)
        didChangeText()
        setSelectedRange(NSRange(location: affected.location, length: (rebuilt as NSString).length))
        if didSubstitute { onIndentSubstitution?() }
    }
}

/// The name this view had before language profiles.
public typealias PythonCodeTextView = CodeTextView
