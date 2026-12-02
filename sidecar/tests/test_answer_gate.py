"""Engine item E24: the wrong-answer gate, per atom and per slice.

Every atom ships a reference answer that must pass its route and a known wrong
answer that must fail it, on every draw. A wrong answer that "fails" because
the engine could not grade it (a broken atom, a route the language lacks)
never reached its route, so it proves nothing and is refused.
"""

from __future__ import annotations

import importlib.util
import subprocess
import sys
from pathlib import Path
from types import ModuleType

import pytest

from pyladder_sidecar import answer_gate
from pyladder_sidecar.exercise_db import Atom
from pyladder_sidecar.plugins.base import GradeResult
from pyladder_sidecar.plugins.php import sandbox

TOOLS = Path(__file__).resolve().parents[1] / "tools"


def atom(name_pool: list[str]) -> Atom:
    return Atom(id=1, rule="r", grader_type="run", name_pool=name_pool, value_pool=[1],
                difficulty=3, ladder_order=1, prerequisites=[], ast_matcher_spec={},
                prompt_template="p {name}", run_spec={"checks": []})


class FakeGrader:
    """Grades by a table of source -> (passed, reason), recording each call."""

    def __init__(self, table: dict[str, tuple[bool, str]]):
        self.table = table
        self.graded: list[str] = []

    def grade(self, request) -> GradeResult:
        self.graded.append(request.source)
        passed, reason = self.table[request.source]
        return GradeResult(passed=passed, reason=reason)


class DescribeEngineFailures:
    @pytest.mark.parametrize("reason", [
        "the atom is broken: exactly one choice must be what the snippet prints",
        "no grading strategy for grader_type 'mutants'",
        "no test-suite route for python",
        "atom has no run_spec to execute against",
        "grader could not read the sandbox verdict",
        "the atom's snippet did not run: x",
        "setup failed: Error: y",
    ])
    def it_knows_each_reason_the_engine_writes(self, reason):
        assert answer_gate.engine_failure(reason)

    @pytest.mark.parametrize("reason", [
        "", "Assertion failed", "your tests pass on code with a bug they should catch: x",
        "PHPUnit did not run your tests: Parse error: syntax error",
        "Parse error: syntax error, unexpected token \"def\" on line 1",
    ])
    def it_leaves_a_failure_of_the_answer_alone(self, reason):
        assert not answer_gate.engine_failure(reason)


class DescribeThePair:
    def it_accepts_two_different_answers(self):
        assert answer_gate.pair_problems("a", "b") == []

    @pytest.mark.parametrize(("correct", "wrong", "problem"), [
        ("a", "", "no known-wrong answer"),
        ("a", "  \n", "no known-wrong answer"),
        ("", "b", "no reference answer"),
        ("a", " a\n", "is the reference answer"),
    ])
    def it_refuses_a_missing_or_copied_wrong_answer(self, correct, wrong, problem):
        assert any(problem in p for p in answer_gate.pair_problems(correct, wrong))

    def it_refuses_a_wrong_answer_the_engine_failed(self):
        problems = answer_gate.verdict_problems(True, "", False, "the atom is broken: x")
        assert len(problems) == 1 and "never reached its route" in problems[0]

    def it_words_the_other_verdicts_as_atomctl_always_has(self):
        assert answer_gate.verdict_problems(True, "", False, "Assertion failed") == []
        assert answer_gate.verdict_problems(False, "boom", True, "") == [
            "known-correct answer was REJECTED (boom) — atom or answer is wrong",
            "known-wrong answer PASSED — grader does not discriminate",
        ]


class DescribeReplay:
    def it_replays_each_distinct_draw_once(self):
        grader = FakeGrader({"ok a": (True, ""), "bad a": (False, "no"),
                             "ok b": (True, ""), "bad b": (False, "no")})
        problem = answer_gate.replay(grader, atom(["a", "b"]),
                                     {"correct": "ok {name}", "wrong": "bad {name}"}, range(20))
        assert problem is None
        assert sorted(grader.graded) == ["bad a", "bad b", "ok a", "ok b"]

    def it_names_the_draw_that_fails(self):
        grader = FakeGrader({"ok a": (True, ""), "bad a": (False, "no"),
                             "ok b": (True, ""), "bad b": (True, "")})
        problem = answer_gate.replay(grader, atom(["a", "b"]),
                                     {"correct": "ok {name}", "wrong": "bad {name}"}, range(20))
        assert problem is not None
        assert "name='b'" in problem and "PASSED" in problem

    def it_refuses_a_pair_before_grading_it(self):
        grader = FakeGrader({})
        problem = answer_gate.replay(grader, atom(["a"]), {"correct": "ok"}, range(3))
        assert problem == "no known-wrong answer"
        assert grader.graded == []

    def it_needs_every_alternative_to_pass_every_draw(self):
        grader = FakeGrader({"ok a": (True, ""), "bad a": (False, "no"), "alt a": (True, ""),
                             "ok b": (True, ""), "bad b": (False, "no"), "alt b": (False, "too tight")})
        example = {"correct": "ok {name}", "wrong": "bad {name}", "alternatives": ["alt {name}"]}
        problem = answer_gate.replay(grader, atom(["a", "b"]), example, range(20))
        assert problem is not None
        assert "name='b'" in problem and "alternative 1 was REJECTED (too tight)" in problem

    @pytest.mark.parametrize(("alternatives", "problem"), [
        (["ok"], "alternative 1 repeats the reference or another alternative"),
        (["x", " x "], "alternative 2 repeats the reference or another alternative"),
        (["bad"], "alternative 1 is the known-wrong answer"),
        ([""], "alternative 1 is empty"),
        ("x", "alternatives must be a list of answers"),
    ])
    def it_refuses_alternatives_that_prove_nothing(self, alternatives, problem):
        assert answer_gate.alternative_problems("ok", "bad", alternatives) == [problem]


def load_atomctl(monkeypatch, plugin: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(f"atomctl_e24_{plugin}", TOOLS / "atomctl.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    monkeypatch.setattr(module, "PLUGIN", plugin)
    table = {"ok": (True, ""), "bad": (False, "the atom is broken: x"), "habit": (False, "no")}
    monkeypatch.setattr(module, "_run_grader", lambda atom, source: table[source])
    return module


RUN = {"grader_type": "run", "run_spec": {"checks": []}}


class DescribeTheAuthoringGate:
    def it_refuses_a_php_wrong_answer_the_engine_failed(self, monkeypatch):
        atomctl = load_atomctl(monkeypatch, "php")
        passed, notes = atomctl.gate(RUN, "ok", "bad")
        assert not passed and "never reached its route" in notes[0]
        assert atomctl.gate(RUN, "ok", "habit") == (True, [])

    def it_refuses_a_php_wrong_answer_equal_to_the_reference(self, monkeypatch):
        atomctl = load_atomctl(monkeypatch, "php")
        passed, notes = atomctl.gate(RUN, "ok", "ok")
        assert not passed and "is the reference answer" in notes[0]

    def it_keeps_pythons_gate_as_it_was(self, monkeypatch):
        atomctl = load_atomctl(monkeypatch, "python")
        assert atomctl.gate(RUN, "ok", "bad") == (True, [])

    def it_refuses_a_malformed_mutants_spec_before_grading(self, monkeypatch):
        atomctl = load_atomctl(monkeypatch, "php")
        passed, notes = atomctl.gate({"grader_type": "mutants", "run_spec": {}}, "ok", "habit")
        assert not passed and any("subject" in note for note in notes)


class DescribeTheSliceTool:
    @pytest.fixture(autouse=True)
    def needs_php(self):
        if sandbox.find_php() is None:
            pytest.skip("no php to run")

    def it_passes_a_shipped_slice(self):
        completed = subprocess.run(
            [sys.executable, str(TOOLS / "wrong_answer_gate.py"), "--language", "php", "--atoms", "1-3"],
            capture_output=True, text=True, check=False)
        assert completed.returncode == 0, completed.stdout + completed.stderr
        assert completed.stdout.strip().endswith("wrong-answer gate: 3 atom(s), 0 failing")

    def it_fails_on_an_empty_slice(self):
        completed = subprocess.run(
            [sys.executable, str(TOOLS / "wrong_answer_gate.py"), "--language", "php", "--atoms",
             "99999"], capture_output=True, text=True, check=False)
        assert completed.returncode == 1

    def it_reports_an_atom_whose_wrong_answer_passes(self, tmp_path, monkeypatch):
        spec = importlib.util.spec_from_file_location("wrong_answer_gate", TOOLS / "wrong_answer_gate.py")
        assert spec is not None and spec.loader is not None
        sys.path.insert(0, str(TOOLS))
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        language = module._language.resolve("php")
        monkeypatch.setattr(module.answer_gate, "verdict_problems",
                            lambda *a: ["known-wrong answer PASSED — grader does not discriminate"])
        checked, problems = module.check(language, range(1, 2))
        assert checked == 1
        assert problems and problems[0].startswith("A1 ") and "PASSED" in problems[0]

