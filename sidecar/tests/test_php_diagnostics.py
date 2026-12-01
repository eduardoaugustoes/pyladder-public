"""Engine item E2: diagnostic and stdout matching (``run+stderr`` / ``run+stdout``).

A run atom may say what PHP itself must report while the answer runs::

    "expect_diagnostics": [{"level": "Warning", "contains": "Undefined variable"}]
    "expect_stdout": "bye"

Either key turns on the diagnostics mode: php runs with
``display_errors=stderr``, so a Warning goes to stderr, never into the output,
and the learner's top-level code runs as ``php`` runs it (an uncaught exception
is a real ``Fatal error``). The grade passes only when the checks pass, every
listed diagnostic was printed (each entry claims a diagnostic of its own), no
unlisted Warning or Fatal was, and the output equals ``expect_stdout`` after
trimming. When the source dies of a listed Fatal (#109: a shutdown callback
prints ``bye``), the checks run from the runner's shutdown hook, in function
scope, so they can still require a construct.
"""

from __future__ import annotations

import pytest

from pyladder_sidecar import diagnostics, plugins
from pyladder_sidecar.exercise_db import Atom
from pyladder_sidecar.grader import Grader, GradeRequest
from pyladder_sidecar.plugins.base import LEARNER_NAMESPACE, RunPayload, run_payload
from pyladder_sidecar.plugins.php import sandbox

STDERR = (
    "Warning: Undefined variable $u in /x/runner.php(400) : eval()'d code on line 2\n"
    "Deprecated: Increment on non-numeric string is deprecated, use str_increment() "
    "instead in /x/runner.php(400) : eval()'d code on line 4\n"
    "Fatal error: Uncaught ArgumentCountError: strlen() expects exactly 1 argument, 0 given "
    "in /x/runner.php(400) : eval()'d code:5\n"
    "Stack trace:\n"
    "#0 {main}\n"
    "  thrown in /x/runner.php(400) : eval()'d code on line 5\n"
)


WARNING = {"checks": ["assert($n === 1);"],
           "expect_diagnostics": [{"level": "Warning", "contains": "Undefined variable $missing"}]}

SHUTDOWN = {
    "checks": [("assert(Pyladder::uses('Expr\\FuncCall', "
                "fn($c) => $c->name->toString() === 'register_shutdown_function'));")],
    "expect_stdout": "{value}",
    "expect_diagnostics": [{"level": "Fatal", "contains": "Call to undefined function"}],
}


def php_atom(run_spec: dict) -> Atom:
    return Atom(
        id=1, rule="r", grader_type="run", name_pool=["f"], value_pool=["bye"],
        difficulty=3, ladder_order=1, prerequisites=[], ast_matcher_spec={},
        prompt_template="p", run_spec=run_spec,
    )


@pytest.fixture
def grade():
    if sandbox.find_php() is None:
        pytest.skip("no php to run")
    grader = Grader(plugins.get("php"))

    def run(run_spec: dict, source: str, value: str = "bye"):
        bindings = {"name": "f", "value": value}
        return grader.grade(GradeRequest(atom=php_atom(run_spec), source=source,
                                         bindings=bindings))

    return run


class DescribeParsing:
    def it_reads_each_level_line_and_location(self):
        found = diagnostics.parse(STDERR)
        assert [d.level for d in found] == ["Warning", "Deprecated", "Fatal"]
        assert [d.line for d in found] == [2, 4, 5]
        assert found[0].message == "Undefined variable $u"
        assert found[1].message.endswith("use str_increment() instead")
        assert found[2].message.startswith("Uncaught ArgumentCountError: strlen()")

    def it_keeps_a_stack_trace_with_its_diagnostic(self):
        fatal = diagnostics.parse(STDERR)[2]
        assert "#0 {main}" in fatal.text

    def it_ignores_text_that_is_no_diagnostic(self):
        assert diagnostics.parse("") == []
        assert diagnostics.parse("note: Warning is a word\n") == []


class DescribeTheSpec:
    def it_asks_for_the_mode_only_when_a_key_is_present(self):
        assert not run_payload({"checks": []}, "", {}).diagnostics
        assert run_payload({"checks": [], "expect_diagnostics": []}, "", {}).diagnostics
        assert run_payload({"checks": [], "expect_stdout": "x"}, "", {}).diagnostics

    def it_fills_bindings_in_contains_and_stdout(self):
        spec = {"expect_diagnostics": [{"level": "Warning", "contains": "${name}"}],
                "expect_stdout": "{value}"}
        listed, stdout = diagnostics.expectations(spec, {"name": "total", "value": "bye"})
        assert listed == [("Warning", "$total")]
        assert stdout == "bye"

    @pytest.mark.parametrize("spec", [
        {"expect_diagnostics": {"level": "Warning"}},
        {"expect_diagnostics": [{"level": "Error", "contains": "x"}]},
        {"expect_diagnostics": [{"level": "Warning", "contains": ""}]},
        {"expect_diagnostics": [{"level": "Warning", "contains": "x", "count": 2}]},
        {"expect_stdout": 3},
    ])
    def it_refuses_a_malformed_spec(self, spec):
        with pytest.raises(TypeError):
            diagnostics.expectations(spec, {})
        assert diagnostics.spec_problems({"grader_type": "run", "run_spec": spec})

    def it_accepts_a_well_formed_spec(self):
        spec = {"checks": ["assert($n === 1);"],
                "expect_diagnostics": [{"level": "Warning", "contains": "x"}],
                "expect_stdout": "done"}
        assert diagnostics.spec_problems({"grader_type": "run", "run_spec": spec}) == []
        assert diagnostics.spec_problems({"grader_type": "run", "run_spec": {"checks": []}}) == []


class DescribeTheSandbox:
    def it_sends_diagnostics_to_stderr_only_in_the_mode(self):
        if sandbox.find_php() is None:
            pytest.skip("no php to run")
        source = "echo $nope;\necho 'done';"
        plain = sandbox.run(RunPayload(setup=(), checks=(), source=source,
                                       namespace=LEARNER_NAMESPACE))
        assert "Warning" in plain.output
        assert plain.stderr == ""
        loud = sandbox.run(RunPayload(setup=(), checks=(), source=source,
                                      namespace=LEARNER_NAMESPACE, diagnostics=True))
        assert loud.output == "done"
        assert "Warning: Undefined variable $nope" in loud.stderr

    def it_adds_the_flags_only_in_the_mode(self, tmp_path):
        verdict, work = tmp_path / "verdict.json", tmp_path / "run"
        plain = sandbox.command("/bin/php", verdict, work)
        loud = sandbox.command("/bin/php", verdict, work, diagnostics=True)
        assert [flag for flag in loud if flag not in plain] == [
            "display_errors=stderr", "error_reporting=E_ALL", "log_errors=0"]


class DescribeExpectDiagnostics:
    def it_passes_when_the_listed_warning_is_printed(self, grade):
        assert grade(WARNING, "$n = 1 + (int) $missing;").passed

    def it_fails_when_the_listed_warning_is_missing(self, grade):
        result = grade(WARNING, "$n = 1;")
        assert not result.passed
        assert "Warning" in result.reason and "Undefined variable $missing" in result.reason

    def it_fails_on_an_unlisted_warning(self, grade):
        result = grade(WARNING, "$n = 1 + (int) $missing + (int) $other;")
        assert not result.passed
        assert "$other" in result.reason and "line 1" in result.reason

    def it_lets_each_entry_claim_its_own_diagnostic(self, grade):
        twice = "$n = 1 + (int) $missing;\n$m = $missing;"
        assert not grade(WARNING, twice).passed
        both = {**WARNING, "expect_diagnostics": WARNING["expect_diagnostics"] * 2}
        assert grade(both, twice).passed

    def it_still_needs_the_checks(self, grade):
        result = grade(WARNING, "$n = 2 + (int) $missing;")
        assert not result.passed
        assert result.reason.startswith("assertion failed")

    def it_allows_an_unlisted_deprecation_but_matches_a_listed_one(self, grade):
        spec = {"checks": ["assert($s === 'b');"], "expect_diagnostics": []}
        assert grade(spec, "$s = 'a';\n$s++;").passed
        listed = {**spec, "expect_diagnostics": [{"level": "Deprecated", "contains": "str_increment"}]}
        assert grade(listed, "$s = 'a';\n$s++;").passed
        assert not grade(listed, "$s = 'b';").passed

    def it_reads_an_empty_list_as_no_warning_at_all(self, grade):
        spec = {"checks": ["assert($n === 0);"], "expect_diagnostics": []}
        assert grade(spec, "$n = 0;").passed
        assert not grade(spec, "$n = (int) $missing;").passed
        assert grade(spec, "$n = (int) @$missing;").passed

    def it_sees_a_warning_a_learner_function_raises_from_a_check(self, grade):
        spec = {"checks": ["assert(f() === 1);"], "expect_diagnostics": []}
        assert not grade(spec, "function f(): int { return 1 + (int) $x; }").passed


class DescribeExpectStdout:
    def it_compares_the_trimmed_output(self, grade):
        spec = {"checks": [], "expect_stdout": "{value}"}
        assert grade(spec, "echo \"bye\\r\\n\";").passed
        result = grade(spec, "echo 'hi';")
        assert not result.passed
        assert "'hi'" in result.reason

    def it_keeps_diagnostics_out_of_the_output(self, grade):
        spec = {"checks": [], "expect_stdout": "done",
                "expect_diagnostics": [{"level": "Warning", "contains": "$nope"}]}
        assert grade(spec, "echo $nope;\necho 'done';").passed

    def it_grades_a_shutdown_callback_after_a_fatal(self, grade):
        right = "register_shutdown_function(function () { echo 'bye'; });\nnot_defined();"
        assert grade(SHUTDOWN, right).passed
        no_fatal = "register_shutdown_function(function () { echo 'bye'; });"
        assert not grade(SHUTDOWN, no_fatal).passed
        silent = "register_shutdown_function(function () { echo 'hi'; });\nnot_defined();"
        assert not grade(SHUTDOWN, silent).passed

    def it_runs_the_checks_after_an_expected_fatal(self, grade):
        # PHP runs `finally` before the fatal, so this prints "bye" too; only
        # the tree check, run from the shutdown hook, tells it apart.
        finally_habit = "try {\n    not_defined();\n} finally {\n    echo 'bye';\n}"
        result = grade(SHUTDOWN, finally_habit)
        assert not result.passed
        assert result.reason.startswith("assertion failed")
        reads_globals = {**SHUTDOWN, "checks": ["assert($GLOBALS['n'] === 1);"]}
        assert grade(reads_globals, "$n = 1;\nregister_shutdown_function(fn() => print 'bye');\nnope();").passed

    def it_fails_an_unexpected_fatal(self, grade):
        spec = {"checks": [], "expect_stdout": "bye"}
        result = grade(spec, "register_shutdown_function(function () { echo 'bye'; });\nnot_defined();")
        assert not result.passed
        assert result.reason.startswith("Fatal error: Uncaught Error: Call to undefined function")
        assert "\n" not in result.reason


class DescribeTheOtherAtoms:
    def it_leaves_a_plain_run_atom_as_it_was(self, grade):
        spec = {"checks": ["assert($n === 1);"]}
        assert grade(spec, "$n = 1 + (int) $missing;").passed
        result = grade(spec, "throw new \\RuntimeException('no');")
        assert result.reason == "RuntimeException: no"


class DescribeTheAtomctlGate:
    @pytest.fixture
    def atomctl(self, monkeypatch):
        import importlib.util
        from pathlib import Path

        path = Path(__file__).resolve().parents[1] / "tools" / "atomctl.py"
        spec = importlib.util.spec_from_file_location("atomctl_diagnostics", path)
        assert spec is not None and spec.loader is not None
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        graded: list[str] = []
        monkeypatch.setattr(module, "_run_grader",
                            lambda atom, source: (graded.append(source), (source == "ok", ""))[1])
        module.graded = graded
        return module

    def it_refuses_a_malformed_spec_before_grading(self, atomctl):
        atom = {"grader_type": "run",
                "run_spec": {"checks": [], "expect_diagnostics": [{"level": "Error", "contains": "x"}]}}
        passed, notes = atomctl.gate(atom, "ok", "bad")
        assert not passed and any("level" in note for note in notes)
        assert atomctl.graded == []

    def it_grades_a_sound_spec_as_usual(self, atomctl):
        atom = {"grader_type": "run",
                "run_spec": {"checks": [], "expect_diagnostics": [{"level": "Warning", "contains": "x"}]}}
        assert atomctl.gate(atom, "ok", "bad") == (True, [])
