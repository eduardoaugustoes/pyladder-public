#!/usr/bin/env python3
"""Coverage audit: does every line an atom demands have a concept behind it?

Deterministic and repeatable — same curriculum in, same report out, no model in
the loop. Safe to run on every change to the curriculum.

The chain it checks, end to end:

1. Every atom carries a verified correct example (``atomctl`` will not write one
   without it), so the lines a learner must write are known, not guessed.
2. Each line collapses to a PATTERN through the language's plug-in
   (``plugin.line_patterns``), so ``class Router:`` and ``class Counter:`` are
   one row rather than two.
3. A pattern is TAUGHT by the earliest atom that makes the learner write it, and
   belongs to whichever concept owns that atom.
4. An atom is COVERED when every pattern it needs was taught by an atom it
   transitively depends on.

Step 4 keys on PREREQUISITES, not on ``ladder_order``. Ordering proves nothing:
the teacher is by definition the earliest user, so "taught earlier" is true by
construction and a check against it can never fail. Only a prerequisite is
guaranteed to have been drilled first.

**One audit, every language.** Patterns come from the plug-in named by the
language's registry entry, after ``{name}``/``{value}`` are filled exactly as
the gate fills them (:func:`resolve`). Plug-ins disagree on shape: Python's
``line_patterns`` is a sorted set of statements, PHP's is one pattern per
source line, in order, repeats included (a ``{`` stays on its line). The audit
asks only WHICH lines an atom needs, never how often or in what order, so each
atom's list is normalised to a set (:func:`harvest`). For Python that set is
exactly what :func:`pyladder_sidecar.patterns.patterns` returned before the
plug-ins existed (510 of 510 atoms equal when this was ported), so its
ratchets did not move.

Three defects fall out, each reported separately because each has a different
fix:

``unreached``
    The atom needs a pattern taught by an atom it does not depend on, so a
    learner can arrive here never having written that line. Fix by adding the
    prerequisite, or by teaching the pattern earlier.

    Split in two on report: patterns tripped over by more than
    ``UBIQUITY_CUTOFF`` atoms are primitives (``return N``, ``def F(A):``) that
    no concept meaningfully owns, and are counted but not listed. The rest are
    specific enough to act on.

``unattributed``
    The pattern's teaching atom belongs to no concept, so no briefing can ever
    introduce it. Fix by assigning that atom to a concept.

``undeclared``
    The concept owning the teaching atom does not list the pattern in its
    ``patterns`` field. Fix by declaring it — which is what makes the concept's
    claim about what it teaches checkable instead of prose.

Usage:
    audit_patterns.py                  # summary; exit 1 if specific gaps exist
    audit_patterns.py --atom 165       # which lines one atom needs, and who teaches them
    audit_patterns.py --concept <key>  # what one concept teaches, and what it misses
    audit_patterns.py --json           # machine-readable, for a hook or CI
    audit_patterns.py --strict         # exit 1 on ANY defect, not just specific gaps
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import defaultdict
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "sidecar" / "src"))

from pyladder_sidecar import plugins, predict
from pyladder_sidecar.patterns import resolve, taught_by

CURRICULUM = REPO / "curriculum" / "atoms-live.json"
CONCEPTS = REPO / "curriculum" / "concepts.json"
PLUGIN = "python"

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _language


def _use(language: _language.Language) -> None:
    """Read ``language``'s curriculum, through its plug-in, instead of Python's (``--language``)."""
    global CURRICULUM, CONCEPTS, PLUGIN
    CURRICULUM = language.curriculum.atoms_path()
    CONCEPTS = language.curriculum.concepts_path()
    PLUGIN = language.plugin


def harvest(source: str, atom: dict) -> set[str]:
    """The distinct patterns ``source`` uses, in the current language.

    A set, whatever the plug-in returns: order and repeats say nothing about
    coverage. A source that does not parse gives no patterns, never an error.
    """
    return set(plugins.get(PLUGIN).line_patterns(resolve(source, atom)))


def patterns_by_atom(atoms: list[dict]) -> dict[int, set[str]]:
    """Every atom's patterns, harvested from its stored correct example.

    A predict atom's example is typed output, so its snippet is read instead.
    """
    return {atom["id"]: harvest(predict.shown_code(atom), atom) for atom in atoms}

# A pattern tripped over by more atoms than this is a primitive, not a gap.
UBIQUITY_CUTOFF = 2


def _load(path: Path, key: str) -> list[dict]:
    data = json.loads(path.read_text())
    return data if isinstance(data, list) else data.get(key, data)


def audit() -> dict:
    """The whole report, as data. Rendering is a separate concern."""
    atoms = _load(CURRICULUM, "atoms")
    concepts = _load(CONCEPTS, "concepts")

    by_atom = patterns_by_atom(atoms)
    teacher = taught_by(atoms, by_atom)
    by_id = {a["id"]: a for a in atoms}

    concept_of: dict[int, str] = {}
    declared: dict[str, set[str]] = {}
    for concept in concepts:
        declared[concept["key"]] = set(concept.get("patterns", []))
        for atom_id in concept.get("atoms", []):
            concept_of[atom_id] = concept["key"]

    # An atom's REACHABLE set: itself plus everything its prerequisites transitively
    # require. A pattern taught merely "earlier in the ladder" proves nothing --
    # ladder_order is a display order, and the learner does not drill it front to
    # back. Only a prerequisite is guaranteed to have been met first.
    def reachable(atom_id: int, seen: set[int] | None = None) -> set[int]:
        seen = seen if seen is not None else set()
        for prerequisite in by_id.get(atom_id, {}).get("prerequisites") or []:
            if prerequisite not in seen and prerequisite in by_id:
                seen.add(prerequisite)
                reachable(prerequisite, seen)
        return seen

    forward: list[dict] = []
    unattributed: list[dict] = []
    undeclared: dict[str, set[str]] = defaultdict(set)

    for atom in atoms:
        prior = reachable(atom["id"])
        for pattern in by_atom.get(atom["id"], set()):
            teaching_atom = teacher.get(pattern)
            if teaching_atom is None or teaching_atom == atom["id"]:
                continue
            if teaching_atom not in prior:
                # The line is taught by an atom this one never depends on, so a
                # learner can arrive here without having met it.
                forward.append({
                    "atom": atom["id"], "rule": atom["rule"],
                    "pattern": pattern, "taught_by": teaching_atom,
                })
                continue
            key = concept_of.get(teaching_atom)
            if key is None:
                unattributed.append({
                    "atom": atom["id"], "rule": atom["rule"],
                    "pattern": pattern, "taught_by": teaching_atom,
                })
            elif pattern not in declared[key]:
                undeclared[key].add(pattern)

    # What each concept teaches first, whether or not it has declared it.
    teaches: dict[str, set[str]] = defaultdict(set)
    for pattern, atom_id in teacher.items():
        key = concept_of.get(atom_id)
        if key:
            teaches[key].add(pattern)

    # A pattern is undeclared whenever its teaching concept does not list it --
    # independently of whether some later atom happens to reuse it. Deriving this
    # only from cross-atom demand (above) silently exempts every pattern that
    # appears in exactly one atom, which is 64% of them.
    for key, taught in teaches.items():
        undeclared[key] |= taught - declared.get(key, set())

    # A pattern reported against dozens of atoms is not a curriculum gap, it is
    # a primitive: `return N` and `def F(A):` appear everywhere and no concept
    # meaningfully "owns" them. Reporting those buries the real finding, so
    # split the list on how many atoms trip over the same pattern. The cutoff is
    # a reporting choice, not a fact -- both halves are returned.
    tripped = defaultdict(int)
    for row in forward:
        tripped[row["pattern"]] += 1
    specific = [r for r in forward if tripped[r["pattern"]] <= UBIQUITY_CUTOFF]

    return {
        "atoms": len(atoms),
        "patterns": len(teacher),
        "atoms_without_concept": sorted(a["id"] for a in atoms if a["id"] not in concept_of),
        "forward_references": forward,
        "unreached_specific": specific,
        "unattributed": unattributed,
        "undeclared": {k: sorted(v) for k, v in undeclared.items()},
        "teaches": {k: sorted(v) for k, v in teaches.items()},
        "_by_atom": by_atom,
        "_teacher": teacher,
        "_by_id": by_id,
        "_concept_of": concept_of,
    }


def _flat(pattern: str, width: int = 62) -> str:
    text = pattern.replace("\n", " ").replace("    pass", "").strip()
    return text if len(text) <= width else text[: width - 3] + "..."


def show_atom(report: dict, atom_id: int) -> None:
    by_atom, teacher = report["_by_atom"], report["_teacher"]
    by_id, concept_of = report["_by_id"], report["_concept_of"]
    atom = by_id.get(atom_id)
    if atom is None:
        print(f"no atom {atom_id}")
        return
    print(f"A{atom_id} {atom['rule']}  (ladder_order {atom['ladder_order']})")
    print(f"concept: {concept_of.get(atom_id, '(none)')}\n")
    print("patterns it requires:")
    for pattern in sorted(by_atom.get(atom_id, set())):
        who = teacher.get(pattern)
        if who == atom_id:
            note = "first taught HERE"
        else:
            key = concept_of.get(who, "(no concept)")
            later = by_id[who]["ladder_order"] > atom["ladder_order"]
            note = f"A{who} {key}" + ("  <-- FORWARD REFERENCE" if later else "")
        print(f"  {_flat(pattern):<64} {note}")


def show_concept(report: dict, key: str) -> None:
    teaches = report["teaches"].get(key)
    if teaches is None:
        print(f"no concept {key!r}")
        return
    undeclared = report["undeclared"].get(key, [])
    print(f"concept {key}")
    print(f"  patterns it first teaches: {len(teaches)}")
    print(f"  of those, undeclared:      {len(undeclared)}\n")
    for pattern in teaches:
        mark = "UNDECLARED" if pattern in undeclared else "declared"
        print(f"  [{mark:^10}] {_flat(pattern)}")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--atom", type=int, help="explain one atom's requirements")
    parser.add_argument("--concept", help="show one concept's taught patterns")
    parser.add_argument("--json", action="store_true", help="machine-readable report")
    parser.add_argument("--strict", action="store_true",
                        help="exit 1 on any defect, not just forward references")
    _language.add_arguments(parser)
    args = parser.parse_args()
    if _language.explicit(args):
        _use(_language.from_args(args))

    report = audit()

    if args.atom:
        show_atom(report, args.atom)
        return 0
    if args.concept:
        show_concept(report, args.concept)
        return 0
    if args.json:
        public = {k: v for k, v in report.items() if not k.startswith("_")}
        print(json.dumps(public, indent=2, ensure_ascii=False))
    else:
        forward = report["unreached_specific"]
        unattributed = report["unattributed"]
        undeclared = report["undeclared"]
        print(f"atoms {report['atoms']}, distinct patterns {report['patterns']}")
        print(f"atoms belonging to no concept: {len(report['atoms_without_concept'])}")
        print()
        print(f"unreached, specific (a real ordering gap): {len(forward)}")
        print(f"unreached, ubiquitous primitives (informational): "
              f"{len(report['forward_references']) - len(forward)}")
        for row in forward[:10]:
            print(f"  A{row['atom']} {row['rule']}: `{_flat(row['pattern'], 44)}` "
                  f"first taught by A{row['taught_by']}")
        print(f"\nunattributed (teaching atom is in no concept): "
              f"{len({r['pattern'] for r in unattributed})} patterns")
        print(f"undeclared (concept teaches it but does not list it): "
              f"{sum(len(v) for v in undeclared.values())} patterns "
              f"across {len(undeclared)} concepts")

    if forward := report["forward_references"]:
        return 1
    if args.strict and (report["unattributed"] or report["undeclared"]):
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
