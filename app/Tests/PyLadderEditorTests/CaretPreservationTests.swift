import Foundation
import Testing
@testable import PyLadderEditor

@Suite("The caret survives text replaced underneath it")
struct CaretPreservationTests {
    private func restore(_ caret: Int, _ before: String, _ after: String) -> Int {
        CaretPreservation.restoredOffset(caret: caret, from: before, to: after)
    }

    @Test("an insertion ABOVE the caret carries it down")
    func insertionAboveShiftsDown() {
        // The bug the length-only version had: it left the caret where it was,
        // pointing at earlier text than where it visually sat, so the next
        // keystroke landed mid-token somewhere else entirely.
        let before = "line1\nline2\nCARET"
        let after = "inserted\nline1\nline2\nCARET"
        let caret = (before as NSString).range(of: "CARET").location

        let restored = restore(caret, before, after)

        #expect(restored == (after as NSString).range(of: "CARET").location,
                "the caret must still sit at the same text")
    }

    @Test("a deletion ABOVE the caret carries it up")
    func deletionAboveShiftsUp() {
        let before = "deleted\nline1\nCARET"
        let after = "line1\nCARET"
        let caret = (before as NSString).range(of: "CARET").location

        #expect(restore(caret, before, after)
            == (after as NSString).range(of: "CARET").location)
    }

    @Test("a change BELOW the caret leaves it alone")
    func changeBelowDoesNotMoveIt() {
        let before = "CARET\nline2\n"
        let after = "CARET\nline2\nappended\n"
        let caret = 2   // inside CARET

        #expect(restore(caret, before, after) == 2)
    }

    @Test("identical text leaves the caret exactly where it was")
    func identicalTextIsIdentity() {
        let text = "def add(a, b):\n    return a + b\n"
        #expect(restore(17, text, text) == 17)
    }

    @Test("the caret never lands outside the new text")
    func staysInsideTheDocument() {
        // The edit may have removed the line the caret sat on entirely.
        let before = String(repeating: "x\n", count: 300)
        #expect(restore(500, before, "tiny\n") <= 5)
        #expect(restore(500, before, "") == 0)
    }

    @Test("the result is a valid offset for any pair of texts")
    func alwaysValid() {
        let samples = ["", "a", "abc\ndef\n", String(repeating: "line\n", count: 40)]
        for before in samples {
            for after in samples {
                for caret in [-5, 0, 1, 7, 200] {
                    let result = restore(caret, before, after)
                    #expect(result >= 0)
                    #expect(result <= (after as NSString).length,
                            "caret=\(caret) gave \(result) for a \((after as NSString).length)-unit text")
                }
            }
        }
    }
}
