"""FSRS scheduling for PyLadder atoms.

The :class:`Scheduler` is a thin, faithful wrapper over the pinned ``fsrs``
package (FSRS-6, default published weights). It never reimplements the
forgetting-curve math — that would be a correctness trap. Its only job is to be
the bridge between two representations:

* the database's :class:`MemoryState` projection — the four durable fields
  ``(stability, difficulty, last_review, due)`` the exercise DB persists per
  atom, with ISO-8601 UTC strings for the two timestamps; and
* ``fsrs.Card`` — the in-memory value the ``fsrs`` engine advances.

Reconstruction detail (why the projection is lossless enough): ``fsrs.Card``
also carries ``state`` and ``step``, which the DB does not store. Once an atom
has been reviewed at least once we rebuild it as ``State.Review`` with
``step=None``; a never-reviewed atom rebuilds as a fresh ``Card``. With the
default learning/relearning steps this reconstruction reproduces the engine's
schedule exactly — see the golden-vector test — because ``fsrs`` drives
relearning off the stored ``due``/``last_review`` and stability, not off a
carried ``step``. So the four persisted fields are a sufficient statistic for
the next review, and no ``state``/``step`` column (nor a reorder of the frozen
:class:`MemoryState`) is needed.

The wrapper exposes exactly the two operations the ladder needs — advance an
atom's memory on a graded review, and read its retrievability along the
forgetting curve — and returns a single :class:`ScheduleResult` value carrying
the updated projection, the next interval in days, and whether the review was a
lapse (an ``Again`` on an already-learned atom).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from enum import IntEnum

from fsrs import Card, Rating, State
from fsrs import Scheduler as FsrsScheduler

from pyladder_sidecar.exercise_db import MemoryState

DEFAULT_TARGET_RETENTION = 0.9


class Grade(IntEnum):
    """A review grade, aligned one-to-one with ``fsrs.Rating`` (1..4)."""

    AGAIN = int(Rating.Again)
    HARD = int(Rating.Hard)
    GOOD = int(Rating.Good)
    EASY = int(Rating.Easy)


@dataclass(frozen=True)
class ScheduleResult:
    """The outcome of grading one review of one atom.

    ``memory_state`` is the updated projection ready to persist; ``next_interval_days``
    is the gap until the atom is next due; ``is_lapse`` is ``True`` when a learned
    atom was forgotten (an ``Again`` grade on a non-learning card).
    """

    memory_state: MemoryState
    next_interval_days: int
    is_lapse: bool


class Scheduler:
    """Advances per-atom FSRS memory state via the pinned ``fsrs`` engine."""

    def __init__(self, target_retention: float = DEFAULT_TARGET_RETENTION) -> None:
        self.target_retention = target_retention
        self._engine = FsrsScheduler(
            desired_retention=target_retention,
            enable_fuzzing=False,
        )

    def review(
        self,
        memory_state: MemoryState,
        grade: Grade,
        review_datetime: datetime,
    ) -> ScheduleResult:
        """Grade a review and return the atom's updated schedule."""
        card = self._to_card(memory_state, review_datetime)
        was_learned = card.state is State.Review

        card, _ = self._engine.review_card(
            card=card,
            rating=Rating(int(grade)),
            review_datetime=review_datetime,
        )

        interval_days = (card.due - card.last_review).days
        is_lapse = grade is Grade.AGAIN and was_learned
        return ScheduleResult(
            memory_state=self._to_memory_state(memory_state.atom_id, card),
            next_interval_days=interval_days,
            is_lapse=is_lapse,
        )

    def retrievability(self, memory_state: MemoryState | None, at: datetime) -> float:
        """Probability the atom is still recalled at ``at`` (1.0 if unreviewed).

        A missing row counts as unreviewed, the same as a row with no
        ``last_review`` — the atom has simply never been studied."""
        if memory_state is None or memory_state.last_review is None:
            return 1.0
        card = self._to_card(memory_state, at)
        return self._engine.get_card_retrievability(card, current_datetime=at)

    @staticmethod
    def _to_card(memory_state: MemoryState, fallback_due: datetime) -> Card:
        if memory_state.last_review is None:
            return Card(due=fallback_due)
        return Card(
            state=State.Review,
            step=None,
            stability=memory_state.stability,
            difficulty=memory_state.difficulty,
            due=datetime.fromisoformat(memory_state.due),
            last_review=datetime.fromisoformat(memory_state.last_review),
        )

    @staticmethod
    def _to_memory_state(atom_id: int, card: Card) -> MemoryState:
        return MemoryState(
            atom_id=atom_id,
            stability=card.stability,
            difficulty=card.difficulty,
            last_review=card.last_review.isoformat(),
            due=card.due.isoformat(),
        )
