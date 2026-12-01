"""Tests for the FSRS :class:`Scheduler` wrapper.

The wrapper never reimplements FSRS; it delegates to the pinned ``fsrs`` package
(FSRS-6, default published weights). These tests pin that contract with a
GOLDEN VECTOR: a fixed review history fed through ``fsrs`` directly must produce
exactly the ``(stability, difficulty, next_interval)`` the wrapper returns when
driven with the same history, proving the wrapper is a faithful, lossless bridge
between the database :class:`MemoryState` projection and ``fsrs.Card``.
"""

from datetime import datetime, timedelta, timezone

import pytest
from fsrs import Card, Rating
from fsrs import Scheduler as FsrsScheduler

from pyladder_sidecar.exercise_db import MemoryState
from pyladder_sidecar.scheduler import (
    DEFAULT_TARGET_RETENTION,
    Grade,
    ScheduleResult,
    Scheduler,
)

REVIEW_START = datetime(2022, 11, 29, 12, 30, 0, 0, timezone.utc)

ATOM_ID = 1


def _unreviewed(atom_id: int = ATOM_ID) -> MemoryState:
    return MemoryState(
        atom_id=atom_id,
        stability=None,
        difficulty=None,
        last_review=None,
        due=None,
    )


def _drive_wrapper(ratings, start=REVIEW_START):
    """Drive the wrapper through a rating history, advancing the clock to due."""
    scheduler = Scheduler()
    state = _unreviewed()
    review_datetime = start
    results = []
    for rating in ratings:
        result = scheduler.review(state, rating, review_datetime=review_datetime)
        results.append(result)
        state = result.memory_state
        review_datetime = datetime.fromisoformat(state.due)
    return results


def _drive_fsrs_directly(ratings, start=REVIEW_START):
    """The independent golden reference: the raw ``fsrs`` package, no wrapper."""
    scheduler = FsrsScheduler(enable_fuzzing=False)
    card = Card()
    review_datetime = start
    stabilities = []
    difficulties = []
    intervals = []
    for rating in ratings:
        card, _ = scheduler.review_card(
            card=card, rating=rating, review_datetime=review_datetime
        )
        stabilities.append(card.stability)
        difficulties.append(card.difficulty)
        intervals.append((card.due - card.last_review).days)
        review_datetime = card.due
    return stabilities, difficulties, intervals


GOOD_THEN_LAPSE = (
    (Grade.GOOD,) * 6 + (Grade.AGAIN, Grade.AGAIN) + (Grade.GOOD,) * 5
)


class DescribeDefaults:
    def it_defaults_target_retention_to_ninety_percent(self):
        assert DEFAULT_TARGET_RETENTION == pytest.approx(0.9)

    def it_maps_grades_to_the_fsrs_rating_values(self):
        assert int(Grade.AGAIN) == int(Rating.Again)
        assert int(Grade.HARD) == int(Rating.Hard)
        assert int(Grade.GOOD) == int(Rating.Good)
        assert int(Grade.EASY) == int(Rating.Easy)


class DescribeFirstReview:
    def it_returns_a_schedule_result_for_the_same_atom(self):
        scheduler = Scheduler()
        result = scheduler.review(
            _unreviewed(atom_id=7), Grade.GOOD, review_datetime=REVIEW_START
        )
        assert isinstance(result, ScheduleResult)
        assert result.memory_state.atom_id == 7

    def it_populates_previously_unreviewed_memory_state(self):
        scheduler = Scheduler()
        result = scheduler.review(
            _unreviewed(), Grade.GOOD, review_datetime=REVIEW_START
        )
        state = result.memory_state
        assert state.stability is not None
        assert state.difficulty is not None
        assert state.last_review is not None
        assert state.due is not None

    def it_stamps_last_review_at_the_review_datetime(self):
        scheduler = Scheduler()
        result = scheduler.review(
            _unreviewed(), Grade.GOOD, review_datetime=REVIEW_START
        )
        assert datetime.fromisoformat(result.memory_state.last_review) == REVIEW_START

    def it_schedules_the_next_due_after_the_review(self):
        scheduler = Scheduler()
        result = scheduler.review(
            _unreviewed(), Grade.GOOD, review_datetime=REVIEW_START
        )
        assert datetime.fromisoformat(result.memory_state.due) >= REVIEW_START

    def it_reports_a_nonnegative_next_interval(self):
        scheduler = Scheduler()
        result = scheduler.review(
            _unreviewed(), Grade.GOOD, review_datetime=REVIEW_START
        )
        assert result.next_interval_days >= 0


class DescribeStabilityGrowthOnSuccess:
    def it_grows_stability_across_successful_reviews(self):
        results = _drive_wrapper((Grade.GOOD,) * 5)
        stabilities = [r.memory_state.stability for r in results]
        assert stabilities == sorted(stabilities)
        assert stabilities[-1] > stabilities[0]

    def it_lengthens_intervals_as_stability_grows(self):
        results = _drive_wrapper((Grade.GOOD,) * 6)
        intervals = [r.next_interval_days for r in results]
        assert intervals[-1] > intervals[1]


class DescribeLapseHandling:
    def it_flags_an_again_grade_as_a_lapse(self):
        scheduler = Scheduler()
        reviewed = scheduler.review(
            _unreviewed(), Grade.GOOD, review_datetime=REVIEW_START
        ).memory_state
        later = datetime.fromisoformat(reviewed.due)
        lapse = scheduler.review(reviewed, Grade.AGAIN, review_datetime=later)
        assert lapse.is_lapse is True

    def it_does_not_flag_a_passing_grade_as_a_lapse(self):
        scheduler = Scheduler()
        result = scheduler.review(
            _unreviewed(), Grade.GOOD, review_datetime=REVIEW_START
        )
        assert result.is_lapse is False

    def it_drops_stability_and_reschedules_sooner_on_lapse(self):
        scheduler = Scheduler()
        # Build a well-learned atom.
        state = _unreviewed()
        review_datetime = REVIEW_START
        for _ in range(5):
            state = scheduler.review(
                state, Grade.GOOD, review_datetime=review_datetime
            ).memory_state
            review_datetime = datetime.fromisoformat(state.due)

        strong_stability = state.stability
        strong_interval = (
            datetime.fromisoformat(state.due)
            - datetime.fromisoformat(state.last_review)
        ).days

        lapse = scheduler.review(state, Grade.AGAIN, review_datetime=review_datetime)

        assert lapse.memory_state.stability < strong_stability
        assert lapse.next_interval_days < strong_interval


class DescribeRetrievability:
    def it_decays_retrievability_along_the_forgetting_curve(self):
        scheduler = Scheduler()
        state = scheduler.review(
            _unreviewed(), Grade.GOOD, review_datetime=REVIEW_START
        ).memory_state

        immediate = scheduler.retrievability(state, at=REVIEW_START)
        much_later = scheduler.retrievability(
            state, at=REVIEW_START + timedelta(days=365)
        )
        assert 0.0 <= much_later <= immediate <= 1.0
        assert much_later < immediate

    def it_reports_full_retrievability_for_an_unreviewed_atom(self):
        scheduler = Scheduler()
        assert scheduler.retrievability(_unreviewed(), at=REVIEW_START) == 1.0


class DescribeGoldenVector:
    def it_matches_raw_fsrs_stability_within_epsilon(self):
        results = _drive_wrapper(GOOD_THEN_LAPSE)
        stabilities, _, _ = _drive_fsrs_directly(GOOD_THEN_LAPSE)
        for result, expected in zip(results, stabilities):
            assert result.memory_state.stability == pytest.approx(expected, abs=1e-9)

    def it_matches_raw_fsrs_difficulty_within_epsilon(self):
        results = _drive_wrapper(GOOD_THEN_LAPSE)
        _, difficulties, _ = _drive_fsrs_directly(GOOD_THEN_LAPSE)
        for result, expected in zip(results, difficulties):
            assert result.memory_state.difficulty == pytest.approx(expected, abs=1e-9)

    def it_matches_raw_fsrs_next_intervals_exactly(self):
        results = _drive_wrapper(GOOD_THEN_LAPSE)
        _, _, intervals = _drive_fsrs_directly(GOOD_THEN_LAPSE)
        assert [r.next_interval_days for r in results] == intervals

    def it_matches_the_published_reference_interval_history(self):
        results = _drive_wrapper(GOOD_THEN_LAPSE)
        assert [r.next_interval_days for r in results] == [
            0,
            2,
            11,
            46,
            163,
            498,
            0,
            0,
            2,
            4,
            7,
            12,
            21,
        ]


class DescribeDeterminism:
    def it_produces_identical_results_for_identical_input(self):
        first = _drive_wrapper(GOOD_THEN_LAPSE)
        second = _drive_wrapper(GOOD_THEN_LAPSE)
        assert [r.memory_state for r in first] == [r.memory_state for r in second]
        assert [r.next_interval_days for r in first] == [
            r.next_interval_days for r in second
        ]
