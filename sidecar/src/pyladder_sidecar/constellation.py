"""The skill constellation: the atom graph as a navigable star-map.

The Progress screen renders atoms as a constellation — a left-to-right prerequisite
DAG, clustered by domain category, where each node's *state* (locked → available →
in-progress → learning → mastered, or decaying) and *brightness* (FSRS stability)
tell the learner what they've mastered, what's fading, and what to reach for next.

This module owns the read-model for that view. It is a pure projection over the
:class:`ExerciseDB` graph and the :class:`Scheduler`'s memory read — it computes,
per atom: the mastery ``state``, the topological ``depth`` (its column in the map),
its ``category`` (its cluster), and its recall ``stability`` (its glow) — plus the
prerequisite ``edges``. The view never re-derives progression rules; it draws what
this builder returns.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from pyladder_sidecar.exercise_db import ExerciseDB
from pyladder_sidecar.mastery import is_mastered
from pyladder_sidecar.scheduler import Scheduler
from pyladder_sidecar.timeutil import to_aware_utc


@dataclass(frozen=True)
class ConstellationNode:
    """One atom as a star: where it sits, how it's doing, how bright it burns."""

    atom_id: int
    rule: str
    category: str
    difficulty: int
    depth: int
    state: str  # locked | available | in-progress | learning | mastered | decaying
    stability: float  # FSRS stability (days); 0 for never-reviewed. Drives node glow.
    prerequisites: list[int]


@dataclass(frozen=True)
class Constellation:
    """The whole map: nodes plus the per-category roll-up the header bars show."""

    nodes: list[ConstellationNode]
    categories: dict[str, dict[str, int]]  # category -> {total, mastered, learning, ...}


class ConstellationBuilder:
    """Projects the atom graph into the constellation read-model."""

    def __init__(self, exercise_db: ExerciseDB, scheduler: Scheduler) -> None:
        self.exercise_db = exercise_db
        self.scheduler = scheduler

    def build(self, now: datetime) -> Constellation:
        atoms = self.exercise_db.list_atoms()
        by_id = {atom.id: atom for atom in atoms}
        memory = {atom.id: self.exercise_db.get_memory_state(atom.id) for atom in atoms}
        attempts = self.exercise_db.attempt_counts()  # atom_id -> (tries, passes)

        learned = {aid: self._is_learned(aid, memory) for aid in by_id}
        depths = self._depths(by_id)

        nodes: list[ConstellationNode] = []
        for atom in atoms:
            tries, passes = attempts.get(atom.id, (0, 0))
            state = self._state(atom, memory[atom.id], tries, passes, learned, now)
            stability = memory[atom.id].stability or 0.0 if memory[atom.id] else 0.0
            nodes.append(
                ConstellationNode(
                    atom_id=atom.id,
                    rule=atom.rule,
                    category=atom.category,
                    difficulty=atom.difficulty,
                    depth=depths[atom.id],
                    state=state,
                    stability=stability,
                    prerequisites=list(atom.prerequisites),
                )
            )

        return Constellation(nodes=nodes, categories=self._roll_up(nodes))

    def _is_learned(self, atom_id: int, memory: dict) -> bool:
        """A prereq is satisfied once the atom has accrued any FSRS stability —
        which only happens on a review, and a review only follows a pass. So
        "has stability" is the stable "has been cleared" record we want for the
        unlock gate, independent of momentary retrievability decay.
        """
        state = memory.get(atom_id)
        return bool(state and state.stability and state.stability > 0)

    def _state(self, atom, ms, tries, passes, learned, now: datetime) -> str:
        prereqs = atom.prerequisites
        if tries == 0:
            locked = any(not learned.get(p, False) for p in prereqs)
            return "locked" if locked else "available"
        if passes == 0:
            return "in-progress"
        stability = (ms.stability or 0.0) if ms else 0.0
        if ms and ms.due and stability < 3.0 and self._is_overdue(ms.due, now):
            return "decaying"
        return "mastered" if is_mastered(stability) else "learning"

    @staticmethod
    def _is_overdue(due, now: datetime) -> bool:
        return to_aware_utc(due) < now

    @staticmethod
    def _depths(by_id: dict) -> dict[int, int]:
        """Longest prerequisite chain per atom — its column in the star-map."""
        memo: dict[int, int] = {}

        def depth(atom_id: int) -> int:
            if atom_id in memo:
                return memo[atom_id]
            atom = by_id.get(atom_id)
            prereqs = [p for p in (atom.prerequisites if atom else []) if p in by_id]
            memo[atom_id] = 0 if not prereqs else 1 + max(depth(p) for p in prereqs)
            return memo[atom_id]

        return {atom_id: depth(atom_id) for atom_id in by_id}

    @staticmethod
    def _roll_up(nodes: list[ConstellationNode]) -> dict[str, dict[str, int]]:
        summary: dict[str, dict[str, int]] = {}
        for node in nodes:
            bucket = summary.setdefault(
                node.category,
                {
                    "total": 0,
                    "mastered": 0,
                    "learning": 0,
                    "in-progress": 0,
                    "available": 0,
                    "locked": 0,
                    "decaying": 0,
                },
            )
            bucket["total"] += 1
            bucket[node.state] += 1
        return summary
