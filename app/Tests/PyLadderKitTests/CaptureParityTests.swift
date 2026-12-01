import Testing
@testable import PyLadderKit

/// The safety net the editor rewrite requires: the observed keystroke stream
/// (now derived from the editor's edit events, not intercepted keys) must still
/// reconstruct to the SAME text the editor reports as the source of truth. If
/// these ever drift, we'd grade the right text but log wrong analytics, or
/// vice-versa. This also preserves the `<bs>`/`<nl>` wire-format the Python
/// trainer shares.
struct CaptureParityTests {
    private let engine = CaptureEngine()

    private func reconstruct(_ tokens: [Keystroke.Token]) -> String {
        engine.reconstructText(tokens.enumerated().map { index, token in
            Keystroke(offsetSeconds: Double(index), token: token)
        })
    }

    @Test func plain_typing_reconstructs_to_the_text() {
        let tokens: [Keystroke.Token] = "x = 1".map { .character($0) }
        #expect(reconstruct(tokens) == "x = 1")
    }

    @Test func accented_insert_reconstructs_with_one_grapheme() {
        // The editor emits ONE .character("ã") for the composed grapheme, so the
        // reconstruction contains "São" (3 graphemes), matching editor.currentText.
        let tokens: [Keystroke.Token] = "São".map { .character($0) }
        #expect(reconstruct(tokens) == "São")
        #expect(reconstruct(tokens).count == 3)
    }

    @Test func backspace_and_newline_reconstruct_correctly() {
        let tokens: [Keystroke.Token] = [
            .character("a"), .character("b"), .backspace, .newline, .character("c"),
        ]
        #expect(reconstruct(tokens) == "a\nc")
    }
}
