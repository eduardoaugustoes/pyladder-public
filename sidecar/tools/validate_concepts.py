#!/usr/bin/env python3
"""Adversarial validator for authored concept declarations.

Concepts are written by agents and read by the app as fact. Nothing downstream
re-derives them, so a bad declaration is permanent in a way a harvested
structure is not — it must be caught here, before it is merged.

The checks are deliberately hostile. Each one exists because it is a mistake a
plausible-looking declaration can make while reading fine to a skim:

* an atom id that does not exist, or belongs to another concept
* a quiz whose answer index is out of range, or whose per-option explanations
  do not line up with its options
* option strings of visibly different length — a formatting tell that leaks the
  answer without teaching anything
* code that does not parse, so the briefing shows something that cannot run;
  parsed by the language's own plug-in (``parse_check``), never by Python's
  ``ast`` for every language (C9)
* a source link that is not a real documentation host of that language

Usage:  validate_concepts.py [--language ID] <candidates.json> [more.json ...]
Exit 0 when every declaration is safe to merge, 1 otherwise.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from urllib.parse import urlsplit

REPO = Path(__file__).resolve().parents[2]
ATOMS_JSON = REPO / "curriculum" / "atoms-live.json"
CONCEPTS_JSON = REPO / "curriculum" / "concepts.json"

# Length spread beyond which the correct option is visually identifiable.
MAX_OPTION_LENGTH_SPREAD = 6
TRUSTED_HOSTS = ("docs.python.org", "requests.readthedocs.io",
                 "pandas.pydata.org", "numpy.org", "runestone.academy")
PLUGIN = "python"

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _language

from pyladder_sidecar import plugins
from pyladder_sidecar.rungs import transfer_class_problems


def _use(language: _language.Language) -> None:
    """Validate against ``language``'s curriculum and hosts (``--language``)."""
    global ATOMS_JSON, CONCEPTS_JSON, TRUSTED_HOSTS, PLUGIN
    ATOMS_JSON = language.curriculum.atoms_path()
    CONCEPTS_JSON = language.curriculum.concepts_path()
    TRUSTED_HOSTS = language.trusted_hosts
    PLUGIN = language.plugin


def parse_problem(code: str) -> str | None:
    """Why ``code`` does not parse in the current language, or ``None`` when it does.

    Only the syntax half of ``parse_check`` is read: a briefing block answers no
    atom, so the empty spec's \"does not satisfy the rule\" verdict means nothing.
    """
    result = plugins.get(PLUGIN).parse_check(code, {}, {})
    return None if result.parse_error is None else result.parse_error.msg


def trusted(url: str, hosts: tuple[str, ...] | list[str]) -> bool:
    """Whether ``url`` is an http(s) link on one of ``hosts``.

    A bare entry (``php.net``) must equal the URL's host. An entry with a path
    (``github.com/hhvm``) also needs the URL's path to sit under it, so trusting
    the HHVM organisation does not trust every repository on GitHub. Matching
    the host, not a substring of the URL, keeps ``https://evil.example/?php.net``
    out.
    """
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        return False
    for entry in hosts:
        host, _, prefix = entry.partition("/")
        if parts.hostname != host.lower():
            continue
        if not prefix or (parts.path + "/").startswith(f"/{prefix.strip('/')}/"):
            return True
    return False


#: The language whose habit a habit is: the learner's Python (the default) or,
#: for a Hack concept, their PHP (engine item E16).
HABIT_ORIGINS = ("python", "php")


def _learning_loop_problems(concept: dict, where: str) -> list[str]:
    """Shape defects in the optional ``python_contrast`` and ``habits`` (spec §6).

    Both are optional; Python concepts carry neither. A contrast needs both
    halves, and a habit needs the pinned ``{id, matcher, note}`` (C16) with a
    unique id, because the grade reply names the habit by it.
    """
    problems: list[str] = []
    for name, known in (("python_contrast", "python"), ("php_contrast", "php")):
        if name not in concept:
            continue
        contrast = concept[name]
        if not isinstance(contrast, dict):
            problems.append(f"{where}: {name} must be an object")
            continue
        for field in (known, "false_friend"):
            value = contrast.get(field)
            if not isinstance(value, str) or not value.strip():
                problems.append(f"{where}: {name}.{field} missing or empty")
    habits = concept.get("habits", [])
    if not isinstance(habits, list):
        return [*problems, f"{where}: habits must be a list"]
    seen: set[str] = set()
    for index, habit in enumerate(habits):
        label = f"{where}: habit {index}"
        if not isinstance(habit, dict):
            problems.append(f"{label} must be an object")
            continue
        habit_id = habit.get("id")
        if not isinstance(habit_id, str) or not habit_id:
            problems.append(f"{label} has no id")
        elif habit_id in seen:
            problems.append(f"{label} repeats id {habit_id!r}")
        else:
            seen.add(habit_id)
        if not isinstance(habit.get("matcher"), dict):
            problems.append(f"{label} matcher must be a parse spec object")
        note = habit.get("note")
        if not isinstance(note, str) or not note.strip():
            problems.append(f"{label} note missing or empty")
        origin = habit.get("from", "python")
        if origin not in HABIT_ORIGINS:
            problems.append(f"{label} from must be 'python' or 'php', not {origin!r}")
        if "atoms" in habit:
            scope = habit["atoms"]
            own = set(concept.get("atoms", []))
            if (not isinstance(scope, list) or not scope
                    or not all(isinstance(a, int) and not isinstance(a, bool) for a in scope)):
                problems.append(f"{label} atoms must be a non-empty list of atom ids")
            elif not set(scope) <= own:
                problems.append(f"{label} atoms {sorted(set(scope) - own)} are not atoms of this concept")
    return problems


def _rung_problems(concept: dict, where: str) -> list[str]:
    """``transfer_class`` and ``pre_read`` shape (E13); the card itself is
    ``concept_graph``'s to check, since it reads the decks."""
    return transfer_class_problems(concept, where)


def check(
    candidates: list[dict],
    atoms: dict,
    claimed: dict[int, str],
    already_keys: set[str] | None = None,
) -> list[str]:
    problems: list[str] = []
    seen_keys: set[str] = set()
    already_keys = already_keys or set()

    for concept in candidates:
        key = concept.get("key", "<no key>")
        where = f"{key}"

        for field in ("key", "title", "atoms", "entry", "mastery"):
            if field not in concept:
                problems.append(f"{where}: missing '{field}'")
        if "entry" not in concept or "atoms" not in concept:
            continue

        if key in seen_keys:
            problems.append(f"{where}: duplicate key in this batch")
        if key in already_keys:
            # Two concepts sharing a key means the loader keeps one and the
            # other's atoms brief for a concept that can never award.
            problems.append(f"{where}: key already used by a merged concept")
        seen_keys.add(key)

        # A briefing-only concept (E21) is read, never drilled: it has no atoms.
        briefing_only = concept.get("briefing_only") is True
        if not concept["atoms"] and not briefing_only:
            problems.append(f"{where}: claims no atoms")
        if briefing_only and concept["atoms"]:
            problems.append(f"{where}: is briefing_only but claims atoms {concept['atoms']}")
        for atom_id in concept["atoms"]:
            if atom_id not in atoms:
                problems.append(f"{where}: atom A{atom_id} does not exist")
            elif atom_id in claimed:
                problems.append(
                    f"{where}: atom A{atom_id} already belongs to '{claimed[atom_id]}'"
                )

        entry = concept["entry"]
        for field in ("headline", "why", "sections", "questions", "source"):
            if not entry.get(field):
                problems.append(f"{where}: entry.{field} missing or empty")

        for section in entry.get("sections", []):
            code = section.get("code", "")
            runtime = section.get("runtime")
            if runtime not in (None, "hhvm"):
                problems.append(f"{where}: section '{section.get('heading','?')}' runtime "
                                f"{runtime!r} is not 'hhvm'")
            # Hack code is not PHP: hhvm decides, when verify_briefings runs it.
            problem = parse_problem(code) if code and runtime is None else None
            if problem is not None:
                problems.append(
                    f"{where}: section '{section.get('heading','?')}' code "
                    f"does not parse ({problem})"
                )

        for question in entry.get("questions", []):
            options = question.get("options", [])
            why = question.get("why", [])
            answer = question.get("answer")
            label = question.get("q", "?")[:40]
            if len(options) < 2:
                problems.append(f"{where}: question '{label}' has fewer than 2 options")
                continue
            if not isinstance(answer, int) or not 0 <= answer < len(options):
                problems.append(
                    f"{where}: question '{label}' answer index {answer} out of range"
                )
            if len(why) != len(options):
                problems.append(
                    f"{where}: question '{label}' has {len(why)} explanations "
                    f"for {len(options)} options"
                )
            lengths = [len(o) for o in options]
            spread = max(lengths) - min(lengths)
            if spread > MAX_OPTION_LENGTH_SPREAD:
                problems.append(
                    f"{where}: question '{label}' option lengths {lengths} spread "
                    f"{spread} — the odd one out is visually identifiable"
                )

        url = entry.get("source", {}).get("url", "")
        if not trusted(url, TRUSTED_HOSTS):
            problems.append(f"{where}: source url is not a trusted docs host: {url!r}")

        problems.extend(_learning_loop_problems(concept, where))
        problems.extend(_rung_problems(concept, where))

        mastery = concept.get("mastery", {})
        for field in ("headline", "earned"):
            if not mastery.get(field):
                problems.append(f"{where}: mastery.{field} missing or empty")

    # Corpus-wide: if the correct answer nearly always sits in the same slot,
    # the learner can score without reading the options. A length rule alone
    # does not catch this — an agent rebalancing lengths put every answer at
    # index 0 and the batch still passed every other check.
    positions = [
        q["answer"]
        for c in candidates
        for q in c.get("entry", {}).get("questions", [])
        if isinstance(q.get("answer"), int)
    ]
    if len(positions) >= 4:
        commonest = max(set(positions), key=positions.count)
        share = positions.count(commonest) / len(positions)
        if share > 0.6:
            problems.append(
                f"answer sits at index {commonest} in {positions.count(commonest)} "
                f"of {len(positions)} questions ({share:.0%}) — position is a tell"
            )

    # Cross-batch: two candidates claiming the same atom.
    by_atom: dict[int, list[str]] = {}
    for concept in candidates:
        for atom_id in concept.get("atoms", []):
            by_atom.setdefault(atom_id, []).append(concept.get("key", "?"))
    for atom_id, keys in by_atom.items():
        if len(keys) > 1:
            problems.append(f"atom A{atom_id} claimed by {', '.join(keys)}")

    return problems


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="validate_concepts.py", add_help=False)
    parser.add_argument("candidates", nargs="*")
    _language.add_arguments(parser)
    args = parser.parse_args(argv)
    if not args.candidates:
        print("usage: validate_concepts.py [--language ID] <candidates.json> [...]")
        return 2
    if _language.explicit(args):
        _use(_language.from_args(args))

    atoms = {a["id"]: a for a in json.loads(ATOMS_JSON.read_text())}
    existing = json.loads(CONCEPTS_JSON.read_text())["concepts"]
    claimed = {i: c["key"] for c in existing for i in c["atoms"]}

    candidates: list[dict] = []
    for path in args.candidates:
        data = json.loads(Path(path).read_text())
        candidates.extend(data if isinstance(data, list) else data.get("concepts", []))

    problems = check(candidates, atoms, claimed, {c["key"] for c in existing})
    covered = sum(len(c.get("atoms", [])) for c in candidates)
    print(f"candidates: {len(candidates)} concepts covering {covered} atoms")
    if problems:
        print(f"REJECTED — {len(problems)} problems:")
        for problem in problems:
            print(f"  {problem}")
        return 1
    print("PASSED — safe to merge")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
