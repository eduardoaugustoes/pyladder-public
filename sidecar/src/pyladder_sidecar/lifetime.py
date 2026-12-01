"""All-time and per-atom statistics — the durable, cross-session read-model.

The Progress screen's header answers *"am I being consistent, and how far have I
come?"* — the macro questions the per-session meters (which reset every launch)
could never answer. This module projects the durable ``attempts`` log and the
FSRS memory states into two read-models:

* :class:`LifetimeStats` — the header: a daily-practice **streak** (with a
  research-grounded freeze budget), the count of **mastered** atoms, and the
  **all-time best WPM**. These survive relaunch because they are derived from the
  database, not from in-memory session counters.
* :class:`AtomStats` — one atom's track record: reps, pass rate, best WPM,
  lapses, and the one legible memory signal — **days until (or overdue since) its
  next review**. Shown on the atom itself, it answers "how do I stand on *this*?"

The streak-freeze rule is a deliberate hybrid (see :meth:`_freeze_budget`): a flat
base everyone gets from day one, plus a bonus earned by accumulating *mature*
atoms. The science is real — past ~21 days of stability the forgetting curve is
so flat that a missed day costs a fraction of a percent of recall — so durable
knowledge genuinely can afford skipped days. But the flat base is what keeps the
rule legible and fair to the beginner, who needs the habit most and whose memory
has earned no bonus yet.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta

from pyladder_sidecar.exercise_db import ExerciseDB
from pyladder_sidecar.mastery import is_mastered
from pyladder_sidecar.scheduler import Scheduler
from pyladder_sidecar.timeutil import to_aware_utc

# The streak-freeze hybrid. FLAT_BASE is the floor everyone gets from day one —
# legible ("you always get a skip a week") and fair to the beginner. The bonus
# adds one freeze per MATURE_ATOMS_PER_FREEZE mastered atoms, capped, honoring
# that durable knowledge can afford missed days. See module docstring.
FLAT_BASE_FREEZES = 1
MATURE_ATOMS_PER_FREEZE = 40
MAX_FREEZE_BONUS = 3


@dataclass(frozen=True)
class LifetimeStats:
    """The all-time header read-model — persisted, cross-session progress."""

    streak_days: int          # current consecutive-day streak (freezes applied)
    longest_streak_days: int  # best streak ever reached
    freeze_budget: int        # skip-days the learner earns in total
    freezes_left: int         # of that budget, how many the CURRENT run has not spent
    frozen_days: tuple[str, ...]  # ISO days the current run bridged, newest first
    active_today: bool        # has the learner practised today (streak already safe)?
    mastered: int             # atoms at mature stability — the "collection" count
    total_atoms: int
    best_wpm: float | None    # all-time fastest passing run
    total_attempts: int


@dataclass(frozen=True)
class AtomStats:
    """One atom's durable track record — the per-atom history card."""

    atom_id: int
    reps: int
    passes: int
    lapses: int
    best_wpm: float | None
    reviewed: bool                 # attempted and graded at least once
    days_until_due: float | None   # +N = review in N days; −N = overdue by N; None = new


class LifetimeStatsBuilder:
    """Projects the attempts log + memory states into the all-time and per-atom
    read-models. Pure over the database — advances no state.
    """

    def __init__(self, exercise_db: ExerciseDB, scheduler: Scheduler) -> None:
        self.exercise_db = exercise_db
        self.scheduler = scheduler

    def lifetime(self, now: datetime) -> LifetimeStats:
        atoms = self.exercise_db.list_atoms()
        mastered = 0
        for atom in atoms:
            state = self.exercise_db.get_memory_state(atom.id)
            if state and is_mastered(state.stability):
                mastered += 1

        days = self._active_days()
        budget = self._freeze_budget(mastered)
        current, longest, freezes_left, bridged = self._streaks(
            days, now.date(), budget
        )

        return LifetimeStats(
            streak_days=current,
            longest_streak_days=longest,
            freeze_budget=budget,
            freezes_left=freezes_left,
            frozen_days=tuple(d.isoformat() for d in bridged),
            active_today=now.date() in days,
            mastered=mastered,
            total_atoms=len(atoms),
            best_wpm=self.exercise_db.best_wpm(),
            total_attempts=self.exercise_db.total_attempts(),
        )

    def atom(self, atom_id: int, now: datetime) -> AtomStats:
        rollup = self.exercise_db.atom_attempt_rollup(atom_id)
        state = self.exercise_db.get_memory_state(atom_id)
        reviewed = bool(state and state.last_review is not None)
        days_until_due = self._days_until_due(state, now) if reviewed else None
        return AtomStats(
            atom_id=atom_id,
            reps=rollup.reps,
            passes=rollup.passes,
            lapses=rollup.lapses,
            best_wpm=rollup.best_wpm,
            reviewed=reviewed,
            days_until_due=days_until_due,
        )

    # -- streak & freeze -----------------------------------------------------

    def _active_days(self) -> set[date]:
        """The set of calendar days on which at least one attempt was recorded —
        the "≥1 practice = a day counts" threshold (mirrors Duolingo's one-action
        rule; never gated on a WPM or count target, which would breed anxiety)."""
        return {
            date.fromisoformat(day)
            for (day, _attempts, _passed) in self.exercise_db.attempts_by_day()
        }

    @staticmethod
    def _freeze_budget(mastered: int) -> int:
        """Skip-days the learner can currently afford — the hybrid rule.

        A flat base from day one, plus one freeze per block of mastered atoms,
        capped. Durable knowledge earns grace; the beginner is never left with
        none.
        """
        bonus = min(mastered // MATURE_ATOMS_PER_FREEZE, MAX_FREEZE_BONUS)
        return FLAT_BASE_FREEZES + bonus

    @staticmethod
    def _streaks(
        active_days: set[date], today: date, freeze_budget: int
    ) -> tuple[int, int, int, list[date]]:
        """Current and longest consecutive-day streaks, allowing up to
        ``freeze_budget`` missed days to be *cumulatively* absorbed within one run.

        Both are folds over the same freeze-spending walk (:meth:`_run_length`), so
        the "a freeze is a consumable that bridges one skipped day" rule lives in
        exactly one place — current and longest can never disagree about what a
        streak is. Days after ``today`` (clock skew, a row logged just before UTC
        midnight) are dropped so a future attempt can neither extend a run nor be
        counted into it.
        """
        practised = sorted(d for d in active_days if d <= today)
        if not practised:
            return 0, 0, freeze_budget, []

        longest = LifetimeStatsBuilder._longest_run(practised, freeze_budget)
        current, freezes_left, bridged = LifetimeStatsBuilder._current_run(
            set(practised), today, freeze_budget
        )
        return current, max(longest, current), freezes_left, bridged

    @staticmethod
    def _current_run(
        practised: set[date], today: date, freeze_budget: int
    ) -> tuple[int, int, list[date]]:
        """The current run as ``(practised_days, freezes_left, bridged_days)``.

        Today, if not yet practised, is *skipped free* — the day isn't over, so an
        untouched today is not a missed day. From the first past day onward, each
        un-practised day spends a freeze; the run ends the moment a missing day has
        no freeze left to cover it.

        The walk already knows which days it bridged and what it had left over, and
        both are what make the streak explainable: a learner looking at a calendar
        full of holes cannot otherwise tell why the number is 6 and not 4. Returning
        them here keeps that answer derived from the same walk that sets the count,
        so the header and the calendar can never disagree about which days were held.
        """
        count = 0
        freezes = freeze_budget
        bridged: list[date] = []
        pending: list[date] = []   # freezes spent since the last practised day
        cursor = today
        while True:
            if cursor in practised:
                count += 1
                # Those pending freezes reached another practised day, so they
                # genuinely bridged the run — bank them.
                bridged.extend(pending)
                pending.clear()
            elif cursor == today:
                pass           # today not yet practised — the day isn't over
            elif freezes > 0:
                freezes -= 1   # spend a freeze to bridge this past skipped day
                pending.append(cursor)
            else:
                break          # unaffordable gap → the run is over
            cursor -= timedelta(days=1)
        # Freezes still pending when the walk ended were spent on empty days
        # BEFORE the oldest practised day. They bridged nothing, so they are not
        # reported as held — otherwise the calendar draws flames on days that
        # precede the learner's first practice — and they are refunded to the
        # remaining budget, which is what the header offers for the days ahead.
        return count, freezes + len(pending), bridged

    @staticmethod
    def _longest_run(practised: list[date], freeze_budget: int) -> int:
        """The longest historical run, spending the freeze budget *cumulatively*
        across the gaps within a run (not once per gap). When a single gap costs
        more than the freezes remaining, the run breaks and a fresh budget starts.
        """
        best = count = 0
        freezes = freeze_budget
        prev: date | None = None
        for day in practised:
            gap = 0 if prev is None else (day - prev).days - 1
            if gap == 0:
                count += 1
            elif gap <= freezes:
                freezes -= gap    # freezes bridge the gap; the run continues
                count += 1
            else:
                count = 1         # gap too wide for the remaining budget → new run
                freezes = freeze_budget
            best = max(best, count)
            prev = day
        return best

    # -- per-atom ------------------------------------------------------------

    @staticmethod
    def _days_until_due(state, now: datetime) -> float | None:
        """Signed days to the atom's next review: positive = still ahead of
        schedule, negative = overdue. The one legible per-atom memory signal
        (Anki leads with interval-in-days, never raw stability/retrievability)."""
        if state is None or state.due is None:
            return None
        due = to_aware_utc(state.due)
        return (due - now).total_seconds() / 86400.0
