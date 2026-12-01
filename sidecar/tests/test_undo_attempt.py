"""Undoing an atom's last attempt: the attempt goes, and so does its review.

The two are stored apart. ``attempts`` is the log; ``memory_state`` is the
current schedule, written by each review and never derived from the log. So
deleting the attempt alone leaves the schedule the slip produced — measured on
the live database on 2026-09-27 (A249: stability stayed 1.91, due in 10
minutes, with the attempt gone).

The schedule is rebuilt by REPLAY instead: FSRS is a pure function of
``(state, grade, when)``, so the attempts left after the atom's last reset give
back the state before the undone one. Measured against the live database first:
the replay matched the stored stability and difficulty for 505 of 505 atoms.
"""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from pyladder_sidecar.exercise_db import ExerciseDB
from pyladder_sidecar.scheduler import Grade, Scheduler
from pyladder_sidecar.server import Server
from pyladder_sidecar.undo import NothingToUndo, undo_last_attempt

ATOM = 2
T1 = datetime(2026, 9, 1, 10, 0, tzinfo=UTC)
T2 = datetime(2026, 9, 5, 10, 0, tzinfo=UTC)
T3 = datetime(2026, 9, 9, 10, 0, tzinfo=UTC)
LATER = datetime(2026, 9, 27, 10, 0, tzinfo=UTC)


@pytest.fixture
def database(tmp_path):
    db = ExerciseDB(tmp_path / "undo.sqlite3")
    db.migrate()
    yield db
    db.close()


def attempt(db: ExerciseDB, when: datetime, passed: bool) -> None:
    """One attempt as the app makes it: a review, then the logged attempt."""
    state = db.get_memory_state(ATOM)
    grade = Grade.GOOD if passed else Grade.AGAIN
    db.save_memory_state(Scheduler().review(state, grade, review_datetime=when).memory_state)
    db.record_attempt(
        {
            "attempt_id": f"{ATOM}-{when.isoformat()}",
            "atom_id": ATOM,
            "ts": when.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "final_source": "def two_sums(nums, target): ..." if not passed else "# ok",
            "bindings": {},
            "grade_verdict": {"passed": passed, "reason": ""},
            "passed": passed,
        }
    )


def schedule(db: ExerciseDB) -> tuple:
    state = db.get_memory_state(ATOM)
    return (state.stability, state.difficulty, state.last_review, state.due) if state else None


class DescribeUndoingTheLastAttempt:
    def it_puts_the_schedule_back_to_before_the_attempt(self, database):
        attempt(database, T1, passed=True)
        attempt(database, T2, passed=True)
        before = schedule(database)
        attempt(database, T3, passed=False)

        undo_last_attempt(database, Scheduler(), ATOM, now=LATER)

        assert schedule(database) == before
        assert len(database.list_attempts(atom_id=ATOM)) == 2

    def it_returns_the_atom_to_new_when_its_only_attempt_is_undone(self, database):
        attempt(database, T1, passed=False)

        undo_last_attempt(database, Scheduler(), ATOM, now=LATER)

        assert database.get_memory_state(ATOM).stability is None
        assert database.list_attempts(atom_id=ATOM) == []

    def it_keeps_the_undone_attempt_in_a_log(self, database):
        """An undo is a change to history, so it is recorded, not silent."""
        attempt(database, T1, passed=True)
        attempt(database, T2, passed=False)

        undo_last_attempt(database, Scheduler(), ATOM, now=LATER)

        (row,) = database.connection.execute(
            "SELECT atom_id, attempt_ts, undone_at, attempt_json FROM undone_attempts"
        ).fetchall()
        assert row[0] == ATOM
        assert row[1] == "2026-09-05T10:00:00Z"
        assert row[2] == LATER.isoformat()
        assert "two_sums" in row[3]

    def it_reports_what_it_undid_and_the_new_schedule(self, database):
        attempt(database, T1, passed=True)
        attempt(database, T2, passed=False)

        result = undo_last_attempt(database, Scheduler(), ATOM, now=LATER)

        assert result["undone_ts"] == "2026-09-05T10:00:00Z"
        assert result["passed"] is False
        assert result["attempts_left"] == 1
        assert result["stability"] == schedule(database)[0]


class DescribeADryRun:
    def it_reports_the_same_result_and_writes_nothing(self, database):
        attempt(database, T1, passed=True)
        attempt(database, T2, passed=False)
        before = schedule(database)

        preview = undo_last_attempt(database, Scheduler(), ATOM, now=LATER, apply=False)

        assert schedule(database) == before
        assert len(database.list_attempts(atom_id=ATOM)) == 2
        assert database.connection.execute("SELECT COUNT(*) FROM undone_attempts").fetchone()[0] == 0
        assert preview == undo_last_attempt(database, Scheduler(), ATOM, now=LATER)


class DescribeRefusing:
    def it_refuses_an_atom_with_no_attempt(self, database):
        with pytest.raises(NothingToUndo):
            undo_last_attempt(database, Scheduler(), ATOM, now=LATER)

    def it_refuses_to_reach_back_past_a_reset(self, database):
        """The attempt before a reset already stopped counting; undoing it
        would change nothing, and a silent no-op reads as a success."""
        attempt(database, T1, passed=False)
        database.reset_memory_state(ATOM, ts=T2.isoformat())

        with pytest.raises(NothingToUndo):
            undo_last_attempt(database, Scheduler(), ATOM, now=LATER)
        assert len(database.list_attempts(atom_id=ATOM)) == 1


class DescribeResets:
    def it_replays_only_the_attempts_after_the_last_reset(self, database):
        attempt(database, T1, passed=False)
        database.reset_memory_state(ATOM, ts=(T1.replace(hour=12)).isoformat())
        attempt(database, T2, passed=True)
        before = schedule(database)
        attempt(database, T3, passed=False)

        undo_last_attempt(database, Scheduler(), ATOM, now=LATER)

        assert schedule(database) == before


class DescribeTheLogTable:
    def it_is_created_on_an_install_that_predates_it(self, tmp_path):
        """The shape of a real install, not a fresh file: at the current version
        the gate short-circuits, so only an ungated helper can add the table."""
        db = ExerciseDB(tmp_path / "old.sqlite3")
        db.migrate()
        db.connection.execute("DROP TABLE undone_attempts")
        db.connection.commit()

        assert db.migrate() is False
        tables = {r[0] for r in db.connection.execute("SELECT name FROM sqlite_master")}
        assert "undone_attempts" in tables
        db.close()


class DescribeTheWire:
    def it_is_reachable_through_the_server(self, database):
        attempt(database, T1, passed=True)
        attempt(database, T2, passed=False)
        server = Server(database)

        response = server.handle(
            {
                "id": "u1",
                "method": "undo_last_attempt",
                "params": {"atom_id": ATOM, "now": LATER.isoformat()},
            }
        )

        assert response["ok"], response
        assert response["result"]["attempts_left"] == 1

    def it_says_so_when_there_is_nothing_to_undo(self, database):
        response = Server(database).handle(
            {
                "id": "u1",
                "method": "undo_last_attempt",
                "params": {"atom_id": ATOM, "now": LATER.isoformat()},
            }
        )

        assert not response["ok"]
        assert "no attempt" in response["error"]["message"]
