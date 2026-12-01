import Foundation
import Testing
@testable import PyLadderProject

/// A clock the test moves by hand, mirroring `RecallSessionTests`. A reference
/// type because the session's clock closure is `@Sendable`, which a captured
/// `var` cannot satisfy.
private final class MovableClock: @unchecked Sendable {
    var now: Date
    init(_ now: Date) { self.now = now }
}

/// The exercise session clock.
///
/// Two properties carry the weight. **Re-entering the workspace does not reset
/// the time** — the view can appear more than once in a sitting, and a clock
/// that restarted on each would quietly hand the learner back a zero. And
/// **going over the budget is not a failure**: the clock keeps counting and the
/// run is still recorded, because when someone got there is more interesting
/// than whether they beat a buzzer.
@Suite("The exercise clock measures the sitting, and does not police it")
@MainActor
struct ExerciseClockTests {

    private static func clockAt(_ seconds: TimeInterval) -> MovableClock {
        MovableClock(Date(timeIntervalSince1970: seconds))
    }

    @Test("a fresh clock has not started")
    func startsAtZero() {
        let clock = ExerciseClock()

        #expect(clock.elapsed == 0)
        #expect(clock.elapsedLabel == "00:00")
    }

    @Test("elapsed time comes from the clock")
    func measuresElapsed() {
        let time = Self.clockAt(100)
        let exerciseClock = ExerciseClock(clock: { time.now })
        exerciseClock.start(limitSeconds: 2700)

        time.now = Date(timeIntervalSince1970: 172)
        exerciseClock.tick()

        #expect(exerciseClock.elapsed == 72)
        #expect(exerciseClock.elapsedLabel == "01:12")
    }

    /// The property that keeps a sitting honest. Switching to another lens and
    /// back re-runs `onAppear`, so a restart here would silently zero the time
    /// the learner had already spent.
    @Test("restarting an already-running clock keeps the elapsed time")
    func restartDoesNotReset() {
        let time = Self.clockAt(0)
        let exerciseClock = ExerciseClock(clock: { time.now })
        exerciseClock.start(limitSeconds: 2700)
        time.now = Date(timeIntervalSince1970: 600)
        exerciseClock.tick()

        exerciseClock.start(limitSeconds: 2700)
        exerciseClock.tick()

        #expect(exerciseClock.elapsed == 600)
    }

    /// Recomputed from the clock rather than counted, so time that passes while
    /// the machine sleeps is still counted — a learner who shuts the lid for
    /// lunch has not done the exercise in zero seconds.
    @Test("time that passes without ticks is still counted")
    func survivesASleep() {
        let time = Self.clockAt(0)
        let exerciseClock = ExerciseClock(clock: { time.now })
        exerciseClock.start(limitSeconds: 2700)

        time.now = Date(timeIntervalSince1970: 3600)
        exerciseClock.tick()

        #expect(exerciseClock.elapsed == 3600)
    }

    @Test("stopping keeps the total")
    func stopKeepsTheTotal() {
        let time = Self.clockAt(0)
        let exerciseClock = ExerciseClock(clock: { time.now })
        exerciseClock.start(limitSeconds: 2700)
        time.now = Date(timeIntervalSince1970: 300)
        exerciseClock.tick()

        exerciseClock.stop()

        #expect(exerciseClock.elapsed == 300)
    }

    @Test("under the budget is not over it")
    func underBudget() {
        let time = Self.clockAt(0)
        let exerciseClock = ExerciseClock(clock: { time.now })
        exerciseClock.start(limitSeconds: 2700)

        time.now = Date(timeIntervalSince1970: 2699)
        exerciseClock.tick()

        #expect(exerciseClock.isOverBudget == false)
    }

    @Test("past the budget is flagged, and the clock keeps running")
    func overBudgetKeepsCounting() {
        let time = Self.clockAt(0)
        let exerciseClock = ExerciseClock(clock: { time.now })
        exerciseClock.start(limitSeconds: 2700)

        time.now = Date(timeIntervalSince1970: 3000)
        exerciseClock.tick()

        #expect(exerciseClock.isOverBudget)
        #expect(exerciseClock.elapsed == 3000, "the clock must not stop at the buzzer")
    }

    /// Without a limit there is nothing to exceed. Reporting over-budget would
    /// colour the banner as a warning about a rule the author never set.
    @Test("no budget means never over budget")
    func noLimitIsNeverOver() {
        let time = Self.clockAt(0)
        let exerciseClock = ExerciseClock(clock: { time.now })
        exerciseClock.start(limitSeconds: 0)

        time.now = Date(timeIntervalSince1970: 100_000)
        exerciseClock.tick()

        #expect(exerciseClock.hasLimit == false)
        #expect(exerciseClock.isOverBudget == false)
    }

    @Test(
        "a budget reads in minutes, and in hours once it is long enough",
        arguments: [(2700, "45m"), (300, "5m"), (3600, "1h 00m"), (5400, "1h 30m")]
    )
    func budgetLabels(seconds: Int, expected: String) {
        #expect(ExerciseClock.budget(seconds) == expected)
    }

    @Test(
        "elapsed time reads to the second, and grows an hours field",
        arguments: [
            (0, "00:00"), (72, "01:12"), (3599, "59:59"),
            (3600, "1:00:00"), (3870, "1:04:30"),
        ]
    )
    func elapsedLabels(seconds: Int, expected: String) {
        #expect(ExerciseClock.label(seconds) == expected)
    }

    /// A negative interval means the system clock moved backwards under us.
    /// Rendering "-1:-5" would look like a bug in the exercise rather than in
    /// the machine.
    @Test("a backwards clock reads as zero, not as garbage")
    func negativeIsClamped() {
        #expect(ExerciseClock.label(-30) == "00:00")
    }
}
