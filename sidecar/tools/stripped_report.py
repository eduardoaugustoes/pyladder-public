#!/usr/bin/env python3
"""Report what a briefing stopped showing, so it can be judged rather than lost.

Trimming a briefing to the barely-necessary example moves scaffolding out of
``code`` and into ``setup``: the block still runs and still asserts, but the
learner no longer reads a fake HTTP session to learn status triage.

That move is silent, and silence is the risk. Some of what gets stripped is
genuinely inert scaffolding — a stub class, a literal fixture, an import the
lesson does not turn on. But some of it is real machinery that happened to be
sitting in the setup position: ``__enter__``/``__exit__`` on a stub, a
``__init_subclass__`` hook, a ``functools.wraps``. Those are not scaffolding.
They are concepts the curriculum touches and does not teach, and hiding them
behind ``setup`` converts a visible gap into an invisible one.

So every strip is classified against the atoms:

``owed``       the pattern is written by NO atom and shown by no other concept.
               It left the screen and nothing else covers it. If it is real
               machinery, this is the list to mint atoms from.
``covered``    some atom already makes the learner write it, so the briefing was
               not its only home. Safe to strip.
``elsewhere``  another concept still shows it. Safe to strip here.

Usage:
    stripped_report.py --before <concepts.json>   # diff live tree against it
    stripped_report.py --before X --json
    stripped_report.py --before X --class owed    # just the candidates
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "sidecar" / "src"))

from pyladder_sidecar.patterns import patterns, patterns_by_atom  # noqa: E402

CURRICULUM = REPO / "curriculum" / "atoms-live.json"
CONCEPTS = REPO / "curriculum" / "concepts.json"

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _language


def _use(language: _language.Language) -> None:
    """Read ``language``'s curriculum instead of Python's (``--language``)."""
    global CURRICULUM, CONCEPTS
    CURRICULUM = language.curriculum.atoms_path()
    CONCEPTS = language.curriculum.concepts_path()

# Briefing code is not templated per atom, so it needs a stand-in binding to
# resolve against. Any name works: the normaliser abstracts it away.
NEUTRAL_ATOM = {"name_pool": ["f"], "value_pool": [""]}


def _load(path: Path, key: str) -> list[dict]:
    data = json.loads(path.read_text())
    return data if isinstance(data, list) else data.get(key, data)


def _shown(concepts: list[dict]) -> dict[str, set[str]]:
    """Patterns each concept puts on screen, from ``code`` only.

    ``setup`` is deliberately excluded: it runs, but the learner does not read
    it, so it does not teach.
    """
    result: dict[str, set[str]] = {}
    for concept in concepts:
        found: set[str] = set()
        for section in _code_sections(concept):
            found |= patterns(section["code"], NEUTRAL_ATOM)
        result[concept["key"]] = found
    return result


def _code_sections(concept: dict):
    """Sections carrying code, across both screens.

    Mastery screens are prose today, but code shown there reaches the learner
    the same way entry code does — so a strip from one is as real as a strip
    from the other.
    """
    for screen in ("entry", "mastery"):
        for section in (concept.get(screen) or {}).get("sections", []):
            if section.get("code"):
                yield section


def report(before_path: Path) -> dict:
    atoms = _load(CURRICULUM, "atoms")
    before = _load(before_path, "concepts")
    after = _load(CONCEPTS, "concepts")

    written = set().union(*patterns_by_atom(atoms).values()) if atoms else set()
    was, now = _shown(before), _shown(after)
    still_shown_somewhere = set().union(*now.values()) if now else set()

    strips = []
    for key, old in was.items():
        for pattern in sorted(old - now.get(key, set())):
            if pattern in written:
                verdict = "covered"
            elif pattern in still_shown_somewhere:
                verdict = "elsewhere"
            else:
                verdict = "owed"
            strips.append({"concept": key, "pattern": pattern, "class": verdict})

    lines_before = sum(
        len(s["code"].strip().splitlines())
        for c in before for s in _code_sections(c)
    )
    lines_after = sum(
        len(s["code"].strip().splitlines())
        for c in after for s in _code_sections(c)
    )
    counts = {v: sum(1 for s in strips if s["class"] == v)
              for v in ("owed", "covered", "elsewhere")}
    return {
        "strips": strips,
        "counts": counts,
        "lines_before": lines_before,
        "lines_after": lines_after,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--before", required=True, type=Path,
                        help="concepts.json as it stood before trimming")
    parser.add_argument("--class", dest="verdict",
                        choices=("owed", "covered", "elsewhere"))
    parser.add_argument("--json", action="store_true")
    _language.add_arguments(parser)
    args = parser.parse_args()
    if _language.explicit(args):
        _use(_language.from_args(args))

    result = report(args.before)

    if args.json:
        print(json.dumps(result, indent=2, ensure_ascii=False))
        return 0

    if args.verdict:
        for strip in [s for s in result["strips"] if s["class"] == args.verdict]:
            print(f"{strip['concept']:<34} {strip['pattern']}")
        return 0

    print(f"visible briefing lines: {result['lines_before']} -> {result['lines_after']}")
    print(f"patterns stripped from screens: {len(result['strips'])}")
    print(f"  covered   (an atom already makes the learner write it): {result['counts']['covered']}")
    print(f"  elsewhere (another concept still shows it): {result['counts']['elsewhere']}")
    print(f"  owed      (no atom writes it, no concept shows it): {result['counts']['owed']}")
    for strip in [s for s in result["strips"] if s["class"] == "owed"][:20]:
        print(f"    {strip['concept']:<32} {strip['pattern']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
