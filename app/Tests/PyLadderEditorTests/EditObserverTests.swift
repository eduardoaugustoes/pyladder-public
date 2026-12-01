import AppKit
import Testing
@testable import PyLadderEditor

/// Tests the capture sibling through the behavior that matters: given real edits
/// to an NSTextStorage (the same events the text view produces), does the observer
/// emit the correct `EditorEdit` stream — crucially, an accented composite as ONE
/// insert (the São fix), and a deletion as one delete per grapheme.
@MainActor
struct EditObserverTests {

    private func run(_ mutate: (NSTextStorage) -> Void) -> [EditorEdit] {
        var emitted: [EditorEdit] = []
        var clock = 0.0
        let observer = EditObserver(now: { clock += 1; return clock }, emit: { emitted.append($0) })
        let storage = NSTextStorage()
        storage.delegate = observer
        mutate(storage)
        return emitted
    }

    @Test func it_emits_one_insert_per_typed_character() {
        let edits = run { storage in
            for ch in "x = 1" {
                storage.replaceCharacters(in: NSRange(location: storage.length, length: 0),
                                          with: String(ch))
            }
        }
        let inserts = edits.compactMap { if case .insert(let s) = $0.kind { return s } else { return nil } }
        #expect(inserts == ["x", " ", "=", " ", "1"])
    }

    @Test func it_counts_an_accented_composite_as_one_insert() {
        // São: macOS commits the ã as a single grapheme. Observing the committed
        // text (not key events) must yield ONE insert for "ã", not two.
        let edits = run { storage in
            storage.replaceCharacters(in: NSRange(location: 0, length: 0), with: "São")
        }
        let inserts = edits.compactMap { if case .insert(let s) = $0.kind { return s } else { return nil } }
        #expect(inserts == ["S", "ã", "o"])
        #expect(inserts.count == 3)   // three graphemes, not four
    }

    @Test func it_emits_delete_for_a_removal() {
        let edits = run { storage in
            storage.replaceCharacters(in: NSRange(location: 0, length: 0), with: "ab")
            storage.replaceCharacters(in: NSRange(location: 1, length: 1), with: "")  // delete 'b'
        }
        #expect(edits.last?.kind == .delete)
    }

    @Test func it_emits_newline_for_a_committed_return() {
        let edits = run { storage in
            storage.replaceCharacters(in: NSRange(location: 0, length: 0), with: "a\n")
        }
        let kinds = edits.map(\.kind)
        #expect(kinds == [.insert("a"), .newline])
    }

    @Test func it_reports_the_line_an_edit_landed_on() {
        let edits = run { storage in
            storage.replaceCharacters(in: NSRange(location: 0, length: 0), with: "a\nb\nc")
        }
        // "a" on line 1; the newline closes line 1; "b" opens line 2, and so on.
        #expect(edits.map(\.line) == [1, 1, 2, 2, 3])
    }

    @Test func it_reports_the_line_for_an_edit_into_existing_text() {
        let edits = run { storage in
            storage.replaceCharacters(in: NSRange(location: 0, length: 0), with: "one\ntwo\n")
            // Append to the third (empty) line.
            storage.replaceCharacters(in: NSRange(location: 8, length: 0), with: "x")
        }
        #expect(edits.last?.line == 3)
    }

    @Test func it_reports_the_line_a_delete_came_from() {
        let edits = run { storage in
            storage.replaceCharacters(in: NSRange(location: 0, length: 0), with: "ab\ncd")
            storage.replaceCharacters(in: NSRange(location: 4, length: 1), with: "")  // 'd'
        }
        #expect(edits.last?.kind == .delete)
        #expect(edits.last?.line == 2)
    }

    @Test func it_counts_lines_over_utf16_so_an_emoji_does_not_shift_them() {
        // NSRange indexes UTF-16; an astral-plane grapheme is two units. Walking
        // Characters instead would report the line after an emoji as line 1.
        let edits = run { storage in
            storage.replaceCharacters(in: NSRange(location: 0, length: 0), with: "x = '🎉'\n")
            storage.replaceCharacters(in: NSRange(location: 9, length: 0), with: "y")
        }
        #expect(edits.last?.line == 2)
    }

    @Test func it_ignores_attribute_only_edits() {
        // A future highlighting pass sets attributes, not characters — must emit nothing.
        var emitted: [EditorEdit] = []
        let observer = EditObserver(now: { 0 }, emit: { emitted.append($0) })
        let storage = NSTextStorage(string: "abc")
        storage.delegate = observer
        storage.addAttributes([.foregroundColor: NSColor.red], range: NSRange(location: 0, length: 3))
        #expect(emitted.isEmpty)
    }
}
