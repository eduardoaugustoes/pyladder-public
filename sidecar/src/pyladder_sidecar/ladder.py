"""The ladder read-model: the curriculum as a linear 1-N progress checklist.

Where the constellation lays the atom graph out as a prerequisite DAG (a "map"),
the ladder is the complementary "checklist" — every atom in ``ladder_order``,
banded by curriculum ``tier`` (beginner → advanced), each rung carrying its
mastery ``state`` and the one legible memory signal, ``days_until_due``.

It is a thin projection: the mastery ``state`` is exactly what the constellation
computes (this builder reuses :class:`ConstellationBuilder` rather than
re-deriving the locked/available/in-progress/learning/mastered/decaying rules),
joined with each atom's ``ladder_order``/``tier`` and its due timing. Nothing here
advances state.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from pyladder_sidecar.concepts import ENTRY, ConceptStore, load_concepts
from pyladder_sidecar.constellation import ConstellationBuilder
from pyladder_sidecar.exercise_db import Atom, ExerciseDB
from pyladder_sidecar.lifetime import LifetimeStatsBuilder
from pyladder_sidecar.scheduler import Scheduler

# The three tier bands, coarsest-first — the order the ladder groups them in.
#
# There used to be five, because two vocabularies had grown side by side: the
# authored curriculum said beginner/intermediate/advanced while the track
# expansions said easy/medium/hard. Both were spelled into this tuple, so the
# ladder rendered five bands for three real levels and the two spellings of
# "middle" sorted apart. The curriculum is now normalized to one vocabulary
# (easy→beginner, medium→intermediate, hard→advanced), and the synonyms are gone
# from here too — a tier outside this tuple is now a data error worth raising on.
TIER_ORDER = ("beginner", "intermediate", "advanced")

# Difficulty (1-10) → tier band. Used only for atoms added outside the authored
# 100-rung curriculum (the track expansions), which carry a real difficulty but no
# authored tier. The curriculum's own atoms keep their hand-assigned tier.
def _tier_for_difficulty(difficulty: int) -> str:
    if difficulty <= 3:
        return "beginner"
    if difficulty <= 7:
        return "intermediate"
    return "advanced"


# The first this many RUNGS are the authored curriculum (hand-assigned tiers);
# beyond them are track-expansion atoms whose tier is difficulty-derived.
#
# Counted by POSITION, not by comparing `ladder_order` to a literal. The column
# is a sparse sort key — spaced so atoms can be inserted between others without
# renumbering — so its raw values carry no meaning beyond their relative order.
# Comparing them to 100 silently reclassified 99 authored atoms the moment the
# ladder was re-spaced.
CURRICULUM_SIZE = 100


@dataclass(frozen=True)
class LadderRow:
    """One rung: its ordinal, identity, mastery state, and next-review timing."""

    atom_id: int
    ladder_order: int
    rule: str
    concept: str            # the human concept label (the atom's category)
    tier: str               # curriculum difficulty band, for grouping
    difficulty: int
    state: str              # locked | available | in-progress | learning | mastered | decaying
    days_until_due: float | None  # +N ahead / −N overdue / None when never reviewed

    # Which concept BRIEFING owns this atom — a different thing from ``concept``
    # above, which is the atom's free-text category label. A briefing is the
    # screen shown once before the concept's first atom is served, and 112 of
    # the atoms belong to no concept at all. Surfacing both here is what lets
    # the ladder show that gap instead of hiding it.
    concept_key: str | None      # the owning concept, or None when uncovered
    concept_title: str | None    # its human title, for the row subtitle
    briefing_seen: bool          # whether its entry briefing has already fired


class LadderBuilder:
    """Projects the atom ladder into the linear, tier-banded checklist read-model."""

    def __init__(self, exercise_db: ExerciseDB, scheduler: Scheduler) -> None:
        self.exercise_db = exercise_db
        self.scheduler = scheduler
        self.events = ConceptStore(exercise_db.connection)
        self.constellation = ConstellationBuilder(exercise_db, scheduler)
        self.lifetime = LifetimeStatsBuilder(exercise_db, scheduler)

    def build(self, now: datetime) -> list[LadderRow]:
        # Reuse the constellation's state computation verbatim — one source of
        # truth for what "mastered/learning/locked/…" means across both views.
        states = {
            node.atom_id: node.state
            for node in self.constellation.build(now).nodes
        }
        # Atom -> owning concept, resolved once. Concepts are declared in the
        # curriculum file, so this is a read of git-tracked content, not of
        # learner state; only ``fired`` below comes from the database.
        owner: dict[int, tuple[str, str]] = {
            atom_id: (concept.key, concept.title)
            for concept in load_concepts(self.exercise_db.curriculum.concepts_path())
            for atom_id in concept.atoms
        }
        # ENTRY, not MASTERY: entry is the screen that TEACHES, and so the one
        # worth re-arming after its content is rewritten.
        fired = {
            event.concept_key
            for event in self.events.history()
            if event.kind == ENTRY
        }
        rows: list[LadderRow] = []
        # `list_atoms` returns them in ladder_order, so the index IS the rung
        # number — which is what the curriculum cutoff means. The raw
        # `ladder_order` value cannot serve: it is a sparse sort key whose
        # spacing changes whenever the ladder is re-spaced.
        for rung, atom in enumerate(self.exercise_db.list_atoms(), start=1):
            state = self.exercise_db.get_memory_state(atom.id)
            rows.append(
                LadderRow(
                    atom_id=atom.id,
                    ladder_order=atom.ladder_order,
                    rule=atom.rule,
                    concept=atom.category,
                    tier=self._tier(atom, rung),
                    difficulty=atom.difficulty,
                    state=states.get(atom.id, "locked"),
                    days_until_due=self.lifetime._days_until_due(state, now)
                    if state and state.last_review is not None
                    else None,
                    concept_key=owner.get(atom.id, (None, None))[0],
                    concept_title=owner.get(atom.id, (None, None))[1],
                    briefing_seen=owner.get(atom.id, (None,))[0] in fired,
                )
            )
        # Group globally by tier (beginner → advanced), ladder order within each,
        # so the view renders exactly five contiguous bands — not the fragmented
        # runs that raw ladder order would give once the track-expansion atoms
        # (with difficulty-derived tiers) interleave with the curriculum.
        rows.sort(key=lambda r: (TIER_ORDER.index(r.tier), r.ladder_order))
        return rows

    @staticmethod
    def _tier(atom: Atom, rung: int) -> str:
        """An atom's tier band: the authored tier for the 100-rung curriculum, or
        a difficulty-derived band for the track-expansion atoms beyond it (which
        carry a real difficulty but no hand-assigned tier).

        ``rung`` is the atom's 1-based POSITION in ladder order, not its
        ``ladder_order`` value — the two stopped coinciding once the column was
        re-spaced to leave insertion gaps."""
        if rung <= CURRICULUM_SIZE:
            return atom.tier
        return _tier_for_difficulty(atom.difficulty)
