"""Goldens: today's behaviour, pinned byte for byte (plan S0.2, constraint C10).

The multi-language refactor (Phases 1-2) moves loaders, the grader and the prompt
assembler behind a language plug-in, and must change nothing a learner can see.
The other tests pin pass/fail only. These pin the bytes: every prompt draw, every
stored example's full verdict, every curriculum path and the default DB path.

``tests/goldens/`` holds the recorded files. ``--regen-goldens`` rewrites them
from the current code. It is FORBIDDEN during Phases 1-2: there, a golden that
changes is a regression to find, never a file to re-record.

Excluded on purpose:
- ``GradeResult.type_verdict``: it carries mypy's output, which depends on the
  installed mypy and its cache. Only whether a verdict is present is recorded;
  that follows from the source alone (``typecheck.worth_checking``).
- ``reason`` of the wrong half of A490, A491 and A492 (see
  ``HASH_ORDERED_WRONG_REASONS``). Measured over 3 fresh-process regens.
"""

from __future__ import annotations

import dataclasses
import json
from pathlib import Path
from typing import Any

import pytest
from test_atom_examples import SEED, _load_atoms, _to_atom, stored_example_grades

from pyladder_sidecar.curriculum_root import default_root
from pyladder_sidecar.exercise_db import SCHEMA_VERSION
from pyladder_sidecar.grader import GradeResult
from pyladder_sidecar.prompt_assembler import PromptAssembler
from pyladder_sidecar.server import _parse_db_path

GOLDENS = Path(__file__).resolve().parent / "goldens"
REPO = Path(__file__).resolve().parents[2]
PROMPT_SEEDS = (1, 7, 12345)

#: Each stored wrong answer here is ``list(set(items))``. It fails every time,
#: but WHICH assert fails first depends on the iteration order of a set of
#: strings, and that follows the per-process string hash seed. Three regens in
#: fresh processes gave three different first-failing asserts. ``passed`` and
#: every other field stay pinned; only this one string is not recorded.
HASH_ORDERED_WRONG_REASONS = frozenset({490, 491, 492})
EXCLUDED = "<excluded: first failing assert depends on string hash order>"


def _dump(data: Any) -> str:
    return json.dumps(data, indent=2, ensure_ascii=False, sort_keys=True) + "\n"


def build_prompts(atoms: list[dict[str, Any]]) -> dict[str, Any]:
    assembler = PromptAssembler()
    golden: dict[str, Any] = {}
    for record in atoms:
        atom = _to_atom(record)
        draws = {}
        for seed in PROMPT_SEEDS:
            assembled = assembler.assemble(atom, seed=seed)
            draws[str(seed)] = {
                "prompt": assembled.prompt, "name": assembled.name, "value": assembled.value,
            }
        golden[str(record["id"])] = draws
    return golden


def _serialize(result: GradeResult, *, hash_ordered_reason: bool) -> dict[str, Any]:
    fields = dataclasses.asdict(result)
    fields.pop("type_verdict")
    if hash_ordered_reason:
        fields["reason"] = EXCLUDED
    fields["type_verdict_present"] = result.type_verdict is not None
    return fields


def build_verdicts(atoms: list[dict[str, Any]]) -> dict[str, Any]:
    """Each stored example's verdict, graded by ``test_atom_examples._grade``.

    The grades are the ones ``test_atom_examples`` asserts on, made once
    (``stored_example_grades``); the source recorded beside each is rebuilt here.
    """
    grades = stored_example_grades()
    assembler = PromptAssembler()
    golden: dict[str, Any] = {}
    for record in atoms:
        example = record.get("example") or {}
        atom = _to_atom(record)
        assembled = assembler.assemble(atom, seed=SEED)
        halves = {}
        for half in ("correct", "wrong"):
            if not example.get(half):
                continue
            source = example[half].replace("{name}", str(assembled.name)).replace(
                "{value}", str(assembled.value)
            )
            result = grades[(record["id"], half)]
            hash_ordered = half == "wrong" and record["id"] in HASH_ORDERED_WRONG_REASONS
            halves[half] = {
                "source": source,
                "result": _serialize(result, hash_ordered_reason=hash_ordered),
            }
        golden[str(record["id"])] = halves
    return golden


def build_paths(monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    """The six curriculum loaders, and the DB the app opens (cwd ``sidecar/``, no args).

    The loaders all read through the default root (``test_curriculum_root`` pins
    the zero-argument ones to it), so the root is what is recorded here.
    """
    root = default_root()
    loaders = {
        "atoms": root.atoms_path(),
        "concepts": root.concepts_path(),
        "apply_problems": root.apply_problems_path(),
        "exercises": root.exercises_dir(),
        "decks": root.decks_dir(),
        "psl_symbols": root.psl_symbols_path(),
    }
    monkeypatch.chdir(REPO / "sidecar")
    database = _parse_db_path([])
    return {
        "loaders": {key: str(path.resolve().relative_to(REPO)) for key, path in loaders.items()},
        "default_db": {
            "argument": str(database),
            "resolved": str(database.resolve().relative_to(REPO)),
        },
    }


def _compare(request: pytest.FixtureRequest, filename: str, actual: dict[str, Any]) -> None:
    path = GOLDENS / filename
    if request.config.getoption("--regen-goldens"):
        GOLDENS.mkdir(exist_ok=True)
        path.write_text(_dump(actual), encoding="utf-8")
    recorded = path.read_text(encoding="utf-8")
    expected = json.loads(recorded)
    normalized = json.loads(_dump(actual))
    changed = sorted(k for k in expected.keys() | normalized.keys()
                     if expected.get(k) != normalized.get(k))
    detail = "\n".join(
        f"  {k}:\n    golden: {expected.get(k)!r}\n    now:    {normalized.get(k)!r}"
        for k in changed[:3]
    )
    assert not changed, (
        f"{filename}: {len(changed)} entries differ from the golden ({changed[:20]}):\n{detail}"
    )
    assert _dump(actual) == recorded, f"{filename}: same data, different bytes"


@pytest.fixture(scope="module")
def atoms() -> list[dict[str, Any]]:
    return _load_atoms()


def test_schema_version_is_still_3():
    """A bump runs ``_create_schema``, which drops ``memory_state`` (plan guardrail 1)."""
    assert SCHEMA_VERSION == 3


def test_prompts_match_golden(request, atoms):
    _compare(request, "prompts.json", build_prompts(atoms))


def test_verdicts_match_golden(request, atoms):
    _compare(request, "verdicts.json", build_verdicts(atoms))


def test_paths_match_golden(request, monkeypatch):
    _compare(request, "paths.json", build_paths(monkeypatch))
