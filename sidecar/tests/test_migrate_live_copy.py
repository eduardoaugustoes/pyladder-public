"""`migrate()` on a copy of the real DB keeps every row of learner history (C7),
and marks it as a Python DB (C3).

Fresh fixtures hide migration bugs: an empty DB has no history to lose. This test
copies the live DB through the backup API, from a read-only source, and migrates
the copy. The live file is only ever read.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path
from urllib.parse import quote

import pytest

from pyladder_sidecar.exercise_db import ExerciseDB

LIVE = Path(__file__).resolve().parents[2] / "sidecar" / "pyladder-exercises.sqlite3"
HISTORY_TABLES = (
    "atoms",
    "memory_state",
    "attempts",
    "card_memory_state",
    "card_reviews",
    "typing_drills",
    "concept_events",
    "apply_sessions",
)

pytestmark = pytest.mark.skipif(not LIVE.is_file(), reason="no live DB on this machine")


def counts(connection: sqlite3.Connection) -> dict[str, int]:
    return {
        table: int(connection.execute(f'SELECT COUNT(*) FROM "{table}"').fetchone()[0])
        for table in HISTORY_TABLES
    }


def test_migrate_keeps_every_history_row(tmp_path):
    copy = tmp_path / "live-copy.sqlite3"
    source = sqlite3.connect(f"file:{quote(str(LIVE))}?mode=ro", uri=True)
    target = sqlite3.connect(copy)
    try:
        source.backup(target)
        before = counts(target)
    finally:
        target.close()
        source.close()

    database = ExerciseDB(copy)
    try:
        database.migrate()
        after = counts(database.connection)
        language = database.language()
    finally:
        database.close()

    assert after == before
    assert before["memory_state"] > 0
    assert language == "python"
