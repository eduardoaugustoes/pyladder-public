"""Predict atoms (engine item E11): the learner says what a snippet prints.

A predict atom shows code and asks for its output, either typed exactly or as
the letter of one listed choice. Its ``run_spec`` holds the code, never the
answer::

    {"snippet": "<code>", "choices": ["<output>", ...]}   # choices optional

The truth is what the language's own runtime prints for the snippet, found at
grade time (:meth:`Grader._grade_predict`). An author never types it, so it
cannot be wrong or drift from the code. ``{name}``/``{value}`` fill the snippet
and the choices like any run_spec entry, so a value pool flips the answer and a
remembered one fails.

Matching is exact after trimming: CRLF becomes LF and the outer whitespace
goes. A letter is matched without case, because its case says nothing about
what the learner knows.

The prompt must show the snippet and letter every choice (``A) <choice>``)
verbatim, checked by :func:`spec_problems` before atomctl writes the atom: the
learner can only predict the code they are shown.

``"runtime": "hhvm"`` runs the snippet on hhvm instead of the language's own
runtime (E11 three-way, the Hack field): the snippet is a whole ``.hack``
file whose ``<<__EntryPoint>>`` prints, so a learner who knows the PHP result
types the Hack one. :func:`run_snippet` is the one place a snippet meets a
runtime; three-way cards (:mod:`pyladder_sidecar.recall.three_way`) use it too.
"""

from __future__ import annotations

from typing import Any

from pyladder_sidecar.plugins.base import (
    HackRun,
    LanguagePlugin,
    RunPayload,
    RuntimeUnavailable,
    RunVerdict,
)

GRADER_TYPE = "predict"

#: The one runtime a snippet may name; absent, it runs on the language's own.
HHVM = "hhvm"

#: Below three a lucky guess is indistinguishable from knowing (the deck rule,
#: ``validate_decks.MIN_OPTIONS``).
MIN_CHOICES = 3
LETTERS = "ABCDEFGH"


def run_snippet(plugin: LanguagePlugin, snippet: str, runtime: str | None = None) -> RunVerdict:
    """What ``snippet`` does as a whole program, on ``plugin``'s runtime or hhvm.

    Raises :class:`RuntimeUnavailable` when the runtime cannot be reached (no
    Hack route in this language, no docker), so a caller never mistakes a
    missing runtime for a snippet that failed.
    """
    payload = RunPayload(setup=(), checks=(), source=snippet)
    if runtime != HHVM:
        return plugin.run_checks(payload)
    run_hack = getattr(plugin, "run_hack", None)
    if run_hack is None:
        raise RuntimeUnavailable(f"no Hack route for {plugin.id}")
    verdict = run_hack(HackRun(payload=payload))
    return verdict.run if verdict.run is not None else RunVerdict(verdict=None)


def runs_on_hhvm(atom: dict[str, Any]) -> bool:
    """Whether ``atom`` is a predict atom whose snippet is Hack."""
    run_spec = atom.get("run_spec") or {}
    return atom.get("grader_type") == GRADER_TYPE and run_spec.get("runtime") == HHVM


def normalize(text: str) -> str:
    """``text`` as it is compared: LF line ends, no outer whitespace."""
    return text.replace("\r\n", "\n").strip()


def letter_line(index: int, choice: str) -> str:
    """How the prompt shows choice ``index``: ``B) int(5)``."""
    return f"{LETTERS[index]}) {choice}"


def expected_answer(output: str, choices: list[str]) -> str | None:
    """The answer that passes, given what the snippet printed.

    With choices, the letter of the one choice equal to the output; ``None``
    when no choice, or more than one, is: the atom cannot be answered.
    """
    printed = normalize(output)
    if not choices:
        return printed
    letters = [LETTERS[i] for i, choice in enumerate(choices) if normalize(choice) == printed]
    return letters[0] if len(letters) == 1 else None


def matches(answer: str, expected: str, *, lettered: bool) -> bool:
    typed = normalize(answer)
    return typed.upper() == expected if lettered else typed == expected


def spec_problems(atom: dict[str, Any]) -> list[str]:
    """Every reason a predict atom's spec cannot be graded or answered."""
    run_spec = atom.get("run_spec")
    if not isinstance(run_spec, dict):
        return ["a predict atom needs a run_spec with a snippet"]
    problems = []
    stray = sorted(set(run_spec) - {"snippet", "choices", "runtime"})
    if stray:
        problems.append(f"a predict run_spec holds only snippet, choices and runtime, not {stray}")
    if run_spec.get("runtime", HHVM) != HHVM:
        problems.append(f"run_spec.runtime may only be {HHVM!r} (absent: the language's own)")
    snippet = run_spec.get("snippet")
    if not isinstance(snippet, str) or not snippet.strip():
        return [*problems, "a predict atom needs a non-empty run_spec.snippet"]
    prompt = atom.get("prompt_template") or ""
    if snippet not in prompt:
        problems.append("the prompt does not show run_spec.snippet verbatim")
    choices = run_spec.get("choices")
    if choices is None:
        return problems
    if not isinstance(choices, list) or not all(isinstance(c, str) and c.strip() for c in choices):
        return [*problems, "choices must be a list of non-empty strings"]
    if not MIN_CHOICES <= len(choices) <= len(LETTERS):
        problems.append(f"choices must number {MIN_CHOICES} to {len(LETTERS)}")
    if len({normalize(c) for c in choices}) != len(choices):
        problems.append("choices repeat")
    problems += [
        f"the prompt does not letter a choice as {letter_line(i, c)!r}"
        for i, c in enumerate(choices[: len(LETTERS)])
        if letter_line(i, c) not in prompt
    ]
    return problems


def shown_code(atom: dict[str, Any]) -> str:
    """The code an atom puts in front of the learner, for the ladder checks.

    A predict atom's stored answer is output, not code; what it uses is its
    snippet. Every other atom uses the code of its verified answer.
    """
    if atom.get("grader_type") == GRADER_TYPE:
        run_spec = atom.get("run_spec") or {}
        return str(run_spec.get("snippet") or "")
    return str((atom.get("example") or {}).get("correct") or "")
