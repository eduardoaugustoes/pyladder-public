"""Engine item E17: the timing-ratio grader.

A ``run`` or ``hhvm-run`` atom may also hold the answer to a speed-up, graded
as a ratio against the atom's own slow version, never as an absolute time::

    "timing": {"new": "for ($i = 0; $i < 800; $i++) first($rows);",
               "old": "for ($i = 0; $i < 800; $i++) old_first($rows);",
               "max_ratio": 0.25}

``old`` calls the slow version the atom defines (in setup for PHP, in a
fixture file for Hack); ``new`` calls the learner's. Once every check has
passed, the runner times the two statements in turn, three rounds each, in
the checks' scope. The grade passes when the fastest ``new`` round takes
less than ``max_ratio`` of the fastest ``old`` round. ``max_ratio`` is one of
the design's two thresholds (0.25 for a quadratic fix, 0.75 for overlapped
waits), and the old version must take at least 100 ms, or the ratio means
nothing. The learner is told the ratio, never a time.
"""

from __future__ import annotations

import pytest
from test_hack_runtime import docker_ready

from pyladder_sidecar import answer_gate, hack, plugins, timing
from pyladder_sidecar.exercise_db import Atom
from pyladder_sidecar.grader import Grader, GradeRequest
from pyladder_sidecar.plugins.base import (
    GradeResult,
    RunPayload,
    RunVerdict,
    run_payload,
)
from pyladder_sidecar.plugins.hack import sandbox as hack_sandbox
from pyladder_sidecar.plugins.php import sandbox

# The #118 shape, measured on php 8.6 -n: 800 calls that write a by-value
# parameter of 100000 ints take about 160 ms; 800 that only read it, 0.02 ms.
COPY_SETUP = [
    "$rows = range(1, 100000);",
    "function old_first(array $xs): int { $xs[0] = 0; return $xs[1]; }",
]
COPY_TIMING = {
    "new": "for ($i = 0; $i < 800; $i++) { first($rows); }",
    "old": "for ($i = 0; $i < 800; $i++) { old_first($rows); }",
    "max_ratio": 0.25,
}
COPY_SPEC = {
    "setup": COPY_SETUP,
    "checks": ["assert(first([5, 6, 7]) === 6)", "assert(first($rows) === 2)"],
    "timing": COPY_TIMING,
}
FAST = "function first(array $xs): int { return $xs[1]; }"
SLOW = "function first(array $xs): int { $xs[0] = 0; return $xs[1]; }"
WRONG = "function first(array $xs): int { return $xs[0]; }"


def php_atom(run_spec: dict, grader_type: str = "run") -> Atom:
    return Atom(
        id=1, rule="r", grader_type=grader_type, name_pool=["first"], value_pool=[7],
        difficulty=5, ladder_order=1, prerequisites=[], ast_matcher_spec={},
        prompt_template="p", run_spec=run_spec,
    )


def timed(new: list[float], old: list[float]) -> RunVerdict:
    return RunVerdict(verdict={"passed": True, "timing": {"new": new, "old": old}})


PASSED = GradeResult(passed=True)


class DescribeTheSpecGate:
    def it_accepts_both_thresholds_on_run_and_hhvm_run(self):
        assert timing.spec_problems({"grader_type": "run", "run_spec": COPY_SPEC}) == []
        overlap = {**COPY_SPEC, "timing": {**COPY_TIMING, "max_ratio": 0.75}}
        assert timing.spec_problems({"grader_type": "hhvm-run", "run_spec": overlap}) == []

    def it_says_nothing_about_an_atom_without_timing(self):
        assert timing.spec_problems({"grader_type": "predict", "run_spec": {"snippet": "x"}}) == []

    @pytest.mark.parametrize("route", ["predict", "phpunit", "mutants", "hh-typecheck", "parse"])
    def it_refuses_timing_on_any_other_route(self, route):
        problems = timing.spec_problems({"grader_type": route, "run_spec": COPY_SPEC})
        assert any("run or hhvm-run atom only" in p for p in problems)

    @pytest.mark.parametrize("ratio", [0.5, 1, 0.1, "0.25", None])
    def it_refuses_any_threshold_but_the_designs_two(self, ratio):
        spec = {**COPY_SPEC, "timing": {**COPY_TIMING, "max_ratio": ratio}}
        problems = timing.spec_problems({"grader_type": "run", "run_spec": spec})
        assert any("max_ratio" in p for p in problems)

    @pytest.mark.parametrize("side", ["new", "old"])
    def it_refuses_a_missing_or_empty_statement(self, side):
        for value in ("", "  ", None, ["x"]):
            spec = {**COPY_SPEC, "timing": {**COPY_TIMING, side: value}}
            problems = timing.spec_problems({"grader_type": "run", "run_spec": spec})
            assert any(f"timing.{side}" in p for p in problems)

    def it_refuses_an_absolute_time_or_any_stray_key(self):
        spec = {**COPY_SPEC, "timing": {**COPY_TIMING, "max_seconds": 0.1}}
        problems = timing.spec_problems({"grader_type": "run", "run_spec": spec})
        assert any("max_seconds" in p for p in problems)

    def it_refuses_a_timing_that_is_not_an_object(self):
        problems = timing.spec_problems({"grader_type": "run",
                                         "run_spec": {**COPY_SPEC, "timing": "fast"}})
        assert problems

    def it_holds_a_hack_atoms_timing_in_the_hack_spec(self):
        bad = {**OVERLAP_SPEC, "timing": {**OVERLAP_SPEC["timing"], "max_ratio": 0.5}}
        assert any("max_ratio" in p for p in hack.spec_problems(
            {"grader_type": "hhvm-run", "run_spec": bad}))
        assert hack.spec_problems({"grader_type": "hhvm-run", "run_spec": OVERLAP_SPEC}) == []
        typecheck = {**OVERLAP_SPEC, "expect_errors": []}
        assert any("timing" in p for p in hack.spec_problems(
            {"grader_type": "hh-typecheck", "run_spec": typecheck}))

    def it_refuses_a_timed_atom_without_checks(self):
        # A fast wrong answer (`return 0;`) would pass on speed alone.
        spec = {**COPY_SPEC, "checks": []}
        problems = timing.spec_problems({"grader_type": "run", "run_spec": spec})
        assert any("checks" in p for p in problems)


class DescribeTheJudge:
    def it_passes_a_ratio_under_the_threshold(self):
        assert timing.judge(PASSED, timed([0.01, 0.01, 0.01], [0.2, 0.2, 0.2]), 0.25).passed

    def it_fails_a_ratio_at_or_over_the_threshold_naming_only_the_ratio(self):
        result = timing.judge(PASSED, timed([0.05, 0.06, 0.07], [0.2, 0.21, 0.2]), 0.25)
        assert not result.passed
        assert "0.25" in result.reason and "0.25x" in result.reason
        assert "ms" not in result.reason and "second" not in result.reason

    def it_compares_the_fastest_round_of_each_so_one_hiccup_does_not_decide(self):
        assert timing.judge(PASSED, timed([0.9, 0.01, 0.01], [0.2, 0.2, 0.9]), 0.25).passed

    def it_calls_an_old_version_under_100_ms_a_broken_atom(self):
        result = timing.judge(PASSED, timed([0.001] * 3, [0.05, 0.09, 0.2]), 0.25)
        assert not result.passed
        assert answer_gate.engine_failure(result.reason)
        assert "100 ms" in result.reason

    def it_leaves_a_failed_grade_alone(self):
        failed = GradeResult(passed=False, reason="assertion failed: x")
        assert timing.judge(failed, RunVerdict(verdict={"passed": False}), 0.25) is failed

    @pytest.mark.parametrize("verdict", [
        {"passed": True}, {"passed": True, "timing": {"new": [], "old": [0.2]}},
        {"passed": True, "timing": {"new": [0.1], "old": "x"}}, None])
    def it_treats_a_missing_or_malformed_timing_as_the_engines_failure(self, verdict):
        result = timing.judge(PASSED, RunVerdict(verdict=verdict), 0.25)
        assert not result.passed
        assert answer_gate.engine_failure(result.reason)


class DescribeThePayload:
    def it_carries_the_two_statements_with_bindings_filled(self):
        spec = {**COPY_SPEC, "timing": {**COPY_TIMING, "new": "{name}($rows);"}}
        payload = run_payload(spec, FAST, {"name": "first", "value": 7})
        assert payload.timing == ("first($rows);", COPY_TIMING["old"])

    def it_carries_no_timing_without_the_key_or_on_a_scratch_run(self):
        assert run_payload({"checks": ["assert(true)"]}, FAST, {}).timing is None
        assert run_payload(COPY_SPEC, FAST, {}, scratch="first([1, 2])").timing is None

    def it_sends_the_statements_to_the_php_runner(self):
        wire = sandbox.wire_payload(run_payload(COPY_SPEC, FAST, {}))
        assert wire["timing"] == {"new": COPY_TIMING["new"], "old": COPY_TIMING["old"]}
        assert "timing" not in sandbox.wire_payload(run_payload({"checks": []}, FAST, {}))

    def it_writes_the_timed_rounds_into_the_hack_runner_only_when_asked(self):
        plain = RunPayload(setup=(), checks=("assert(true)",), source="")
        assert hack_sandbox.TIMING_MARKER not in hack_sandbox.runner_source(plain)
        assert "$pyladder_timing" not in hack_sandbox.runner_source(plain)
        asked = RunPayload(setup=(), checks=("assert(true)",), source="",
                           timing=("go_new();", "go_old();"))
        source = hack_sandbox.runner_source(asked)
        assert "go_new();" in source and "go_old();" in source
        assert "\\microtime(true)" in source


@pytest.fixture
def grade():
    if sandbox.find_php() is None:
        pytest.skip("no php to run")
    grader = Grader(plugins.get("php"))

    def run(run_spec: dict, source: str, **request):
        return grader.grade(GradeRequest(atom=php_atom(run_spec), source=source,
                                         bindings={"name": "first", "value": 7}, **request))

    return run


class DescribeGradingPhp:
    def it_passes_the_answer_that_stops_copying(self, grade):
        result = grade(COPY_SPEC, FAST)
        assert result.passed, result.reason

    def it_fails_the_answer_that_still_copies_on_speed(self, grade):
        result = grade(COPY_SPEC, SLOW)
        assert not result.passed
        assert "0.25x" in result.reason
        assert not answer_gate.engine_failure(result.reason)

    def it_fails_a_wrong_answer_on_its_checks_before_any_timing(self, grade):
        result = grade(COPY_SPEC, WRONG)
        assert not result.passed
        assert result.reason.startswith("assertion failed")

    def it_times_in_the_checks_namespace_and_scope(self, grade):
        # `first` and `old_first` are Learner\ functions; `$rows` is setup's.
        verdict = sandbox.run(run_payload(COPY_SPEC, FAST, {})).verdict
        assert verdict is not None and verdict["passed"]
        assert len(verdict["timing"]["new"]) == len(verdict["timing"]["old"]) == timing.ROUNDS

    def it_reports_an_answer_that_throws_while_timed(self, grade):
        spec = {**COPY_SPEC, "timing": {**COPY_TIMING, "new": "first([]);"}}
        result = grade(spec, "function first(array $xs): int { return $xs[1] ?? throw new "
                             "\\RuntimeException('empty'); }")
        assert not result.passed
        assert "while timing your version" in result.reason
        assert "RuntimeException: empty" in result.reason

    def it_calls_an_old_version_that_throws_a_broken_atom(self, grade):
        spec = {**COPY_SPEC, "timing": {**COPY_TIMING, "old": "nope();"}}
        result = grade(spec, FAST)
        assert not result.passed
        assert answer_gate.engine_failure(result.reason)

    def it_calls_a_too_short_old_version_a_broken_atom(self, grade):
        spec = {**COPY_SPEC, "timing": {**COPY_TIMING, "old": "old_first($rows);"}}
        result = grade(spec, FAST)
        assert not result.passed
        assert answer_gate.engine_failure(result.reason)

    def it_does_not_time_on_the_apply_path(self, grade):
        verdict = sandbox.run(run_payload(COPY_SPEC, SLOW, {}, collect_all=True)).verdict
        assert verdict is not None and "timing" not in verdict
        assert grade(COPY_SPEC, SLOW, collect_all=True).passed

    def it_refuses_a_malformed_spec_as_a_broken_atom(self, grade):
        result = grade({**COPY_SPEC, "timing": {**COPY_TIMING, "max_ratio": 0.5}}, FAST)
        assert not result.passed
        assert result.reason.startswith("the atom is broken")

    def it_passes_the_wrong_answer_gate(self, grade):
        right, wrong = grade(COPY_SPEC, FAST), grade(COPY_SPEC, SLOW)
        assert answer_gate.verdict_problems(right.passed, right.reason,
                                            wrong.passed, wrong.reason) == []

    def it_times_the_array_merge_fix_the_same_way(self, grade):
        # #118's second r5: `array_merge` accumulation is quadratic, `$a[] =` is not.
        spec = {
            "setup": [("function old_build(int $n): array { $a = []; for ($i = 0; $i < $n; $i++) "
                       "{ $a = array_merge($a, [$i]); } return $a; }")],
            "checks": ["assert(build(3) === [0, 1, 2])", "assert(build(0) === [])"],
            "timing": {"new": "build(12000);", "old": "old_build(12000);", "max_ratio": 0.25},
        }
        fast = ("function build(int $n): array { $a = []; for ($i = 0; $i < $n; $i++) "
                "{ $a[] = $i; } return $a; }")
        slow = ("function build(int $n): array { $a = []; for ($i = 0; $i < $n; $i++) "
                "{ $a = array_merge($a, [$i]); } return $a; }")
        assert grade(spec, fast).passed
        assert not grade(spec, slow).passed


# Measured on hhvm 6.33 (emulated): two `await \HH\Asio\usleep(150000)` in a
# row take about 300 ms, the same two under `concurrent` about 150 ms.
WAITS = (
    "async function old_both(): Awaitable<int> {\n"
    "  await \\HH\\Asio\\usleep(150000);\n"
    "  await \\HH\\Asio\\usleep(150000);\n"
    "  return 2;\n"
    "}\n"
)
OVERLAP_SPEC = {
    "files": {"Old.hack": WAITS},
    "checks": ["assert(\\HH\\Asio\\join(both()) === 2)"],
    "timing": {"new": "\\HH\\Asio\\join(both());", "old": "\\HH\\Asio\\join(old_both());",
               "max_ratio": 0.75},
}
OVERLAPPED = (
    "async function both(): Awaitable<int> {\n"
    "  concurrent {\n"
    "    await \\HH\\Asio\\usleep(150000);\n"
    "    await \\HH\\Asio\\usleep(150000);\n"
    "  }\n"
    "  return 2;\n"
    "}\n"
)
IN_TURN = WAITS.replace("old_both", "both")


class DescribeGradingHack:
    @pytest.fixture(autouse=True)
    def _needs_hhvm(self):
        if not docker_ready():
            pytest.skip("no docker with the pinned hhvm image")

    def hack(self, source: str):
        return Grader(plugins.get("php")).grade(GradeRequest(
            atom=php_atom(OVERLAP_SPEC, grader_type="hhvm-run"), source=source,
            bindings={"name": "both", "value": 7}))

    def it_passes_waits_that_overlap(self):
        result = self.hack(OVERLAPPED)
        assert result.passed, result.reason

    def it_fails_waits_taken_in_turn_on_speed(self):
        result = self.hack(IN_TURN)
        assert not result.passed
        assert "0.75x" in result.reason
        assert not answer_gate.engine_failure(result.reason)


class DescribeTheAtomctlGate:
    @pytest.fixture
    def atomctl(self, monkeypatch):
        import importlib.util
        from pathlib import Path

        path = Path(__file__).resolve().parents[1] / "tools" / "atomctl.py"
        spec = importlib.util.spec_from_file_location("atomctl_timing", path)
        assert spec is not None and spec.loader is not None
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        graded: list[str] = []
        monkeypatch.setattr(module, "_run_grader",
                            lambda atom, source: (graded.append(source), (source == "ok", ""))[1])
        module.graded = graded
        return module

    def it_refuses_a_malformed_timing_before_grading(self, atomctl):
        atom = {"grader_type": "run",
                "run_spec": {**COPY_SPEC, "timing": {**COPY_TIMING, "max_ratio": 0.5}}}
        passed, notes = atomctl.gate(atom, "ok", "bad")
        assert not passed and any("max_ratio" in note for note in notes)
        assert atomctl.graded == []

    def it_names_a_hack_timing_problem_once(self, atomctl):
        atom = {"grader_type": "hhvm-run",
                "run_spec": {**OVERLAP_SPEC, "timing": {**OVERLAP_SPEC["timing"], "max_ratio": 1}}}
        passed, notes = atomctl.gate(atom, "ok", "bad")
        assert not passed and len([n for n in notes if "max_ratio" in n]) == 1

    def it_grades_a_sound_timing_as_usual(self, atomctl):
        assert atomctl.gate({"grader_type": "run", "run_spec": COPY_SPEC}, "ok", "bad") == (True, [])
