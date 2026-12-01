"""Reset atoms whose FSRS state is stuck, not genuinely weak.

An atom lands here when its stability is floored AND its difficulty is pinned at
the ceiling: the signature of state corrupted by grading practice retries as
reviews, not of a hard concept. `comment-line` sitting at difficulty 9.7 with a
50% pass rate is the tell — the numbers measure the grading loop, not recall.

Reset clears the FSRS projection to never-reviewed so the atom re-enters the
ladder and climbs cleanly. Attempts survive (they are the durable record) and
every reset is logged to `reset_events` with its prior values, so this is
auditable rather than a silent rewrite.

Dry run by default; pass --apply to write. `--language` (default python) picks
the DB from the registry; `--db` overrides it. A DB marked for another language
is refused.
"""

from __future__ import annotations

import argparse
import sqlite3
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _language

# Floored stability with ceiling difficulty. Either alone is a false positive: a
# brand-new atom has low stability with difficulty ~2, and a genuinely hard atom
# can hold high difficulty while still growing a real interval.
MAX_STABILITY_DAYS = 3.0
MIN_DIFFICULTY = 9.5


def stuck_atoms(connection: sqlite3.Connection) -> list[sqlite3.Row]:
    return connection.execute(
        """SELECT m.atom_id, m.stability, m.difficulty, a.rule,
                  (SELECT COUNT(*) FROM attempts WHERE atom_id = m.atom_id) AS tries,
                  (SELECT COALESCE(SUM(passed), 0) FROM attempts WHERE atom_id = m.atom_id) AS passes
             FROM memory_state m JOIN atoms a ON a.id = m.atom_id
            WHERE m.stability IS NOT NULL
              AND m.stability < ? AND m.difficulty > ?
         ORDER BY m.stability""",
        (MAX_STABILITY_DAYS, MIN_DIFFICULTY),
    ).fetchall()


def reset(connection: sqlite3.Connection, atom_id: int, ts: str) -> None:
    """Mirrors ExerciseDB.reset_memory_state: log prior values, then clear."""
    with connection:
        prior = connection.execute(
            "SELECT stability, difficulty FROM memory_state WHERE atom_id = ?",
            (atom_id,),
        ).fetchone()
        connection.execute(
            "INSERT INTO reset_events (atom_id, ts, prior_stability, prior_difficulty)"
            " VALUES (?, ?, ?, ?)",
            (atom_id, ts, prior["stability"], prior["difficulty"]),
        )
        connection.execute(
            "UPDATE memory_state SET stability = NULL, difficulty = NULL,"
            " last_review = NULL, due = NULL WHERE atom_id = ?",
            (atom_id,),
        )


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, default=None,
                        help="exercise DB (default: the language's, from the registry)")
    parser.add_argument("--apply", action="store_true", help="write (default: dry run)")
    _language.add_arguments(parser)
    arguments = parser.parse_args(argv)
    language = _language.from_args(arguments)
    database = _language.checked(arguments.db or language.database, language)

    connection = sqlite3.connect(database)
    connection.row_factory = sqlite3.Row
    candidates = stuck_atoms(connection)

    print(f"{len(candidates)} atoms stuck (stability < {MAX_STABILITY_DAYS}d, "
          f"difficulty > {MIN_DIFFICULTY}):\n")
    for row in candidates:
        rate = row["passes"] / row["tries"] if row["tries"] else 0.0
        print(f"  A{row['atom_id']:03d} stab={row['stability']:5.2f} "
              f"diff={row['difficulty']:4.1f} {row['passes']:2d}/{row['tries']:2d}"
              f"={rate:4.0%}  {row['rule']}")

    if not arguments.apply:
        print(f"\nDRY RUN — nothing written. Re-run with --apply to reset these "
              f"{len(candidates)} atoms.")
        return

    ts = datetime.now(timezone.utc).isoformat()
    for row in candidates:
        reset(connection, row["atom_id"], ts)
    print(f"\nReset {len(candidates)} atoms. Attempts kept; "
          f"prior values logged to reset_events.")


if __name__ == "__main__":
    main()
