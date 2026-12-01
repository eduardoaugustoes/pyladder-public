"""Undo an atom's last attempt: remove the attempt AND the review it caused.

Deleting the attempt row alone is not an undo. ``attempts`` is the log, but the
schedule lives in ``memory_state``, which each review overwrites and nothing
derives from the log. Measured on 2026-09-27: with A249's slip deleted, its
schedule still said stability 1.91, due in ten minutes.

The schedule is rebuilt by replaying what remains. FSRS is a pure function of
``(state, grade, when)`` — the same fact ``stability.StabilityBuilder._history``
stands on — and a reset starts the atom from nothing, so the attempts after the
atom's last reset are enough. Measured before this was written: that replay
matched the stored stability and difficulty for 505 of 505 live atoms. The
grade mapping is the app's (``TypingSession.passRating``/``lapseRating``):
pass → GOOD, fail → AGAIN.

Everything happens in one transaction, and the removed row is copied to
``undone_attempts`` first, so an undo is recorded rather than silent.
"""

from __future__ import annotations

import json
from datetime import datetime
from typing import Any

from pyladder_sidecar.exercise_db import ExerciseDB, MemoryState
from pyladder_sidecar.scheduler import Grade, Scheduler
from pyladder_sidecar.timeutil import to_aware_utc


class NothingToUndo(ValueError):
    """No attempt that still counts. A ``ValueError`` so the server returns it
    as a typed error, the way ``_reset_briefing`` reports an unknown concept."""


def _when(ts: str) -> datetime:
    return to_aware_utc(datetime.fromisoformat(ts))


def undo_last_attempt(
    db: ExerciseDB, scheduler: Scheduler, atom_id: int, now: datetime, *, apply: bool = True
) -> dict[str, Any]:
    """Delete ``atom_id``'s newest attempt and rebuild its schedule without it.

    ``apply=False`` computes the same result and writes nothing, so a caller
    can show what would change before changing it.
    """
    connection = db.connection
    cursor = connection.execute(
        "SELECT * FROM attempts WHERE atom_id = ? ORDER BY ts DESC LIMIT 1", (atom_id,)
    )
    columns = [c[0] for c in cursor.description]
    found = cursor.fetchone()
    if found is None:
        raise NothingToUndo(f"A{atom_id} has no attempt to undo")
    last = dict(zip(columns, found))

    reset = connection.execute(
        "SELECT MAX(ts) FROM reset_events WHERE atom_id = ?", (atom_id,)
    ).fetchone()[0]
    since = _when(reset) if reset else None
    # An attempt from before the last reset already stopped counting: the reset
    # cleared the schedule it built. Undoing it would change nothing, and a
    # no-op that reports success is worse than a refusal.
    if since is not None and _when(last["ts"]) <= since:
        raise NothingToUndo(
            f"A{atom_id}'s last attempt is from before its reset on {reset}; nothing to undo"
        )

    remaining = [
        (ts, bool(passed))
        for ts, passed in connection.execute(
            "SELECT ts, passed FROM attempts WHERE atom_id = ? AND attempt_id != ? ORDER BY ts",
            (atom_id, last["attempt_id"]),
        )
        if since is None or _when(ts) > since
    ]
    state: MemoryState | None = None
    for ts, passed in remaining:
        current = state or MemoryState(
            atom_id=atom_id, stability=None, difficulty=None, last_review=None, due=None
        )
        grade = Grade.GOOD if passed else Grade.AGAIN
        state = scheduler.review(current, grade, review_datetime=_when(ts)).memory_state

    if apply:
        _write(connection, atom_id, last, state, now)
    return {
        "atom_id": atom_id,
        "undone_ts": last["ts"],
        "passed": bool(last["passed"]),
        "attempts_left": len(remaining),
        "stability": state.stability if state else None,
        "difficulty": state.difficulty if state else None,
        "due": state.due if state else None,
    }


def _write(connection, atom_id: int, last: dict[str, Any], state: MemoryState | None, now: datetime) -> None:
    """One transaction: log the attempt, delete it, store the rebuilt schedule."""
    with connection:
        connection.execute(
            "INSERT INTO undone_attempts (atom_id, attempt_ts, undone_at, attempt_json) "
            "VALUES (?, ?, ?, ?)",
            (atom_id, last["ts"], now.isoformat(), json.dumps(last)),
        )
        connection.execute("DELETE FROM attempts WHERE attempt_id = ?", (last["attempt_id"],))
        connection.execute(
            "UPDATE memory_state SET stability = ?, difficulty = ?, last_review = ?, due = ? "
            "WHERE atom_id = ?",
            (
                state.stability if state else None,
                state.difficulty if state else None,
                state.last_review if state else None,
                state.due if state else None,
                atom_id,
            ),
        )
