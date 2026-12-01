import Testing
@testable import PyLadderKit

/// `masteryProgress` is duplicated logic — the sidecar scales the Progress
/// screen's bars with the same curve, and the verdict card scales its bar with
/// this one. They must agree, or the same atom reads as two different distances
/// from mastery on two screens.
@Suite("masteryProgress — the shared log scale")
struct MasteryProgressTests {

    /// Values produced by the sidecar's `StabilityBuilder._progress` on Python
    /// 3.14.3. If either side's formula changes, this fails.
    @Test("matches the sidecar's curve point for point")
    func matchesSidecar() {
        let expected: [(Double, Double)] = [
            (0.0, 0.0),
            (2.307, 0.3869),
            (5.0, 0.5797),
            (10.0, 0.7758),
            (19.9, 0.9834),
        ]
        for (stability, share) in expected {
            #expect(abs(masteryProgress(stability: stability) - share) < 0.0001)
        }
    }

    @Test("clamps at and beyond the mastery threshold")
    func clampsAtThreshold() {
        #expect(masteryProgress(stability: masteryStabilityDays) == 1)
        #expect(masteryProgress(stability: 60) == 1)
    }

    @Test("a never-reviewed atom is zero, not negative")
    func floorsAtZero() {
        #expect(masteryProgress(stability: 0) == 0)
        #expect(masteryProgress(stability: -1) == 0)
    }

    @Test("is log-scaled, so early stability is worth more than linear")
    func isLogScaled() {
        // Linear would put 2 days at 2/21 ≈ 9.5%. The log curve lifts it well
        // above that — the point of the scale, since 2 -> 21 days is several
        // reviews, not "90% of the work remaining".
        #expect(masteryProgress(stability: 2) > 0.3)
    }
}
