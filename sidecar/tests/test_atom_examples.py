"""Every atom carries an executable example, and every example is re-run here.

The curriculum used to keep only ``reference_structures`` — a handful of coarse
vocabulary terms harvested from a solution that was then thrown away. That was
not enough to answer the two questions that matter: *is this atom still
gradeable?* and *what machinery does it actually require?* ``decorator`` cannot
distinguish ``@property`` from ``@runtime_checkable``, and nothing could be
re-run to find out.

So each atom now stores the ``(correct, wrong)`` pair that passed the gate at
authoring time, and this module replays every one of them through the REAL
grader: correct must PASS, wrong must FAIL. An atom whose example has rotted —
because the run_spec changed, or the asserts were tightened — fails here rather
than waiting to be discovered by a learner mid-drill.

:func:`test_every_atom_carries_an_example` is the ratchet. It holds coverage at
a recorded floor so the number can only go up; when the backfill completes the
floor becomes 367 and examples are mandatory outright.
"""

from __future__ import annotations

import functools
import json
from pathlib import Path
from typing import Any

import pytest

from pyladder_sidecar import parallel
from pyladder_sidecar.exercise_db import Atom
from pyladder_sidecar.grader import Grader, GradeRequest, GradeResult
from pyladder_sidecar.prompt_assembler import PromptAssembler

CURRICULUM = Path(__file__).resolve().parents[2] / "curriculum" / "atoms-live.json"

# The seed atomctl grades with, so a stored example is replayed against the very
# same draw that verified it. A different seed draws a different name and the
# example would be judged against a prompt it was never written for.
SEED = 12345

# The backfill is complete: every atom carries an example, so this is no longer a
# ratchet but a flat requirement. A new atom without a verified pair fails here.
MINIMUM_ATOMS_WITH_EXAMPLES = 367


def _load_atoms() -> list[dict[str, Any]]:
    data = json.loads(CURRICULUM.read_text())
    return data if isinstance(data, list) else data["atoms"]


def _to_atom(d: dict[str, Any]) -> Atom:
    """Rebuild the runtime Atom from its curriculum JSON record."""
    return Atom(
        id=d["id"], rule=d["rule"], grader_type=d["grader_type"],
        name_pool=d["name_pool"], value_pool=d["value_pool"],
        difficulty=d.get("difficulty", 5), ladder_order=d.get("ladder_order", 9999),
        prerequisites=d.get("prerequisites", []),
        ast_matcher_spec=d.get("ast_matcher_spec", {}),
        prompt_template=d["prompt_template"], run_spec=d.get("run_spec"),
        track=d.get("track", "general-purpose"), category=d.get("category", "Other"),
        tier=d.get("tier", "medium"),
    )


def _grade(grader: Grader, record: dict[str, Any], source: str):
    """Grade one stored example exactly as atomctl's gate does."""
    atom = _to_atom(record)
    assembled = PromptAssembler().assemble(atom, seed=SEED)
    filled = source.replace("{name}", str(assembled.name)).replace(
        "{value}", str(assembled.value)
    )
    return grader.grade(GradeRequest(
        atom=atom, source=filled,
        bindings={"name": assembled.name, "value": assembled.value},
    ))


@functools.cache
def stored_example_grades() -> dict[tuple[int, str], GradeResult]:
    """Every stored example half, graded once with :func:`_grade`, by (atom id, half).

    This module and ``test_goldens`` judge the same stored halves at the same
    seed, so they share one grading of each, run on parallel threads.
    """
    halves = [(record, half) for record in _load_atoms() for half in ("correct", "wrong")
              if (record.get("example") or {}).get(half)]
    grader = Grader()
    results = parallel.ordered_map(
        lambda job: _grade(grader, job[0], job[0]["example"][job[1]]), halves)
    grades = {(record["id"], half): result for (record, half), result in zip(halves, results)}
    assert len(grades) == len(halves), "two atoms share an id"
    return grades


@pytest.fixture(scope="module")
def atoms() -> list[dict[str, Any]]:
    return _load_atoms()


@pytest.fixture(scope="module")
def with_examples(atoms: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [a for a in atoms if a.get("example", {}).get("correct")]


def test_every_atom_carries_an_example(atoms, with_examples):
    """Examples are mandatory: every atom must ship a verified pair."""
    missing = [f"A{a['id']} {a['rule']}" for a in atoms
               if not a.get("example", {}).get("correct")]
    print(f"\nexamples: {len(with_examples)}/{len(atoms)} atoms")
    detail = "\n".join(f"  {m}" for m in missing)
    assert not missing, (
        f"{len(missing)} atoms carry no example. Author one with a known-correct "
        f"and known-wrong answer and add it through atomctl, which gates the pair "
        f"before storing it:\n{detail}"
    )
    assert len(with_examples) >= MINIMUM_ATOMS_WITH_EXAMPLES, (
        f"example coverage fell to {len(with_examples)}, below "
        f"{MINIMUM_ATOMS_WITH_EXAMPLES} — a stored example was dropped."
    )


def test_stored_correct_examples_still_pass(with_examples):
    """The correct half of every stored example must still grade as a PASS."""
    grades = stored_example_grades()
    broken: dict[str, str] = {}
    for atom in with_examples:
        result = grades[(atom["id"], "correct")]
        if not result.passed:
            broken[f"A{atom['id']} {atom['rule']}"] = result.reason[:120]
    detail = "\n".join(f"  {k}: {v}" for k, v in sorted(broken.items()))
    assert not broken, (
        f"{len(broken)} stored CORRECT examples no longer pass their own "
        f"grader — the atom changed under them:\n{detail}"
    )


def test_run_specs_do_not_hardcode_a_name_the_assembler_may_not_draw(atoms):
    """A run_spec must reference {name}, never one pool entry spelled out.

    A20 atoms in the DSA block hardcoded ``name_pool[0]`` in their signature and
    asserts while the prompt asked for whichever name was drawn. On 9 of 12 seeds
    the learner was told to write ``warmer_wait`` and graded against calls to
    ``daily_temperatures`` — a correct answer marked wrong, with no way to tell
    why. Templating is what makes every draw gradeable.
    """
    offenders = []
    for atom in atoms:
        run_spec = atom.get("run_spec")
        pool = atom.get("name_pool") or []
        if not isinstance(run_spec, dict) or len(pool) < 2:
            continue
        blob = (run_spec.get("signature") or "") + "\n" + "\n".join(
            run_spec.get("asserts") or []
        )
        if "{name}" in blob:
            continue
        if pool[0] in blob:
            offenders.append(f"A{atom['id']} {atom['rule']} (hardcodes {pool[0]!r})")
    detail = "\n".join(f"  {o}" for o in offenders)
    assert not offenders, (
        f"{len(offenders)} run_specs hardcode one pool name, so every other draw "
        f"grades a correct answer as wrong:\n{detail}"
    )


def test_stored_wrong_examples_still_fail(with_examples):
    """The wrong half must still FAIL, or the atom stopped discriminating."""
    grades = stored_example_grades()
    undiscriminating: dict[str, str] = {}
    for atom in with_examples:
        wrong = atom["example"].get("wrong")
        if not wrong:
            continue
        result = grades[(atom["id"], "wrong")]
        if result.passed:
            undiscriminating[f"A{atom['id']} {atom['rule']}"] = (
                "known-wrong answer PASSED"
            )
    detail = "\n".join(f"  {k}: {v}" for k, v in sorted(undiscriminating.items()))
    assert not undiscriminating, (
        f"{len(undiscriminating)} atoms accepted their own known-WRONG example, "
        f"so the grader no longer discriminates:\n{detail}"
    )
