"""Tests for the concept milestone read-model.

A concept is a named cluster of atoms teaching one idea. Two events mark it:

* **entry** — the first time any atom of the concept is served. The briefing
  that answers *"why do we have this?"*, which today nothing answers: 71 atoms
  are unlocked on the live database and 61 have no lesson that names them.
* **mastery** — when every atom in the concept passes the mastery threshold.
  The durable record that a whole idea is now owned.

Both are *once-ever* events. A briefing shown twice is not a milestone, and an
award that re-fires is not an achievement, so the store enforces that rather
than trusting callers.
"""

from datetime import datetime, timedelta, timezone

import pytest

from pyladder_sidecar.concepts import Concept, ConceptStore, ConceptTracker
from pyladder_sidecar.exercise_db import ExerciseDB, MemoryState
from pyladder_sidecar.mastery import MATURE_STABILITY_DAYS

NOW = datetime(2026, 7, 28, 12, 0, 0, 0, timezone.utc)


@pytest.fixture
def exercise_db(tmp_path):
    database = ExerciseDB(tmp_path / "exercises.sqlite3")
    database.migrate()
    yield database
    database.close()


@pytest.fixture
def store(exercise_db):
    return ConceptStore(exercise_db.connection)


def _atom_ids(exercise_db, count):
    return [atom.id for atom in exercise_db.list_atoms()[:count]]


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


class DescribeTheEventStore:
    def it_records_an_event_once_and_reports_it_afterwards(self, store):
        assert store.has_fired("graphs", "entry") is False

        assert store.record("graphs", "entry", ts=NOW.isoformat()) is True

        assert store.has_fired("graphs", "entry") is True

    def it_refuses_to_fire_the_same_event_twice(self, store):
        store.record("graphs", "entry", ts=NOW.isoformat())

        # A second call is a no-op, not an error and not a duplicate row: a
        # briefing shown twice is not a milestone.
        assert store.record("graphs", "entry", ts="2026-08-01T00:00:00+00:00") is False

        assert len(store.history()) == 1

    def it_keeps_entry_and_mastery_as_separate_events(self, store):
        store.record("graphs", "entry", ts=NOW.isoformat())

        assert store.record("graphs", "mastery", ts=NOW.isoformat()) is True
        assert {(e.concept_key, e.kind) for e in store.history()} == {
            ("graphs", "entry"),
            ("graphs", "mastery"),
        }

    def it_returns_history_newest_first(self, store):
        store.record("sets", "entry", ts="2026-07-01T00:00:00+00:00")
        store.record("graphs", "entry", ts="2026-07-20T00:00:00+00:00")

        assert [e.concept_key for e in store.history()] == ["graphs", "sets"]


class DescribeEntryDetection:
    def it_fires_on_first_contact_with_a_concept(self, exercise_db, store):
        ids = _atom_ids(exercise_db, 3)
        tracker = ConceptTracker(
            exercise_db, store, [Concept(key="graphs", title="Graphs", atoms=ids)]
        )

        fired = tracker.on_atom_served(ids[0], now=NOW)

        assert fired is not None and fired.kind == "entry"
        assert fired.concept_key == "graphs"

    def it_does_not_fire_again_for_a_sibling_atom(self, exercise_db, store):
        # The briefing introduces the IDEA, not the atom. Meeting the second
        # graph atom is not new territory.
        ids = _atom_ids(exercise_db, 3)
        tracker = ConceptTracker(
            exercise_db, store, [Concept(key="graphs", title="Graphs", atoms=ids)]
        )
        tracker.on_atom_served(ids[0], now=NOW)

        assert tracker.on_atom_served(ids[1], now=NOW) is None

    def it_ignores_an_atom_belonging_to_no_concept(self, exercise_db, store):
        ids = _atom_ids(exercise_db, 3)
        tracker = ConceptTracker(
            exercise_db, store, [Concept(key="graphs", title="Graphs", atoms=[ids[0]])]
        )

        assert tracker.on_atom_served(ids[2], now=NOW) is None


class DescribeMasteryDetection:
    def it_fires_only_when_every_atom_in_the_concept_is_mastered(
        self, exercise_db, store
    ):
        ids = _atom_ids(exercise_db, 3)
        tracker = ConceptTracker(
            exercise_db, store, [Concept(key="graphs", title="Graphs", atoms=ids)]
        )

        _master(exercise_db, ids[0])
        assert tracker.check_mastery(now=NOW, triggered_by=ids[0]) == []

        _master(exercise_db, ids[1])
        assert tracker.check_mastery(now=NOW, triggered_by=ids[1]) == []

        _master(exercise_db, ids[2])
        # Announced because the atom that completed it is the trigger.
        fired = tracker.check_mastery(now=NOW, triggered_by=ids[2])

        assert [e.concept_key for e in fired] == ["graphs"]
        assert fired[0].kind == "mastery"

    def it_does_not_re_award_a_concept_already_mastered(self, exercise_db, store):
        ids = _atom_ids(exercise_db, 2)
        tracker = ConceptTracker(
            exercise_db, store, [Concept(key="graphs", title="Graphs", atoms=ids)]
        )
        for atom_id in ids:
            _master(exercise_db, atom_id)
        tracker.check_mastery(now=NOW)

        assert tracker.check_mastery(now=NOW) == []

    def it_stays_awarded_even_if_an_atom_later_decays(self, exercise_db, store):
        # An award is a record of something achieved, not a live status. Letting
        # it un-fire would rewrite history every time a review slipped.
        ids = _atom_ids(exercise_db, 2)
        tracker = ConceptTracker(
            exercise_db, store, [Concept(key="graphs", title="Graphs", atoms=ids)]
        )
        for atom_id in ids:
            _master(exercise_db, atom_id)
        tracker.check_mastery(now=NOW)

        exercise_db.save_memory_state(
            MemoryState(
                atom_id=ids[0], stability=0.5, difficulty=5.0,
                last_review=NOW.isoformat(), due=NOW.isoformat(),
            )
        )

        assert store.has_fired("graphs", "mastery") is True

    def it_reports_progress_toward_an_unearned_award(self, exercise_db, store):
        ids = _atom_ids(exercise_db, 4)
        tracker = ConceptTracker(
            exercise_db, store, [Concept(key="graphs", title="Graphs", atoms=ids)]
        )
        _master(exercise_db, ids[0])
        _master(exercise_db, ids[1])

        progress = tracker.progress(now=NOW)

        assert (progress["graphs"].mastered, progress["graphs"].total) == (2, 4)

    def it_counts_a_met_atom_as_started_long_before_it_is_mastered(
        self, exercise_db, store
    ):
        """The distinction the verdict line depends on.

        An atom passed today sits near two days of stability — genuinely met,
        nowhere near the 21-day award line. If ``started`` tracked ``mastered``
        here, the verdict would report no movement for weeks of real work.
        """
        ids = _atom_ids(exercise_db, 3)
        tracker = ConceptTracker(
            exercise_db, store, [Concept(key="props", title="Props", atoms=ids)]
        )
        _master(exercise_db, ids[0])
        exercise_db.save_memory_state(
            MemoryState(
                atom_id=ids[1], stability=2.3, difficulty=5.0,
                last_review=NOW.isoformat(), due=NOW.isoformat(),
            )
        )

        counts = tracker.progress(now=NOW)["props"]

        assert (counts.mastered, counts.started, counts.total) == (1, 2, 3)


class DescribeLoadingTheDeclarations:
    def it_loads_every_concept_from_the_curriculum_file(self):
        from pyladder_sidecar.concepts import load_concepts

        concepts = load_concepts()

        assert len(concepts) >= 9
        keys = {c.key for c in concepts}
        assert {"tuples", "loops", "functions"} <= keys

    def it_carries_the_briefing_content_through(self):
        from pyladder_sidecar.concepts import load_concepts

        tuples = next(c for c in load_concepts() if c.key == "tuples")

        assert tuples.entry["headline"]
        assert tuples.entry["why"]
        assert tuples.entry["sections"]
        assert tuples.mastery["earned"]

    def it_never_lets_two_concepts_claim_the_same_atom(self):
        # An atom in two concepts would make "first contact" ambiguous — which
        # briefing fires? The tracker indexes atoms flatly, so this must hold.
        from pyladder_sidecar.concepts import load_concepts

        seen: set[int] = set()
        for concept in load_concepts():
            clash = seen & set(concept.atoms)
            assert not clash, f"{concept.key} re-claims atoms {sorted(clash)}"
            seen |= set(concept.atoms)

    def it_only_references_atoms_that_exist(self, exercise_db):
        from pyladder_sidecar.concepts import load_concepts

        real = {atom.id for atom in exercise_db.list_atoms()}
        for concept in load_concepts():
            missing = set(concept.atoms) - real
            assert not missing, f"{concept.key} references missing atoms {sorted(missing)}"

    def it_carries_the_primitives_a_concept_composes(self):
        # `composes` names the concepts a synthesis concept builds on, so a
        # briefing can say "this combines what you already know" instead of
        # re-teaching. Primitives omit the field entirely.
        from pyladder_sidecar.concepts import load_concepts

        graphs = next(c for c in load_concepts() if c.key == "graph-representation")

        assert graphs.composes == ["list-aliasing"]

    def it_leaves_composes_empty_for_a_primitive(self):
        from pyladder_sidecar.concepts import load_concepts

        aliasing = next(c for c in load_concepts() if c.key == "list-aliasing")

        assert aliasing.composes == []

    def it_only_composes_concepts_that_exist(self):
        # A composes entry naming a retired or misspelled key would silently
        # promise a prerequisite the learner can never have met.
        from pyladder_sidecar.concepts import load_concepts

        concepts = load_concepts()
        keys = {c.key for c in concepts}
        for concept in concepts:
            unknown = set(concept.composes) - keys
            assert not unknown, f"{concept.key} composes unknown {sorted(unknown)}"

    def it_never_composes_itself(self):
        from pyladder_sidecar.concepts import load_concepts

        for concept in load_concepts():
            assert concept.key not in concept.composes, f"{concept.key} composes itself"


class DescribeWhenAnAwardIsAnnounced:
    def it_does_not_announce_an_award_earned_before_this_session(self, exercise_db, store):
        # The bug this pins: the tuples award was earned on July 19 but announced
        # nine days later, the moment an unrelated composition atom was passed.
        # An award that arrives with no connection to what the learner just did
        # reads as random, and teaches them the app's praise is untethered.
        ids = _atom_ids(exercise_db, 2)
        tracker = ConceptTracker(
            exercise_db, store, [Concept(key="tuples", title="Tuples", atoms=ids)]
        )
        long_ago = (NOW - timedelta(days=9)).isoformat()
        for atom_id in ids:
            exercise_db.save_memory_state(
                MemoryState(
                    atom_id=atom_id,
                    stability=MATURE_STABILITY_DAYS + 1,
                    difficulty=5.0,
                    last_review=long_ago,
                    due=(NOW + timedelta(days=12)).isoformat(),
                )
            )

        # Serving an atom that has nothing to do with the concept.
        unrelated = _atom_ids(exercise_db, 5)[4]
        fired = tracker.check_mastery(now=NOW, triggered_by=unrelated)

        assert fired == [], "announced an award unrelated to what was just drilled"

    def it_announces_an_award_the_learner_just_completed(self, exercise_db, store):
        # The honest case: the atom just passed is the one that finished the
        # concept, so the award belongs to this moment.
        ids = _atom_ids(exercise_db, 2)
        tracker = ConceptTracker(
            exercise_db, store, [Concept(key="tuples", title="Tuples", atoms=ids)]
        )
        for atom_id in ids:
            _master(exercise_db, atom_id)

        fired = tracker.check_mastery(now=NOW, triggered_by=ids[1])

        assert [e.concept_key for e in fired] == ["tuples"]

    def it_still_records_a_past_award_without_announcing_it(self, exercise_db, store):
        # The achievement is real and must appear in the history — it just should
        # not interrupt with a card. Silently banking it also means it can never
        # ambush the learner later.
        ids = _atom_ids(exercise_db, 2)
        tracker = ConceptTracker(
            exercise_db, store, [Concept(key="tuples", title="Tuples", atoms=ids)]
        )
        for atom_id in ids:
            _master(exercise_db, atom_id)
        unrelated = _atom_ids(exercise_db, 5)[4]

        tracker.check_mastery(now=NOW, triggered_by=unrelated)

        assert store.has_fired("tuples", "mastery") is True
