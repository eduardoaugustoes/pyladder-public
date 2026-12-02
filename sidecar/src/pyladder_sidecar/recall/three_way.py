"""Three-way cards (engine item E11): one idea in Python, PHP and Hack.

A ``three-way`` card holds three programs, never their output::

    {"id": "...", "shape": "three-way", "front": "...", "back": "...",
     "runs": {"python": "print(1 == '1')",
              "php": "var_dump(1 == '1');",
              "hack": "<<__EntryPoint>>\\nfunction main(): void { ... }"}}

The learner types what each prints, and each field is graded on its own
against what that language's real runtime prints: python, php 8.6, and hhvm
6.33 for Hack (a whole ``.hack`` file whose ``<<__EntryPoint>>`` prints). The
truth is found by running, as for a predict atom (:func:`predict.run_snippet`),
so no author types a result and a card cannot drift from its code. Matching
is :func:`predict.normalize` (CRLF to LF, outer whitespace dropped).

The deck validator checks the shape on load; running needs docker for Hack,
so it happens on first reveal (the server keeps the results per card) and in
the suite's gate over every shipped card.
"""

from __future__ import annotations

from typing import Any

from pyladder_sidecar import predict

SHAPE = "three-way"

#: The order the fields are shown, typed and graded in.
FIELDS = ("python", "php", "hack")
LABELS = {"python": "Python", "php": "PHP", "hack": "Hack"}

#: Which plug-in runs a field's program, and on which runtime.
_RUNTIMES: dict[str, tuple[str, str | None]] = {
    "python": ("python", None),
    "php": ("php", None),
    "hack": ("php", predict.HHVM),
}


class BrokenCard(Exception):
    """A program on the card did not run: the card is wrong, not the learner."""


def runs_problem(runs: Any) -> bool:
    """Whether ``runs`` is not one non-empty program per field."""
    return not (
        isinstance(runs, dict)
        and set(runs) == set(FIELDS)
        and all(isinstance(code, str) and code.strip() for code in runs.values())
    )


def results(runs: dict[str, str]) -> dict[str, str]:
    """What each field's program prints on its own runtime, normalized.

    Raises :class:`BrokenCard` when a program fails, and lets the runtime's
    ``RuntimeUnavailable`` through: neither is the learner's answer.
    """
    from pyladder_sidecar import plugins

    printed = {}
    for field in FIELDS:
        plugin_id, runtime = _RUNTIMES[field]
        run = predict.run_snippet(plugins.get(plugin_id), runs[field], runtime)
        verdict = run.verdict or {}
        if not verdict.get("passed"):
            reason = verdict.get("reason") or "no verdict"
            raise BrokenCard(f"the {field} program did not run: {reason}")
        printed[field] = predict.normalize(run.output)
    return printed


def check_typed(typed: Any) -> dict[str, str]:
    """``typed`` as one string per field, or ``ValueError``."""
    if not isinstance(typed, dict) or set(typed) != set(FIELDS) or not all(
        isinstance(value, str) for value in typed.values()
    ):
        raise ValueError("typed answers must be one string for each of python, php, hack")
    return typed


def grade(typed: Any, printed: dict[str, str]) -> dict[str, bool]:
    """Each field's verdict: the typed answer, normalized, is what it printed."""
    answers = check_typed(typed)
    return {field: predict.normalize(answers[field]) == printed[field] for field in FIELDS}


def as_text(typed: dict[str, str]) -> str:
    """The typed answers as one line, for the review log."""
    return " · ".join(f"{LABELS[field]}: {predict.normalize(typed[field])}" for field in FIELDS)


def question_runs(runs: tuple[tuple[str, str], ...]) -> list[dict[str, str]]:
    """The programs as the question carries them: field, label and code."""
    code = dict(runs)
    return [{"field": field, "label": LABELS[field], "code": code[field]}
            for field in FIELDS if field in code]
