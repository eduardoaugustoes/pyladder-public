import Foundation
import Testing
@testable import PyLadderKit

/// The two learning-loop fields the sidecar adds for a language taught to a
/// Python programmer (spec §6, plan S4.1): `python_contrast` on an entry
/// briefing and `false_friend` on a failed grade. Both are optional on the
/// wire, so a Python reply decodes exactly as before.
@Suite("FalseFriend and Python contrast: decoding and what the screens show")
struct FalseFriendTests {
    private static let friend: JSONValue = .object([
        "id": .string("loose-equality"),
        "note": .string("== compares after juggling types; PHP wants ==="),
    ])

    @Test("decodes false_friend from a failed grade")
    func decodesFalseFriend() throws {
        let grade = try SidecarClient.decodeGradeResult(.object([
            "passed": .bool(false), "reason": .string("no"), "false_friend": Self.friend,
        ]))
        #expect(grade.falseFriend == FalseFriend(
            id: "loose-equality", note: "== compares after juggling types; PHP wants ==="
        ))
        #expect(grade.shownFalseFriend == grade.falseFriend)
    }

    @Test("decodes a grade without false_friend as nil, so the card shows none")
    func absentFalseFriend() throws {
        let grade = try SidecarClient.decodeGradeResult(.object([
            "passed": .bool(false), "reason": .string("no"),
        ]))
        #expect(grade.falseFriend == nil)
        #expect(grade.shownFalseFriend == nil)
    }

    @Test("never shows a false friend on a pass, even if one arrived")
    func neverOnAPass() throws {
        let grade = try SidecarClient.decodeGradeResult(.object([
            "passed": .bool(true), "reason": .string(""), "false_friend": Self.friend,
        ]))
        #expect(grade.shownFalseFriend == nil)
    }

    @Test("labels the verdict note and the briefing block with the snake")
    func labels() {
        #expect(FalseFriend.label == "🐍 False friend")
        #expect(PythonContrast.heading == "🐍 In Python")
        #expect(PythonContrast.falseFriendLabel == "False friend")
    }

    @Test("decodes python_contrast on an entry briefing")
    func decodesContrast() {
        let entry = SidecarClient.decodeMilestone(.object([
            "key": .string("strict-equality"), "title": .string("Equality"),
            "kind": .string("entry"), "headline": .string("h"),
            "python_contrast": .object([
                "python": .string("a == b"), "false_friend": .string("== is loose in PHP"),
            ]),
        ]))
        #expect(entry?.pythonContrast == PythonContrast(
            python: "a == b", falseFriend: "== is loose in PHP"
        ))
    }

    @Test("decodes a Python briefing, which has no contrast, as nil")
    func absentContrast() {
        let entry = SidecarClient.decodeMilestone(.object([
            "key": .string("tuples"), "title": .string("Tuples"),
            "kind": .string("entry"), "headline": .string("h"),
        ]))
        #expect(entry != nil)
        #expect(entry?.pythonContrast == nil)
    }

    @Test("an AttemptRecord grade without a false friend encodes no key for it")
    func encodesNoKeyWhenAbsent() throws {
        let data = try JSONEncoder().encode(GradeResult(passed: false, detail: "no"))
        #expect(!String(decoding: data, as: UTF8.self).contains("falseFriend"))
        let decoded = try JSONDecoder().decode(GradeResult.self, from: data)
        #expect(decoded == GradeResult(passed: false, detail: "no"))
    }
}

/// Engine item E16: a Hack concept may also carry `php_contrast`, and a habit
/// may come `from` PHP. Both are optional, so every other reply is unchanged.
@Suite("PHP contrast and PHP habits: decoding and labels")
struct PhpContrastTests {
    @Test("decodes php_contrast beside python_contrast")
    func decodesPhpContrast() {
        let entry = SidecarClient.decodeMilestone(.object([
            "key": .string("hack-vec"), "title": .string("vec"),
            "kind": .string("entry"), "headline": .string("h"),
            "php_contrast": .object([
                "php": .string("$xs = [1, 2];"), "false_friend": .string("a vec is not an array"),
            ]),
        ]))
        #expect(entry?.phpContrast == PhpContrast(php: "$xs = [1, 2];", falseFriend: "a vec is not an array"))
        #expect(entry?.pythonContrast == nil)
    }

    @Test("decodes a briefing without php_contrast as nil")
    func absentPhpContrast() {
        let entry = SidecarClient.decodeMilestone(.object([
            "key": .string("tuples"), "title": .string("Tuples"),
            "kind": .string("entry"), "headline": .string("h"),
        ]))
        #expect(entry?.phpContrast == nil)
    }

    @Test("labels a PHP habit as PHP and a Python habit as before")
    func labelsByOrigin() throws {
        let grade = try SidecarClient.decodeGradeResult(.object([
            "passed": .bool(false), "reason": .string("no"),
            "false_friend": .object([
                "id": .string("php-array"), "note": .string("n"), "from": .string("php"),
            ]),
        ]))
        #expect(grade.falseFriend == FalseFriend(id: "php-array", note: "n", from: "php"))
        #expect(grade.falseFriend?.shownLabel == "🐘 False friend from PHP")
        #expect(FalseFriend(id: "x", note: "n").shownLabel == FalseFriend.label)
        #expect(PhpContrast.heading == "🐘 In PHP")
    }

    @Test("an old record without from still decodes, and nil from encodes no key")
    func codableWithoutFrom() throws {
        let data = try JSONEncoder().encode(FalseFriend(id: "x", note: "n"))
        #expect(!String(decoding: data, as: UTF8.self).contains("from"))
        let old = Data(#"{"id":"x","note":"n"}"#.utf8)
        #expect(try JSONDecoder().decode(FalseFriend.self, from: old) == FalseFriend(id: "x", note: "n"))
    }

    @Test("concept_state's briefings decode in order, and an older reply has none")
    func decodesBriefings() {
        let opener: JSONValue = .object(["key": .string("hack-history"), "title": .string("Why Hack"),
                                         "kind": .string("entry"), "headline": .string("Why")])
        let state = SidecarClient.decodeConceptState(.object([
            "entry": .object(["key": .string("hack-files"), "kind": .string("entry")]),
            "briefings": .array([opener]),
        ]))
        #expect(state.briefings.map(\.key) == ["hack-history"])
        #expect(state.briefings.first?.isEntry == true)
        #expect(state.entry?.key == "hack-files")
        #expect(SidecarClient.decodeConceptState(.object(["entry": .null])).briefings.isEmpty)
    }

    @Test("concept_state's pre_read decodes as a card with no answer, and null is none")
    func decodesPreRead() {
        let card: JSONValue = .object([
            "card_key": .string("php-b15/gen-predict"), "deck": .string("php-b15"),
            "shape": .string("distinction"), "front": .string("What prints?"),
            "options": .array([.string("1"), .string("2"), .string("3")]),
            "blank": .null, "tags": .array([]), "runs": .array([]),
        ])
        let state = SidecarClient.decodeConceptState(.object(["pre_read": card]))
        #expect(state.preRead?.cardKey == "php-b15/gen-predict")
        #expect(state.preRead?.options == ["1", "2", "3"])
        #expect(SidecarClient.decodeConceptState(.object(["pre_read": .null])).preRead == nil)
        #expect(SidecarClient.decodeConceptState(.object([:])).preRead == nil)
    }
}
