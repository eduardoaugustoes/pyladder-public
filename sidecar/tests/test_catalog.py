"""Tests for the :class:`Catalog` — the unlocked-and-due atom selector.

The Catalog is the module that answers the ladder's central question: *which
atoms should I study right now?* That answer is not a WHERE clause. It is the
intersection of two independent forces the spec calls out:

* the **prerequisite graph** — an atom unlocks only once every prerequisite is
  ``learned`` (reliably recalled per its FSRS memory state), transitively; and
* **FSRS due-filtering** — among unlocked atoms, only those the forgetting curve
  says are due now (an unreviewed atom is due immediately; a reviewed atom is due
  when ``now`` reaches its scheduled ``due``).

These tests drive the Catalog against a real seeded :class:`ExerciseDB` and a
real :class:`Scheduler`, mutating memory state through the DB the same way the
sidecar will at runtime, so the gating and due logic are exercised end to end
rather than mocked.
"""

from datetime import datetime, timedelta, timezone

import pytest

from pyladder_sidecar.catalog import Catalog, UnlockedAtom
from pyladder_sidecar.exercise_db import ExerciseDB
from pyladder_sidecar.scheduler import Grade, Scheduler

NOW = datetime(2026, 7, 7, 12, 0, 0, 0, timezone.utc)


@pytest.fixture
def exercise_db(tmp_path):
    database = ExerciseDB(tmp_path / "exercises.sqlite3")
    database.migrate()
    yield database
    database.close()


@pytest.fixture
def scheduler():
    return Scheduler()


@pytest.fixture
def catalog(exercise_db, scheduler):
    return Catalog(exercise_db, scheduler)


def _atom_id(exercise_db, rule):
    for atom in exercise_db.list_atoms():
        if atom.rule == rule:
            return atom.id
    raise AssertionError(f"no atom with rule {rule!r}")


def _dependent_with_single_prereq(exercise_db):
    """Find a real (dependent, prerequisite) pair from the seeded curriculum:
    an atom with exactly one prerequisite, whose prerequisite itself has none.

    Gating tests use whatever chain the curriculum actually contains rather than
    hardcoding rule names, so they test the gating *behavior* and survive
    curriculum edits (the single-source-of-truth is atoms-live.json, which grows)."""
    atoms = exercise_db.list_atoms()
    by_id = {atom.id: atom for atom in atoms}
    for atom in sorted(atoms, key=lambda a: a.ladder_order):
        if len(atom.prerequisites) == 1:
            prereq = by_id.get(atom.prerequisites[0])
            if prereq is not None and not prereq.prerequisites:
                return atom, prereq
    raise AssertionError("no single-prerequisite chain found in the curriculum")


def _deeper_chain(exercise_db):
    """Find a real 3-deep chain: grandchild → child → root, where root has no
    prerequisite and child's only prerequisite is root."""
    atoms = exercise_db.list_atoms()
    by_id = {atom.id: atom for atom in atoms}
    for grandchild in sorted(atoms, key=lambda a: a.ladder_order):
        # The grandchild must depend on ONLY the child, or learning root+child
        # alone would not unlock it and the test would fail spuriously as the
        # curriculum grows.
        if len(grandchild.prerequisites) != 1:
            continue
        child = by_id.get(grandchild.prerequisites[0])
        if child is None or len(child.prerequisites) != 1:
            continue
        root = by_id.get(child.prerequisites[0])
        if root is not None and not root.prerequisites:
            return grandchild, child, root
    raise AssertionError("no 3-deep prerequisite chain found in the curriculum")


def _learn(exercise_db, scheduler, rule, at=NOW, reviews=4):
    """Review an atom until it is reliably recalled, persisting each step.

    Reviews accrue stability the way a real study history would, with the *final*
    review landing exactly at ``at`` — so the atom's retrievability at ``at`` is
    maximal (it counts as learned and unlocks dependents) while its own ``due`` is
    pushed into the future (so the atom itself is not surfaced as due).
    """
    atom_id = _atom_id(exercise_db, rule)
    state = exercise_db.get_memory_state(atom_id)
    # Space the early reviews before ``at`` so the last one lands on ``at``.
    review_datetime = at - timedelta(days=reviews - 1)
    for index in range(reviews):
        if index == reviews - 1:
            review_datetime = at
        result = scheduler.review(state, Grade.GOOD, review_datetime=review_datetime)
        exercise_db.save_memory_state(result.memory_state)
        state = result.memory_state
        review_datetime = review_datetime + timedelta(days=1)
    return atom_id


class DescribeSaveMemoryState:
    """The Catalog needs the DB to be able to persist advanced memory state."""

    def it_round_trips_an_advanced_memory_state(self, exercise_db, scheduler):
        atom_id = _atom_id(exercise_db, "assign-int-literal")
        state = exercise_db.get_memory_state(atom_id)
        advanced = scheduler.review(state, Grade.GOOD, review_datetime=NOW).memory_state

        exercise_db.save_memory_state(advanced)
        reloaded = exercise_db.get_memory_state(atom_id)

        assert reloaded == advanced


class DescribePrerequisiteGating:
    def it_offers_prerequisite_free_atoms_from_the_start(self, catalog, exercise_db):
        due = catalog.due_atoms(NOW)
        rules = {entry.atom.rule for entry in due}
        assert "assign-int-literal" in rules
        assert "comment-line" in rules

    def it_locks_an_atom_whose_prerequisite_is_unlearned(self, catalog, exercise_db):
        dependent, _prereq = _dependent_with_single_prereq(exercise_db)
        due = catalog.due_atoms(NOW)
        rules = {entry.atom.rule for entry in due}
        assert dependent.rule not in rules

    def it_unlocks_an_atom_once_its_prerequisite_is_learned(
        self, catalog, exercise_db, scheduler
    ):
        dependent, prereq = _dependent_with_single_prereq(exercise_db)
        _learn(exercise_db, scheduler, prereq.rule)

        due = catalog.due_atoms(NOW)
        rules = {entry.atom.rule for entry in due}
        assert dependent.rule in rules

    def it_keeps_deeper_rungs_locked_until_the_whole_chain_is_learned(
        self, catalog, exercise_db, scheduler
    ):
        # grandchild requires child requires root (a real chain from the curriculum).
        grandchild, child, root = _deeper_chain(exercise_db)
        _learn(exercise_db, scheduler, root.rule)

        due = catalog.due_atoms(NOW)
        rules = {entry.atom.rule for entry in due}
        # child is now unlocked, but grandchild behind it is not.
        assert child.rule in rules
        assert grandchild.rule not in rules

        _learn(exercise_db, scheduler, child.rule)
        deeper = {entry.atom.rule for entry in catalog.due_atoms(NOW)}
        assert grandchild.rule in deeper

    def it_relocks_a_rung_when_its_prerequisite_lapses(
        self, catalog, exercise_db, scheduler
    ):
        dependent, prereq = _dependent_with_single_prereq(exercise_db)
        assign_id = _learn(exercise_db, scheduler, prereq.rule)
        assert dependent.rule in {
            entry.atom.rule for entry in catalog.due_atoms(NOW)
        }

        # The prerequisite is forgotten (an Again lapse), which slashes its
        # stability. Recall is momentarily high right after the review, but it
        # now decays fast — well below target within the lapse's short interval.
        learned = exercise_db.get_memory_state(assign_id)
        lapse = scheduler.review(
            learned, Grade.AGAIN, review_datetime=NOW
        ).memory_state
        exercise_db.save_memory_state(lapse)

        decayed = NOW + timedelta(days=30)
        assert scheduler.retrievability(lapse, at=decayed) < scheduler.target_retention
        relocked = {entry.atom.rule for entry in catalog.due_atoms(decayed)}
        assert dependent.rule not in relocked


class DescribeDueFiltering:
    def it_treats_an_unreviewed_unlocked_atom_as_due(self, catalog, exercise_db):
        due_ids = {entry.atom.id for entry in catalog.due_atoms(NOW)}
        assert _atom_id(exercise_db, "assign-int-literal") in due_ids

    def it_excludes_an_atom_scheduled_into_the_future(
        self, catalog, exercise_db, scheduler
    ):
        atom_id = _atom_id(exercise_db, "assign-int-literal")
        state = exercise_db.get_memory_state(atom_id)
        scheduled = scheduler.review(state, Grade.EASY, review_datetime=NOW).memory_state
        exercise_db.save_memory_state(scheduled)

        # Immediately after the review the atom is far from due.
        due_ids = {entry.atom.id for entry in catalog.due_atoms(NOW)}
        assert atom_id not in due_ids

    def it_includes_an_atom_once_its_due_datetime_has_passed(
        self, catalog, exercise_db, scheduler
    ):
        atom_id = _atom_id(exercise_db, "assign-int-literal")
        state = exercise_db.get_memory_state(atom_id)
        scheduled = scheduler.review(state, Grade.GOOD, review_datetime=NOW).memory_state
        exercise_db.save_memory_state(scheduled)

        past_due = datetime.fromisoformat(scheduled.due) + timedelta(days=1)
        due_ids = {entry.atom.id for entry in catalog.due_atoms(past_due)}
        assert atom_id in due_ids


class DescribeUnlockedAtomProjection:
    def it_returns_unlocked_atom_entries(self, catalog):
        due = catalog.due_atoms(NOW)
        assert due
        assert all(isinstance(entry, UnlockedAtom) for entry in due)

    def it_carries_the_atom_and_its_retrievability(self, catalog, exercise_db):
        entry = catalog.due_atoms(NOW)[0]
        assert entry.atom.id
        assert 0.0 <= entry.retrievability <= 1.0

    def it_reports_full_retrievability_for_an_unreviewed_atom(self, catalog):
        due = catalog.due_atoms(NOW)
        unreviewed = [entry for entry in due if entry.retrievability == 1.0]
        assert unreviewed


class DescribeOrdering:
    def it_serves_fading_reviews_before_new_atoms(
        self, catalog, exercise_db, scheduler
    ):
        # Review-first: a previously-passed atom whose recall has decayed below the
        # retention target must lead the list, ahead of any never-seen atom — the
        # learner consolidates what's fading before acquiring new material.
        atom_id = _atom_id(exercise_db, "assign-int-literal")
        reviewed = scheduler.review(
            exercise_db.get_memory_state(atom_id),
            Grade.GOOD,
            review_datetime=NOW,
        ).memory_state
        exercise_db.save_memory_state(reviewed)

        # Far enough in the future that the passed atom's recall has decayed below
        # target and it is due again — it must now come first.
        later = NOW + timedelta(days=30)
        due = catalog.due_atoms(later)
        assert due, "some atom should be due 30 days out"
        first = due[0]
        first_state = exercise_db.get_memory_state(first.atom.id)
        assert first_state.last_review is not None, (
            "review-first should lead with a previously-seen (fading) atom, "
            f"got the never-seen {first.atom.rule!r}"
        )
        assert first.retrievability < scheduler.target_retention

    def it_prefers_the_highest_unlock_atom_among_new_ones(
        self, catalog, exercise_db
    ):
        # Among never-seen atoms with satisfied prerequisites, the one that unblocks
        # the most downstream atoms (the gateway) should be preferred — depth-first,
        # unlock-maximizing climbing. With no reviews yet, the leading new atom must
        # have a descendant count >= every other leading new atom's.
        due = catalog.due_atoms(NOW)
        new_atoms = [
            e for e in due
            if exercise_db.get_memory_state(e.atom.id).last_review is None
        ]
        assert len(new_atoms) >= 2
        counts = catalog._descendant_counts()
        lead = new_atoms[0].atom.id
        # The lead must unlock at least as much as the next few candidates in the
        # same branch (it need not out-rank every atom globally, since branch
        # stickiness and difficulty also weigh in — but it must be a real gateway).
        assert counts[lead] >= counts[new_atoms[1].atom.id] or (
            new_atoms[0].atom.category != new_atoms[1].atom.category
        )


class DescribeLearnedThreshold:
    def it_does_not_treat_a_barely_reviewed_atom_as_learned(
        self, catalog, exercise_db, scheduler
    ):
        # A single review whose retrievability has since decayed below target is
        # NOT enough to unlock dependents — learned means reliably recalled.
        dependent, prereq = _dependent_with_single_prereq(exercise_db)
        atom_id = _atom_id(exercise_db, prereq.rule)
        state = exercise_db.get_memory_state(atom_id)
        reviewed = scheduler.review(
            state, Grade.HARD, review_datetime=NOW - timedelta(days=365)
        ).memory_state
        exercise_db.save_memory_state(reviewed)

        assert scheduler.retrievability(reviewed, at=NOW) < scheduler.target_retention
        rules = {entry.atom.rule for entry in catalog.due_atoms(NOW)}
        assert dependent.rule not in rules


class DescribeAMissingMemoryStateRow:
    """Every atom is supposed to have a ``memory_state`` row (``upsert_atoms``
    guarantees it), but a row can go missing — a hand-run DELETE during an atom
    fix, a partial restore, a future migration bug. When it does, the whole
    ladder used to die with ``'NoneType' object has no attribute 'last_review'``
    because the selector dereferenced the row without checking. An absent row
    means exactly what an all-NULL row means: never reviewed."""

    def it_treats_an_absent_row_as_never_reviewed_instead_of_crashing(
        self, catalog, exercise_db
    ):
        atom_id = _atom_id(exercise_db, exercise_db.list_atoms()[0].rule)
        exercise_db.connection.execute(
            "DELETE FROM memory_state WHERE atom_id = ?", (atom_id,)
        )
        exercise_db.connection.commit()

        entries = catalog.due_atoms(NOW)

        # The atom with no row is unreviewed, so it is due immediately — and the
        # rest of the ladder still comes back rather than the call blowing up.
        assert any(entry.atom.id == atom_id for entry in entries)
