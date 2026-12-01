import Foundation
import Observation

/// How long the current exercise has taken.
///
/// **Why time is recorded at all.** An exercise is scored on tests passing *and*
/// time taken, because the constraint it trains under is a real one — the
/// interview it models is 45 minutes, and a solution that arrives at minute 90
/// is a different outcome from the same solution at minute 30.
///
/// **Why over-budget is not a failure.** The clock keeps counting past the
/// limit and the run is still recorded. Stopping the learner at the buzzer
/// would throw away the most interesting data — that they got there, and how
/// long it actually took — and an alarm pushes people to stop thinking. The
/// budget is shown so the pressure is real; it is not enforced.
///
/// Lives here rather than in the view for the reason the rest of this module
/// does: `PyLadderApp` is an `executableTarget` with no test target, so logic
/// placed there cannot be asserted at all.
@MainActor
@Observable
public final class ExerciseClock {
    /// Seconds elapsed since `start`. Zero before it is started.
    public private(set) var elapsed: TimeInterval = 0
    /// The author's budget, or `0` when they set none.
    public private(set) var limitSeconds: Int = 0

    /// Injected so tests can move time by hand rather than sleeping, the
    /// pattern `RecallSession` uses (`RecallSessionTests.swift`). A suite that
    /// waits for a real second is a suite that is flaky *and* slow.
    private let clock: @Sendable () -> Date
    private var startedAt: Date?
    private var ticker: Timer?

    public init(clock: @escaping @Sendable () -> Date = { Date() }) {
        self.clock = clock
    }

    /// Whether a budget exists to be over.
    public var hasLimit: Bool { limitSeconds > 0 }

    /// Past the author's budget. Always `false` when there is no budget —
    /// without a limit there is nothing to exceed, and returning `true` would
    /// colour the clock as a warning about a rule nobody set.
    public var isOverBudget: Bool { hasLimit && elapsed > Double(limitSeconds) }

    /// The elapsed time, as the banner shows it.
    public var elapsedLabel: String { Self.label(Int(elapsed)) }

    /// Begin timing. Starting an already-running clock is ignored rather than
    /// restarting it: the workspace view can appear more than once for one
    /// sitting — switching lenses and back — and each of those would otherwise
    /// silently reset the learner's time to zero.
    public func start(limitSeconds: Int) {
        self.limitSeconds = limitSeconds
        guard startedAt == nil else { return }
        startedAt = clock()
        elapsed = 0
        startTicking()
    }

    /// Stop timing and keep the elapsed total, which is what gets recorded.
    public func stop() {
        ticker?.invalidate()
        ticker = nil
    }

    /// Recompute from the clock rather than counting ticks.
    ///
    /// A timer that increments a counter drifts, and loses everything that
    /// happened while the machine was asleep — a learner who closed the lid for
    /// lunch would come back having apparently spent no time at all.
    public func tick() {
        guard let startedAt else { return }
        elapsed = clock().timeIntervalSince(startedAt)
    }

    private func startTicking() {
        ticker?.invalidate()
        // One second: the display shows whole seconds, so anything faster is
        // work nobody can see.
        ticker = Timer.scheduledTimer(
            withTimeInterval: 1.0, repeats: true
        ) { [weak self] _ in
            Task { @MainActor in self?.tick() }
        }
    }

    /// `38m` / `1h 05m` — a budget, rounded to the minute because that is the
    /// precision an author sets one in.
    public static func budget(_ seconds: Int) -> String {
        let minutes = seconds / 60
        guard minutes >= 60 else { return "\(minutes)m" }
        return String(format: "%dh %02dm", minutes / 60, minutes % 60)
    }

    /// `07:12` / `1:04:30` — elapsed time, to the second, because while you are
    /// working the seconds are the part that moves.
    public static func label(_ seconds: Int) -> String {
        let safe = max(0, seconds)
        let (hours, minutes, secs) = (safe / 3600, (safe % 3600) / 60, safe % 60)
        guard hours > 0 else { return String(format: "%02d:%02d", minutes, secs) }
        return String(format: "%d:%02d:%02d", hours, minutes, secs)
    }
}
