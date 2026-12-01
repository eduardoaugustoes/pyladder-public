#!/usr/bin/env python3
"""The wrong-answer gate for a slice (engine item E24).

Every atom of the slice replays its stored ``example`` pair through the real
grader, over the same draws the full test sweep uses: the reference answer must
pass its route on every draw, the known wrong answer must fail it on every
draw, and must fail it for a reason of the route, not of the engine (a broken
atom, a missing route). The rule itself is ``pyladder_sidecar.answer_gate``.

    wrong_answer_gate.py --language php --atoms 158-175

With no ``--atoms`` every atom of the language is checked. Reads the
curriculum JSON and a throw-away DB migrated from it, never a live DB.
"""

from __future__ import annotations

import argparse
import json
import tempfile
from pathlib import Path

import _language

from pyladder_sidecar import answer_gate, plugins
from pyladder_sidecar.exercise_db import ExerciseDB
from pyladder_sidecar.grader import Grader

#: The draws the full sweep replays (``tests/test_all_atoms_gradeable.py``).
SEEDS = (*range(30), answer_gate.AUTHORING_SEED)


def id_range(text: str) -> range:
    """``158-175`` or ``158`` as the ids it names."""
    first, _, last = text.partition("-")
    return range(int(first), int(last or first) + 1)


def check(language: _language.Language, ids: range | None) -> tuple[int, list[str]]:
    """How many atoms were checked, and one line per atom that fails the gate."""
    records = json.loads(language.curriculum.atoms_path().read_text(encoding="utf-8"))
    chosen = [r for r in records if ids is None or r["id"] in ids]
    with tempfile.TemporaryDirectory() as folder:
        database = ExerciseDB(Path(folder) / "gate.sqlite3", curriculum=language.curriculum,
                              expected_language=language.id)
        database.migrate()
        seeded = {atom.rule: atom for atom in database.list_atoms()}
        database.close()
    grader = Grader(plugins.get(language.plugin))
    problems = []
    for record in chosen:
        problem = answer_gate.replay(grader, seeded[record["rule"]], record.get("example") or {},
                                     SEEDS)
        if problem is not None:
            problems.append(f"A{record['id']} {record['rule']}: {problem}")
    return len(chosen), problems


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    _language.add_arguments(parser)
    parser.add_argument("--atoms", type=id_range, default=None,
                        help="the slice's atom ids, as FIRST-LAST or one id (default: all)")
    args = parser.parse_args()
    checked, problems = check(_language.from_args(args), args.atoms)
    for problem in problems:
        print(problem)
    print(f"wrong-answer gate: {checked} atom(s), {len(problems)} failing")
    return 1 if problems or not checked else 0


if __name__ == "__main__":
    raise SystemExit(main())
