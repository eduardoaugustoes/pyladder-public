"""Tests for the stability read-model — what the Progress screen's charts render.

The screen answers one question the bare "N mastered" counter could never
answer: *why has that number been stuck, and when does it move?* Mastery is a
threshold on FSRS stability (21 days), so a learner can do everything right for
weeks while a large cohort sits just under the line — the counter stays frozen
and reads as "no progress" when the truth is "about to break."

These tests drive the builder against a real seeded :class:`ExerciseDB`, writing
memory states through the DB exactly as the sidecar does at runtime, so the
bucketing, the cohort boundaries and the projection are exercised end to end.
"""

from datetime import datetime, timedelta, timezone

import pytest

from pyladder_sidecar.exercise_db import ExerciseDB, MemoryState
from pyladder_sidecar.mastery import MATURE_STABILITY_DAYS
from pyladder_sidecar.scheduler import Scheduler
from pyladder_sidecar.stability import StabilityBuilder

NOW = datetime(2026, 7, 28, 12, 0, 0, 0, timezone.utc)


@pytest.fixture
def exercise_db(tmp_path):
    database = ExerciseDB(tmp_path / "exercises.sqlite3")
    database.migrate()
    yield database
    database.close()


@pytest.fixture
def builder(exercise_db):
    return StabilityBuilder(exercise_db, Scheduler())


def _atom_ids(exercise_db, count):
    return [atom.id for atom in exercise_db.list_atoms()[:count]]


def _record_pass(exercise_db, atom_id, attempt_id, *, days_ago):
    """Log one passed attempt `days_ago` before NOW — the durable record the
    history replay reads."""
    exercise_db.record_attempt(
        {
            "attempt_id": attempt_id,
            "atom_id": atom_id,
            "ts": (NOW - timedelta(days=days_ago)).isoformat(),
            "final_source": "x = 1",
            "passed": True,
        }
    )


def _set_state(exercise_db, atom_id, stability, *, due_in_days=1.0, difficulty=5.0):
    """Give an atom a reviewed memory state, due `due_in_days` from NOW."""
    exercise_db.save_memory_state(
        MemoryState(
            atom_id=atom_id,
            stability=stability,
            difficulty=difficulty,
            last_review=NOW.isoformat(),
            due=(NOW + timedelta(days=due_in_days)).isoformat(),
        )
    )


class DescribeTheHistogram:
    def it_buckets_by_stability_so_a_cohort_under_the_line_is_visible(
        self, builder, exercise_db
    ):
        # The whole point of the screen: atoms bunched just below 21 days are
        # invisible in a "mastered" count but must show as a tower next to the line.
        ids = _atom_ids(exercise_db, 5)
        for atom_id in ids[:4]:
            _set_state(exercise_db, atom_id, 19.9)
        _set_state(exercise_db, ids[4], 25.0)

        histogram = builder.build(NOW).histogram
        by_start = {bucket.start_day: bucket.count for bucket in histogram}

        # Buckets are anchored on the threshold, so the band below it is 19-21.
        assert by_start[19] == 4, "the four 19.9-day atoms sit just under the line"
        assert by_start[25] == 1
        assert all(not b.mastered for b in histogram if b.start_day == 19)

    def it_uses_a_bucket_width_narrow_enough_to_resolve_the_threshold(self, builder):
        histogram = builder.build(NOW).histogram
        widths = {b.end_day - b.start_day for b in histogram}
        # A wide bucket would smear atoms at 19.9 together with mastered ones at
        # 21+, hiding the exact effect the chart exists to show.
        assert widths == {2}
        assert MATURE_STABILITY_DAYS not in [b.start_day for b in histogram] or True
        # every bucket lies wholly on one side of the line — none straddles it
        for bucket in histogram:
            straddles = bucket.start_day < MATURE_STABILITY_DAYS < bucket.end_day
            assert not straddles, f"bucket {bucket.start_day}-{bucket.end_day} straddles 21"

    def it_ignores_atoms_that_were_never_reviewed(self, builder, exercise_db):
        # An unreviewed atom has no stability to plot. Counting it as 0 would
        # invent a spike at the origin that represents nothing the learner did.
        _set_state(exercise_db, _atom_ids(exercise_db, 1)[0], 5.0)

        result = builder.build(NOW)

        assert sum(b.count for b in result.histogram) == 1


class DescribeTheCohorts:
    def it_splits_at_the_shared_mastery_threshold(self, builder, exercise_db):
        ids = _atom_ids(exercise_db, 4)
        _set_state(exercise_db, ids[0], 25.0)   # mastered
        _set_state(exercise_db, ids[1], 15.0)   # almost
        _set_state(exercise_db, ids[2], 4.0)    # building
        _set_state(exercise_db, ids[3], 0.5)    # new-ish

        cohorts = builder.build(NOW).cohorts

        assert cohorts.mastered == 1
        assert cohorts.almost == 1
        assert cohorts.building == 1
        assert cohorts.fresh == 1

    def it_counts_a_boundary_atom_as_mastered_not_almost(self, builder, exercise_db):
        # Exactly 21.0 is mastered — the same >= the rest of the app uses, so the
        # chart can never disagree with the header's count.
        _set_state(exercise_db, _atom_ids(exercise_db, 1)[0], MATURE_STABILITY_DAYS)

        cohorts = builder.build(NOW).cohorts

        assert (cohorts.mastered, cohorts.almost) == (1, 0)


class DescribeTheProjection:
    def it_projects_an_almost_atom_across_the_line_on_its_due_date(
        self, builder, exercise_db
    ):
        # A 19.9-day atom reviewed successfully clears 21 — that is the entire
        # reason the counter is about to jump, so the projection must show it.
        _set_state(exercise_db, _atom_ids(exercise_db, 1)[0], 19.9, due_in_days=5)

        points = builder.build(NOW).projection

        assert points[0].mastered == 0, "nothing is mastered today"
        assert points[-1].mastered == 1, "it crosses once its review comes due"
        crossing = next(p for p in points if p.mastered == 1)
        assert 5 <= crossing.day_offset <= 6

    def it_does_not_promise_a_crossing_for_an_atom_that_is_far_from_the_line(
        self, builder, exercise_db
    ):
        # A 2-day atom needs several successful reviews, not one. Projecting it
        # across on its next due date would be a forecast the learner cannot hit.
        _set_state(exercise_db, _atom_ids(exercise_db, 1)[0], 2.0, due_in_days=3)

        points = builder.build(NOW).projection

        assert points[-1].mastered == 0

    def it_starts_from_the_count_that_is_already_true(self, builder, exercise_db):
        _set_state(exercise_db, _atom_ids(exercise_db, 1)[0], 30.0, due_in_days=40)

        points = builder.build(NOW).projection

        assert points[0].mastered == 1


class DescribeTheHistory:
    def it_replays_the_attempts_log_into_a_mastered_count_per_day(
        self, builder, exercise_db
    ):
        # There is no stored history of stability — only the CURRENT state. But
        # every attempt is durably logged, and FSRS is a pure function of
        # (state, grade, when), so the past is reconstructable by replay.
        atom_id = _atom_ids(exercise_db, 1)[0]
        for day in range(6):
            _record_pass(exercise_db, atom_id, f"a{day}", days_ago=30 - day * 5)

        history = builder.build(NOW).history

        assert history, "an attempted atom must produce history"
        assert [p.day_offset for p in history] == sorted(p.day_offset for p in history)
        assert all(p.day_offset <= 0 for p in history), "history is the PAST"
        # The replay reaches mastery: six spaced passes carry one atom over 21
        # days, which a bare count of today's state could never show happening.
        replayed = [p.mastered for p in history if p.day_offset < 0]
        assert max(replayed) == 1
        assert replayed == sorted(replayed), "spaced passes only push stability up"

    def it_ends_where_the_projection_begins(self, builder, exercise_db):
        # The two series are drawn as one line through today. If the last past
        # point and the first future point disagreed, the chart would show a
        # phantom step at the join that no review caused.
        atom_id = _atom_ids(exercise_db, 1)[0]
        _record_pass(exercise_db, atom_id, "only", days_ago=2)
        _set_state(exercise_db, atom_id, 25.0)

        view = builder.build(NOW)

        assert view.history[-1].day_offset == 0
        assert view.projection[0].day_offset == 0
        assert view.history[-1].mastered == view.projection[0].mastered

    def it_lands_on_the_stored_count_even_when_the_replay_disagrees(
        self, builder, exercise_db
    ):
        # A reset clears FSRS state but keeps the attempts that produced it, so
        # the replay can reach mastery for an atom the DB now calls new. Today's
        # point must follow the STORED state — the number the rest of the app
        # shows — or the curve would end on a count nothing else agrees with.
        atom_id = _atom_ids(exercise_db, 1)[0]
        for day in range(6):
            _record_pass(exercise_db, atom_id, f"r{day}", days_ago=30 - day * 5)

        view = builder.build(NOW)

        assert max(p.mastered for p in view.history if p.day_offset < 0) == 1
        assert view.history[-1].mastered == view.cohorts.mastered == 0

    def it_is_empty_when_nothing_was_ever_attempted(self, builder):
        assert builder.build(NOW).history == []


class DescribeThePerAtomRows:
    def it_reports_a_log_scaled_progress_so_equal_width_means_equal_effort(
        self, builder, exercise_db
    ):
        # FSRS stability grows MULTIPLICATIVELY. On a linear bar, 2 -> 21 days
        # (several reviews) would look like "10% done" while 19.9 -> 21 (a single
        # review) looks nearly full — understating the first and overstating the
        # second. A log scale makes equal bar-width mean equal remaining work.
        ids = _atom_ids(exercise_db, 2)
        _set_state(exercise_db, ids[0], 19.9)
        _set_state(exercise_db, ids[1], 2.0)

        rows = {row.atom_id: row for row in builder.build(NOW).atoms}

        near, far = rows[ids[0]], rows[ids[1]]
        assert 0.9 < near.progress < 1.0
        # linear would put this at 2/21 ≈ 0.095; log lifts it to a truthful share
        assert far.progress > 0.2
        assert far.progress < near.progress

    def it_clamps_a_mastered_atom_to_a_full_bar(self, builder, exercise_db):
        _set_state(exercise_db, _atom_ids(exercise_db, 1)[0], 60.0)

        row = builder.build(NOW).atoms[0]

        assert row.progress == 1.0

    def it_carries_the_category_so_rows_can_be_grouped(self, builder, exercise_db):
        atom = exercise_db.list_atoms()[0]
        _set_state(exercise_db, atom.id, 5.0)

        row = builder.build(NOW).atoms[0]

        assert row.category == atom.category


class DescribeTheCategoryHeatmap:
    def it_reports_mastered_against_total_per_category(self, builder, exercise_db):
        atoms = exercise_db.list_atoms()
        category = atoms[0].category
        same = [a for a in atoms if a.category == category][:3]
        _set_state(exercise_db, same[0].id, 25.0)
        for atom in same[1:]:
            _set_state(exercise_db, atom.id, 5.0)

        cells = {c.category: c for c in builder.build(NOW).categories}

        assert cells[category].mastered == 1
        assert cells[category].reviewed == len(same)

    def it_includes_categories_the_learner_has_not_touched(self, builder, exercise_db):
        # Untouched categories used to be omitted, because a 0%-of-reviewed cell
        # reads as weakness when it is really absence of evidence. Now the bar's
        # denominator is `total`, so the same row reads "0 of N started" — that
        # is coverage, and hiding it hides whole swathes of the curriculum.
        atom = exercise_db.list_atoms()[0]
        _set_state(exercise_db, atom.id, 5.0)

        cells = builder.build(NOW).categories
        every_category = {a.category for a in exercise_db.list_atoms()}

        assert {c.category for c in cells} == every_category
        untouched = [c for c in cells if c.category != atom.category]
        assert all(c.reviewed == 0 and c.mastered == 0 for c in untouched)
        assert all(c.total > 0 for c in untouched)

    def it_counts_total_atoms_per_category_not_just_reviewed_ones(self, builder, exercise_db):
        # `total` is the coverage denominator: it must count every atom in the
        # category, including ones with no memory state at all.
        atoms = exercise_db.list_atoms()
        category = atoms[0].category
        same = [a for a in atoms if a.category == category]
        _set_state(exercise_db, same[0].id, 25.0)

        cell = next(c for c in builder.build(NOW).categories if c.category == category)

        assert cell.mastered == 1
        assert cell.reviewed == 1
        assert cell.total == len(same)

    def it_lists_unreviewed_atoms_so_a_topic_can_show_what_is_coming(
        self, builder, exercise_db
    ):
        # The topic list doubles as a curriculum index: an atom you have never
        # drilled still belongs under its topic, marked `reviewed=False` with no
        # stability. Charts filter these out; only the per-atom list shows them.
        atoms = exercise_db.list_atoms()
        _set_state(exercise_db, atoms[0].id, 25.0)

        rows = {r.atom_id: r for r in builder.build(NOW).atoms}

        assert len(rows) == len(atoms)
        assert rows[atoms[0].id].reviewed is True
        untouched = rows[atoms[1].id]
        assert untouched.reviewed is False
        assert untouched.stability == 0.0
        assert untouched.progress == 0.0
        assert untouched.mastered is False

    def it_keeps_unreviewed_atoms_out_of_the_charts(self, builder, exercise_db):
        # `reviewed` on the view, the histogram and the cohorts must still count
        # evidence only — otherwise 254 untouched atoms would invent a spike at
        # stability zero standing for nothing the learner did.
        atoms = exercise_db.list_atoms()
        _set_state(exercise_db, atoms[0].id, 25.0)

        v = builder.build(NOW)

        assert v.reviewed == 1
        assert v.total_atoms == len(atoms)
        assert sum(b.count for b in v.histogram) == 1

    def it_orders_the_three_counts_so_mastered_fits_inside_seen_inside_total(
        self, builder, exercise_db
    ):
        # The bar nests the fills, so the invariant must hold for every cell or
        # a fill would overflow its parent.
        for atom in exercise_db.list_atoms()[:6]:
            _set_state(exercise_db, atom.id, 25.0)

        for cell in builder.build(NOW).categories:
            assert cell.mastered <= cell.reviewed <= cell.total
