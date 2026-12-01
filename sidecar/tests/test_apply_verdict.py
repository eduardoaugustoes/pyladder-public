"""Bands, the trend, and the wire — what a session looks like once it is over.

Slice 1 produced the number. This decides what is said about it.

Two rules from §3.6 and §5 shape everything here and both are easy to get
subtly wrong. A **provisional** session — one where some axis could not be
computed — is excluded from the trend, because a session that demonstrated
little of the conduct APPLY trains is not evidence about the trend either way.
And a **repeat** attempt at a problem is plotted separately (C19): the verdict
fully discloses, so a second attempt has a known withheld set and its score is
not comparable to a first.
"""

from __future__ import annotations

import pytest

from pyladder_sidecar.apply_ledger import (
    ApplyLedger,
    Failure,
    Question,
    Reveal,
    Withheld,
)
from pyladder_sidecar.apply_verdict import (
    BANDS,
    band_for,
    build_verdict,
    trend_points,
)


def a_ledger(session_id="s1", problem_id="p1", started="2026-09-01T12:00:00Z", **over):
    base = ApplyLedger(
        problem_id=problem_id,
        session_id=session_id,
        started_at=started,
        withheld=(Withheld(key="k1", critical=True, asserts=(0,)),),
        questions=(Question(t=10.0, matched="k1", specificity="named_condition"),),
        reveals=(Reveal(t=11.0, text="...", keys=("k1",)),),
        failures=(
            Failure(
                asked_after_fail=True,
                cause_addressed="cause",
                thrash=0,
                t_first_edit=0.0,
                qualifying=True,
            ),
        ),
    )
    return base.replace(**over) if over else base


class DescribeTheBands:
    """§3.4. Cutoffs are asserted placeholders, not derived — so they are pinned."""

    def it_names_every_band_at_its_own_floor(self):
        assert band_for(0.75) == "Strong"
        assert band_for(0.55) == "Solid"
        assert band_for(0.35) == "Developing"
        assert band_for(0.0) == "Below bar"

    def it_puts_a_value_just_under_a_floor_in_the_lower_band(self):
        """Boundaries are where a band table is wrong, so both sides are tested."""
        assert band_for(0.7499) == "Solid"
        assert band_for(0.5499) == "Developing"
        assert band_for(0.3499) == "Below bar"

    def it_bands_a_perfect_session_as_strong(self):
        assert band_for(1.0) == "Strong"

    def it_covers_the_whole_range_with_no_gap(self):
        """A gap would leave some composite with no band at all.

        Cheap to assert and impossible to eyeball: the table is four ranges and
        an off-by-one in any floor leaves a sliver unnamed.
        """
        value = 0.0
        while value <= 1.0:
            assert band_for(round(value, 4)) in {b for b, _ in BANDS}
            value += 0.0005

    def it_bands_the_worked_fixture_as_solid(self):
        """§3.7's session scores 0.6861, which the plan states lands in Solid.

        Ties the band table back to the one composite computed by hand, so the
        two artifacts cannot drift apart silently.
        """
        assert band_for(0.6861) == "Solid"

    def it_never_reports_a_band_for_a_score_outside_the_scale(self):
        with pytest.raises(ValueError):
            band_for(1.5)
        with pytest.raises(ValueError):
            band_for(-0.1)


class DescribeTheVerdict:
    """What the Results screen is handed."""

    def it_carries_the_composite_and_its_band(self):
        verdict = build_verdict(a_ledger())
        assert verdict.band == band_for(verdict.composite)

    def it_rounds_the_reported_composite_to_four_places(self):
        """Rounded once, here — the rescorer carries full precision throughout.

        Rounding earlier changes the arithmetic: on the §3.7 fixture, rounding
        each axis first gives 0.686091 where full precision gives 0.686087.
        """
        verdict = build_verdict(a_ledger())
        assert verdict.composite == round(verdict.composite, 4)

    def it_marks_a_session_missing_an_axis_as_provisional(self):
        verdict = build_verdict(a_ledger(failures=()))
        assert verdict.provisional

    def it_names_which_axes_were_undefined(self):
        """"Provisional" alone is not actionable.

        A learner who is told only that a session did not count cannot tell
        whether they coded blind or the problem had no critical constraints.
        """
        verdict = build_verdict(a_ledger(failures=()))
        assert "A5" in verdict.undefined_axes

    def it_says_nothing_about_which_constraint_any_check_tested(self):
        """The fourth boundary. Same claim as the sandbox, grader, and wire.

        A verdict is where disclosure is finally *allowed* (L5 discloses at the
        end), but the score itself must not carry assert text — that leaks into
        the trend and into anything that stores a verdict.
        """
        verdict = build_verdict(a_ledger())
        rendered = f"{verdict.composite}{verdict.band}{verdict.undefined_axes}"
        assert "assert" not in rendered


class DescribeTheTrend:
    """§3.6 and C19 — what is plotted, and what is deliberately not."""

    def it_plots_a_complete_session(self):
        points = trend_points([a_ledger()])
        assert len(points) == 1

    def it_excludes_a_provisional_session(self):
        """A session that demonstrated little of the conduct is not evidence.

        Plotting it would drag the trend toward a number that measures the
        session's *shape* rather than the learner's conduct.
        """
        points = trend_points([a_ledger(failures=())])
        assert points == []

    def it_keeps_a_provisional_session_out_without_dropping_the_others(self):
        complete = a_ledger(session_id="s1")
        partial = a_ledger(session_id="s2", failures=())
        assert len(trend_points([complete, partial])) == 1

    def it_plots_a_repeat_attempt_on_its_own_series(self):
        """C19 — the verdict fully discloses, so a repeat has a known answer set.

        Its score is not comparable to a first attempt's, and averaging the two
        would quietly reward re-running a problem whose constraints are known.
        """
        first = a_ledger(session_id="s1", problem_id="p1")
        repeat = a_ledger(session_id="s2", problem_id="p1")
        points = trend_points([first, repeat])
        assert [point.is_repeat for point in points] == [False, True]

    def it_treats_a_different_problem_as_a_first_attempt(self):
        points = trend_points([
            a_ledger(session_id="s1", problem_id="p1"),
            a_ledger(session_id="s2", problem_id="p2"),
        ])
        assert [point.is_repeat for point in points] == [False, False]

    def it_orders_points_oldest_first(self):
        """A trend read backwards inverts its own meaning."""
        points = trend_points([
            a_ledger(session_id="s2", started="2026-09-02T12:00:00Z"),
            a_ledger(session_id="s1", started="2026-09-01T12:00:00Z"),
        ])
        assert [point.session_id for point in points] == ["s1", "s2"]

    def it_decides_repeat_by_order_not_by_input_position(self):
        """The second *chronologically*, not the second in the list.

        Storage returns sessions newest-first, so deciding from list position
        would mark the earlier attempt as the repeat.
        """
        points = trend_points([
            a_ledger(session_id="later", problem_id="p1", started="2026-09-02T12:00:00Z"),
            a_ledger(session_id="earlier", problem_id="p1", started="2026-09-01T12:00:00Z"),
        ])
        repeats = {point.session_id: point.is_repeat for point in points}
        assert repeats == {"earlier": False, "later": True}

    def it_counts_a_provisional_session_toward_repeat_ordering(self):
        """Excluded from the plot is not the same as never happened.

        A provisional first attempt still disclosed the constraints at its
        verdict, so the next attempt is a repeat regardless of whether the first
        was plotted.
        """
        points = trend_points([
            a_ledger(session_id="s1", problem_id="p1", started="2026-09-01T12:00:00Z", failures=()),
            a_ledger(session_id="s2", problem_id="p1", started="2026-09-02T12:00:00Z"),
        ])
        assert [(p.session_id, p.is_repeat) for p in points] == [("s2", True)]
