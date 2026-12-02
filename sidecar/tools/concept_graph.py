#!/usr/bin/env python3
"""The concept graph: nothing a concept shows may lean on a concept not yet met.

Spec §7.4 item 2, for languages taught in concept order (PHP). An atom's
``prerequisites`` gate it at runtime, but nothing checks that those atoms sit
where the concept map says they do, or that a concept's Python contrast, its
habit notes and its RECALL twins talk only about ideas the learner has been
given. This check is that guard. It reads the curriculum JSON only, never a DB.

**The closure.** A concept's *allowed* concepts are itself plus every concept
reachable through ``prerequisite_concepts``, transitively. Its *allowed atoms*
are the atoms of those concepts.

**The rules,** each reported as one line naming the concept, card or atom:

1. Every concept declares ``prerequisite_concepts``: a list, possibly empty,
   of existing concept ids other than its own. A cycle is reported, because a
   concept cannot be met after itself.
2. Every atom belongs to exactly one concept, and every prerequisite of an
   atom is an existing atom inside its concept's allowed atoms. A concept with
   atoms has at least one that is not a ``predict`` atom: predicting output
   does not count as writing code (owner decision Q5). Only a
   ``briefing_only`` concept (engine item E21) has no atoms; it is read, its
   cards are seen, and it may be another concept's prerequisite.
3. Every reference made by a concept's ``python_contrast`` (and a Hack
   concept's ``php_contrast``), its ``habits`` notes and its ``composes``
   list is an allowed concept.
4. A RECALL card with ``twin_of`` declares the ``concept`` it belongs to, and
   ``twin_of`` names (by rule) an atom of THAT concept. Every reference the
   card makes is one of its concept's allowed concepts.
5. Rungs and the pre-read (engine item E13). A ``transfer_class`` is ``T``,
   ``F``, ``N`` or ``X``, and every atom of a concept that has one is on a
   rung (``difficulty`` 1, 3, 5 or 7). An ``F``, ``N`` or ``X`` concept names
   ``pre_read``, the id of a card whose ``concept`` is that concept: a
   ``distinction`` card (a question with options to predict) that is not a
   reading twin, because a twin waits for its atom to pass and a pre-read
   comes before the first atom. No other concept names one.

**How a reference is detected.** Two ways, both checked:

* *declared*: the ids listed in a concept's ``composes``, and a card's
  ``concept``;
* *mentioned*: any concept id that appears in the text as a whole token, that
  is, not touching a letter, digit, ``_`` or ``-`` on either side. Matching is
  case-sensitive and exact, because concept ids are kebab-case
  (``string-interpolation``), so prose that happens to say "string" does not
  count as naming ``string-interpolation``. The text scanned is
  ``python_contrast.python`` and ``.false_friend``; ``php_contrast.php``
  and ``.false_friend``; each habit's ``note``; and
  a card's ``front``, ``back``, ``options``, ``why``, ``note`` and a
  three-way card's ``runs`` programs.

A single-word id (``arrays``) does match the plain English word, on purpose:
a contrast for an early concept that says "arrays" is leaning on a later one,
which is exactly the defect.

Python is not held to this: 11 of its 79 concepts declare
``prerequisite_concepts`` and its order lives in atom prerequisites. Each
language opts in through ``tests/test_php_ordering.py``.

Usage:
    concept_graph.py --language php     # exit 1 and one line per defect
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "sidecar" / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import _language

from pyladder_sidecar.rungs import PRE_READ_SHAPE, rung_problem, transfer_class_problems

ATOMS = REPO / "curriculum" / "atoms-live.json"
CONCEPTS = REPO / "curriculum" / "concepts.json"
DECKS = REPO / "curriculum" / "decks"

CARD_TEXT_FIELDS = ("front", "back", "options", "why", "note", "runs")


def _use(language: _language.Language) -> None:
    """Read ``language``'s curriculum instead of Python's (``--language``)."""
    global ATOMS, CONCEPTS, DECKS
    ATOMS = language.curriculum.atoms_path()
    CONCEPTS = language.curriculum.concepts_path()
    DECKS = language.curriculum.decks_dir()


def _concepts(document: object) -> list[dict]:
    if isinstance(document, dict):
        return list(document.get("concepts", []))
    return list(document) if isinstance(document, list) else []


def load() -> tuple[list[dict], list[dict], list[tuple[str, dict]]]:
    """Atoms, concepts, and every deck card as ``(deck file name, card)``."""
    atoms = json.loads(ATOMS.read_text(encoding="utf-8"))
    concepts = _concepts(json.loads(CONCEPTS.read_text(encoding="utf-8")))
    cards: list[tuple[str, dict]] = []
    for path in sorted(DECKS.glob("*.json")) if DECKS.is_dir() else []:
        deck = json.loads(path.read_text(encoding="utf-8"))
        for card in deck.get("cards", []) if isinstance(deck, dict) else []:
            cards.append((path.name, card))
    return atoms, concepts, cards


def mentions(text: str, ids: set[str]) -> set[str]:
    """The concept ids named in ``text`` as whole tokens (see the module docstring)."""
    return {
        concept_id for concept_id in ids
        if re.search(rf"(?<![\w-]){re.escape(concept_id)}(?![\w-])", text)
    }


def _texts(value: object) -> list[str]:
    if isinstance(value, str):
        return [value]
    if isinstance(value, list):
        return [item for item in value if isinstance(item, str)]
    if isinstance(value, dict):
        # A three-way card's programs (E11), one per language.
        return [item for item in value.values() if isinstance(item, str)]
    return []


def closures(concepts: list[dict]) -> tuple[dict[str, set[str]], list[str]]:
    """Each concept's allowed concepts, and the shape defects of rule 1."""
    problems: list[str] = []
    ids = {concept["key"] for concept in concepts}
    direct: dict[str, list[str]] = {}
    for concept in concepts:
        key = concept["key"]
        declared = concept.get("prerequisite_concepts")
        if declared is None:
            problems.append(f"{key}: does not declare prerequisite_concepts (use [] for none)")
            declared = []
        elif not isinstance(declared, list):
            problems.append(f"{key}: prerequisite_concepts must be a list")
            declared = []
        for prerequisite in declared:
            if prerequisite == key:
                problems.append(f"{key}: lists itself in prerequisite_concepts")
            elif prerequisite not in ids:
                problems.append(f"{key}: prerequisite concept {prerequisite!r} does not exist")
        direct[key] = [p for p in declared if p in ids and p != key]

    allowed: dict[str, set[str]] = {}
    for key, prerequisites in direct.items():
        seen: set[str] = set()
        stack = list(prerequisites)
        while stack:
            current = stack.pop()
            if current not in seen:
                seen.add(current)
                stack.extend(direct[current])
        if key in seen:
            problems.append(f"{key}: prerequisite_concepts form a cycle back to itself")
        allowed[key] = seen | {key}
    return allowed, problems


def check(atoms: list[dict], concepts: list[dict], cards: list[tuple[str, dict]]) -> list[str]:
    """Every defect in the graph, one line each. Empty means the graph is sound."""
    allowed, problems = closures(concepts)
    ids = set(allowed)
    by_id = {atom["id"]: atom for atom in atoms}

    owner: dict[int, str] = {}
    for concept in concepts:
        for atom_id in concept.get("atoms", []):
            if atom_id in owner:
                problems.append(
                    f"atom {atom_id}: belongs to both {owner[atom_id]} and {concept['key']}"
                )
            owner.setdefault(atom_id, concept["key"])

    def allowed_atoms(key: str) -> set[int]:
        return {atom_id for atom_id, home in owner.items() if home in allowed[key]}

    # Rule 2: atoms.
    for atom in atoms:
        key = owner.get(atom["id"])
        label = f"atom {atom['id']} {atom.get('rule', '')}".rstrip()
        if key is None:
            problems.append(f"{label}: belongs to no concept")
            continue
        within = allowed_atoms(key)
        for prerequisite in atom.get("prerequisites") or []:
            if prerequisite not in by_id:
                problems.append(f"{label}: prerequisite {prerequisite} is not an atom")
            elif prerequisite not in within:
                problems.append(
                    f"{label} ({key}): prerequisite {prerequisite} belongs to "
                    f"{owner.get(prerequisite, 'no concept')}, outside {key} and its "
                    f"prerequisite concepts {sorted(allowed[key] - {key})}"
                )

    # Rule 2b: predicting output is not writing code (owner decision Q5). And
    # only a briefing-only concept (E21) may have no atom at all.
    for concept in concepts:
        if not concept.get("atoms") and not concept.get("briefing_only"):
            problems.append(f"{concept['key']}: has no atoms; only a briefing_only concept may have none")
        owned = [by_id[i] for i in concept.get("atoms", []) if i in by_id]
        if owned and all(a.get("grader_type") == "predict" for a in owned):
            problems.append(
                f"{concept['key']}: every atom is a predict atom; a concept needs one that writes code"
            )

    # Rule 3: what a concept's contrast, habits and composes refer to.
    for concept in concepts:
        key = concept["key"]
        found: list[tuple[str, str]] = []
        for name, known in (("python_contrast", "python"), ("php_contrast", "php")):
            contrast = concept.get(name)
            if isinstance(contrast, dict):
                for field in (known, "false_friend"):
                    for text in _texts(contrast.get(field)):
                        found += [(f"{name}.{field}", c) for c in mentions(text, ids)]
        for index, habit in enumerate(concept.get("habits") or []):
            if isinstance(habit, dict):
                for text in _texts(habit.get("note")):
                    label = f"habit {habit.get('id', index)!r} note"
                    found += [(label, c) for c in mentions(text, ids)]
        found += [("composes", c) for c in concept.get("composes") or []]
        for where, referenced in sorted(set(found)):
            if referenced not in allowed[key]:
                problems.append(
                    f"{key}: {where} refers to concept {referenced!r}, which is not "
                    f"{key} or one of its prerequisite concepts"
                )

    # Rule 4: twin cards.
    rule_owner = {
        atom["rule"]: owner.get(atom["id"]) for atom in atoms if "rule" in atom
    }
    for deck, card in cards:
        label = f"{deck} card {card.get('id', '?')!r}"
        key = card.get("concept")
        if key is not None and key not in ids:
            problems.append(f"{label}: concept {key!r} does not exist")
            continue
        twin_of = card.get("twin_of")
        if twin_of is not None:
            if key is None:
                problems.append(f"{label}: a twin must declare the concept it belongs to")
                continue
            if twin_of not in rule_owner:
                problems.append(f"{label}: twin_of {twin_of!r} names no atom")
            elif rule_owner[twin_of] != key:
                problems.append(
                    f"{label}: twin_of {twin_of!r} is an atom of "
                    f"{rule_owner[twin_of] or 'no concept'}, not of its concept {key}"
                )
        if key is None:
            continue
        named = {
            concept_id
            for field in CARD_TEXT_FIELDS
            for text in _texts(card.get(field))
            for concept_id in mentions(text, ids)
        }
        for referenced in sorted(named - allowed[key]):
            problems.append(
                f"{label}: refers to concept {referenced!r}, which is not {key} or one "
                f"of its prerequisite concepts"
            )

    # Rule 5: rungs and the pre-read (E13).
    for concept in concepts:
        problems += _rung_problems(concept, by_id, cards)
    return problems


def _rung_problems(
    concept: dict, by_id: dict[int, dict], cards: list[tuple[str, dict]]
) -> list[str]:
    key = concept["key"]
    shape = transfer_class_problems(concept, key)
    if shape:
        return shape
    problems = []
    if "transfer_class" in concept:
        for atom_id in concept.get("atoms", []):
            atom = by_id.get(atom_id)
            if atom is None:
                continue
            problem = rung_problem(atom.get("difficulty"))
            if problem:
                problems.append(f"atom {atom_id} {atom.get('rule', '')} ({key}): {problem}")
    pre_read = concept.get("pre_read")
    if pre_read is None:
        return problems
    found = [c for _, c in cards if c.get("concept") == key and c.get("id") == pre_read]
    if not found:
        return [*problems, f"{key}: pre_read {pre_read!r} names no card whose concept is {key}"]
    card = found[0]
    if card.get("shape") != PRE_READ_SHAPE:
        problems.append(f"{key}: pre_read {pre_read!r} is a {card.get('shape')} card; "
                        f"a pre-read is a {PRE_READ_SHAPE} card with options")
    if card.get("twin_of") is not None:
        problems.append(f"{key}: pre_read {pre_read!r} is the reading twin of "
                        f"{card['twin_of']!r}, held back until that atom passes; "
                        "a pre-read comes before the first atom")
    return problems


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    _language.add_arguments(parser)
    args = parser.parse_args()
    if _language.explicit(args):
        _use(_language.from_args(args))
    atoms, concepts, cards = load()
    problems = check(atoms, concepts, cards)
    for problem in problems:
        print(problem)
    print(f"concepts {len(concepts)}, atoms {len(atoms)}, cards {len(cards)}: "
          f"{len(problems)} graph defect(s)")
    return 1 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main())
