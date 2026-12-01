"""Export the live atoms table to a version-controlled, diffable JSON file.

This is the durable source-of-truth capture: the DB is the only place the full
316-atom curriculum lives, and a SCHEMA_VERSION reseed would wipe it. Running
this writes every atom (all columns, JSON fields parsed to real objects) to
`curriculum/atoms-live.json`, which is committed to git — so content survives
any future reseed.

Usage:
    python3 sidecar/tools/export_atoms.py [db_path] [out_path] [--language ID]

Defaults: the language's DB and atoms file (Python: sidecar/pyladder-exercises.sqlite3
and curriculum/atoms-live.json). A DB marked for another language is refused, so
its atoms can never overwrite this language's source of truth.
Round-trips with import_atoms.py.
"""
from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
DEFAULT_DB = REPO / "sidecar" / "pyladder-exercises.sqlite3"
DEFAULT_OUT = REPO / "curriculum" / "atoms-live.json"

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _language

# Columns that hold JSON text in the DB; parsed to real objects so the export
# diffs cleanly line-by-line instead of as one escaped string.
JSON_COLUMNS = {"name_pool", "value_pool", "prerequisites", "ast_matcher_spec", "run_spec"}


def export(db_path: Path, out_path: Path) -> int:
    con = sqlite3.connect(db_path)
    con.row_factory = sqlite3.Row
    cols = [r[1] for r in con.execute("PRAGMA table_info(atoms)").fetchall()]
    rows = con.execute(
        "SELECT * FROM atoms ORDER BY ladder_order, id"
    ).fetchall()
    con.close()

    atoms = []
    for row in rows:
        atom = {}
        for col in cols:
            value = row[col]
            if col in JSON_COLUMNS and value is not None:
                atom[col] = json.loads(value)
            else:
                atom[col] = value
        atoms.append(atom)

    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(atoms, indent=2, ensure_ascii=False) + "\n")
    return len(atoms)


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("db", nargs="?", type=Path, default=None)
    parser.add_argument("out", nargs="?", type=Path, default=None)
    _language.add_arguments(parser)
    args = parser.parse_args(argv)
    language = _language.from_args(args)
    follow = _language.explicit(args)
    db = _language.checked(args.db or (language.database if follow else DEFAULT_DB), language)
    out = args.out or (language.curriculum.atoms_path() if follow else DEFAULT_OUT)
    count = export(db, out)
    print(f"exported {count} atoms -> {out}")


if __name__ == "__main__":
    main()
