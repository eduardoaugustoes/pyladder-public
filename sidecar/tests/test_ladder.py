"""The ladder read-model — the linear, tier-banded progress checklist.

The ladder is a thin projection that must (a) come out in ladder order, (b) carry
the curriculum tier, and (c) agree with the constellation about mastery state
(they share one state definition). These tests pin all three plus the due signal.
"""

from datetime import datetime, timezone

import pytest

from pyladder_sidecar.constellation import ConstellationBuilder
from pyladder_sidecar.exercise_db import ExerciseDB, MemoryState
from pyladder_sidecar.ladder import CURRICULUM_SIZE, LadderBuilder
from pyladder_sidecar.scheduler import Scheduler


@pytest.fixture
def db(tmp_path):
    database = ExerciseDB(tmp_path / "t.sqlite3")
    database.migrate()
    yield database
    database.close()


@pytest.fixture
def builder(db):
    return LadderBuilder(db, Scheduler())


NOW = datetime(2026, 7, 18, 20, 0, tzinfo=timezone.utc)


# Three bands, not five: the curriculum used to carry two vocabularies at once
# (authored beginner/intermediate/advanced beside track-expansion easy/medium/hard),
# so the ladder banded five sections for three real levels. The tiers are
# normalized to one vocabulary now.
TIER_RANK = {"beginner": 0, "intermediate": 1, "advanced": 2}


class DescribeLadder:
    def it_returns_every_atom_grouped_by_tier(self, db, builder):
        rows = builder.build(NOW)
        assert len(rows) == len(db.list_atoms())
        # Rows are grouped into contiguous tier bands, coarsest-first, so the view
        # renders exactly three sections. Ladder order is preserved *within* a tier.
        ranks = [TIER_RANK[r.tier] for r in rows]
        assert ranks == sorted(ranks)

    def it_orders_atoms_by_ladder_order_within_a_tier(self, builder):
        rows = builder.build(NOW)
        for tier in TIER_RANK:
            orders = [r.ladder_order for r in rows if r.tier == tier]
            assert orders == sorted(orders)

    def it_carries_the_curriculum_tier_bands(self, builder):
        # The curriculum carries tier bands (see curriculum/atoms-live.json).
        # Assert their structure rather than pinning magic rung numbers against a
        # growing, gap-containing ladder: every rung has a known band, beginner
        # leads the ladder, and more than one band is present.
        by_order = sorted(builder.build(NOW), key=lambda r: r.ladder_order)
        tiers = [r.tier for r in by_order]
        assert set(tiers) <= {"beginner", "intermediate", "advanced"}
        assert tiers[0] == "beginner"
        assert len(set(tiers)) > 1

    def it_agrees_with_the_constellation_about_state(self, db, builder):
        # The two views share one state definition; a divergence means the ladder
        # re-derived rules it should have reused.
        constellation = {
            n.atom_id: n.state
            for n in ConstellationBuilder(db, Scheduler()).build(NOW).nodes
        }
        for row in builder.build(NOW):
            assert row.state == constellation[row.atom_id]

    def it_reports_no_due_signal_for_a_never_reviewed_atom(self, builder):
        rows = builder.build(NOW)
        # A fresh DB has reviewed nothing, so every rung's due is None.
        assert all(r.days_until_due is None for r in rows)

    def it_reports_signed_days_until_due_after_a_review(self, db, builder):
        db.save_memory_state(MemoryState(
            atom_id=1, stability=10.0, difficulty=5.0,
            last_review="2026-07-18T20:00:00+00:00", due="2026-07-23T20:00:00+00:00",
        ))
        row = next(r for r in builder.build(NOW) if r.atom_id == 1)
        assert row.days_until_due == pytest.approx(5.0, abs=0.01)

    def it_carries_concept_and_difficulty(self, db, builder):
        row = next(r for r in builder.build(NOW) if r.atom_id == 1)
        atom = db.get_atom(1)
        assert row.concept == atom.category
        assert row.difficulty == atom.difficulty


class DescribeTheCurriculumTierCutoff:
    """The first CURRICULUM_SIZE rungs keep their hand-authored tier; beyond them
    the tier is derived from difficulty. That cutoff counts RUNGS — it must not
    compare `ladder_order` against a literal, because the column is a sparse sort
    key whose values change whenever the ladder is re-spaced to make room for
    insertions."""

    def it_honours_authored_tiers_for_the_first_rungs_whatever_the_spacing(
        self, builder, db
    ):
        # Space the sort key far above the cutoff CONSTANT. If the cutoff compares
        # raw `ladder_order` to 100, every atom now looks like track-expansion and
        # loses its authored tier; counting rungs is immune.
        atoms = db.list_atoms()
        with db.connection:
            for index, atom in enumerate(atoms, start=1):
                db.connection.execute(
                    "UPDATE atoms SET ladder_order = ? WHERE id = ?",
                    (index * 1000, atom.id),
                )

        rows = {row.atom_id: row.tier for row in builder.build(NOW)}
        authored = {a.id: a.tier for a in db.list_atoms()[:CURRICULUM_SIZE]}

        kept = [i for i, tier in authored.items() if rows.get(i) == tier]
        assert len(kept) == len(authored), (
            f"only {len(kept)} of {len(authored)} early rungs kept their authored "
            "tier — the cutoff is reading raw ladder_order, not rung position"
        )


class DescribeBriefingState:
    """Which concept briefing owns a rung, and whether it has been shown.

    The ladder already carried a ``concept`` field, but it is the atom's
    free-text CATEGORY — unrelated to the concept-briefing system. So the one
    screen listing every atom could not answer "has this been explained to me?",
    and a briefing that fires once ever could never be re-read after its content
    was rewritten. These pin the join that makes both possible.
    """

    def it_names_the_owning_concept_and_leaves_uncovered_atoms_null(self, builder):
        rows = builder.build(NOW)
        covered = [r for r in rows if r.concept_key is not None]
        assert covered, "no rung resolved to a concept — the join is broken"
        assert all(r.concept_title for r in covered), "a key without a title"
        # A third of the ladder belongs to no concept. That is a real curriculum
        # gap; the read-model reports it rather than inventing a placeholder.
        assert any(r.concept_key is None for r in rows)

    def it_reports_a_briefing_as_unseen_until_it_fires(self, db, builder):
        from pyladder_sidecar.concepts import ENTRY, ConceptStore, load_concepts

        concept = next(c for c in load_concepts() if c.atoms)
        atom_id = concept.atoms[0]

        before = next(r for r in builder.build(NOW) if r.atom_id == atom_id)
        assert before.concept_key == concept.key
        assert before.briefing_seen is False

        ConceptStore(db.connection).record(concept.key, ENTRY, NOW.isoformat())
        after = next(r for r in builder.build(NOW) if r.atom_id == atom_id)
        assert after.briefing_seen is True

    def it_marks_every_sibling_atom_seen_not_just_the_one_that_fired(self, db, builder):
        """The trigger is keyed on the CONCEPT, so the flag must be too.

        Reporting it per-atom would show the sibling atoms as still-pending and
        offer a reset that does nothing — the briefing already fired for them.
        """
        from pyladder_sidecar.concepts import ENTRY, ConceptStore, load_concepts

        concept = next(c for c in load_concepts() if len(c.atoms) > 1)
        ConceptStore(db.connection).record(concept.key, ENTRY, NOW.isoformat())
        rows = {r.atom_id: r for r in builder.build(NOW)}
        assert all(rows[a].briefing_seen for a in concept.atoms if a in rows)

    def it_can_be_re_armed_so_a_rewritten_briefing_is_read_again(self, db, builder):
        from pyladder_sidecar.concepts import ENTRY, ConceptStore, load_concepts

        store = ConceptStore(db.connection)
        concept = next(c for c in load_concepts() if c.atoms)
        store.record(concept.key, ENTRY, NOW.isoformat())

        assert store.forget(concept.key, ENTRY) is True
        row = next(r for r in builder.build(NOW) if r.atom_id == concept.atoms[0])
        assert row.briefing_seen is False
        # Idempotent: re-arming an already-armed briefing is a no-op, not an error.
        assert store.forget(concept.key, ENTRY) is False

    def it_does_not_touch_scheduling_when_a_briefing_is_re_armed(self, db, builder):
        """A briefing reset must be free. If it cost FSRS progress nobody would
        use it, and the rewritten screens would go unread."""
        from pyladder_sidecar.concepts import ENTRY, ConceptStore, load_concepts

        concept = next(c for c in load_concepts() if c.atoms)
        atom_id = concept.atoms[0]
        db.save_memory_state(
            MemoryState(atom_id=atom_id, stability=12.0, difficulty=5.0,
                        last_review=NOW.isoformat(), due=NOW.isoformat())
        )
        store = ConceptStore(db.connection)
        store.record(concept.key, ENTRY, NOW.isoformat())
        before = db.get_memory_state(atom_id)

        store.forget(concept.key, ENTRY)

        after = db.get_memory_state(atom_id)
        assert after == before
