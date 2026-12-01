"""The stability read-model — what the Progress screen's charts render.

The all-time header reports a single number: how many atoms are *mastered*. That
number is a **threshold on FSRS stability** (:data:`MATURE_STABILITY_DAYS`), and
a threshold makes a step function: a learner can review diligently for weeks
while a large cohort climbs from 12 to 20 days, and the counter never moves. The
honest reading is "about to break"; the counter reads "stalled."

This module projects the memory states into four views that together answer
*what do I have → why is it stuck → when does it move*:

* :class:`Cohort` counts — the headline bands (mastered / almost / building /
  fresh), so a cohort pressed against the line is a number, not a guess.
* :class:`Bucket` histogram — the distribution, bucketed narrowly enough that no
  bucket straddles the mastery line (a wide bucket would smear atoms at 19.9 days
  together with mastered ones and hide the very effect the chart exists to show).
* :class:`ProjectionPoint` series — when the count actually moves, derived from
  each atom's own due date rather than a growth rate fitted to nothing.
* :class:`AtomRow` / :class:`CategoryCell` — the drill-downs.

Everything here is *pure over the database*: it advances no state and schedules
nothing. It reads :func:`is_mastered` rather than re-deriving the threshold, so
the charts can never disagree with the header they sit beneath.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime, timedelta

from pyladder_sidecar.exercise_db import ExerciseDB, MemoryState
from pyladder_sidecar.mastery import MATURE_STABILITY_DAYS, is_mastered
from pyladder_sidecar.scheduler import Grade, Scheduler
from pyladder_sidecar.timeutil import to_aware_utc

# Two days. The width is load-bearing, not cosmetic: a wide bucket would smear
# atoms at 19.9 days together with mastered ones and hide the very pile-up the
# chart exists to show.
BUCKET_DAYS = 2

# Buckets are anchored so the threshold falls on a BOUNDARY, never inside a bar.
# 21 is odd and the width is even, so counting from 0 would put 20-22 astride the
# line — one bar mixing almost-mastered atoms with mastered ones, which is the
# single reading this chart must never produce. Offsetting by 1 makes the bands
# ...19-21 | 21-23... instead.
BUCKET_OFFSET = int(MATURE_STABILITY_DAYS) % BUCKET_DAYS

# With an odd threshold and an even width the anchored grid starts at -1, so the
# first bar spans -1..1 and holds everything below one day. Stability is never
# negative; the bar simply reads as "under a day".
_FIRST_BUCKET_START = BUCKET_OFFSET - BUCKET_DAYS

# Buckets above this collapse into the final one. Stability is unbounded, and a
# few very durable atoms would otherwise stretch the axis until the dense region
# near the threshold — the part worth reading — is squeezed to nothing.
HISTOGRAM_MAX_DAYS = 30

# The cohort boundaries below mastery. ALMOST is the band that can plausibly
# cross on its next successful review; BUILDING still needs several.
ALMOST_STABILITY_DAYS = 10.0
BUILDING_STABILITY_DAYS = 2.0

PROJECTION_DAYS = 28


@dataclass(frozen=True)
class Bucket:
    start_day: int
    end_day: int
    count: int
    mastered: bool          # wholly at or above the threshold


@dataclass(frozen=True)
class Cohorts:
    mastered: int
    almost: int
    building: int
    fresh: int


@dataclass(frozen=True)
class ProjectionPoint:
    """One point on the mastery curve. ``day_offset`` is signed and relative to
    today: negative is replayed history, 0 is now, positive is projection. One
    type for both halves so the view draws a single continuous line."""

    day_offset: int
    mastered: int


@dataclass(frozen=True)
class AtomRow:
    atom_id: int
    rule: str
    category: str
    stability: float
    progress: float         # 0..1, LOG-scaled — see _progress
    mastered: bool
    days_until_due: float
    # False for an atom with no memory state: it belongs to its topic and is
    # listed so a topic can show what is still coming, but it carries no
    # measurement. Every chart filters on this; only the atom list shows them.
    reviewed: bool = True


@dataclass(frozen=True)
class CategoryCell:
    """Three nested counts for one topic: mastered ⊆ reviewed ⊆ total.

    ``total`` is every atom the curriculum holds in the category, so a topic the
    learner has not started still reports its size. That is the only number that
    answers "how much is left", which mastered-against-reviewed cannot.
    """

    category: str
    reviewed: int
    mastered: int
    total: int


@dataclass(frozen=True)
class StabilityView:
    total_atoms: int
    reviewed: int
    cohorts: Cohorts
    histogram: list[Bucket]
    history: list[ProjectionPoint]
    projection: list[ProjectionPoint]
    atoms: list[AtomRow]
    categories: list[CategoryCell]


class StabilityBuilder:
    """Projects memory states into the Progress screen's charts."""

    def __init__(self, exercise_db: ExerciseDB, scheduler: Scheduler) -> None:
        self.exercise_db = exercise_db
        self.scheduler = scheduler

    def build(self, now: datetime) -> StabilityView:
        atoms = self.exercise_db.list_atoms()
        seen: list[tuple] = []
        for atom in atoms:
            state = self.exercise_db.get_memory_state(atom.id)
            # An unreviewed atom has no stability to plot. Treating it as 0 would
            # invent a spike at the origin standing for nothing the learner did.
            if state is None or state.last_review is None or state.stability is None:
                continue
            seen.append((atom, state))

        cohorts = self._cohorts(seen)
        return StabilityView(
            total_atoms=len(atoms),
            reviewed=len(seen),
            cohorts=cohorts,
            histogram=self._histogram(seen),
            history=self._history(now, cohorts.mastered),
            projection=self._projection(seen, now),
            # EVERY atom, not just the reviewed ones: the topic list doubles as
            # a curriculum index. `reviewed` marks which rows carry a real
            # measurement; the charts above are all built from `seen`.
            atoms=self._rows(atoms, seen, now),
            categories=self._categories(seen, atoms),
        )

    # -- cohorts -------------------------------------------------------------

    @staticmethod
    def _cohorts(seen: list[tuple]) -> Cohorts:
        mastered = almost = building = fresh = 0
        for _atom, state in seen:
            stability = state.stability
            if is_mastered(stability):
                mastered += 1
            elif stability >= ALMOST_STABILITY_DAYS:
                almost += 1
            elif stability >= BUILDING_STABILITY_DAYS:
                building += 1
            else:
                fresh += 1
        return Cohorts(mastered=mastered, almost=almost, building=building, fresh=fresh)

    # -- histogram -----------------------------------------------------------

    @staticmethod
    def _bucket_start(stability: float) -> int:
        """The start day of the bucket a stability falls in, anchored so the
        mastery threshold lands on a boundary (see :data:`BUCKET_OFFSET`)."""
        shifted = stability - BUCKET_OFFSET
        start = math.floor(shifted / BUCKET_DAYS) * BUCKET_DAYS + BUCKET_OFFSET
        return min(max(start, _FIRST_BUCKET_START), HISTOGRAM_MAX_DAYS)

    @staticmethod
    def _histogram(seen: list[tuple]) -> list[Bucket]:
        counts: dict[int, int] = {}
        for _atom, state in seen:
            start = StabilityBuilder._bucket_start(state.stability)
            counts[start] = counts.get(start, 0) + 1
        return [
            Bucket(
                start_day=start,
                end_day=start + BUCKET_DAYS,
                count=counts.get(start, 0),
                mastered=start >= MATURE_STABILITY_DAYS,
            )
            for start in range(
                _FIRST_BUCKET_START, HISTOGRAM_MAX_DAYS + BUCKET_DAYS, BUCKET_DAYS
            )
        ]

    # -- history -------------------------------------------------------------

    def _history(self, now: datetime, mastered_today: int) -> list[ProjectionPoint]:
        """The mastered count per day up to today, reconstructed by REPLAY.

        Nothing stores past stability — ``memory_state`` holds only the current
        value. But every attempt is durably logged, and FSRS is a pure function
        of ``(state, grade, when)``, so replaying the log in timestamp order
        rebuilds the exact curve that produced today's number. Verified against
        the live database: the replay's final count equals the stored one.

        This is what makes the projection credible. A forecast drawn with no past
        is a claim; the same forecast drawn as the continuation of a curve the
        learner recognises is a reading. It also makes the *stall* legible — a
        long flat stretch is the thing they came to the screen to understand.
        """
        attempts = self.exercise_db.all_attempts()
        if not attempts:
            return []

        states: dict[int, MemoryState] = {}
        by_day: dict[int, int] = {}
        today = now.date()
        for atom_id, ts, passed in attempts:
            when = to_aware_utc(datetime.fromisoformat(ts.replace("Z", "+00:00")))
            current = states.get(atom_id) or MemoryState(
                atom_id=atom_id,
                stability=None,
                difficulty=None,
                last_review=None,
                due=None,
            )
            grade = Grade.GOOD if passed else Grade.AGAIN
            states[atom_id] = self.scheduler.review(
                current, grade, review_datetime=when
            ).memory_state
            # Sample once per day, after that day's last attempt — a day is the
            # resolution the learner thinks in, and finer sampling would draw
            # sawteeth that mean nothing.
            offset = (when.date() - today).days
            by_day[offset] = sum(
                1 for state in states.values() if is_mastered(state.stability)
            )

        points = [
            ProjectionPoint(day_offset=d, mastered=n)
            for d, n in sorted(by_day.items())
            if d < 0
        ]
        # Today's point is the STORED count, never the replayed one. The two can
        # legitimately differ — a reset clears FSRS state while leaving the
        # attempts that produced it, and an imported or hand-edited state has no
        # attempts behind it at all. The stored number is what the rest of the app
        # shows, so the curve must land on it; otherwise the join would render a
        # step the learner never earned.
        points.append(ProjectionPoint(day_offset=0, mastered=mastered_today))
        return points

    # -- projection ----------------------------------------------------------

    def _projection(self, seen: list[tuple], now: datetime) -> list[ProjectionPoint]:
        """When the mastered count moves, day by day.

        Each atom crosses on **its own due date**, and only if it is already in
        the ALMOST band — close enough that one successful review carries it over.
        Atoms further down need several reviews whose dates cannot be known yet,
        so projecting them would promise a date the learner cannot hit. This is
        deliberately a floor: it under-promises rather than over-promises.
        """
        already = sum(1 for _atom, state in seen if is_mastered(state.stability))
        crossings: list[int] = []
        for _atom, state in seen:
            if is_mastered(state.stability):
                continue
            if state.stability < ALMOST_STABILITY_DAYS or state.due is None:
                continue
            offset = (to_aware_utc(datetime.fromisoformat(state.due)) - now).days
            crossings.append(max(offset, 0))

        points = []
        for day in range(PROJECTION_DAYS + 1):
            points.append(
                ProjectionPoint(
                    day_offset=day,
                    mastered=already + sum(1 for c in crossings if c <= day),
                )
            )
        return points

    # -- per-atom ------------------------------------------------------------

    def _rows(self, atoms: list, seen: list[tuple], now: datetime) -> list[AtomRow]:
        """Every atom, reviewed or not, in ladder order within each topic."""
        states = {atom.id: state for atom, state in seen}
        rows = []
        for atom in atoms:
            state = states.get(atom.id)
            if state is None:
                rows.append(
                    AtomRow(
                        atom_id=atom.id,
                        rule=atom.rule,
                        category=atom.category,
                        stability=0.0,
                        progress=0.0,
                        mastered=False,
                        days_until_due=0.0,
                        reviewed=False,
                    )
                )
            else:
                rows.append(self._row(atom, state, now))
        return rows

    def _row(self, atom, state: MemoryState, now: datetime) -> AtomRow:
        return AtomRow(
            atom_id=atom.id,
            rule=atom.rule,
            category=atom.category,
            stability=state.stability,
            progress=self._progress(state.stability),
            mastered=is_mastered(state.stability),
            days_until_due=self._days_until_due(state, now),
        )

    @staticmethod
    def _progress(stability: float) -> float:
        """Share of the way to mastery, on a LOG scale.

        FSRS stability grows multiplicatively — each successful review multiplies
        it — so a linear bar lies about the remaining work: 2 → 21 days takes
        several reviews but renders as "10% done", while 19.9 → 21 takes one and
        renders as nearly full. Log scaling makes equal bar-width mean equal
        remaining effort, which is the only reading a progress bar can honestly
        support here.
        """
        if stability >= MATURE_STABILITY_DAYS:
            return 1.0
        if stability <= 0:
            return 0.0
        return min(math.log1p(stability) / math.log1p(MATURE_STABILITY_DAYS), 1.0)

    @staticmethod
    def _days_until_due(state: MemoryState, now: datetime) -> float:
        if state.due is None:
            return 0.0
        due = to_aware_utc(datetime.fromisoformat(state.due))
        return round((due - now).total_seconds() / 86400, 2)

    # -- categories ----------------------------------------------------------

    @staticmethod
    def _categories(seen: list[tuple], atoms: list) -> list[CategoryCell]:
        """Mastered, reviewed and total per category — the three nested counts.

        EVERY category appears, including ones with nothing reviewed. Reporting
        only touched categories hid whole areas of the curriculum: a topic the
        learner had never opened was indistinguishable from one that did not
        exist. With ``total`` as the denominator such a row reads "0 of N
        started", which is coverage rather than a false weakness signal.
        """
        total: dict[str, int] = {}
        for atom in atoms:
            total[atom.category] = total.get(atom.category, 0) + 1

        reviewed: dict[str, int] = {}
        mastered: dict[str, int] = {}
        for atom, state in seen:
            reviewed[atom.category] = reviewed.get(atom.category, 0) + 1
            if is_mastered(state.stability):
                mastered[atom.category] = mastered.get(atom.category, 0) + 1

        return [
            CategoryCell(
                category=category,
                reviewed=reviewed.get(category, 0),
                mastered=mastered.get(category, 0),
                total=count,
            )
            # Largest topic first, so the biggest remaining body of work leads.
            for category, count in sorted(total.items(), key=lambda kv: (-kv[1], kv[0]))
        ]
