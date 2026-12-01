"""Attempts table + record_attempt — the durable, migration-surviving history
that makes every attempt (and its bad characters) inspectable."""

import tempfile
from pathlib import Path

import pytest

from pyladder_sidecar.exercise_db import ExerciseDB


@pytest.fixture
def db(tmp_path):
    database = ExerciseDB(tmp_path / "t.sqlite3")
    database.migrate()
    yield database
    database.close()


def _attempt(**over):
    base = {
        "attempt_id": "a1", "atom_id": 1, "ts": "2026-07-08T20:00:00",
        "final_source": "check = n != 10", "bindings": {"name": "check"},
        "grade_verdict": {"passed": True, "shape_matched": True},
        "passed": True, "wpm": 30.0, "corrections": 0, "pauses": 0, "seconds": 5.0,
    }
    base.update(over)
    return base


class DescribeAttempts:
    def it_records_and_lists_an_attempt(self, db):
        db.record_attempt(_attempt())
        rows = db.list_attempts()
        assert len(rows) == 1
        assert rows[0]["final_source"] == "check = n != 10"
        assert rows[0]["passed"] is True
        assert rows[0]["bindings"] == {"name": "check"}

    def it_preserves_a_bad_char_verdict(self, db):
        db.record_attempt(_attempt(
            final_source="check = “x”", passed=False,
            grade_verdict={"passed": False, "parse_error":
                           {"kind": "SyntaxError", "msg": "invalid character '“' (U+201C)", "offset": 9}},
        ))
        v = db.list_attempts()[0]["grade_verdict"]
        assert v["parse_error"]["kind"] == "SyntaxError"
        assert "U+201C" in v["parse_error"]["msg"]

    def it_survives_a_migration_reseed(self, db):
        # The atoms/memory_state tables are dropped+reseeded on a version bump;
        # attempts must NOT be — they are user history, not derived data.
        db.record_attempt(_attempt())
        db.connection.execute("PRAGMA user_version = 0")
        db.connection.commit()
        db.migrate()  # drops+reseeds the ladder
        assert len(db.list_attempts()) == 1, "attempt lost on reseed"

    def it_filters_by_atom(self, db):
        db.record_attempt(_attempt(attempt_id="a1", atom_id=1))
        db.record_attempt(_attempt(attempt_id="a2", atom_id=2))
        assert len(db.list_attempts(atom_id=1)) == 1
