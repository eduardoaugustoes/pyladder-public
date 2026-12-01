import Testing
@testable import PyLadderKit

@Suite struct AtomComplexityTests {
    private func caseValue(_ bound: String, _ when: String) -> JSONValue {
        .object(["bound": .string(bound), "when": .string(when)])
    }

    @Test func decodesEveryCaseInOrder() throws {
        let value: JSONValue = .object([
            "sizes": .object(["n": .string("len(items)")]),
            "time": .object([
                "worst": caseValue("Θ(n²)", "reverse order"),
                "best": caseValue("Θ(n)", "already sorted"),
                "average": caseValue("Θ(n²)", "random order"),
            ]),
            "space": .object([
                "best": caseValue("Θ(1)", "any input"),
                "average": caseValue("Θ(1)", "any input"),
                "worst": caseValue("Θ(1)", "any input"),
            ]),
            "why": .string("Each item walks left past every larger item."),
            "alternatives": .array([.object([
                "approach": .string("sorted(items)"), "note": .string("Timsort."),
                "time": .object(["worst": caseValue("Θ(n log n)", "any input")]),
                "space": .object(["worst": caseValue("Θ(n)", "any input")]),
            ])]),
        ])
        let c = try #require(AtomComplexity(json: value))
        #expect(c.time.map(\.name) == ["best", "average", "worst"])
        #expect(c.time.first == .init(name: "best", bound: "Θ(n)", when: "already sorted"))
        #expect(c.sizes == [.init(letter: "n", meaning: "len(items)")])
        #expect(c.alternatives.first?.time.first?.bound == "Θ(n log n)")
    }

    @Test func notApplicableDecodesToEmptyCases() throws {
        let value: JSONValue = .object([
            "sizes": .object([:]), "time": .string("n/a"), "space": .string("n/a"),
            "why": .string("A type annotation runs no code."),
        ])
        let c = try #require(AtomComplexity(json: value))
        #expect(c.time.isEmpty && c.space.isEmpty)
    }

    @Test func nullDecodesToNil() {
        #expect(AtomComplexity(json: .null) == nil)
    }

    @Test func alternativeWorstIsTheWorstCaseNotTheLast() throws {
        let value: JSONValue = .object([
            "sizes": .object(["n": .string("len(items)")]),
            "time": .object(["worst": caseValue("Θ(n)", "any")]),
            "space": .object(["worst": caseValue("Θ(1)", "any")]),
            "why": .string("x"),
            "alternatives": .array([.object([
                "approach": .string("list.append"), "note": .string("y"),
                "time": .object([
                    "worst": caseValue("Θ(n)", "a resize"),
                    "amortized": caseValue("Θ(1)", "over many appends"),
                ]),
                "space": .object(["worst": caseValue("Θ(n)", "a resize")]),
            ])]),
        ])
        let alt = try #require(AtomComplexity(json: value)?.alternatives.first)
        #expect(alt.worstTime == "Θ(n)")
        #expect(alt.worstSpace == "Θ(n)")
    }
}
