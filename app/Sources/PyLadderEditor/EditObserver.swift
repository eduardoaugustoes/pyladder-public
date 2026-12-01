import AppKit

/// EditObserver — watches committed edits and emits ``EditorEdit`` events.
///
/// It is a pure, read-only observer of the text storage: it never mutates
/// characters, never moves the cursor, never touches the input path. That is the
/// correction of the old design, where capture *controlled* the text and thereby
/// broke it. Here editing happens normally in ``TextSurface``; this observer only
/// reports what already happened.
///
/// Accented input is handled correctly by construction: macOS commits `São`'s `ã`
/// as ONE grapheme through the text view's own IME, and this observer reads the
/// committed characters from storage — so `ã`/`ç`/`õ` count as one `.insert` each,
/// not the marked-text churn a key interceptor would see.
final class EditObserver: NSObject, NSTextStorageDelegate {
    private let emit: (EditorEdit) -> Void
    private let now: () -> Double
    private let startedAt: Double

    init(now: @escaping () -> Double, emit: @escaping (EditorEdit) -> Void) {
        self.now = now
        self.startedAt = now()
        self.emit = emit
    }

    func textStorage(
        _ textStorage: NSTextStorage,
        didProcessEditing editedMask: NSTextStorageEditActions,
        range editedRange: NSRange,
        changeInLength delta: Int
    ) {
        // Ignore attribute-only edits (e.g. future syntax-highlighting passes) —
        // only actual character changes are typing.
        guard editedMask.contains(.editedCharacters) else { return }

        let offset = now() - startedAt
        // Where the edit landed, read from storage as it stands after the edit.
        // A delete leaves the caret at `editedRange.location`, which is the line
        // the removed text came from; an insert reports the line it went onto.
        let line = Self.line(of: editedRange.location, in: textStorage.string)

        if delta < 0 {
            // One or more graphemes removed. Emit a delete per removed grapheme.
            for _ in 0..<(-delta) {
                emit(EditorEdit(kind: .delete, offsetSeconds: offset, line: line))
            }
            return
        }
        guard delta > 0, editedRange.location != NSNotFound else { return }

        // Read the COMMITTED inserted text and split into graphemes (Characters),
        // so an accented composite counts as one insert. A committed newline is
        // reported as `.newline`.
        let inserted = (textStorage.string as NSString).substring(with: editedRange)
        // A paste spans lines, so the line advances as the run is walked rather
        // than being stamped once for the whole range.
        var cursor = line
        for character in inserted {
            if character == "\n" {
                emit(EditorEdit(kind: .newline, offsetSeconds: offset, line: cursor))
                cursor = cursor.map { $0 + 1 }
            } else {
                emit(EditorEdit(
                    kind: .insert(String(character)), offsetSeconds: offset, line: cursor
                ))
            }
        }
    }

    /// The 1-based line containing `location`, or nil if the offset is not real.
    ///
    /// Counts newlines before the offset over UTF-16 units, which is what
    /// `NSRange` indexes — walking Characters instead would drift on any
    /// astral-plane grapheme (an emoji in a comment is enough).
    static func line(of location: Int, in text: String) -> Int? {
        guard location != NSNotFound, location >= 0 else { return nil }
        let ns = text as NSString
        let bounded = min(location, ns.length)
        var line = 1
        for index in 0..<bounded where ns.character(at: index) == 0x000A {
            line += 1
        }
        return line
    }
}
