import json
import tempfile

from pyladder_sidecar.exercise_db import (
    ExerciseDB,
    SCHEMA_VERSION,
    _find_curriculum_path,
)
from pyladder_sidecar.psl.store import PslStore


def _fresh_db():
    db = ExerciseDB(tempfile.mktemp(suffix=".sqlite3"))
    db.migrate()
    return db


def _curriculum_atom_count() -> int:
    """How many atoms the curriculum file defines — the number a fresh rebuild
    must seed. Read from the same source the seeder uses, so authoring an atom
    never silently breaks the drift-trap regression."""
    data = json.loads(_find_curriculum_path().read_text())
    return len(data["atoms"] if isinstance(data, dict) else data)


class DescribeTypingDrillsTable:
    def it_creates_the_table_without_bumping_schema_version(self):
        db = _fresh_db()
        tables = {
            r[0]
            for r in db.connection.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            )
        }
        assert "typing_drills" in tables
        assert db.schema_version() == SCHEMA_VERSION

    def it_records_and_reads_back_a_drill(self):
        store = PslStore(_fresh_db().connection)
        store.record_drill(
            {
                "drill_id": "d1",
                "ts": "2026-07-26T00:00:00",
                "symbol": ".",
                "target": ".",
                "adjusted_wpm": 40.0,
                "net_accuracy": 0.98,
                "consistency_cov": 0.1,
                "post_error_slowing_ms": 12.0,
                "passed_gate": 1,
            }
        )
        rows = store.history(symbol=".")
        assert len(rows) == 1 and rows[0]["adjusted_wpm"] == 40.0

    def it_round_trips_the_keystroke_stream_with_offsets_intact(self):
        # Offsets are seconds from the FIRST stroke, so differencing consecutive
        # pairs recovers where the learner hesitated mid-row — the 1.24s gap here
        # sits between the 2nd and 3rd key, not at the start or the end.
        store = PslStore(_fresh_db().connection)
        stream = [[0.0, ":"], [0.18, "-"], [1.42, ":"], [1.60, "<bs>"]]
        store.record_drill(
            {
                "drill_id": "d-ks",
                "ts": "2026-07-27T00:00:00",
                "symbol": ":",
                "target": ":-:",
                "passed_gate": 0,
                "keystrokes": stream,
            }
        )
        recorded = store.history(symbol=":")[0]["keystrokes"]
        assert recorded == stream
        gaps = [
            round((b[0] - a[0]) * 1000)
            for a, b in zip(recorded, recorded[1:])
        ]
        assert gaps == [180, 1240, 180]

    def it_distinguishes_an_unrecorded_stream_from_an_empty_one(self):
        # A drill predating keystroke logging must read back as None, never [] —
        # an empty list would claim a run with zero keystrokes, i.e. flawless.
        store = PslStore(_fresh_db().connection)
        store.record_drill(
            {
                "drill_id": "d-old",
                "ts": "2026-07-27T00:00:00",
                "symbol": "/",
                "target": "/",
                "passed_gate": 1,
            }
        )
        assert store.history(symbol="/")[0]["keystrokes"] is None

    def it_keeps_the_typing_table_and_all_atoms_on_a_fresh_rebuild(self):
        # Drift-trap regression: a fresh migrate() must create typing_drills AND
        # still seed the full curriculum — the typing table must never come at the
        # cost of the atoms/memory_state it lives alongside.
        db = _fresh_db()
        tables = {
            r[0]
            for r in db.connection.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            )
        }
        assert "typing_drills" in tables
        # Assert against the curriculum itself, not a literal: the invariant is
        # "a rebuild seeds EVERY atom", which a hardcoded count silently breaks
        # each time an atom is authored.
        atom_count = db.connection.execute("SELECT COUNT(*) FROM atoms").fetchone()[0]
        assert atom_count == _curriculum_atom_count()

    def it_is_idempotent_a_second_migrate_preserves_drills(self):
        db = _fresh_db()
        PslStore(db.connection).record_drill(
            {
                "drill_id": "keep", "ts": "2026-07-26T00:00:00", "symbol": ".",
                "target": ".", "adjusted_wpm": 40.0, "net_accuracy": 0.98,
                "consistency_cov": 0.1, "post_error_slowing_ms": 12.0, "passed_gate": 1,
            }
        )
        assert db.migrate() is False  # already current -> no-op
        assert len(PslStore(db.connection).history()) == 1

    def it_filters_history_by_symbol(self):
        store = PslStore(_fresh_db().connection)
        for drill_id, symbol in [("a", "."), ("b", ","), ("c", ".")]:
            store.record_drill(
                {
                    "drill_id": drill_id,
                    "ts": "2026-07-26T00:00:00",
                    "symbol": symbol,
                    "target": symbol,
                    "adjusted_wpm": 40.0,
                    "net_accuracy": 0.98,
                    "consistency_cov": 0.1,
                    "post_error_slowing_ms": 12.0,
                    "passed_gate": 1,
                }
            )
        assert len(store.history(symbol=".")) == 2
        assert len(store.history()) == 3
