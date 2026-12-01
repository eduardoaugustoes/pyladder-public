"""The wrong-answer gate (engine item E24): every atom proves it discriminates.

Each atom ships the ``example`` pair its authoring gate verified: a reference
answer that must pass its route and a known wrong answer (the plausible
habit, never a stub) that must fail it. This module is the one rule, used by
``atomctl``'s gate when an atom is written, by ``tools/wrong_answer_gate.py``
for a slice before it ships, and by the full sweep in
``tests/test_all_atoms_gradeable.py``:

* the wrong answer is present and is not the reference answer;
* the reference answer passes on every draw (seed) of the atom's pools;
* the wrong answer fails on every draw, and it fails **its route**: a failure
  that comes from the engine (a broken atom, a route the language lacks, a
  verdict nobody could read) proves nothing about the answer, so it does not
  count as failing.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from pyladder_sidecar.exercise_db import Atom
from pyladder_sidecar.grader import Grader, GradeRequest
from pyladder_sidecar.prompt_assembler import PromptAssembler

#: How a grade starts when the engine, not the answer, decided it. Each is a
#: reason the grader itself writes (``grader.py``, ``suites.py``).
ENGINE_FAILURES = (
    "the atom is broken",
    "no grading strategy for grader_type",
    "no test-suite route for",
    "atom has no run_spec",
    "grader could not read the sandbox verdict",
    "the atom's snippet did not run",
    "setup failed:",
)

#: The draw ``atomctl``'s gate grades with (``PromptAssembler`` seed).
AUTHORING_SEED = 12345


def engine_failure(reason: str) -> bool:
    """Whether a failed grade's ``reason`` says the engine could not grade."""
    return reason.lstrip().startswith(ENGINE_FAILURES)


def pair_problems(correct: str, wrong: str) -> list[str]:
    """What is wrong with the pair itself, before anything runs."""
    if not correct.strip():
        return ["no reference answer"]
    if not wrong.strip():
        return ["no known-wrong answer"]
    if wrong.strip() == correct.strip():
        return ["the known-wrong answer is the reference answer"]
    return []


def verdict_problems(correct_passed: bool, correct_reason: str,
                     wrong_passed: bool, wrong_reason: str) -> list[str]:
    """What the two grades show, as atomctl words it."""
    problems = []
    if not correct_passed:
        problems.append(f"known-correct answer was REJECTED ({correct_reason}) "
                        "— atom or answer is wrong")
    if wrong_passed:
        problems.append("known-wrong answer PASSED — grader does not discriminate")
    elif engine_failure(wrong_reason):
        problems.append(f"known-wrong answer failed only because the engine could not grade "
                        f"it ({wrong_reason}) — it never reached its route")
    return problems


def fill(source: str, name: Any, value: Any) -> str:
    """Fill ``{name}``/``{value}`` exactly as atomctl's gate does."""
    return source.replace("{name}", str(name)).replace("{value}", str(value))


def replay(grader: Grader, atom: Atom, example: dict[str, Any],
           seeds: Iterable[int]) -> str | None:
    """The first problem replaying ``example`` over ``seeds``, or ``None``.

    A pool of four names draws few distinct pairs, and a PHP grade is a
    process, so a pair already judged is not judged again.
    """
    correct, wrong = str(example.get("correct") or ""), str(example.get("wrong") or "")
    problems = pair_problems(correct, wrong)
    if problems:
        return problems[0]
    assembler = PromptAssembler()
    judged: set[tuple[str, str]] = set()
    for seed in seeds:
        prompt = assembler.assemble(atom, seed)
        pair = (fill(correct, prompt.name, prompt.value), fill(wrong, prompt.name, prompt.value))
        if pair in judged:
            continue
        judged.add(pair)
        bindings = {"name": prompt.name, "value": prompt.value}
        right = grader.grade(GradeRequest(atom=atom, source=pair[0], bindings=bindings))
        bad = grader.grade(GradeRequest(atom=atom, source=pair[1], bindings=bindings))
        problems = verdict_problems(right.passed, right.reason, bad.passed, bad.reason)
        if problems:
            return f"seed={seed} name={prompt.name!r} value={prompt.value!r}: {problems[0]}"
    return None
