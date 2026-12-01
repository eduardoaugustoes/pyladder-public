import Testing

@testable import PyLadderKit

/// The sentence the Ladder's undo dialog shows before anything is written.
/// It is the learner's only chance to see which attempt goes, so it names the
/// attempt and the schedule that replaces it — in plain words, one fact each.
@Suite("Undo says what it will remove and what is left")
struct UndoResultTests {
    @Test("names the removed attempt and the schedule it returns to")
    func withAttemptsLeft() {
        let result = UndoResult(
            atomID: 249, undoneTimestamp: "2026-09-27T07:13:58Z", passed: false, attemptsLeft: 3,
            stability: 16.188, difficulty: 2.104, due: "2026-09-22T09:29:28+00:00"
        )

        #expect(result.summary == "Removes the fail from 2026-09-27 07:13. "
            + "The schedule goes back to stability 16.2 days, due 2026-09-22.")
    }

    @Test("says the atom is new again when no attempt is left")
    func withNoneLeft() {
        let result = UndoResult(
            atomID: 7, undoneTimestamp: "2026-09-01T10:00:00Z", passed: true, attemptsLeft: 0,
            stability: nil, difficulty: nil, due: nil
        )

        #expect(result.summary == "Removes the pass from 2026-09-01 10:00. "
            + "No attempt is left, so the atom is new again.")
    }
}
