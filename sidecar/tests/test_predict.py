"""Predict atoms (E11): the learner types what a snippet prints, or its letter.

The truth is never typed by an author: the grader runs the atom's snippet with
the real toolchain and compares the learner's answer to what it printed. The
spec checks keep the prompt and the graded snippet from drifting apart.
"""

from __future__ import annotations

import subprocess

import pytest

from pyladder_sidecar import plugins, predict
from pyladder_sidecar.exercise_db import Atom
from pyladder_sidecar.grader import Grader, GradeRequest
from pyladder_sidecar.plugins.hack import sandbox as hack_sandbox
from pyladder_sidecar.plugins.php import sandbox

SNIPPET = 'function f(int $x) { return $x; }\nvar_dump(f("{value}"));'
PROMPT = f"What does this print?\n\n{SNIPPET}"
CHOICES = ['string(1) "{value}"', "int({value})", "NULL"]
LETTERED = PROMPT + "\n\nA) " + CHOICES[0] + "\nB) " + CHOICES[1] + "\nC) " + CHOICES[2]


def an_atom(run_spec: dict, prompt: str = PROMPT) -> Atom:
    return Atom(
        id=1, rule="predict-coercion", grader_type="predict", name_pool=["x"],
        value_pool=["5"], difficulty=5, ladder_order=1, prerequisites=[],
        ast_matcher_spec={}, prompt_template=prompt, run_spec=run_spec,
    )


@pytest.fixture
def grade():
    if sandbox.find_php() is None:
        pytest.skip("no php to run")
    grader = Grader(plugins.get("php"))

    def run(atom: Atom, answer: str, value: str = "5"):
        return grader.grade(GradeRequest(atom=atom, source=answer, bindings={"name": "x", "value": value}))

    return run


class DescribeATypedAnswer:
    def it_passes_what_php_prints_after_trimming(self, grade):
        atom = an_atom({"snippet": SNIPPET})
        assert grade(atom, "int(5)").passed
        assert grade(atom, "  int(5)\r\n").passed

    def it_fails_the_python_answer_and_shows_what_php_prints(self, grade):
        result = grade(an_atom({"snippet": SNIPPET}), 'string(1) "5"')
        assert not result.passed
        assert "int(5)" in result.reason

    def it_follows_the_drawn_value_so_a_remembered_answer_fails(self, grade):
        atom = an_atom({"snippet": SNIPPET})
        assert grade(atom, "int(7)", value="7").passed
        assert not grade(atom, "int(5)", value="7").passed

    def it_never_runs_the_learners_answer(self, grade):
        result = grade(an_atom({"snippet": SNIPPET}), 'echo "int(5)";')
        assert not result.passed

    def it_reports_a_snippet_that_does_not_run_as_an_authoring_error(self, grade):
        result = grade(an_atom({"snippet": "var_dump(f(1));"}), "int(1)")
        assert not result.passed
        assert "snippet" in result.reason


class DescribeALetteredChoice:
    def it_passes_the_letter_of_the_choice_php_prints(self, grade):
        atom = an_atom({"snippet": SNIPPET, "choices": CHOICES}, LETTERED)
        assert grade(atom, "B").passed
        assert grade(atom, " b\n").passed

    def it_fails_another_letter_or_the_value_itself(self, grade):
        atom = an_atom({"snippet": SNIPPET, "choices": CHOICES}, LETTERED)
        assert not grade(atom, "A").passed
        assert not grade(atom, "int(5)").passed

    def it_refuses_choices_where_no_single_one_is_what_php_prints(self, grade):
        atom = an_atom({"snippet": SNIPPET, "choices": ["int(5)", "int(5)", "NULL"]}, LETTERED)
        result = grade(atom, "A")
        assert not result.passed
        assert "exactly one choice" in result.reason


def problems(run_spec: object, prompt: str = PROMPT) -> list[str]:
    return predict.spec_problems({"grader_type": "predict", "prompt_template": prompt, "run_spec": run_spec})


class DescribeTheSpecCheck:
    def it_accepts_a_snippet_the_prompt_shows(self):
        assert problems({"snippet": SNIPPET}) == []
        assert problems({"snippet": SNIPPET, "choices": CHOICES}, LETTERED) == []

    def it_refuses_a_missing_snippet_or_a_stray_check(self):
        assert problems({}) != []
        assert problems({"snippet": SNIPPET, "checks": ["assert(true);"]}) != []

    def it_refuses_a_prompt_that_does_not_show_the_snippet(self):
        assert any("prompt" in p for p in problems({"snippet": SNIPPET}, "What does f print?"))

    def it_refuses_choices_the_prompt_does_not_letter(self):
        found = problems({"snippet": SNIPPET, "choices": CHOICES}, PROMPT)
        assert any("A) " in p for p in found)

    def it_refuses_fewer_than_three_or_repeated_choices(self):
        assert problems({"snippet": SNIPPET, "choices": CHOICES[:2]}, LETTERED) != []
        assert problems({"snippet": SNIPPET, "choices": [CHOICES[0]] * 3}, LETTERED) != []


class DescribeShownCode:
    def it_is_the_snippet_for_a_predict_atom_and_the_answer_otherwise(self):
        assert predict.shown_code({"grader_type": "predict", "run_spec": {"snippet": "echo 1;"},
                                   "example": {"correct": "1"}}) == "echo 1;"
        assert predict.shown_code({"grader_type": "run", "example": {"correct": "$a = 1;"}}) == "$a = 1;"


class DescribeTheAtomctlGate:
    @pytest.fixture
    def atomctl(self, monkeypatch):
        import importlib.util
        from pathlib import Path

        path = Path(__file__).resolve().parents[1] / "tools" / "atomctl.py"
        spec = importlib.util.spec_from_file_location("atomctl_predict", path)
        assert spec is not None and spec.loader is not None
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        graded: list[str] = []
        monkeypatch.setattr(module, "_run_grader", lambda atom, source: (graded.append(source), (source == "ok", ""))[1])
        module.graded = graded
        return module

    def it_refuses_a_predict_atom_whose_prompt_hides_the_snippet_before_grading(self, atomctl):
        atom = {"grader_type": "predict", "prompt_template": "What does f print?", "run_spec": {"snippet": SNIPPET}}
        passed, notes = atomctl.gate(atom, "ok", "bad")
        assert not passed and any("prompt" in note for note in notes)
        assert atomctl.graded == []

    def it_grades_a_sound_predict_atom_as_usual(self, atomctl):
        atom = {"grader_type": "predict", "prompt_template": PROMPT, "run_spec": {"snippet": SNIPPET}}
        assert atomctl.gate(atom, "ok", "bad") == (True, [])

    def it_gates_a_real_predict_atom_with_php(self, grade, monkeypatch):
        import importlib.util
        from pathlib import Path

        path = Path(__file__).resolve().parents[1] / "tools" / "atomctl.py"
        spec = importlib.util.spec_from_file_location("atomctl_predict_real", path)
        assert spec is not None and spec.loader is not None
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        monkeypatch.setattr(module, "PLUGIN", "php")
        atom = {"rule": "predict-coercion", "grader_type": "predict", "name_pool": ["x"],
                "value_pool": ["5"], "prompt_template": PROMPT, "run_spec": {"snippet": SNIPPET}}
        assert module.gate(atom, "int({value})", 'string(1) "{value}"') == (True, [])
        passed, notes = module.gate(atom, 'string(1) "{value}"', "int({value})")
        assert not passed and len(notes) == 2


# E11 three-way, the Hack field: a predict atom may run its snippet on hhvm
# (``run_spec.runtime: "hhvm"``), so the learner types the Hack result whose
# PHP result they know (concept #100). The snippet is a whole ``.hack`` file;
# its ``<<__EntryPoint>>`` prints the output.
def docker_ready() -> bool:
    docker = hack_sandbox.find_docker()
    if docker is None:
        return False
    try:
        found = subprocess.run([docker, "image", "inspect", hack_sandbox.IMAGE], capture_output=True,
                               timeout=30, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return False
    return found.returncode == 0


needs_hhvm = pytest.mark.skipif(not docker_ready(), reason="no docker with the pinned hhvm image")

HACK_SNIPPET = "<<__EntryPoint>>\nfunction main(): void {\n  \\var_dump('1' == '01');\n}"
HACK_PROMPT = f"What does this Hack program print?\n\n{HACK_SNIPPET}"


def hack_atom(run_spec: dict) -> Atom:
    return Atom(
        id=1, rule="predict-hack-equals", grader_type="predict", name_pool=["x"],
        value_pool=["5"], difficulty=5, ladder_order=1, prerequisites=[],
        ast_matcher_spec={}, prompt_template=HACK_PROMPT, run_spec=run_spec,
    )


class DescribeAHackSnippet:
    def it_accepts_hhvm_as_the_only_other_runtime(self):
        assert problems({"snippet": SNIPPET, "runtime": "hhvm"}) == []
        assert any("runtime" in p for p in problems({"snippet": SNIPPET, "runtime": "python"}))

    def it_is_a_hack_atom_only_with_the_hhvm_runtime(self):
        assert predict.runs_on_hhvm({"grader_type": "predict", "run_spec": {"snippet": "x", "runtime": "hhvm"}})
        assert not predict.runs_on_hhvm({"grader_type": "predict", "run_spec": {"snippet": "x"}})
        assert not predict.runs_on_hhvm({"grader_type": "run", "run_spec": {"runtime": "hhvm"}})

    def it_reports_a_missing_hack_runtime_as_unavailable_not_as_a_wrong_answer(self, monkeypatch):
        from pyladder_sidecar import answer_gate

        monkeypatch.setattr(hack_sandbox, "find_docker", lambda: None)
        result = Grader(plugins.get("php")).grade(GradeRequest(
            atom=hack_atom({"snippet": HACK_SNIPPET, "runtime": "hhvm"}), source="bool(false)",
            bindings={"name": "x", "value": "5"}))
        assert not result.passed
        assert answer_gate.engine_failure(result.reason)

    def it_has_no_hack_route_in_a_language_without_one(self):
        result = Grader(plugins.get("python")).grade(GradeRequest(
            atom=hack_atom({"snippet": HACK_SNIPPET, "runtime": "hhvm"}), source="bool(false)",
            bindings={"name": "x", "value": "5"}))
        assert not result.passed and result.reason == "no Hack route for python"

    @needs_hhvm
    def it_grades_the_hack_result_not_the_php_one(self):
        grader = Grader(plugins.get("php"))

        def graded(answer: str) -> bool:
            return grader.grade(GradeRequest(
                atom=hack_atom({"snippet": HACK_SNIPPET, "runtime": "hhvm"}), source=answer,
                bindings={"name": "x", "value": "5"})).passed

        # PHP 8 says bool(true): both are numeric strings. HHVM 6.33 compares
        # them as strings.
        assert graded("bool(false)")
        assert not graded("bool(true)")
