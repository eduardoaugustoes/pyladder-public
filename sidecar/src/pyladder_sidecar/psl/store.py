"""The ``typing_drills`` read/write model — durable PSL drill history.

Like ``attempts``, this table holds user history that must survive a curriculum
reseed, so it is created with ``CREATE TABLE IF NOT EXISTS`` OUTSIDE the
SCHEMA_VERSION gate (see :meth:`ExerciseDB._ensure_typing_drills_table`) and is
never dropped. Operates on a caller-owned connection."""
from __future__ import annotations

import json
import sqlite3

_COLUMNS = [
    "drill_id",
    "ts",
    "symbol",
    "target",
    "adjusted_wpm",
    "net_accuracy",
    "consistency_cov",
    "post_error_slowing_ms",
    "passed_gate",
    "level",
    "partners",
    "reaction_ms",
    "keystrokes",
]
# `partners` is a JSON array of glyphs; `keystrokes` is a JSON array of
# ``[offset_seconds, token]`` pairs — the raw stream every metric is derived
# from. Storing it makes a verdict explainable after the fact (which slips cost
# the accuracy, where the backspaces clustered) and lets a changed formula be
# recomputed against real history instead of only future drills. Everything else
# is scalar.
_JSON_COLUMNS = {"partners", "keystrokes"}


class PslStore:
    def __init__(self, connection: sqlite3.Connection) -> None:
        self.connection = connection

    def record_drill(self, drill: dict) -> None:
        placeholders = ", ".join("?" for _ in _COLUMNS)
        values = []
        for c in _COLUMNS:
            v = drill.get(c)
            if c == "keystrokes":
                # Preserve NULL for an unrecorded stream: "[]" would claim a
                # drill with zero keystrokes, which reads as a flawless run.
                v = json.dumps(v) if v is not None else None
            elif c in _JSON_COLUMNS:
                v = json.dumps(v if v is not None else [])
            elif c == "level" and v is None:
                v = 1
            values.append(v)
        self.connection.execute(
            f"INSERT OR REPLACE INTO typing_drills ({', '.join(_COLUMNS)}) "
            f"VALUES ({placeholders})",
            values,
        )
        self.connection.commit()

    def history(self, symbol: str | None = None) -> list[dict]:
        sql = f"SELECT {', '.join(_COLUMNS)} FROM typing_drills"
        params: tuple = ()
        if symbol is not None:
            sql += " WHERE symbol = ?"
            params = (symbol,)
        sql += " ORDER BY ts"
        rows = []
        for row in self.connection.execute(sql, params):
            d = dict(zip(_COLUMNS, row))
            if isinstance(d.get("partners"), str):
                try:
                    d["partners"] = json.loads(d["partners"])
                except (ValueError, TypeError):
                    d["partners"] = []
            # NULL means the drill predates keystroke logging — "not recorded",
            # which must stay distinguishable from "recorded and empty" ([]), so
            # an analysis can exclude those rows rather than read them as flawless.
            if isinstance(d.get("keystrokes"), str):
                try:
                    d["keystrokes"] = json.loads(d["keystrokes"])
                except (ValueError, TypeError):
                    d["keystrokes"] = None
            rows.append(d)
        return rows
