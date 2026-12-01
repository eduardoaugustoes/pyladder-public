"""The history of finished exercise runs.

Two properties carry the weight, and both are about *not losing* things.

**A run survives a curriculum reseed.** The table is created outside the
`SCHEMA_VERSION` gate for the reason `apply_sessions` is (`exercise_db.py`), and
that is only true if nobody later moves it inside. A reseed drops and rebuilds
the atoms and their FSRS memory state; a learner's finished sitting is not
derived from the curriculum and must not go with them.

**A second attempt does not overwrite the first.** An exercise is meant to be
sat more than once, and getting faster is the improvement worth seeing. A table
keyed on the exercise alone would silently keep only the latest run, which looks
identical to a learner who never repeated one.
"""

from __future__ import annotations

import pytest

from pyladder_sidecar.exercise_db import ExerciseDB


def a_run(run_id: str, *, exercise_id: str = "word-container", **overrides):
    """One finished run. Defaults are a plausible sitting; tests override the
    one field they are about."""
    run = {
        "run_id": run_id,
        "exercise_id": exercise_id,
        "started_at": "2026-09-21T10:00:00",
        "finished_at": "2026-09-21T10:38:00",
        "seconds": 2280.0,
        "passed": 7,
        "total": 7,
        "report": {},
    }
    run.update(overrides)
    return run


@pytest.fixture
def db(tmp_path):
    database = ExerciseDB(tmp_path / "runs.sqlite3")
    database.migrate()
    return database


class DescribeRecordingARun:
    def it_stores_what_it_was_given(self, db):
        db.record_exercise_run(a_run("r1"))

        (stored,) = db.list_exercise_runs()

        assert stored["run_id"] == "r1"
        assert stored["exercise_id"] == "word-container"
        assert stored["passed"] == 7
        assert stored["seconds"] == 2280.0

    def it_roundtrips_the_report_document(self, db):
        """The report is JSON for the reason the APPLY ledger is: what a run
        records moves whenever the rubric does."""
        report = {"tests": [{"name": "test_solver", "outcome": "passed"}]}
        db.record_exercise_run(a_run("r1", report=report))

        (stored,) = db.list_exercise_runs()

        assert stored["report"] == report

    def it_keeps_both_attempts_at_one_exercise(self, db):
        """Append, not replace. The second sitting being faster is the whole
        thing the learner wants to see."""
        db.record_exercise_run(a_run("r1", started_at="2026-09-21T10:00:00", seconds=2280.0))
        db.record_exercise_run(a_run("r2", started_at="2026-09-21T11:00:00", seconds=1200.0))

        runs = db.list_exercise_runs("word-container")

        assert [run["run_id"] for run in runs] == ["r2", "r1"]
        assert runs[0]["seconds"] < runs[1]["seconds"]


class DescribeListingRuns:
    def it_returns_newest_first(self, db):
        db.record_exercise_run(a_run("old", started_at="2026-09-01T09:00:00"))
        db.record_exercise_run(a_run("new", started_at="2026-09-21T09:00:00"))

        assert [run["run_id"] for run in db.list_exercise_runs()] == ["new", "old"]

    def it_filters_to_one_exercise(self, db):
        db.record_exercise_run(a_run("r1", exercise_id="word-container"))
        db.record_exercise_run(a_run("r2", exercise_id="something-else"))

        runs = db.list_exercise_runs("word-container")

        assert [run["run_id"] for run in runs] == ["r1"]

    def it_is_empty_before_anything_is_sat(self, db):
        assert db.list_exercise_runs() == []


class DescribeDurability:
    def it_survives_migrating_again(self, db):
        """Migration is idempotent, so running it twice must not drop history."""
        db.record_exercise_run(a_run("r1"))

        db.migrate()

        assert len(db.list_exercise_runs()) == 1

    def it_is_created_on_an_install_that_predates_it(self, tmp_path):
        """The property the table's placement outside the SCHEMA_VERSION gate
        exists for.

        ``migrate`` returns early once the version is current, so anything
        created *inside* that gate is never created on a database that is
        already at the current version -- which is every existing install. Those
        learners would hit "no such table" forever.

        A fresh database cannot show this, because its first ``migrate`` runs
        the gated branch and creates the table either way. So this builds the
        real shape: a database at the current version with the table DROPPED,
        which is exactly what an install from before this feature looks like.
        """
        path = tmp_path / "old-install.sqlite3"
        database = ExerciseDB(path)
        database.migrate()
        database.connection.execute("DROP TABLE exercise_runs")
        database.connection.commit()
        database.connection.close()

        reopened = ExerciseDB(path)
        assert reopened.migrate() is False, "expected the version gate to short-circuit"

        reopened.record_exercise_run(a_run("r1"))
        assert [run["run_id"] for run in reopened.list_exercise_runs()] == ["r1"]

    def it_keeps_runs_through_a_curriculum_reseed(self, db):
        """A reseed rebuilds the atoms and drops ``memory_state``
        (``exercise_db.py``: ``_create_schema``). A learner's finished sitting is
        not derived from the curriculum and must not go with them."""
        db.record_exercise_run(a_run("r1"))

        db.connection.execute("PRAGMA user_version = 0")
        db.connection.commit()
        assert db.migrate() is True, "expected the reseed branch to actually run"

        assert [run["run_id"] for run in db.list_exercise_runs()] == ["r1"]
