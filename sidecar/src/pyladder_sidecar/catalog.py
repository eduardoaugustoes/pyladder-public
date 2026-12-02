"""Catalog: the atoms unlocked and due for study right now.

The Catalog answers the ladder's central question — *which atoms should I study
at this moment?* — behind a single method, :meth:`Catalog.due_atoms`. The answer
is the intersection of the two progression forces the design pins down, and
computing it is the module's hidden depth (deliberately more than a WHERE clause):

* **Prerequisite gating (the ladder graph).** An atom unlocks only once every one
  of its prerequisites is *learned*, and a prerequisite may itself sit behind its
  own prerequisites, so unlocking is a transitive property over the atom graph.
  ``learned`` is not "has a memory row" — it is a memory-model judgment: the atom
  has been reviewed at least once and its FSRS retrievability at ``now`` is still
  at or above the target retention (it is reliably recalled). A lapsed atom whose
  recall has decayed below target therefore *re-locks* everything downstream of it.

* **FSRS due-filtering (the forgetting curve).** Among the unlocked atoms, only
  those the scheduler says are due are surfaced: an atom never reviewed is due
  immediately, and a reviewed atom becomes due when ``now`` reaches its stored
  ``due`` datetime.

Both forces read exactly the same per-atom :class:`MemoryState` the Scheduler
advances, so the Catalog stays consistent with scheduling by construction. It
owns no schedule math of its own — it composes the :class:`ExerciseDB` graph with
the :class:`Scheduler`'s retrievability read and returns the ready atoms in ladder
order, each paired with its current retrievability.

A language on rungs (engine item E13) adds a third filter, the
:class:`~pyladder_sidecar.rungs.RungGate`: a new r5 atom waits until its
concept's r3 atoms are stable. Python has no gate, so nothing changes for it.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone

from pyladder_sidecar.exercise_db import Atom, ExerciseDB, MemoryState
from pyladder_sidecar.rungs import RungGate
from pyladder_sidecar.scheduler import Scheduler


@dataclass(frozen=True)
class UnlockedAtom:
    """An atom that is both unlocked and due, with its current recall probability.

    ``retrievability`` is ``1.0`` for an atom never reviewed and decays along the
    forgetting curve otherwise, so a caller can order or annotate a study session
    (fluency drills vs. rescue reviews) without re-reading the memory model.
    """

    atom: Atom
    retrievability: float


class Catalog:
    """Selects the unlocked-and-due atoms from the exercise graph."""

    def __init__(
        self,
        exercise_db: ExerciseDB,
        scheduler: Scheduler,
        rung_gate: RungGate | None = None,
    ) -> None:
        self.exercise_db = exercise_db
        self.scheduler = scheduler
        self.rung_gate = rung_gate

    def due_atoms(self, now: datetime) -> list[UnlockedAtom]:
        """The atoms unlocked and due at ``now``, CLIMB-FIRST.

        An atom qualifies when every prerequisite (transitively) is reliably
        recalled at ``now`` *and* the atom itself is due. The list is ordered so
        a session keeps CLIMBING: never-seen atoms come first (in ladder order),
        and already-reviewed atoms that are merely due-for-repetition come after.

        Why: this is a "zero to hero" ladder, not a flashcard deck. FSRS parks a
        freshly-passed atom in a ~10-minute learning step, so within one sitting
        early rungs keep coming due and would crowd out new ground — the user
        ends up re-drilling rungs 1-7 instead of reaching rung 20. Serving unseen
        atoms first means the session advances the ladder; spaced repetition of
        earlier rungs still happens, just after the new material each session,
        and genuinely (days-later) due atoms still surface.
        """
        atoms = self.exercise_db.list_atoms()
        memory_by_id = {
            atom.id: self.exercise_db.get_memory_state(atom.id) for atom in atoms
        }
        learned = {
            atom_id: self._is_learned(state, now)
            for atom_id, state in memory_by_id.items()
        }

        atoms_by_id = {atom.id: atom for atom in atoms}
        unlocked_and_due = []
        for atom in atoms:
            if not self._prerequisites_learned(atom, learned):
                continue
            if self.rung_gate is not None and self.rung_gate.holds_back(
                atom, atoms_by_id, memory_by_id
            ):
                continue
            state = memory_by_id[atom.id]
            if not self._is_due(state, now):
                continue
            unlocked_and_due.append(
                UnlockedAtom(
                    atom=atom,
                    retrievability=self.scheduler.retrievability(state, at=now),
                )
            )

        # Review-first, then depth-first unlock-maximizing (the learner's policy):
        #
        #   1. FADING REVIEWS FIRST. An atom that was passed before but whose recall
        #      has decayed below the retention target is genuinely at risk of being
        #      forgotten — rescue it before acquiring anything new (Anki's core idea:
        #      consolidate, then advance). Freshly-passed atoms still comfortably
        #      recalled are NOT surfaced here — they aren't fading.
        #
        #   2. THEN NEW ATOMS, DEPTH-FIRST + UNLOCK-MAXIMIZING. Stay in the branch the
        #      learner is already climbing (the category of their most recent work),
        #      and within reach prefer the atom that unblocks the most downstream
        #      atoms — the gateway holding back the most leaves. This grows one
        #      branch to its tips before wandering, instead of spreading thin.
        descendants = self._descendant_counts()
        current_branch = self._current_branch(memory_by_id)

        def sort_key(entry: UnlockedAtom) -> tuple:
            state = memory_by_id[entry.atom.id]
            seen = state is not None and state.last_review is not None
            fading = seen and entry.retrievability < self.scheduler.target_retention
            # tier 0 = fading review (most urgent), tier 1 = new material.
            tier = 0 if fading else 1
            in_branch = 0 if entry.atom.category == current_branch else 1
            # within a tier: reviews by lowest retention (most-forgotten first);
            # new atoms stay in-branch, then by unlock leverage (descending).
            if fading:
                return (tier, entry.retrievability, entry.atom.ladder_order)
            return (
                tier,
                in_branch,
                -descendants.get(entry.atom.id, 0),
                entry.atom.difficulty,
                entry.atom.ladder_order,
            )

        unlocked_and_due.sort(key=sort_key)
        return unlocked_and_due

    def _descendant_counts(self) -> dict[int, int]:
        """How many atoms each atom ultimately unblocks (transitive dependents).

        The traversal's leverage signal: a high count means clearing this atom
        frees the most downstream work, so it's the gateway to climb next.
        """
        atoms = self.exercise_db.list_atoms()
        dependents: dict[int, list[int]] = {}
        for atom in atoms:
            for prerequisite in atom.prerequisites:
                dependents.setdefault(prerequisite, []).append(atom.id)

        memo: dict[int, set[int]] = {}

        def descendants(atom_id: int) -> set[int]:
            if atom_id in memo:
                return memo[atom_id]
            memo[atom_id] = set()  # guard against cycles (the graph is a DAG anyway)
            result: set[int] = set(dependents.get(atom_id, []))
            for child in dependents.get(atom_id, []):
                result |= descendants(child)
            memo[atom_id] = result
            return result

        return {atom.id: len(descendants(atom.id)) for atom in atoms}

    def _current_branch(self, memory_by_id: dict) -> str | None:
        """The category the learner is actively climbing — the branch to stay in.

        Taken from the most recently reviewed atom, so depth-first traversal sticks
        to one domain until it runs dry (or the learner switches by drilling elsewhere).
        """
        latest_atom_id = None
        latest_review = None
        for atom_id, state in memory_by_id.items():
            if state and state.last_review:
                if latest_review is None or state.last_review > latest_review:
                    latest_review = state.last_review
                    latest_atom_id = atom_id
        if latest_atom_id is None:
            return None
        atom = self.exercise_db.get_atom(latest_atom_id)
        return atom.category if atom else None

    def _prerequisites_learned(
        self, atom: Atom, learned: dict[int, bool]
    ) -> bool:
        return all(learned.get(prerequisite, False) for prerequisite in atom.prerequisites)

    def _is_learned(self, state: MemoryState | None, now: datetime) -> bool:
        # An ABSENT row means the same as an all-NULL one: never reviewed. The
        # rows are meant to exist for every atom (`upsert_atoms` ensures it), but
        # one can go missing — a hand-run fix, a partial restore — and a missing
        # row must not take down the whole ladder.
        if state is None or state.last_review is None:
            return False
        return self.scheduler.retrievability(state, at=now) >= self.scheduler.target_retention

    def _is_due(self, state: MemoryState | None, now: datetime) -> bool:
        if state is None or state.due is None:
            return True
        due = datetime.fromisoformat(state.due)
        # `now` arrives timezone-aware (UTC) from the server boundary. A stored
        # `due` may be naive (older records / seed defaults); assume UTC so the
        # comparison never mixes aware and naive datetimes.
        if due.tzinfo is None:
            due = due.replace(tzinfo=timezone.utc)
        return due <= now
