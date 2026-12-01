import Foundation

/// Where the caret should land after text was replaced underneath it.
///
/// Extracted from the view so it can be tested at all: an executable target
/// cannot be imported by tests, and this arithmetic is exactly the kind that
/// looks right and is off by one.
///
/// The problem it solves: an agent edits a document over MCP, the view is
/// updated to match, and leaving the caret at zero would throw the user to the
/// top of the file every time. Shifting it by however much the text before it
/// changed keeps them where they were.
public enum CaretPreservation {

    /// The caret's new offset, given the text before and after.
    ///
    /// Needs both texts, not just their lengths. A length delta says how much
    /// changed but not *where*, and the caret only moves when the change was
    /// above it — so the first version of this, which keyed on lengths alone,
    /// left the caret at 900 when a hundred characters were inserted above it,
    /// pointing a hundred characters earlier in the text than where it visually
    /// sat. The next keystroke landed mid-token in an unrelated function.
    ///
    /// Comparing the common prefix answers the real question. It is O(n) over
    /// UTF-16 units, which for a source file is nothing next to the relayout
    /// the replacement itself causes.
    public static func restoredOffset(
        caret: Int,
        from previous: String,
        to updated: String
    ) -> Int {
        let before = Array(previous.utf16)
        let after = Array(updated.utf16)

        // Where the two texts stop agreeing — the first character the edit
        // touched.
        var common = 0
        while common < before.count, common < after.count,
              before[common] == after[common] {
            common += 1
        }

        // A caret at or before the change does not move. One after it shifts by
        // however much the text grew or shrank.
        let shifted = caret <= common ? caret : caret + (after.count - before.count)
        return min(max(0, shifted), after.count)
    }
}
