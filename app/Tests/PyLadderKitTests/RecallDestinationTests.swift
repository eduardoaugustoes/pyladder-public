import Foundation
import Testing

/// S4's done criterion, kept as a test rather than a one-off check.
///
/// Both halves are here deliberately, because the weaker one already let a
/// half-built screen ship. `ApplyDestinationTests` records it: slice 3b's
/// criterion was "does not render `ComingSoon`", which *a screen with no editor
/// and no Run button satisfies completely*. APPLY shipped able to ask questions
/// and watch a timer, with no path from `clarifying` to a verdict at all —
/// every method that advances the loop was unreachable from the UI, while the
/// view-model tests drove them directly and stayed green.
///
/// So: an arm must exist AND the screen must call the transitions. A RECALL
/// screen rendering a front with no reveal button is precisely that shape.
///
/// Both are source-text oracles and weak in the same way — they cannot tell
/// whether a button is reachable or sensibly placed. `PyLadderApp` is an
/// `executableTarget` with no test target, so nothing can construct `AppShell`
/// at all. They catch the specific failure that actually happened.
@Suite("RECALL destinations are built")
struct RecallDestinationTests {
    private static func source(_ file: String) throws -> String {
        let url = URL(fileURLWithPath: #filePath)
            .deletingLastPathComponent()   // PyLadderKitTests
            .deletingLastPathComponent()   // Tests
            .deletingLastPathComponent()   // app
            .appendingPathComponent("Sources/PyLadderApp/\(file)")
        return try String(contentsOf: url, encoding: .utf8)
    }

    private var switchBody: String {
        get throws {
            let source = try Self.source("AppShell.swift")
            let start = try #require(source.range(of: "private func screen(for destination"))
            let end = try #require(
                source.range(of: "private var header", range: start.upperBound..<source.endIndex)
            )
            return String(source[start.lowerBound..<end.lowerBound])
        }
    }

    @Test("each RECALL lens has its own arm, not ComingSoon")
    func lensesAreBuilt() throws {
        let body = try switchBody
        for lens in ["recallPractice", "recallDecks", "recallProgress"] {
            #expect(body.contains("case .\(lens):"), "\(lens) falls through to ComingSoon")
        }
    }

    /// The oracle that would have caught APPLY's half-built screen.
    ///
    /// Not "an arm exists" but "the screen drives the loop": without a call to
    /// `reveal()` the learner sees a question they can never answer, and
    /// without `rate(` nothing is ever graded — a review mode that reviews
    /// nothing, with every view-model test still green.
    @Test("the practice screen drives every transition the loop needs")
    func practiceScreenDrivesTheLoop() throws {
        let source = try Self.source("RecallScreens.swift")

        for call in ["session.loadNext()", "session.reveal()", "session.rate("] {
            #expect(source.contains(call), "the practice screen never calls \(call)")
        }
    }

    /// The drill must be WIRED, not merely offered.
    ///
    /// The Decks lens can declare an `onDrill` closure, render a Drill button
    /// and call it, and still do nothing — because the shell is what decides
    /// where that tag goes. This is the same failure `lensesAreBuilt` guards in
    /// the other direction: a screen whose transitions are all reachable from
    /// the UI but land nowhere, with every view-model test green.
    ///
    /// So assert the three links in the chain the shell owns: it passes a
    /// handler to Decks, that handler moves the selection to Practice, and the
    /// tag it captured reaches Practice's initialiser. Break any one and the
    /// button becomes decoration.
    @Test("drilling a tag is wired from the Decks lens through to Practice")
    func drillIsWiredThroughTheShell() throws {
        let body = try switchBody

        #expect(body.contains("onDrill:"), "the shell never hands Decks a drill handler")
        #expect(
            body.contains("selection = .recallPractice"),
            "drilling a tag never moves the learner to Practice"
        )
        #expect(
            body.contains("tag: recallTag"),
            "the drilled tag never reaches the practice screen"
        )
    }

    /// The Decks lens must offer the drill, and order the tags by what is owed.
    ///
    /// `tagsByDebt` is tested in `RecallClientTests`, but a screen that sorts
    /// correctly in a type nobody renders is worth nothing — this asserts the
    /// lens actually reads it rather than iterating the raw `tags` dictionary,
    /// whose order Swift does not even define.
    ///
    /// It asserts the **loop**, not the file. A first attempt searched for
    /// `deck.tagsByDebt` anywhere in the source and was vacuous: swapping the
    /// `ForEach` to `deck.tags.sorted` left the name in a doc comment and in
    /// the show-all count, and the test stayed green — verified by mutation.
    @Test("the decks lens ranks tags by debt and offers a drill")
    func decksLensOffersTheDrill() throws {
        let source = try Self.source("RecallScreens.swift")

        #expect(
            source.contains("ForEach(deck.tagsByDebt.prefix"),
            "the tag rows are not built from the debt ranking"
        )
        #expect(source.contains("onDrill(row.tag)"), "the Drill button does not pass its tag")
    }

    /// All four ratings must be offered, not just the two a drill can express.
    ///
    /// `TypingSession` hardcodes pass→3 / fail→1 because typing is binary, so
    /// `Grade.HARD` and `Grade.EASY` have been accepted on the wire for the
    /// app's whole history and never sent. Rendering the row from
    /// `RecallRating.allCases` is what finally sends them; iterating a subset
    /// would quietly keep two of them dead.
    @Test("the rating row is built from every rating, not a hand-picked subset")
    func everyRatingIsOffered() throws {
        let source = try Self.source("RecallScreens.swift")

        #expect(source.contains("RecallRating.allCases"))
    }
}
