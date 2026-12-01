"""Lifetime & per-atom stats — the durable, cross-session read-model.

The streak-freeze rule is a research-backed hybrid: a flat base everyone gets
from day one, plus a bonus earned by accumulating mature atoms. These tests pin
the freeze math (the tricky part) directly on the pure helpers, then exercise the
whole builder end-to-end over a real seeded DB.
"""

from datetime import date, datetime, timezone

import pytest

from pyladder_sidecar.exercise_db import ExerciseDB, MemoryState
from pyladder_sidecar.lifetime import (
    FLAT_BASE_FREEZES,
    LifetimeStatsBuilder,
)
from pyladder_sidecar.scheduler import Scheduler


@pytest.fixture
def db(tmp_path):
    database = ExerciseDB(tmp_path / "t.sqlite3")
    database.migrate()
    yield database
    database.close()


@pytest.fixture
def builder(db):
    return LifetimeStatsBuilder(db, Scheduler())


def _at(day: str, **over):
    """A recorded attempt on a given day (ISO date), passed by default."""
    base = {
        "attempt_id": f"{day}-{over.get('atom_id', 1)}",
        "atom_id": 1, "ts": f"{day}T20:00:00", "final_source": "x = 1",
        "bindings": {}, "grade_verdict": {"passed": True}, "passed": True,
        "wpm": 30.0, "corrections": 0, "pauses": 0, "seconds": 5.0,
    }
    base.update(over)
    return base


# -- freeze budget: the hybrid rule ------------------------------------------

class DescribeFreezeBudget:
    def it_gives_the_flat_base_to_a_beginner_with_no_mastery(self):
        assert LifetimeStatsBuilder._freeze_budget(mastered=0) == FLAT_BASE_FREEZES

    def it_adds_no_bonus_below_one_full_block_of_mastered_atoms(self):
        assert LifetimeStatsBuilder._freeze_budget(mastered=39) == FLAT_BASE_FREEZES

    def it_earns_one_bonus_freeze_per_forty_mastered_atoms(self):
        assert LifetimeStatsBuilder._freeze_budget(mastered=40) == FLAT_BASE_FREEZES + 1
        assert LifetimeStatsBuilder._freeze_budget(mastered=120) == FLAT_BASE_FREEZES + 3

    def it_caps_the_bonus_so_the_streak_stays_meaningful(self):
        # 200 mastered would be 5 bonus, but the cap holds it at 3.
        assert LifetimeStatsBuilder._freeze_budget(mastered=200) == FLAT_BASE_FREEZES + 3


# -- streak counting with freezes --------------------------------------------

class DescribeStreaks:
    def it_is_zero_with_no_activity(self):
        current, longest, *_ = LifetimeStatsBuilder._streaks(set(), date(2026, 7, 15), 1)
        assert (current, longest) == (0, 0)

    def it_counts_consecutive_days_ending_today(self):
        days = {date(2026, 7, 13), date(2026, 7, 14), date(2026, 7, 15)}
        current, longest, *_ = LifetimeStatsBuilder._streaks(days, date(2026, 7, 15), 0)
        assert current == 3
        assert longest == 3

    def it_keeps_the_streak_alive_when_today_is_not_yet_practised(self):
        # Practised through yesterday; today untouched must NOT read as broken.
        days = {date(2026, 7, 13), date(2026, 7, 14)}
        current, *_ = LifetimeStatsBuilder._streaks(days, date(2026, 7, 15), 0)
        assert current == 2

    def it_breaks_when_a_gap_exceeds_the_freeze_budget(self):
        # Missed both the 14th and 15th with zero freezes → the run is dead.
        days = {date(2026, 7, 11), date(2026, 7, 12), date(2026, 7, 13)}
        current, *_ = LifetimeStatsBuilder._streaks(days, date(2026, 7, 15), 0)
        assert current == 0

    def it_spends_a_freeze_to_bridge_a_single_missed_day(self):
        # Missed the 14th, but one freeze absorbs it so the run isn't broken.
        # The streak counts *practised* days (12, 13, 15) — the freeze bridges the
        # gap, it does not conjure a phantom practised day.
        days = {date(2026, 7, 12), date(2026, 7, 13), date(2026, 7, 15)}
        current, *_ = LifetimeStatsBuilder._streaks(days, date(2026, 7, 15), freeze_budget=1)
        assert current == 3  # 15, (14 frozen — not counted), 13, 12

    def it_would_break_the_same_run_without_a_freeze(self):
        # Same days, zero budget: the 14th gap severs today from the 12–13 run,
        # leaving only today's single practised day.
        days = {date(2026, 7, 12), date(2026, 7, 13), date(2026, 7, 15)}
        current, *_ = LifetimeStatsBuilder._streaks(days, date(2026, 7, 15), freeze_budget=0)
        assert current == 1

    def it_bridges_gaps_in_the_longest_historical_run(self):
        # A one-day gap inside history is bridged by a freeze into one long run.
        days = {date(2026, 7, 1), date(2026, 7, 2), date(2026, 7, 4), date(2026, 7, 5)}
        _, longest, *_rest = LifetimeStatsBuilder._streaks(days, date(2026, 7, 20), freeze_budget=1)
        assert longest == 4  # 1,2,(3 frozen),4,5

    def it_spends_the_freeze_budget_only_once_across_multiple_gaps(self):
        # Three separate 1-day gaps but only ONE freeze: the budget can bridge one
        # gap, not all three. The longest affordable run is 2 (a single bridged
        # gap), NOT 4. (Regression: _longest_run used to reuse the freeze per gap.)
        days = {date(2026, 7, 1), date(2026, 7, 3), date(2026, 7, 5), date(2026, 7, 7)}
        _, longest, *_rest = LifetimeStatsBuilder._streaks(days, date(2026, 7, 20), freeze_budget=1)
        assert longest == 2

    def it_breaks_the_current_run_when_the_gap_exceeds_the_budget(self):
        # Practised only the 12th; today is the 15th. Today isn't over (free), but
        # the 13th and 14th are two genuine missed days and the budget is 1 → the
        # second missed day is unaffordable, so the run cannot reach the 12th.
        days = {date(2026, 7, 12)}
        current, *_ = LifetimeStatsBuilder._streaks(days, date(2026, 7, 15), freeze_budget=1)
        assert current == 0

    def it_keeps_the_run_alive_across_one_missed_past_day_within_budget(self):
        # Practised the 13th; today is the 15th. Today is free (not over); the 14th
        # is one missed day the single freeze bridges → the run reaches the 13th.
        days = {date(2026, 7, 13)}
        current, *_ = LifetimeStatsBuilder._streaks(days, date(2026, 7, 15), freeze_budget=1)
        assert current == 1

    def it_reports_which_days_a_freeze_bridged(self):
        # The calendar draws a flame on these days, so the walk must name them —
        # newest first, and ONLY the gaps it actually paid for. The 11th is
        # outside the run (the budget ran out), so it is not reported as held.
        days = {date(2026, 7, 13), date(2026, 7, 15)}
        _current, _longest, left, bridged = LifetimeStatsBuilder._streaks(
            days, date(2026, 7, 15), freeze_budget=2
        )
        assert bridged == [date(2026, 7, 14)]
        assert left == 1

    def it_reports_freezes_left_after_the_run_spends_them(self):
        # The header shows what is LEFT, not the budget: a run standing on its last
        # freeze has none to offer. Two gaps (12th, 14th) eat the whole budget.
        days = {date(2026, 7, 11), date(2026, 7, 13), date(2026, 7, 15)}
        current, _longest, left, bridged = LifetimeStatsBuilder._streaks(
            days, date(2026, 7, 15), freeze_budget=2
        )
        assert current == 3
        assert left == 0
        assert bridged == [date(2026, 7, 14), date(2026, 7, 12)]

    def it_reports_no_bridged_days_for_an_unbroken_run(self):
        # Nothing was held, so the calendar shows no flames and the full budget
        # remains — the quiet case the caption still has to state honestly.
        days = {date(2026, 7, 13), date(2026, 7, 14), date(2026, 7, 15)}
        _current, _longest, left, bridged = LifetimeStatsBuilder._streaks(
            days, date(2026, 7, 15), freeze_budget=3
        )
        assert bridged == []
        assert left == 3

    def it_reports_the_full_budget_when_there_is_no_activity(self):
        days: set[date] = set()
        current, longest, left, bridged = LifetimeStatsBuilder._streaks(
            days, date(2026, 7, 15), freeze_budget=2
        )
        assert (current, longest) == (0, 0)
        assert left == 2
        assert bridged == []

    def it_drops_future_dated_days_from_both_runs(self):
        # A clock-skewed attempt logged for tomorrow must not extend or inflate
        # any streak. Only the 14th and 15th count; the 16th is dropped.
        days = {date(2026, 7, 14), date(2026, 7, 15), date(2026, 7, 16)}
        current, longest, *_ = LifetimeStatsBuilder._streaks(days, date(2026, 7, 15), freeze_budget=0)
        assert current == 2
        assert longest == 2


# -- end to end over a real DB -----------------------------------------------

class DescribeLifetimeBuild:
    def it_reports_streak_mastered_and_best_wpm(self, db, builder):
        db.record_attempt(_at("2026-07-14", wpm=40.0))
        db.record_attempt(_at("2026-07-15", wpm=55.0))
        # Mark atom 1 mature so it counts as mastered.
        db.save_memory_state(MemoryState(
            atom_id=1, stability=30.0, difficulty=5.0,
            last_review="2026-07-15T20:00:00+00:00", due="2026-08-14T20:00:00+00:00",
        ))
        now = datetime(2026, 7, 15, 21, 0, tzinfo=timezone.utc)
        s = builder.lifetime(now)
        assert s.streak_days == 2
        assert s.active_today is True
        assert s.mastered == 1
        assert s.best_wpm == 55.0
        assert s.total_attempts == 2
        assert s.freeze_budget == FLAT_BASE_FREEZES  # 1 mastered < a full block

    def it_reports_no_streak_and_no_best_wpm_on_a_fresh_db(self, db, builder):
        now = datetime(2026, 7, 15, 21, 0, tzinfo=timezone.utc)
        s = builder.lifetime(now)
        assert s.streak_days == 0
        assert s.best_wpm is None
        assert s.mastered == 0


# -- per-atom card -----------------------------------------------------------

class DescribeAtomStats:
    def it_folds_reps_passes_and_lapses(self, db, builder):
        # pass, then a post-graduation fail (a lapse), then a recovery pass.
        db.record_attempt(_at("2026-07-13", attempt_id="p1", passed=True, wpm=20.0))
        db.record_attempt(_at("2026-07-14", attempt_id="f1", passed=False, wpm=25.0))
        db.record_attempt(_at("2026-07-15", attempt_id="p2", passed=True, wpm=35.0))
        now = datetime(2026, 7, 15, 21, 0, tzinfo=timezone.utc)
        s = builder.atom(1, now)
        assert s.reps == 3
        assert s.passes == 2
        assert s.lapses == 1
        assert s.best_wpm == 35.0

    def it_is_marked_new_and_dueless_before_any_review(self, db, builder):
        now = datetime(2026, 7, 15, 21, 0, tzinfo=timezone.utc)
        s = builder.atom(1, now)
        assert s.reviewed is False
        assert s.days_until_due is None

    def it_reports_positive_days_until_a_future_review(self, db, builder):
        db.record_attempt(_at("2026-07-15", passed=True))
        db.save_memory_state(MemoryState(
            atom_id=1, stability=10.0, difficulty=5.0,
            last_review="2026-07-15T20:00:00+00:00", due="2026-07-20T20:00:00+00:00",
        ))
        now = datetime(2026, 7, 15, 20, 0, tzinfo=timezone.utc)
        s = builder.atom(1, now)
        assert s.reviewed is True
        assert s.days_until_due == pytest.approx(5.0, abs=0.01)

    def it_reports_negative_days_when_overdue(self, db, builder):
        db.record_attempt(_at("2026-07-10", passed=True))
        db.save_memory_state(MemoryState(
            atom_id=1, stability=2.0, difficulty=5.0,
            last_review="2026-07-10T20:00:00+00:00", due="2026-07-12T20:00:00+00:00",
        ))
        now = datetime(2026, 7, 15, 20, 0, tzinfo=timezone.utc)
        s = builder.atom(1, now)
        assert s.days_until_due == pytest.approx(-3.0, abs=0.01)
