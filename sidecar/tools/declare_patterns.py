#!/usr/bin/env python3
"""Populate each concept's ``patterns`` — the lines it is responsible for teaching.

A concept claimed what it taught in prose. ``value-objects-with-dataclasses``
promised "total_ordering from just __eq__ and __lt__" on its mastery screen, for
machinery no briefing introduced, and nothing could catch that because nothing
knew what a concept taught. ``patterns`` is that claim made checkable.

**The rule.** A concept declares a pattern when one of its own atoms is the
FIRST in the ladder to make the learner write it. First, because a pattern
introduced by an earlier concept is that concept's to teach — declaring it twice
would make every concept claim credit for ``return N``.

**Why the atoms and not the briefing.** Both are available: the briefing shows
code, and the concept's atoms demand code. They are derived differently and do
not match on the nose — ``arithmetic``'s briefing asserts ``INT // INT == INT``
while its atom writes ``N = N // N``. Same lesson, different statement form, and
exact comparison scores that as no overlap at all. The atoms are the honest
source: what the learner must WRITE to pass is what the concept is accountable
for. The briefing-derived set is recorded alongside as ``patterns_shown``, which
makes the mismatch visible instead of hiding it.

Idempotent: re-running writes the same lists. Safe to re-run after any curriculum
change, and that is the point — the declaration should never drift from what the
atoms actually require.

Usage:
    declare_patterns.py            # write the patterns fields
    declare_patterns.py --dry-run  # report what would change, write nothing
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "sidecar" / "src"))

from pyladder_sidecar.patterns import taught_by  # noqa: E402

CURRICULUM = REPO / "curriculum" / "atoms-live.json"
CONCEPTS = REPO / "curriculum" / "concepts.json"

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _language
import audit_patterns

# Patterns come from the language's plug-in, normalised to a set, exactly as
# the audit harvests them (``audit_patterns.harvest``): a declaration and the
# audit that checks it must never disagree on what a line is.
patterns = audit_patterns.harvest
patterns_by_atom = audit_patterns.patterns_by_atom


def _use(language: _language.Language) -> None:
    """Read ``language``'s curriculum instead of Python's (``--language``)."""
    global CURRICULUM, CONCEPTS
    CURRICULUM = language.curriculum.atoms_path()
    CONCEPTS = language.curriculum.concepts_path()
    audit_patterns._use(language)

# Briefing code is not templated per atom, so it needs a stand-in binding to
# resolve against. Any name works: the normaliser abstracts it away.
NEUTRAL_ATOM = {"name_pool": ["f"], "value_pool": [""]}


def _load(path: Path, key: str):
    data = json.loads(path.read_text())
    return (data if isinstance(data, list) else data.get(key, data)), data


def derive() -> tuple[dict, dict, dict]:
    """Return (taught-per-concept, shown-per-concept, raw concepts document)."""
    atoms, _ = _load(CURRICULUM, "atoms")
    concepts, raw = _load(CONCEPTS, "concepts")

    by_atom = patterns_by_atom(atoms)
    teacher = taught_by(atoms, by_atom)

    concept_of: dict[int, str] = {}
    for concept in concepts:
        for atom_id in concept.get("atoms", []):
            concept_of[atom_id] = concept["key"]

    taught: dict[str, set[str]] = {c["key"]: set() for c in concepts}
    for pattern, atom_id in teacher.items():
        key = concept_of.get(atom_id)
        if key is not None:
            taught[key].add(pattern)

    shown: dict[str, set[str]] = {}
    for concept in concepts:
        found: set[str] = set()
        # Both screens, not just entry: code on a mastery screen is shown to the
        # learner exactly like code on an entry screen, so it counts as taught.
        for screen in ("entry", "mastery"):
            for section in (concept.get(screen) or {}).get("sections", []):
                if section.get("code"):
                    found |= patterns(section["code"], NEUTRAL_ATOM)
        shown[concept["key"]] = found

    return taught, shown, raw


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--dry-run", action="store_true")
    _language.add_arguments(parser)
    args = parser.parse_args()
    if _language.explicit(args):
        _use(_language.from_args(args))

    taught, shown, raw = derive()
    concepts = raw if isinstance(raw, list) else raw.get("concepts", raw)

    changed = 0
    for concept in concepts:
        key = concept["key"]
        new_taught = sorted(taught.get(key, set()))
        new_shown = sorted(shown.get(key, set()))
        if concept.get("patterns") != new_taught or concept.get("patterns_shown") != new_shown:
            changed += 1
        if not args.dry_run:
            concept["patterns"] = new_taught
            concept["patterns_shown"] = new_shown

    if not args.dry_run and changed:
        CONCEPTS.write_text(json.dumps(raw, indent=2, ensure_ascii=False) + "\n")

    total_taught = sum(len(v) for v in taught.values())
    empty = [k for k, v in taught.items() if not v]
    print(f"concepts: {len(concepts)}, changed: {changed}")
    print(f"patterns declared (first-taught by that concept's atoms): {total_taught}")
    print(f"concepts declaring nothing: {len(empty)}")
    for key in empty:
        print(f"  {key}")
    if args.dry_run:
        print("\n(dry run — nothing written)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
