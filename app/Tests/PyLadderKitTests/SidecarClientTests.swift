import Foundation
import Testing
@testable import PyLadderKit

/// Integration tests that spawn the REAL `pyladderd` sidecar over stdio and
/// exercise the reliability contract end to end. They are the Swift half of the
/// spec's "Sidecar reliability" falsifying tests: the readiness handshake
/// completes, a full round-trip works, and killing the child mid-call surfaces
/// a typed error within the timeout instead of hanging.
///
/// Each test points the sidecar at a throwaway DB in a temp dir so runs are
/// isolated and the migration seeds a fresh ladder.
@Suite("SidecarClient — owns the sidecar reliability contract", .serialized)
struct SidecarClientTests {
    /// A `now` at which the seeded ladder's first atom is unlocked and due.
    private static let now = ISO8601DateFormatter().date(from: "2026-07-07T12:00:00Z")!

    /// Build a client bound to the real sidecar, writing to a unique temp DB.
    /// `timeout` is short in the crash test so the assertion is fast if the
    /// contract were ever violated (a hang would blow the test's own deadline).
    private func makeClient(timeout: Double = SidecarClient.defaultRequestTimeout) -> SidecarClient {
        let launcher = SidecarLauncher.pyladderd(databasePath: temporaryDatabasePath())
        return SidecarClient(launcher: launcher, requestTimeout: timeout)
    }

    @Test("completes the readiness handshake before accepting calls")
    func readinessHandshake() async throws {
        let client = makeClient()
        // start() returns only once the child sent {type:ready, protocol_version:1}
        // and the version matched; a hang or mismatch would throw/fail here.
        try await client.start()
        await client.shutdown()
    }

    @Test("round-trips next_atom to grade to review over the real sidecar")
    func roundTrip() async throws {
        let client = makeClient()

        let atom = try await client.nextAtom(now: Self.now, seed: 7)
        #expect(atom.atomID > 0)
        #expect(!atom.prompt.isEmpty)
        #expect(atom.graderType == "parse")
        // The topic chip on the prompt card: must arrive over the real wire.
        #expect(!atom.category.isEmpty)

        let source = renderAssignment(name: atom.name, value: atom.value)
        let grade = try await client.grade(
            GradeRequest(
                atomID: atom.atomID,
                source: source,
                bindings: ["name": .string(atom.name), "value": atom.value]
            )
        )
        #expect(grade.passed)

        let review = try await client.review(
            ReviewRequest(atomID: atom.atomID, grade: 3, reviewDate: Self.now)
        )
        #expect(review.nextIntervalDays >= 0)
        #expect(!review.isLapse)
        #expect(!review.due.isEmpty)

        await client.shutdown()
    }

    @Test("decodes the caret view from a syntax failure over the real sidecar")
    func decodesCaretView() async throws {
        let client = makeClient()
        let atom = try await client.nextAtom(now: Self.now, seed: 7)

        // `return x = 1` is a statement where an expression must be — the exact
        // shape that used to grade as a bare "syntax error" with no location.
        let grade = try await client.grade(
            GradeRequest(
                atomID: atom.atomID,
                source: "def f():\n    return x = 1\n",
                bindings: ["name": .string(atom.name), "value": atom.value]
            )
        )
        #expect(!grade.passed)
        #expect(grade.detail.contains("line 2"))
        let caret = try #require(grade.caretView)
        #expect(caret.contains("^"))
        #expect(caret.contains("return x = 1"))

        await client.shutdown()
    }

    @Test("surfaces a typed error when the sidecar is killed mid-call, never hangs")
    func crashMidCallSurfacesTypedError() async throws {
        let client = makeClient(timeout: 10)

        // Warm the child and capture its pid, then kill it out from under a
        // fresh request. The contract: every in-flight caller fails immediately
        // with a typed error (childExited), well inside the request timeout.
        try await client.start()
        let pid = await client.childProcessID()
        #expect(pid != nil)

        await withThrowingTaskGroup(of: Void.self) { group in
            group.addTask {
                // This call is in flight when the child dies.
                do {
                    _ = try await client.nextAtom(now: Self.now, seed: 1)
                } catch let error as SidecarError {
                    // Any typed sidecar error is a pass — it did NOT hang.
                    switch error {
                    case .childExited, .timedOut, .launchFailed, .handshakeFailed:
                        break
                    default:
                        Issue.record("unexpected sidecar error: \(error)")
                    }
                    return
                } catch {
                    Issue.record("non-typed error escaped: \(error)")
                    return
                }
                // If nextAtom returned a value, the kill raced after completion;
                // still not a hang, so acceptable but note it.
            }
            group.addTask {
                // Give the request a moment to be sent, then SIGKILL the child.
                try await Task.sleep(nanoseconds: 200_000_000)
                if let pid { kill(pid, SIGKILL) }
            }
            try? await group.waitForAll()
        }

        // A subsequent call transparently relaunches the child (restart on crash).
        let recovered = try await client.nextAtom(now: Self.now, seed: 2)
        #expect(recovered.atomID > 0)

        await client.shutdown()
    }

    @Test("maps a sidecar-reported error to a typed sidecarRejected")
    func typedRejection() async throws {
        let client = makeClient()
        do {
            _ = try await client.grade(
                GradeRequest(atomID: 999_999, source: "x = 1", bindings: [:])
            )
            Issue.record("expected an unknown_atom rejection")
        } catch let error as SidecarError {
            guard case .sidecarRejected(let type, _) = error else {
                Issue.record("expected sidecarRejected, got \(error)")
                await client.shutdown()
                return
            }
            #expect(type == "unknown_atom")
        }
        await client.shutdown()
    }

    @Test("decodes a real psl_progress payload field-for-field over the sidecar")
    func pslProgressRoundTrip() async throws {
        let client = makeClient()
        // Record two clean isolated drills on the first symbol so the ladder has
        // real state (an unlocked key), then read the progress snapshot back and
        // assert the JSON decoded into the Swift model correctly. This is the
        // only test that exercises the snake_case→camelCase + nested-array +
        // optional-reaction mapping in SidecarClient.pslProgress against actual
        // sidecar JSON (not a stub).
        let target = try await client.pslNextTarget(keyboardLanguage: "U.S.")
        for i in 0..<2 {
            let strokes = target.target.enumerated().map { idx, ch in
                Keystroke(offsetSeconds: Double(idx) * 0.12, token: .character(ch))
            }
            _ = try await client.pslRecordDrill(PslDrillRequest(
                drillID: "\(target.symbol)-rt-\(i)", timestamp: Self.now,
                symbol: target.symbol, target: target.target, keystrokes: strokes,
                level: target.level, active: target.active
            ))
        }

        let progress = try await client.pslProgress(now: Self.now, keyboardLanguage: "U.S.")
        #expect(progress.totalDrills >= 2)
        #expect(progress.keysUnlocked >= 1)          // keys_unlocked decoded
        #expect(progress.requiredCoverage >= 1)      // required_coverage decoded
        #expect(!progress.nextUp.isEmpty)            // next_up decoded
        // the drilled key is present with its camelCase-mapped fields intact.
        let key = try #require(progress.keys.first { $0.glyph == target.symbol })
        #expect(key.unlocked)
        #expect(key.drills >= 2)                     // drills (not "drills" typo'd away)
        #expect(key.level >= 1)
        #expect(key.coverageHave == key.coveredPartners.count)  // coverage[0] mapped
        #expect(key.coverageNeed == progress.requiredCoverage)  // coverage[1] mapped

        await client.shutdown()
    }

    /// Undo is two writes on the sidecar side — delete the attempt, rebuild
    /// the schedule by replay — so the only honest test is the real one: two
    /// attempts made the way the app makes them, then undone over the wire.
    @Test("undoes the last attempt over the real sidecar: preview, apply, refuse")
    func undoLastAttemptRoundTrip() async throws {
        let client = makeClient()
        let atom = try await client.nextAtom(now: Self.now, seed: 7)
        let later = Self.now.addingTimeInterval(86_400)
        let iso = ISO8601DateFormatter()
        // `record_attempt` re-grades the source and logs THAT verdict, and the
        // replay reads the log. So the passing attempt must really pass — a
        // placeholder source is logged as a fail, and the replay then rebuilds
        // a schedule no review produced. In the app both come from one grade.
        let bindings: [String: AtomValue] = ["name": .string(atom.name), "value": atom.value]
        let passing = renderAssignment(name: atom.name, value: atom.value)

        let first = try await client.review(ReviewRequest(atomID: atom.atomID, grade: 3, reviewDate: Self.now))
        try await client.recordAttempt(RecordAttemptRequest(
            atomID: atom.atomID, source: passing, bindings: bindings, ts: iso.string(from: Self.now),
            wordsPerMinute: 30, corrections: 0, pauses: 0, seconds: 5
        ))
        _ = try await client.review(ReviewRequest(atomID: atom.atomID, grade: 1, reviewDate: later))
        try await client.recordAttempt(RecordAttemptRequest(
            atomID: atom.atomID, source: "", bindings: bindings, ts: iso.string(from: later),
            wordsPerMinute: 30, corrections: 0, pauses: 0, seconds: 5
        ))

        let preview = try await client.undoLastAttempt(atomID: atom.atomID, now: later, apply: false)
        #expect(preview.attemptsLeft == 1)
        #expect(preview.stability == first.stability, "the rebuilt schedule is the one before the slip")

        let applied = try await client.undoLastAttempt(atomID: atom.atomID, now: later, apply: true)
        #expect(applied == preview, "the preview promised exactly what was applied")

        // A preview writes nothing, and an apply does: one attempt was left, so
        // one more undo empties the atom, and the next has nothing to undo.
        let emptied = try await client.undoLastAttempt(atomID: atom.atomID, now: later, apply: true)
        #expect(emptied.attemptsLeft == 0)
        #expect(emptied.stability == nil)
        await #expect(throws: SidecarError.self) {
            _ = try await client.undoLastAttempt(atomID: atom.atomID, now: later, apply: true)
        }

        await client.shutdown()
    }

    @Test("decodes a real stability payload field-for-field over the sidecar")
    func stabilityRoundTrip() async throws {
        let client = makeClient()
        // Grade one atom so at least one memory state exists, then read the
        // snapshot back. This is the only test exercising the snake_case→camelCase
        // mapping of SidecarClient.stability against actual sidecar JSON.
        let atom = try await client.nextAtom(now: Self.now, seed: 1)
        _ = try await client.review(ReviewRequest(
            atomID: atom.atomID, grade: 3, reviewDate: Self.now
        ))
        // The history series is replayed from the ATTEMPTS log, which `review`
        // does not write — the app records both, so the test must too or the
        // replay has nothing to walk.
        try await client.recordAttempt(RecordAttemptRequest(
            atomID: atom.atomID, source: "x = 1", bindings: [:],
            ts: ISO8601DateFormatter().string(from: Self.now),
            wordsPerMinute: 30, corrections: 0, pauses: 0, seconds: 5
        ))

        let view = try await client.stability(now: Self.now)

        #expect(view.totalAtoms > 0)                 // total_atoms decoded
        #expect(view.reviewed >= 1)                  // reviewed decoded
        // Buckets are anchored so the threshold is a boundary — a bar is wholly
        // mastered or wholly not. If the mapping or the anchoring regressed, some
        // bar would span it and this would fail.
        #expect(!view.histogram.isEmpty)
        for bucket in view.histogram {
            #expect(bucket.mastered == (Double(bucket.startDay) >= 21.0))
        }
        // every reviewed atom is counted in exactly one cohort
        let c = view.cohorts
        #expect(c.mastered + c.almost + c.building + c.fresh == view.reviewed)
        // the projection starts at today's real mastered count and never falls
        let first = try #require(view.projection.first)
        #expect(first.mastered == c.mastered)
        // History is the replayed past, ending exactly where the forecast begins
        // — the two are drawn as one line, so a mismatch would render a step at
        // the join that no review caused.
        let last = try #require(view.history.last)
        #expect(last.dayOffset == 0)
        #expect(last.mastered == first.mastered)
        #expect(view.history.allSatisfy { $0.dayOffset <= 0 })
        let counts: [Int] = view.projection.map(\.mastered)
        let isMonotonic = counts == counts.sorted()
        #expect(isMonotonic)
        // per-atom rows decoded, progress in range
        let row = try #require(view.atoms.first)
        #expect(!row.rule.isEmpty)                   // rule decoded
        #expect(row.progress >= 0 && row.progress <= 1)

        await client.shutdown()
    }

    @Test("decodes a real concept_state payload over the sidecar")
    func conceptStateRoundTrip() async throws {
        let client = makeClient()

        // No atom id: read state without firing anything.
        let quiet = try await client.conceptState(now: Self.now, atomID: nil)
        #expect(!quiet.concepts.isEmpty)
        #expect(quiet.entry == nil)
        let tuples = try #require(quiet.concepts.first { $0.key == "tuples" })
        #expect(tuples.total == 2)

        // Serving an atom of a declared concept fires its briefing, with the
        // authored content decoded field-for-field.
        let indexing = try #require(quiet.concepts.first { $0.key == "indexing-and-slicing" })
        #expect(indexing.total == 3)
        let served = try await client.conceptState(now: Self.now, atomID: 24)
        let entry = try #require(served.entry)
        #expect(entry.key == "indexing-and-slicing")
        #expect(entry.isEntry)
        #expect(!entry.headline.isEmpty)
        #expect(!entry.why.isEmpty)
        #expect(!entry.sections.isEmpty)
        let question = try #require(entry.questions.first)
        #expect(question.options.count == question.why.count)
        #expect(question.answer < question.options.count)

        // Once-ever: the same atom served again briefs nothing.
        let again = try await client.conceptState(now: Self.now, atomID: 24)
        #expect(again.entry == nil)

        await client.shutdown()
    }

    /// The APPLY loop against the real sidecar — the seam nothing covered.
    ///
    /// Every other APPLY test sits on one side of the wire. The Swift tests use
    /// a scripted `Sidecar` conformer that accepts whatever arguments it is
    /// handed, and the Python tests call `Server.handle` directly with params
    /// written by hand. Both were green while the client sent `apply_ask` and
    /// `apply_run` without the `problem_id` the server requires — so every
    /// question and every run failed with `unknown APPLY problem: None`, and
    /// `ApplySession`'s `try?` swallowed the error into a no-op.
    ///
    /// A mock that never asserts its arguments cannot fail this way, which is
    /// precisely why this one talks to the real process.
    @Test("the APPLY loop works against the real sidecar, params and all")
    func applyLoopOverTheWire() async throws {
        let client = makeClient()

        let problem = try await client.applyProblem(id: "longest-unique-substring")
        #expect(!problem.prompt.isEmpty)
        #expect(problem.durationSeconds > 0)

        // The name the checks will call, and the prompt saying it.
        //
        // Not decoration: until the sidecar sent this, `apply_run` graded with
        // no binding at all, so `{name}` in the atom's template never resolved
        // and EVERY check failed for EVERY submission — including provably
        // correct ones. The problems were unsolvable as authored, and no test
        // on either side could see it, because both sides agreed the run had
        // failed.
        //
        // Asserted here rather than against a mock for the reason this whole
        // test exists: a mock returns whatever it was handed, so it cannot
        // fail when a field stops crossing the wire.
        #expect(!problem.symbolName.isEmpty)
        #expect(problem.prompt.contains(problem.symbolName))

        // A question that lands on a constraint this problem actually withholds.
        let answer = try await client.applyAsk(
            sessionID: "s1",
            problemID: "longest-unique-substring",
            question: "What if every character is the same?",
            source: "",
            offsetSeconds: 12.0
        )
        #expect(!answer.text.isEmpty)
        #expect(answer.revealedKeys == ["all_same_character"])

        // A correct solution, written under the name the prompt stated, passes
        // every check. This is the end-to-end form of the claim: the half that
        // tells the learner and the half that binds the grader agree.
        let correct = try await client.applyRun(
            sessionID: "s1",
            problemID: "longest-unique-substring",
            source: """
            def \(problem.symbolName)(s):
                seen = {}
                best = left = 0
                for i, ch in enumerate(s):
                    if ch in seen and seen[ch] >= left:
                        left = seen[ch] + 1
                    seen[ch] = i
                    best = max(best, i - left + 1)
                return best
            """,
            offsetSeconds: 20.0
        )
        let allPassed = correct.results.allSatisfy { $0.passed }
        #expect(allPassed, "a correct solution failed a check")
        #expect(correct.blocked == nil, "a correct solution was reported as blocked")
        #expect(!correct.results.isEmpty, "a correct solution ran no checks")

        // A wrong answer still runs: what is asserted is that checks come back
        // at all, which is what failed before.
        let results = try await client.applyRun(
            sessionID: "s1",
            problemID: "longest-unique-substring",
            source: "def f(s):\n    return 0",
            offsetSeconds: 30.0
        )
        #expect(!results.results.isEmpty)

        // Source that does not COMPILE must never look like a pass. Before
        // this, the server returned an empty result list and the app counted
        // zero failures, so a SyntaxError rendered as "every check passed".
        let broken = try await client.applyRun(
            sessionID: "s1",
            problemID: "longest-unique-substring",
            source: "def f(s): // not python\n    return 0",
            offsetSeconds: 45.0
        )
        #expect(broken.results.isEmpty, "a syntax error cannot run checks")
        #expect(broken.blocked != nil, "a syntax error must be reported as blocked")
        #expect(broken.blocked?.kind == "SyntaxError")

        // And the verdict decodes. Asserted here rather than against a mock
        // because the field this covers — `undefined_axes` — was dropped at the
        // wire, and a scripted conformer returns whatever it was handed, so it
        // cannot see a decode that never happens. Found by mutation.
        let verdict = try await client.applySubmit(
            ApplyLedger(
                problemID: "longest-unique-substring",
                sessionID: "s1",
                questions: [],
                runs: [],
                edits: [],
                submittedAt: 300,
                idleAfterLastReveal: 0,
                source: ""
            )
        )
        #expect(!verdict.band.isEmpty)
        #expect(verdict.provisional, "a session with no qualifying failure is provisional")
        #expect(verdict.undefinedAxes.contains("A5"), "the undefined axes were not decoded")

        // The session just submitted must be readable back. This is the whole
        // history feature end to end: for weeks sessions were stored correctly
        // and none could be listed or opened, because nothing ever asked. A
        // mock cannot catch that -- it returns what it was handed, so a verb
        // the client never sends and a decode that never runs both look fine.
        let sessions = try await client.applySessions()
        let mine = sessions.first { $0.sessionID == "s1" }
        #expect(mine != nil, "a session that was just submitted is not in history")
        #expect(mine?.problemID == "longest-unique-substring")
        #expect(mine?.finished == true, "a submitted session is not marked finished")
        #expect(mine?.title.isEmpty == false, "the history row has no readable title")

        // And opening it returns the same verdict, rescored from the ledger
        // rather than replayed from a stored score.
        let reopened = try await client.applySession("s1")
        #expect(reopened.band == verdict.band, "a reopened session scored differently")
        #expect(
            reopened.undefinedAxes.contains("A5"),
            "the reopened verdict lost its undefined axes"
        )

        await client.shutdown()
    }

    // MARK: Helpers

    /// Render a Python assignment for the `parse` grader, quoting strings.
    private func renderAssignment(name: String, value: AtomValue) -> String {
        switch value {
        case .int(let v): return "\(name) = \(v)"
        case .double(let v): return "\(name) = \(v)"
        case .bool(let v): return "\(name) = \(v ? "True" : "False")"
        case .null: return "\(name) = None"
        case .string(let v):
            // The sidecar sends every pool value as a JSON string (the pools mix
            // types), so an int atom's value arrives as "0", decoding to .string.
            // Render a numeric/bool/None literal UNQUOTED — the way a user types
            // it — so the assignment matches the atom's rule. Only genuine string
            // literals get quotes.
            if Int(v) != nil || Double(v) != nil || v == "True" || v == "False" || v == "None" {
                return "\(name) = \(v)"
            }
            return "\(name) = '\(v)'"
        }
    }

    /// A unique throwaway SQLite path so each test seeds an isolated ladder.
    private func temporaryDatabasePath() -> String {
        let dir = FileManager.default.temporaryDirectory
            .appendingPathComponent("pyladder-tests-\(UUID().uuidString)", isDirectory: true)
        try? FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
        return dir.appendingPathComponent("exercises.sqlite3").path
    }
}
