"""Tests for dropping the UNIQUE constraint on ``atoms.ladder_order``.

``ladder_order`` is presentation only — it decides the order atoms are LISTED
in, and breaks ties between atoms that are already unlocked. Gating is the
``prerequisites`` graph. But the column was declared ``NOT NULL UNIQUE`` over a
near-dense 1..361 sequence, which made inserting an atom mid-ladder require
renumbering every row above it. The importer upserts row by row, so a renumber
passes through a transient state where two rows briefly share a value — valid by
the time the loop ends, rejected by UNIQUE mid-flight. The import aborted.

The migration removes the constraint and keeps a plain index (identical query
plan for ordered reads). It must run OUTSIDE the ``SCHEMA_VERSION`` gate: a
version bump calls ``_create_schema``, which drops ``memory_state`` — the
learner's FSRS progress. And because it rebuilds ``atoms``, foreign keys must be
off for the drop, or ``memory_state``'s ``ON DELETE CASCADE`` takes the progress
with it.
"""

import sqlite3

import pytest

from pyladder_sidecar.exercise_db import ExerciseDB, MemoryState, SCHEMA_VERSION


@pytest.fixture
def exercise_db(tmp_path):
    """A database in the PRE-migration shape.

    A fresh seed already creates the fixed table, so migrating it would be a
    no-op and every assertion here would pass vacuously. These tests must run
    against the shape a real user's database is actually in: `atoms` carrying the
    old `UNIQUE` on `ladder_order`.
    """
    database = ExerciseDB(tmp_path / "exercises.sqlite3")
    database.migrate()
    _revert_to_unique_shape(database)
    yield database
    database.close()


def _revert_to_unique_shape(database):
    """Rebuild `atoms` with the old UNIQUE constraint, preserving its rows."""
    from pyladder_sidecar.exercise_db import ATOM_COLUMNS

    columns = ", ".join(ATOM_COLUMNS)
    database.connection.execute("PRAGMA foreign_keys=OFF")
    with database.connection:
        database._create_atoms_table("atoms_old", unique_ladder_order=True)
        database.connection.execute(
            f"INSERT INTO atoms_old ({columns}) SELECT {columns} FROM atoms"
        )
        database.connection.execute("DROP TABLE atoms")
        database.connection.execute("ALTER TABLE atoms_old RENAME TO atoms")
    assert "UNIQUE" in _atoms_ddl(database.connection).split("ladder_order")[-1][:40]


def _atoms_ddl(connection) -> str:
    row = connection.execute(
        "SELECT sql FROM sqlite_master WHERE type='table' AND name='atoms'"
    ).fetchone()
    return row[0] if row else ""


def _give_progress(exercise_db, count):
    """Put real FSRS state on `count` atoms — the rows a bad migration destroys."""
    ids = [atom.id for atom in exercise_db.list_atoms()[:count]]
    for atom_id in ids:
        exercise_db.save_memory_state(
            MemoryState(
                atom_id=atom_id,
                stability=12.5,
                difficulty=5.0,
                last_review="2026-07-01T00:00:00+00:00",
                due="2026-07-20T00:00:00+00:00",
            )
        )
    return ids


class DescribeTheMigration:
    def it_removes_the_unique_constraint_from_ladder_order(self, exercise_db):
        assert "UNIQUE" in _atoms_ddl(exercise_db.connection)

        exercise_db.ensure_ladder_order_unindexed()

        ddl = _atoms_ddl(exercise_db.connection)
        assert "ladder_order     INTEGER NOT NULL UNIQUE" not in ddl
        assert "ladder_order" in ddl

    def it_keeps_an_index_so_ordered_reads_stay_a_covering_scan(self, exercise_db):
        exercise_db.ensure_ladder_order_unindexed()

        plan = exercise_db.connection.execute(
            "EXPLAIN QUERY PLAN SELECT ladder_order FROM atoms ORDER BY ladder_order"
        ).fetchall()

        # No "USE TEMP B-TREE FOR ORDER BY" — the index still satisfies the sort.
        assert not any("TEMP B-TREE" in str(row) for row in plan), plan

    def it_preserves_every_atom(self, exercise_db):
        before = {a.id: a.rule for a in exercise_db.list_atoms()}

        exercise_db.ensure_ladder_order_unindexed()

        assert {a.id: a.rule for a in exercise_db.list_atoms()} == before

    def it_preserves_fsrs_progress_through_the_table_rebuild(self, exercise_db):
        # The whole point. Rebuilding `atoms` means dropping it, and
        # memory_state.atom_id CASCADEs on delete — with foreign keys enabled
        # that drop silently takes every row of the learner's progress.
        ids = _give_progress(exercise_db, 5)

        exercise_db.ensure_ladder_order_unindexed()

        for atom_id in ids:
            state = exercise_db.get_memory_state(atom_id)
            assert state is not None, f"lost memory_state for atom {atom_id}"
            assert state.stability == 12.5
            assert state.last_review == "2026-07-01T00:00:00+00:00"

    def it_survives_the_rebuild_with_foreign_keys_enabled(self, exercise_db):
        # A caller may have FKs on. The migration must turn them off itself
        # rather than trusting the ambient setting.
        exercise_db.connection.execute("PRAGMA foreign_keys=ON")
        ids = _give_progress(exercise_db, 3)

        exercise_db.ensure_ladder_order_unindexed()

        assert all(exercise_db.get_memory_state(i) is not None for i in ids)

    def it_leaves_every_other_table_untouched(self, exercise_db):
        exercise_db.record_attempt(
            {
                "attempt_id": "keep-me",
                "atom_id": exercise_db.list_atoms()[0].id,
                "ts": "2026-07-01T00:00:00",
                "final_source": "x = 1",
                "passed": True,
            }
        )

        exercise_db.ensure_ladder_order_unindexed()

        assert exercise_db.total_attempts() == 1

    def it_does_not_bump_the_schema_version(self, exercise_db):
        # A bump would route the next migrate() through _create_schema, which
        # drops memory_state. This migration must stay outside that gate.
        exercise_db.ensure_ladder_order_unindexed()

        assert exercise_db.schema_version() == SCHEMA_VERSION

    def it_is_idempotent(self, exercise_db):
        exercise_db.ensure_ladder_order_unindexed()
        ddl_once = _atoms_ddl(exercise_db.connection)

        exercise_db.ensure_ladder_order_unindexed()

        assert _atoms_ddl(exercise_db.connection) == ddl_once

    def it_runs_automatically_on_migrate_for_an_existing_database(self, tmp_path):
        # The real upgrade path: a user's DB is in the old shape, and simply
        # launching the app must fix it without them running anything.
        path = tmp_path / "exercises.sqlite3"
        first = ExerciseDB(path)
        first.migrate()
        _revert_to_unique_shape(first)
        first.close()

        reopened = ExerciseDB(path)
        reopened.migrate()
        try:
            tail = _atoms_ddl(reopened.connection).split("ladder_order")[-1][:40]
            assert "UNIQUE" not in tail
        finally:
            reopened.close()


class DescribeWhatTheConstraintWasBlocking:
    def it_accepts_a_renumber_that_transiently_duplicates_an_order(self, exercise_db):
        # The exact shape that aborted the import: shift a block up by one, row
        # by row, ascending. Row N takes row N+1's value before N+1 has moved.
        exercise_db.ensure_ladder_order_unindexed()
        rows = exercise_db.connection.execute(
            "SELECT id, ladder_order FROM atoms ORDER BY ladder_order LIMIT 5"
        ).fetchall()

        for atom_id, order in rows:
            exercise_db.connection.execute(
                "UPDATE atoms SET ladder_order = ? WHERE id = ?", (order + 1, atom_id)
            )
        exercise_db.connection.commit()

        shifted = exercise_db.connection.execute(
            "SELECT ladder_order FROM atoms ORDER BY ladder_order LIMIT 5"
        ).fetchall()
        assert [r[0] for r in shifted] == [o + 1 for _, o in rows]

    def it_still_rejects_a_null_order(self, exercise_db):
        # NOT NULL is kept: an atom with no rung has no place in the listing.
        exercise_db.ensure_ladder_order_unindexed()
        atom_id = exercise_db.list_atoms()[0].id

        with pytest.raises(sqlite3.IntegrityError):
            exercise_db.connection.execute(
                "UPDATE atoms SET ladder_order = NULL WHERE id = ?", (atom_id,)
            )
