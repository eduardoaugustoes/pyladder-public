import Foundation
import Testing

/// Slice 3b's done criterion, kept as a test rather than a one-off check.
///
/// `PyLadderApp` is an `executableTarget` with no test target, so no assertion
/// can construct `AppShell` or render a view. What *can* be checked is the
/// source: whether the three APPLY destinations have their own `case` arms in
/// the destination switch, or fall through to `ComingSoon`.
///
/// A source-text assertion is a weak oracle and worth being honest about — it
/// proves an arm exists, not that it renders anything sensible. It earns its
/// place because the failure it guards against is specifically a *deletion*: a
/// refactor that drops an arm sends the lens silently back to "Coming soon",
/// the app still builds, every other test still passes, and nobody notices
/// until they open the screen.
@Suite("APPLY destinations are built")
struct ApplyDestinationTests {
    private var switchBody: String {
        get throws {
            let shell = URL(fileURLWithPath: #filePath)
                .deletingLastPathComponent()   // PyLadderKitTests
                .deletingLastPathComponent()   // Tests
                .deletingLastPathComponent()   // app
                .appendingPathComponent("Sources/PyLadderApp/AppShell.swift")
            let source = try String(contentsOf: shell, encoding: .utf8)
            let start = try #require(source.range(of: "private func screen(for destination"))
            let end = try #require(source.range(of: "private var header", range: start.upperBound..<source.endIndex))
            return String(source[start.lowerBound..<end.lowerBound])
        }
    }

    @Test("each APPLY lens has its own arm, not ComingSoon")
    func lensesAreBuilt() throws {
        let body = try switchBody
        for lens in ["applyProblems", "applySession", "applyResults"] {
            #expect(body.contains("case .\(lens):"), "\(lens) falls through to ComingSoon")
        }
    }

    /// The gap that shipped a half-built screen, closed.
    ///
    /// Slice 3b's criterion was "does not render `ComingSoon`", which a screen
    /// with no editor and no Run button satisfies completely. The session
    /// shipped able to ask questions and watch a timer, with no path from
    /// `clarifying` to a verdict at all — every method that advances the loop
    /// was unreachable from the UI, while the view-model tests drove them
    /// directly and stayed green.
    ///
    /// So the oracle is now "the screen calls the transitions", not merely "an
    /// arm exists". Still source text, and still weak in the same way — it
    /// cannot tell whether a button is reachable or sensibly placed. It catches
    /// the specific failure that actually happened: a view that renders a
    /// feature's first third.
    @Test("the session screen drives every transition the loop needs")
    func sessionScreenDrivesTheLoop() throws {
        let screens = URL(fileURLWithPath: #filePath)
            .deletingLastPathComponent()
            .deletingLastPathComponent()
            .deletingLastPathComponent()
            .appendingPathComponent("Sources/PyLadderApp/ApplyScreens.swift")
        let source = try String(contentsOf: screens, encoding: .utf8)

        for call in ["session.ask(", "session.beginCoding()", "session.run(source:", "session.submit()"] {
            #expect(source.contains(call), "the session screen never calls \(call)")
        }
    }

    /// C1 and D1's view halves, which no assertion can render.
    ///
    /// Weak in the way this whole suite is weak — source text proves a call
    /// exists, not that it works. Included because both failures it guards are
    /// *deletions* that leave the app building and every other test green: an
    /// editor that stops timing its edits, and a verdict that stops being
    /// forwarded. Both shipped that way before.
    @Test("the session screen captures edits and forwards its verdict")
    func sessionScreenRecordsAndReports() throws {
        let screens = URL(fileURLWithPath: #filePath)
            .deletingLastPathComponent()
            .deletingLastPathComponent()
            .deletingLastPathComponent()
            .appendingPathComponent("Sources/PyLadderApp/ApplyScreens.swift")
        let source = try String(contentsOf: screens, encoding: .utf8)

        #expect(source.contains("captureTiming: true"), "edits are not timed, so none are recorded")
        #expect(source.contains("session.recordEdit("), "edit events are observed and dropped")
        #expect(source.contains("onFinished(verdict)"), "the verdict never leaves the session screen")
        // An undefined axis must still appear on the results screen, labelled
        // as not scored rather than omitted or drawn as zero -- "not scored"
        // and "scored 0.00" are opposite facts, and a table that silently drops
        // a row cannot say which one happened.
        #expect(source.contains("not scored"), "the results screen cannot name a dropped axis")
        #expect(source.contains("verdict.axes["), "the results screen shows no per-axis score")
        #expect(source.contains("ApplyTimelineTable"), "the results screen shows no timeline")
        // The disclosure is the session's teaching content (C19), and it is
        // the piece most easily lost: every other element on the page renders
        // something the learner produced, so a dropped disclosure leaves a
        // page that still looks complete while saying nothing they can learn
        // from. A session with no questions scores zero on every asking axis
        // for one reason, and these rows are that reason.
        #expect(
            source.contains("ApplyDisclosureTable"),
            "the results screen never says what was withheld"
        )
        #expect(
            source.contains("verdict.axisNotes["),
            "the results screen shows a bare 0.00 with no reason for it"
        )
        #expect(
            source.contains("shown?.problemID"),
            "the results screen names a band without naming the problem"
        )
        // History, which is the difference between a results page and a
        // receipt. Sessions were stored correctly for weeks and none were
        // reachable, because the screen read a @State verdict and never asked
        // the sidecar for anything. Both calls are deletions that leave the app
        // building and every other test green.
        #expect(
            source.contains("sidecar.applySessions()"),
            "the results screen never loads stored sessions"
        )
        #expect(
            source.contains("sidecar.applySession("),
            "a stored session can be listed but never opened"
        )
    }

    /// Trap S2. The `default:` arm catches five destinations, not three:
    /// `typingLadder` and `settings` are genuinely unbuilt and rely on it.
    /// "Replace the default with explicit cases" is the plausible tidy-up that
    /// breaks the build.
    @Test("the default arm survives, because two other lenses still need it")
    func defaultArmSurvives() throws {
        let body = try switchBody
        #expect(body.contains("default:"))
        for unbuilt in ["typingLadder", "settings"] {
            #expect(
                !body.contains("case .\(unbuilt):"),
                "\(unbuilt) gained an arm — if that is deliberate, this test needs updating"
            )
        }
    }
}
