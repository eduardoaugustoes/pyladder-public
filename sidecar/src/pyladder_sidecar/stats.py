"""Review statistics: the memory model made visible.

The Progress screen's review dashboard answers "how solid is what I know, and
what's fading?" — the questions an Anki-style spaced-repetition tool exists to
surface. This module is a pure projection over the atom memory states and the
durable attempts log:

* **due now** — atoms whose FSRS-computed recall has decayed below the retention
  target (the review-first scheduler's queue depth).
* **maturity buckets** — new / learning / young / mature by stability, so the
  learner sees how much of their knowledge is durable vs. freshly acquired.
* **retention** — the average currently-computed recall across reviewed atoms.
* **activity** — attempts and pass-rate per day, the review-habit heatmap.

Nothing here advances state; it reads the same memory the Scheduler writes.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from pyladder_sidecar.exercise_db import ExerciseDB
from pyladder_sidecar.mastery import MATURE_STABILITY_DAYS
from pyladder_sidecar.scheduler import Scheduler

# The young/mature split for the maturity buckets. ``MATURE_STABILITY_DAYS`` is
# the shared mastery boundary (see :mod:`pyladder_sidecar.mastery`); "young" is
# retained but still consolidating below it.
YOUNG_STABILITY_DAYS = 1.0


@dataclass(frozen=True)
class DayActivity:
    """One day's review activity — a cell in the habit heatmap."""

    date: str  # YYYY-MM-DD
    attempts: int
    passed: int


@dataclass(frozen=True)
class ReviewStats:
    total_atoms: int
    reviewed: int          # seen at least once
    due_now: int           # recall decayed below target → in the review queue
    new: int               # never reviewed
    learning: int          # reviewed, stability < YOUNG
    young: int             # YOUNG ≤ stability < MATURE
    mature: int            # stability ≥ MATURE
    average_retention: float  # mean computed recall across reviewed atoms (0..1)
    target_retention: float
    activity: list[DayActivity]


class StatsBuilder:
    """Projects memory states + attempts into the review dashboard read-model."""

    def __init__(self, exercise_db: ExerciseDB, scheduler: Scheduler) -> None:
        self.exercise_db = exercise_db
        self.scheduler = scheduler

    def build(self, now: datetime) -> ReviewStats:
        atoms = self.exercise_db.list_atoms()
        new = learning = young = mature = reviewed = due_now = 0
        retentions: list[float] = []

        for atom in atoms:
            state = self.exercise_db.get_memory_state(atom.id)
            if state is None or state.last_review is None:
                new += 1
                continue
            reviewed += 1
            retrievability = self.scheduler.retrievability(state, at=now)
            retentions.append(retrievability)
            if retrievability < self.scheduler.target_retention:
                due_now += 1
            stability = state.stability or 0.0
            if stability < YOUNG_STABILITY_DAYS:
                learning += 1
            elif stability < MATURE_STABILITY_DAYS:
                young += 1
            else:
                mature += 1

        average = sum(retentions) / len(retentions) if retentions else 0.0

        return ReviewStats(
            total_atoms=len(atoms),
            reviewed=reviewed,
            due_now=due_now,
            new=new,
            learning=learning,
            young=young,
            mature=mature,
            average_retention=average,
            target_retention=self.scheduler.target_retention,
            activity=self._activity(),
        )

    def _activity(self) -> list[DayActivity]:
        rows = self.exercise_db.attempts_by_day()
        return [
            DayActivity(date=date, attempts=attempts, passed=passed)
            for (date, attempts, passed) in rows
        ]
