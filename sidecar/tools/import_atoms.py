"""Import atoms from the version-controlled JSON file into a DB.

The inverse of export_atoms.py. This is how new atoms authored in
`curriculum/atoms-live.json` reach the live DB WITHOUT a SCHEMA_VERSION bump
(which would trigger a destructive reseed from the stale 100-atom fossil).

For each atom in the file it UPSERTs the atoms row AND ensures a companion
memory_state row exists (never-reviewed atoms need one, or the scheduler
crashes with 'NoneType has no attribute last_review'). Existing memory_state
and attempts are left untouched — importing content never touches progress.

Usage:
    python3 sidecar/tools/import_atoms.py [in_path] [db_path] [--language ID]

Defaults: the language's atoms and DB (Python: curriculum/atoms-live.json and
sidecar/pyladder-exercises.sqlite3). A DB marked for another language is refused.
"""
from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
DEFAULT_IN = REPO / "curriculum" / "atoms-live.json"
DEFAULT_DB = REPO / "sidecar" / "pyladder-exercises.sqlite3"

# The atoms-row shape and the memory-safe UPSERT live in the runtime package —
# the single authority both this tool and the fresh-DB seed go through, so the
# two can never drift. Ensure the package is importable when run as a subprocess.
sys.path.insert(0, str(REPO / "sidecar" / "src"))
from pyladder_sidecar.exercise_db import upsert_atoms  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _language


def import_atoms(in_path: Path, db_path: Path) -> tuple[int, int]:
    atoms = json.loads(in_path.read_text())
    con = sqlite3.connect(db_path)
    con.execute("PRAGMA foreign_keys = ON")
    upserted, memory_added = upsert_atoms(con, atoms)
    con.commit()
    con.close()
    return upserted, memory_added


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("in_path", nargs="?", type=Path, default=None)
    parser.add_argument("db", nargs="?", type=Path, default=None)
    _language.add_arguments(parser)
    args = parser.parse_args(argv)
    language = _language.from_args(args)
    follow = _language.explicit(args)
    in_path = args.in_path or (language.curriculum.atoms_path() if follow else DEFAULT_IN)
    db = _language.checked(args.db or (language.database if follow else DEFAULT_DB), language)
    upserted, memory_added = import_atoms(in_path, db)
    print(f"imported {upserted} atoms ({memory_added} new memory_state rows) -> {db}")


if __name__ == "__main__":
    main()
