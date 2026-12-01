"""`atomctl snapshot` copies through the backup API and proves the copy is complete (C5).

A plain file copy misses rows that still sit in the WAL. These fixtures keep a
writer open with checkpointing off, so the newest rows exist only in the WAL.
"""

from __future__ import annotations

import importlib.util
import sqlite3
from collections.abc import Iterator
from pathlib import Path

import pytest

from pyladder_sidecar.exercise_db import ExerciseDB

REPO = Path(__file__).resolve().parents[2]
_spec = importlib.util.spec_from_file_location("atomctl", REPO / "sidecar" / "tools" / "atomctl.py")
assert _spec is not None and _spec.loader is not None
atomctl = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(atomctl)


def count(path: Path, table: str) -> int:
    connection = sqlite3.connect(path)
    try:
        return int(connection.execute(f'SELECT COUNT(*) FROM "{table}"').fetchone()[0])
    finally:
        connection.close()


@pytest.fixture
def wal_pending(tmp_path: Path) -> Iterator[Path]:
    """A DB whose three rows live only in an uncheckpointed WAL."""
    path = tmp_path / "source.sqlite3"
    writer = sqlite3.connect(path)
    writer.execute("PRAGMA journal_mode = WAL")
    writer.execute("CREATE TABLE notes (id INTEGER PRIMARY KEY)")
    writer.commit()
    writer.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    writer.execute("PRAGMA wal_autocheckpoint = 0")
    writer.executemany("INSERT INTO notes (id) VALUES (?)", [(1,), (2,), (3,)])
    writer.commit()
    yield path
    writer.close()


class DescribeBackupDatabase:
    def test_copies_rows_still_in_the_wal(self, wal_pending, tmp_path):
        target = tmp_path / "copy.sqlite3"
        counts = atomctl.backup_database(wal_pending, target)
        assert counts == {"notes": 3}
        assert count(target, "notes") == 3

    def test_never_writes_to_the_source(self, wal_pending, tmp_path):
        before = wal_pending.read_bytes()
        atomctl.backup_database(wal_pending, tmp_path / "copy.sqlite3")
        assert wal_pending.read_bytes() == before


class DescribeSnapshotCommand:
    def test_snapshots_a_migrated_db_and_verifies_it(self, tmp_path, monkeypatch, capsys):
        source = tmp_path / "live.sqlite3"
        database = ExerciseDB(source)
        database.migrate()
        database.close()
        monkeypatch.setattr(atomctl, "DB", source)
        monkeypatch.setattr(atomctl, "SNAP_ROOT", tmp_path / "snapshots")
        monkeypatch.setattr(atomctl, "ATOMS_JSON", tmp_path / "absent.json")

        assert atomctl.main(["snapshot"]) == 0

        out = capsys.readouterr().out
        assert "row counts match the source" in out
        (snapshot,) = (tmp_path / "snapshots").glob("*/pyladder-exercises.sqlite3")
        assert count(snapshot, "atoms") == count(source, "atoms")
