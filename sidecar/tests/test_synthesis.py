"""Tests for the synthesis briefing — "you already own X; here is how it composes".

An introduction says *here is a thing you have never seen*. A synthesis says
*you already own the while loop and indexing — binary search is those plus one
idea*. The second is only possible because three layers now exist: `patterns`
names what an algorithm IS, `reference_structures` says what it is BUILT FROM,
and the structure->concept map turns those into things the learner has a mastery
record for.

The rule that shapes every test here: **never claim credit the learner has not
earned.** A synthesis that says "you already own loops" to someone who has not
mastered loops is worse than no synthesis, because it teaches them that the
app's praise is noise.
"""

from datetime import datetime, timedelta, timezone

import pytest

from pyladder_sidecar.concepts import Concept, ConceptStore, ConceptTracker
from pyladder_sidecar.exercise_db import ExerciseDB, MemoryState
from pyladder_sidecar.mastery import MATURE_STABILITY_DAYS
from pyladder_sidecar.synthesis import SynthesisBuilder

NOW = datetime(2026, 7, 28, 12, 0, 0, 0, timezone.utc)


@pytest.fixture
def exercise_db(tmp_path):
    database = ExerciseDB(tmp_path / "exercises.sqlite3")
    database.migrate()
    yield database
    database.close()


def _master(exercise_db, atom_id):
    exercise_db.save_memory_state(
        MemoryState(
            atom_id=atom_id,
            stability=MATURE_STABILITY_DAYS + 1,
            difficulty=5.0,
            last_review=NOW.isoformat(),
            due=(NOW + timedelta(days=30)).isoformat(),
        )
    )


def _builder(exercise_db, concepts):
    store = ConceptStore(exercise_db.connection)
    return SynthesisBuilder(exercise_db, ConceptTracker(exercise_db, store, concepts))


class DescribeNamingWhatIsAlreadyOwned:
    def it_names_a_concept_the_learner_has_mastered(self, exercise_db):
        ids = [a.id for a in exercise_db.list_atoms()[:2]]
        for atom_id in ids:
            _master(exercise_db, atom_id)
        builder = _builder(exercise_db, [Concept(key="loops", title="Loops", atoms=ids)])

        result = builder.build(
            structures=["while-loop", "for-loop"], patterns=["binary-search-on-index"], now=NOW
        )

        assert result.owned == ["Loops"]

    def it_does_not_claim_a_concept_the_learner_has_not_mastered(self, exercise_db):
        # The load-bearing rule. Praise for something unearned teaches the
        # learner that the app's praise means nothing.
        ids = [a.id for a in exercise_db.list_atoms()[:2]]
        builder = _builder(exercise_db, [Concept(key="loops", title="Loops", atoms=ids)])

        result = builder.build(structures=["while-loop"], patterns=[], now=NOW)

        assert result.owned == []

    def it_lists_a_partly_mastered_concept_as_still_building(self, exercise_db):
        ids = [a.id for a in exercise_db.list_atoms()[:3]]
        _master(exercise_db, ids[0])
        builder = _builder(exercise_db, [Concept(key="loops", title="Loops", atoms=ids)])

        result = builder.build(structures=["for-loop"], patterns=[], now=NOW)

        assert result.owned == []
        assert result.building == ["Loops"]

    def it_counts_a_met_but_immature_concept_as_building(self, exercise_db):
        """Met counts as building; only mastery counts as owned.

        The test above masters an atom, so it passes whether "building" keys on
        met or on mastered. This one separates them: a single review leaves an
        atom near two days of stability, weeks short of the 21-day line. That
        atom is unmistakably being worked on, and describing it as nothing is
        the failure this distinction exists to prevent.
        """
        ids = [a.id for a in exercise_db.list_atoms()[:3]]
        exercise_db.save_memory_state(
            MemoryState(
                atom_id=ids[0], stability=2.3, difficulty=5.0,
                last_review=NOW.isoformat(), due=NOW.isoformat(),
            )
        )
        builder = _builder(exercise_db, [Concept(key="loops", title="Loops", atoms=ids)])

        result = builder.build(structures=["for-loop"], patterns=[], now=NOW)

        assert result.owned == []
        assert result.building == ["Loops"]

    def it_ignores_a_structure_no_declared_concept_teaches(self, exercise_db):
        # `deque` has no concept yet. Silence is correct — inventing one would
        # promise a briefing and an award that do not exist.
        builder = _builder(exercise_db, [])

        result = builder.build(structures=["deque"], patterns=[], now=NOW)

        assert result.owned == [] and result.building == []


class DescribeTheSynthesisSentence:
    def it_composes_a_sentence_naming_what_is_owned(self, exercise_db):
        ids = [a.id for a in exercise_db.list_atoms()[:2]]
        for atom_id in ids:
            _master(exercise_db, atom_id)
        builder = _builder(exercise_db, [Concept(key="loops", title="Loops", atoms=ids)])

        result = builder.build(structures=["while-loop"], patterns=["binary-search-on-index"], now=NOW)

        assert "Loops" in result.sentence
        assert "already" in result.sentence.lower()

    def it_says_nothing_rather_than_something_empty(self, exercise_db):
        # With no owned concepts there is no synthesis to make, and the view
        # should fall back to an ordinary introduction.
        builder = _builder(exercise_db, [])

        result = builder.build(structures=["deque"], patterns=["frontier-queue"], now=NOW)

        assert result.sentence == ""
        assert not result.has_synthesis

    def it_names_the_pattern_being_composed(self, exercise_db):
        ids = [a.id for a in exercise_db.list_atoms()[:2]]
        for atom_id in ids:
            _master(exercise_db, atom_id)
        builder = _builder(exercise_db, [Concept(key="loops", title="Loops", atoms=ids)])

        result = builder.build(structures=["while-loop"], patterns=["two-pointer"], now=NOW)

        assert result.pattern == "two-pointer"
