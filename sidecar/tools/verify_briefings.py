#!/usr/bin/env python3
"""Hold briefing code to the same bar as an atom's example: it must RUN.

An atom cannot enter the curriculum without a correct/wrong pair that the real
grader accepts — ``atomctl`` refuses to write one otherwise. Concept briefings
had no such gate. They are authored prose with code beside it, shown to the
learner as fact, and never executed: 22 of 94 blocks raise ``NameError`` on
sight, and only 20 assert anything at all. A briefing that cannot run is worse
than no briefing, because the learner copies it.

This applies the atom standard, in three ascending grades:

``broken``    the block raises. Nothing to defend — the screen shows code that
              cannot work. Usually a missing import, or a name the fragment
              never defines.
``inert``     the block runs but asserts nothing. It cannot be wrong, because it
              claims nothing. An atom example proves itself by passing a grader;
              a briefing block proves itself by asserting the behaviour it
              teaches.
``verified``  the block runs AND asserts. This is the bar.

Fragments are not exempt. ``for key, value in mapping.items():`` with no
``mapping`` illustrates a shape, but the learner cannot paste it and watch it
work, and nothing stops it drifting from what the atoms actually require.
Defining the two lines of setup costs little and makes the claim checkable.

Each language's blocks run in that language (C9). Python's run in a fresh
interpreter, exactly as before the plug-ins existed: the briefing ratchets
were measured that way, and the Python plug-in's sandbox caps CPU at 2 s, so
moving them would change verdicts with nothing to check the change against.
Every other language runs through its plug-in's runner (``run_checks``): for
PHP that is real ``php`` under the same limits an answer gets.

Usage:
    verify_briefings.py                 # summary; exit 1 if any block is broken
    verify_briefings.py --concept <key> # one concept's blocks, with output
    verify_briefings.py --grade inert   # list blocks at one grade
    verify_briefings.py --json          # machine-readable, for a hook or CI
    verify_briefings.py --strict        # exit 1 unless every block is verified
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
CONCEPTS = REPO / "curriculum" / "concepts.json"
PYTHON = REPO.parent / ".venv" / "bin" / "python3"
TIMEOUT_SECONDS = 15

PLUGIN = "python"

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _language

from pyladder_sidecar import plugins
from pyladder_sidecar.plugins.base import RunPayload


def _use(language: _language.Language) -> None:
    """Read and run ``language``'s briefings instead of Python's (``--language``)."""
    global CONCEPTS, PLUGIN
    CONCEPTS = language.curriculum.concepts_path()
    PLUGIN = language.plugin


def _load() -> list[dict]:
    data = json.loads(CONCEPTS.read_text())
    return data if isinstance(data, list) else data.get("concepts", data)


def grade_block(code: str, setup: str = "") -> tuple[str, str]:
    """Run one block (after its ``setup``) in the current language. Returns (grade, detail)."""
    if PLUGIN != "python":
        return _grade_with_plugin(code, setup)
    code = f"{setup}\n{code}" if setup else code
    interpreter = str(PYTHON) if PYTHON.exists() else sys.executable
    try:
        result = subprocess.run(
            [interpreter, "-c", code],
            capture_output=True, text=True, timeout=TIMEOUT_SECONDS,
        )
    except subprocess.TimeoutExpired:
        return "broken", f"did not finish in {TIMEOUT_SECONDS}s"
    if result.returncode != 0:
        last = (result.stderr.strip().splitlines() or [""])[-1]
        return "broken", last
    if not _claims_something(code):
        return "inert", "runs but asserts nothing"
    return "verified", ""


def _grade_with_plugin(code: str, setup: str) -> tuple[str, str]:
    """Run one block through the current plug-in's runner, with no checks.

    The block's own assertions are the claim, so it runs as the learner's
    source; ``setup`` runs first, as an answer's setup does.
    """
    payload = RunPayload(setup=(setup,) if setup else (), checks=(), source=code)
    result = plugins.get(PLUGIN).run_checks(payload)
    if result.timed_out:
        return "broken", "did not finish within the runner's limits"
    verdict = result.verdict or {}
    if not verdict.get("passed"):
        reason = str(verdict.get("reason") or f"runner exited {result.exit_code} with no verdict")
        return "broken", (reason.strip().splitlines() or [""])[-1]
    if not ("assert" in code or "throw new AssertionError" in code):
        return "inert", "runs but asserts nothing"
    return "verified", ""


def _claims_something(code: str) -> bool:
    """Whether the block proves anything, not merely whether it says ``assert``.

    Failure-first teaching hits this: a block that demonstrates a bug with

        try:
            broken()
        except TypeError as exc:
            ...
        else:
            raise AssertionError("expected TypeError")

    makes a checkable claim — it fails loudly if the bug stops happening — but a
    bare substring test for ``assert`` scores it inert and pushes the author
    toward weaker code to satisfy the grader.
    """
    return "assert" in code or "raise AssertionError" in code


def _sections(concept: dict):
    """Every section of a concept that could carry code, tagged by screen.

    Walking ``entry`` alone was a hole waiting to open. Mastery screens are
    prose today — headline, earned, unlocks — so nothing was ungraded, but the
    verifier had no way to notice if a ``code`` field appeared there tomorrow:
    it would render to the learner and never run. Enumerating both screens
    means the gate covers whatever the curriculum grows into.
    """
    for screen in ("entry", "mastery"):
        for section in (concept.get(screen) or {}).get("sections", []):
            yield screen, section


def verify() -> dict:
    blocks = []
    for concept in _load():
        for screen, section in _sections(concept):
            code = section.get("code")
            if not code:
                continue
            # ``setup`` holds the fakes and imports a block needs to RUN but the
            # learner does not need to READ: a stub HTTP session teaches nothing
            # about status triage, yet without one the block cannot execute
            # offline. Running setup+code keeps the assertion honest while
            # ``code`` stays the barely-necessary example.
            setup = section.get("setup", "")
            grade, detail = grade_block(code, setup)
            blocks.append({
                "concept": concept["key"],
                "screen": screen,
                "heading": section.get("heading", ""),
                "grade": grade,
                "detail": detail,
                "shown_lines": len(code.strip().splitlines()),
                "setup_lines": len(setup.strip().splitlines()) if setup else 0,
            })
    counts = {g: sum(1 for b in blocks if b["grade"] == g)
              for g in ("verified", "inert", "broken")}
    return {"blocks": blocks, "counts": counts, "total": len(blocks)}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--concept", help="show one concept's blocks")
    parser.add_argument("--grade", choices=("verified", "inert", "broken"),
                        help="list every block at one grade")
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--strict", action="store_true",
                        help="exit 1 unless every block is verified")
    _language.add_arguments(parser)
    args = parser.parse_args()
    if _language.explicit(args):
        _use(_language.from_args(args))

    report = verify()
    blocks, counts = report["blocks"], report["counts"]

    if args.json:
        print(json.dumps(report, indent=2, ensure_ascii=False))
    elif args.concept:
        rows = [b for b in blocks if b["concept"] == args.concept]
        if not rows:
            print(f"no briefing code for {args.concept!r}")
            return 1
        for block in rows:
            print(f"[{block['grade']:^8}] {block['heading']}")
            if block["detail"]:
                print(f"           {block['detail']}")
    elif args.grade:
        for block in [b for b in blocks if b["grade"] == args.grade]:
            print(f"{block['concept']:<34} {block['heading'][:38]:<40} {block['detail'][:50]}")
    else:
        print(f"briefing code blocks: {report['total']}")
        print(f"  verified (runs and asserts): {counts['verified']}")
        print(f"  inert    (runs, proves nothing): {counts['inert']}")
        print(f"  broken   (raises on sight): {counts['broken']}")
        for block in [b for b in blocks if b["grade"] == "broken"][:12]:
            print(f"    {block['concept']}/{block['heading'][:30]}: {block['detail'][:60]}")

    if counts["broken"]:
        return 1
    if args.strict and counts["inert"]:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
