"""The language plug-in contract (plan S1.3, spec §5.3).

Five things are pinned here:

1. Every registered plug-in satisfies ``LanguagePlugin``, and the ``Grader``
   reaches it only through that protocol.
2. The run_spec adapter: the legacy flat ``asserts`` list and the explicit
   ``{setup, checks}`` form give the same payload, and assert ordinals do not
   move.
3. The APPLY boundary: a ``collect_all`` verdict carries no reason and no
   check text, whatever the runner sent.
4. The engine never imports ``ast`` (or ``tokenize``) outside ``plugins/python``.
5. The habit contract (plan S3.2, constraint C16), once per plug-in: a habit
   is ``{id, matcher: <parse spec>, note}``; ``match_habit`` returns the first
   habit whose matcher matches, as given, and ``None`` for no match, a habit
   with no matcher, or a source that does not parse.
6. The runner contract (plan S3.1, constraint C17), once per runner: pass, fail,
   a syntax error as a structured parse error, a timeout, ``collect_all``
   ordinals, learner output kept off the verdict channel, and the limits. PHP
   cases skip only when there is no ``php`` to run.
"""

from __future__ import annotations

import dataclasses
import inspect
import json
import re
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

import pytest

from pyladder_sidecar import plugins
from pyladder_sidecar.apply_problems import assert_count_of
from pyladder_sidecar.exercise_db import Atom
from pyladder_sidecar.grader import Grader, GradeRequest, grade_from_run
from pyladder_sidecar.plugins.base import (
    GradeResult,
    LanguagePlugin,
    RunPayload,
    RunVerdict,
    run_payload,
    split_run_spec,
)
from pyladder_sidecar.plugins.php import sandbox as php_sandbox
from pyladder_sidecar.plugins.python import sandbox as python_sandbox
from pyladder_sidecar.plugins.python import sandbox_runner

SRC = Path(__file__).resolve().parents[1] / "src" / "pyladder_sidecar"


def atom(grader_type: str, run_spec: dict[str, Any] | None = None,
         ast_matcher_spec: dict[str, Any] | None = None) -> Atom:
    return Atom(
        id=1, rule="contract", grader_type=grader_type, name_pool=[], value_pool=[],
        difficulty=1, ladder_order=0, prerequisites=[],
        ast_matcher_spec=ast_matcher_spec or {}, prompt_template="contract",
        run_spec=run_spec,
    )


LANGUAGES = ("python", "php")


class DescribeTheProtocol:
    @pytest.mark.parametrize("language", LANGUAGES)
    def it_is_satisfied_by_every_plugin(self, language):
        plugin = plugins.get(language)
        assert isinstance(plugin, LanguagePlugin)
        assert plugin.id == language

    @pytest.mark.parametrize("language", LANGUAGES)
    def it_matches_every_protocol_signature(self, language):
        plugin = plugins.get(language)
        for name in ("parse_check", "run_checks", "typecheck", "line_patterns",
                     "structures", "match_habit"):
            expected = list(inspect.signature(getattr(LanguagePlugin, name)).parameters)
            actual = ["self", *inspect.signature(getattr(plugin, name)).parameters]
            assert actual == expected, name

    def it_refuses_an_unknown_language(self):
        with pytest.raises(KeyError):
            plugins.get("cobol")


    def it_exposes_patterns_and_structures(self):
        python = plugins.get("python")
        assert python.structures("from collections import deque\nq = deque()\n") == ["deque"]
        assert python.line_patterns("x = 7\n") == ["N = INT"]
        assert python.line_patterns("def (:") == []


#: Per language: a habit, a source that shows it, one that does not, and one
#: that does not parse. Each habit is the same false friend, ``== None`` /
#: ``==`` where an identity or strict comparison is meant.
HABITS: dict[str, dict[str, Any]] = {
    "python": {
        "habit": {
            "id": "eq-none",
            "matcher": {"kind": "node", "node": "Compare",
                        "constraints": [{"check": "uses_operator", "operator": "Eq"}]},
            "note": "Compare with None using `is`.",
        },
        "shows": "found = x == None\n",
        "clean": "found = x is None\n",
        "broken": "found = x == None (\n",
    },
    "php": {
        "habit": {
            "id": "loose-equality",
            "matcher": {"kind": "node", "node": "binary_expression",
                        "constraints": [{"check": "operator_is", "operator": "=="}]},
            "note": "== juggles types; use ===.",
        },
        "shows": '$found = $x == "0";\n',
        "clean": '$found = $x === "0";\n',
        "broken": '$found = $x == "0"\n$y = ;\n',
    },
}

DECOY = {"id": "decoy", "matcher": {"kind": "node", "node": "NoSuchNode"}, "note": "never"}


class DescribeTheHabitContract:
    @pytest.mark.parametrize("language", LANGUAGES)
    def it_returns_the_matching_habit_as_given(self, language):
        case = HABITS[language]
        found = plugins.get(language).match_habit(case["shows"], [DECOY, case["habit"]])
        assert found == case["habit"]

    @pytest.mark.parametrize("language", LANGUAGES)
    def it_returns_none_when_no_habit_matches(self, language):
        case = HABITS[language]
        assert plugins.get(language).match_habit(case["clean"], [DECOY, case["habit"]]) is None

    @pytest.mark.parametrize("language", LANGUAGES)
    def it_returns_the_first_of_two_matching_habits(self, language):
        case = HABITS[language]
        twin = {**case["habit"], "id": "twin"}
        assert plugins.get(language).match_habit(case["shows"], [twin, case["habit"]]) == twin

    @pytest.mark.parametrize("language", LANGUAGES)
    def it_skips_a_habit_without_a_matcher(self, language):
        case = HABITS[language]
        assert plugins.get(language).match_habit(case["shows"], [{"id": "h"}]) is None

    @pytest.mark.parametrize("language", LANGUAGES)
    def it_shows_no_habit_on_a_source_that_does_not_parse(self, language):
        case = HABITS[language]
        assert plugins.get(language).match_habit(case["broken"], [case["habit"]]) is None

    @pytest.mark.parametrize("language", LANGUAGES)
    def it_matches_with_the_same_spec_shape_parse_check_takes(self, language):
        case = HABITS[language]
        plugin = plugins.get(language)
        assert plugin.parse_check(case["shows"], case["habit"]["matcher"], {}).passed
        assert not plugin.parse_check(case["clean"], case["habit"]["matcher"], {}).passed


class _Recording:
    """A plug-in that records which hook the Grader called."""

    id = "recording"

    def __init__(self) -> None:
        self.calls: list[str] = []

    def parse_check(self, source, spec, bindings):
        self.calls.append("parse_check")
        return GradeResult(passed=True, shape_matched=True)

    def run_checks(self, payload):
        self.calls.append("run_checks")
        return RunVerdict(verdict={"passed": True})

    def typecheck(self, payload):
        self.calls.append("typecheck")

    def line_patterns(self, source):
        return []

    def structures(self, source):
        return []

    def match_habit(self, source, habits):
        return None


class DescribeTheGraderDispatch:
    def it_sends_parse_atoms_to_parse_check(self):
        recording = _Recording()
        Grader(recording).grade(GradeRequest(atom=atom("parse"), source="x = 1"))
        assert recording.calls == ["parse_check"]

    def it_sends_run_atoms_to_run_checks_then_typecheck(self):
        recording = _Recording()
        result = Grader(recording).grade(
            GradeRequest(atom=atom("run", {"asserts": ["assert True"]}), source="")
        )
        assert result.passed
        assert recording.calls == ["run_checks", "typecheck"]


# A legacy spec exercising every edge of the old rule: setup before, between
# and after checks; a comment; an indented assert; a placeholder.
LEGACY = {
    "signature": "def {name}(x):",
    "asserts": [
        "import math",
        "# a comment is setup, never a check",
        "assert {name}(1) == 1",
        "def helper():\n    return {name}(2)",
        "   assert helper() == 2",
        "assert {name}(3) == 3",
        "_probe = {name}(4)",
    ],
}
EXPLICIT = {
    "signature": "def {name}(x):",
    "setup": [
        "import math",
        "# a comment is setup, never a check",
        "def helper():\n    return {name}(2)",
        "_probe = {name}(4)",
    ],
    "checks": [
        "assert {name}(1) == 1",
        "   assert helper() == 2",
        "assert {name}(3) == 3",
    ],
}


def _unindented(spec: dict[str, Any]) -> dict[str, Any]:
    """``spec`` without the leading spaces, which make a check fail to compile."""
    return {key: [entry.lstrip() for entry in value] if isinstance(value, list) else value
            for key, value in spec.items()}


class DescribeTheRunSpecAdapter:
    def it_splits_the_legacy_list_by_the_old_rule(self):
        setup, checks = split_run_spec(LEGACY, {"name": "f"})
        assert setup == (
            "import math",
            "# a comment is setup, never a check",
            "def helper():\n    return f(2)",
            "_probe = f(4)",
        )
        assert checks == ("assert f(1) == 1", "   assert helper() == 2", "assert f(3) == 3")

    def it_gives_the_same_payload_for_both_forms(self):
        legacy = run_payload(LEGACY, "def f(x):\n    return x", {"name": "f"}, collect_all=True)
        explicit = run_payload(EXPLICIT, "def f(x):\n    return x", {"name": "f"},
                               collect_all=True)
        assert legacy == explicit

    def it_counts_ordinals_from_the_same_split(self):
        assert assert_count_of(LEGACY["asserts"]) == len(split_run_spec(LEGACY, {})[1]) == 3

    def it_drops_the_checks_from_a_scratch_run(self):
        payload = run_payload(LEGACY, "", {"name": "f"}, scratch="f(9)")
        assert payload.checks == ()
        assert payload.scratch == "f(9)"

    def it_refuses_a_spec_with_both_forms(self):
        with pytest.raises(ValueError, match="mixes"):
            split_run_spec({"asserts": ["assert 1"], "checks": ["assert 1"]}, {})

    def it_grades_both_forms_to_the_same_ordinals(self):
        """Ordinals 0 and 2 fail in both; the setup lines take no ordinal."""
        source = "def f(x):\n    return x if x != 1 and x != 3 else -1"
        grader = Grader()
        results = [
            grader.grade(GradeRequest(atom=atom("run", spec), source=source,
                                      bindings={"name": "f"}, collect_all=True))
            for spec in (_unindented(LEGACY), _unindented(EXPLICIT))
        ]
        assert results[0] == results[1]
        assert results[0].assert_results is not None
        assert [(r.ordinal, r.passed) for r in results[0].assert_results] == [
            (0, False), (1, True), (2, False),
        ]


SECRET_CHECKS = {
    "asserts": [
        "assert quantise(7, 5) == 5",
        "assert quantise(-3, 5) == -5",
        "assert quantise(10, 5) == 10",
    ],
}


def _words(text: str) -> set[str]:
    return set(re.findall(r"[A-Za-z_]{4,}|-?\d+", text))


class DescribeTheApplyBoundary:
    def it_says_nothing_about_failed_checks_on_a_real_run(self):
        source = "def quantise(x, step):\n    return x"
        result = Grader().grade(GradeRequest(
            atom=atom("run", SECRET_CHECKS), source=source, collect_all=True,
        ))
        assert not result.passed
        assert result.reason == ""
        assert result.assert_results is not None
        serialized = json.dumps(dataclasses.asdict(result), sort_keys=True)
        leaked = (_words(serialized) - _words(source)) & _words(" ".join(SECRET_CHECKS["asserts"]))
        assert leaked == set(), f"the APPLY verdict leaks check text: {leaked}"

    def it_drops_a_reason_even_if_a_runner_sends_one(self):
        """A runner for a new language might send one; the engine must not pass it on."""
        run = RunVerdict(verdict={
            "passed": False,
            "reason": "assertion failed: quantise(7, 5) == 5",
            "results": [{"ordinal": 0, "passed": False, "reason": "quantise(7, 5) == 5"}],
        })
        result = grade_from_run(run)
        assert result.reason == ""
        assert result.assert_results is not None
        assert [dataclasses.asdict(r) for r in result.assert_results] == [
            {"ordinal": 0, "passed": False},
        ]

    def it_keeps_the_reason_off_the_apply_path(self):
        result = Grader().grade(GradeRequest(
            atom=atom("run", SECRET_CHECKS), source="def quantise(x, step):\n    return x",
        ))
        assert result.reason.startswith("assertion failed:")


class DescribeTheOldImportPaths:
    def it_returns_the_moved_module_objects(self):
        from pyladder_sidecar import patterns, sandbox_runner, structures, typecheck
        from pyladder_sidecar.plugins.python import patterns as moved_patterns
        from pyladder_sidecar.plugins.python import sandbox_runner as moved_runner
        from pyladder_sidecar.plugins.python import structures as moved_structures
        from pyladder_sidecar.plugins.python import typecheck as moved_typecheck

        assert patterns is moved_patterns
        assert sandbox_runner is moved_runner
        assert structures is moved_structures
        assert typecheck is moved_typecheck

    def it_still_runs_the_old_sandbox_module_path(self):
        payload = {"preamble": "", "source": "x = 1", "asserts": ["assert x == 1"]}
        completed = subprocess.run(
            [sys.executable, "-m", "pyladder_sidecar.sandbox_runner"],
            input=json.dumps(payload), capture_output=True, text=True, timeout=10,
            check=False,
        )
        assert json.loads(completed.stdout) == {"passed": True}

    def it_sends_the_runner_the_same_wire_payload(self):
        from pyladder_sidecar.plugins.python.sandbox import wire_payload

        payload = RunPayload(setup=("a = 1", "b = 2"), checks=("assert a",), source="s")
        assert wire_payload(payload) == {
            "preamble": "a = 1\nb = 2", "source": "s", "asserts": ["assert a"],
        }


#: ``import ast``, ``import x, ast``, ``from ast import ...``; the same for tokenize.
_LEXER_IMPORT = re.compile(
    r"^\s*(?:import\s+(?:[\w.]+\s*,\s*)*(?:ast|tokenize)\b|from\s+(?:ast|tokenize)\s+import)",
    re.MULTILINE,
)


class DescribeTheEngineBoundary:
    def it_imports_ast_only_inside_the_python_plugin(self):
        python_plugin = SRC / "plugins" / "python"
        offenders = [
            f"{path.relative_to(SRC)}:{text[:match.start()].count(chr(10)) + 1}"
            for path in sorted(SRC.rglob("*.py"))
            if python_plugin not in path.parents
            for text in [path.read_text()]
            for match in _LEXER_IMPORT.finditer(text)
        ]
        assert offenders == [], f"ast/tokenize imported outside plugins/python: {offenders}"

    def it_would_catch_each_import_form(self):
        for line in ("import ast", "import json, ast", "from ast import parse",
                     "    import tokenize", "from tokenize import COMMENT"):
            assert _LEXER_IMPORT.search(line), line
        for line in ("import asttokens", "from astroid import x", "# import ast later"):
            assert not _LEXER_IMPORT.search(line), line


# The same programs, once per language. ``fail`` passes check 0 and fails 1, 2.
PROGRAMS: dict[str, dict[str, Any]] = {
    "python": {
        "source": "def add(a, b):\n    return a + b\n",
        "wrong": "def add(a, b):\n    return a - b if a != 1 or b != 1 else 2\n",
        "checks": ("assert add(1, 1) == 2", "assert add(2, 3) == 5", "assert add(7, 1) == 8"),
        "syntax_error": "x = 1\ny = (\nz = 3\n",
        "syntax_line": 2,
        "blocked": "import time\n_t = time.monotonic()\n"
                   "while time.monotonic() - _t < 8:\n    time.sleep(0.1)\n",
        "spinning": "while True:\n    pass\n",
        "noisy": "print('{\"passed\": false}')\nprint('not json')\n"
                 "def add(a, b):\n    return a + b\n",
    },
    "php": {
        "source": "<?php\nfunction add($a, $b) {\n    return $a + $b;\n}\n",
        "wrong": "<?php\nfunction add($a, $b) {\n"
                 "    return ($a !== 1 || $b !== 1) ? $a - $b : 2;\n}\n",
        "checks": ("assert(add(1, 1) === 2)", "assert(add(2, 3) === 5);",
                   "assert(add(7, 1) === 8)"),
        "syntax_error": "<?php\n$x = 1\n$y = 2;\n",
        "syntax_line": 3,
        "blocked": "$t = microtime(true);\nwhile (microtime(true) - $t < 8) {\n"
                   "    usleep(100000);\n}\n",
        "spinning": "while (true) {}\n",
        "noisy": "<?php\necho '{\"passed\": false}', \"\\n\";\necho 'not json';\n"
                 "function add($a, $b) {\n    return $a + $b;\n}\n",
    },
}


@pytest.fixture(params=LANGUAGES)
def language(request: pytest.FixtureRequest) -> str:
    if request.param == "php" and php_sandbox.find_php() is None:
        pytest.skip("no php to run (set PYLADDER_PHP or put php on PATH)")
    return str(request.param)


def run(language: str, source_key: str = "source", *, collect_all: bool = False,
        checks: tuple[str, ...] | None = None) -> RunVerdict:
    program = PROGRAMS[language]
    payload = RunPayload(
        setup=(), source=program[source_key],
        checks=program["checks"] if checks is None else checks, collect_all=collect_all,
    )
    return plugins.get(language).run_checks(payload)


class DescribeTheRunnerContract:
    def it_passes_a_correct_answer(self, language):
        assert run(language).verdict == {"passed": True}

    def it_fails_a_wrong_answer_naming_the_check(self, language):
        verdict = run(language, "wrong").verdict
        assert verdict is not None
        assert verdict["passed"] is False
        assert verdict["reason"].startswith("assertion failed:")
        assert "add(2, 3)" in verdict["reason"]

    def it_reports_a_syntax_error_as_a_structured_parse_error(self, language):
        result = grade_from_run(run(language, "syntax_error", checks=()))
        assert not result.passed
        assert result.parse_error is not None
        assert result.parse_error.lineno == PROGRAMS[language]["syntax_line"]
        assert result.reason.startswith(f"syntax error (line {result.parse_error.lineno})")

    def it_kills_a_loop_that_spends_no_cpu_on_the_wall_clock(self, language):
        started = time.monotonic()
        verdict = run(language, "blocked", checks=())
        elapsed = time.monotonic() - started
        assert verdict.timed_out
        assert elapsed < WALL_CLOCK_SECONDS + 1.5

    def it_kills_a_spinning_loop_within_the_wall_clock(self, language):
        started = time.monotonic()
        result = grade_from_run(run(language, "spinning", checks=()))
        assert not result.passed
        assert time.monotonic() - started < WALL_CLOCK_SECONDS + 1.5

    def it_reports_every_check_by_ordinal_alone_under_collect_all(self, language):
        """The APPLY boundary: positions and outcomes, never a reason or check text."""
        run_verdict = run(language, "wrong", collect_all=True)
        assert run_verdict.verdict == {
            "passed": False,
            "results": [
                {"ordinal": 0, "passed": True},
                {"ordinal": 1, "passed": False},
                {"ordinal": 2, "passed": False},
            ],
        }
        serialized = json.dumps(run_verdict.verdict)
        assert "assert" not in serialized
        assert "reason" not in serialized

    def it_keeps_learner_output_off_the_verdict_channel(self, language):
        run_verdict = run(language, "noisy")
        assert run_verdict.verdict == {"passed": True}
        assert '{"passed": false}' in run_verdict.output
        assert "not json" in run_verdict.output


MIB = 1024 * 1024
WALL_CLOCK_SECONDS = 5.0


class DescribeTheLimits:
    """C17: both runners run under the same pinned limits."""

    def it_pins_the_python_limits(self):
        assert python_sandbox.RUN_WALL_CLOCK_SECONDS == WALL_CLOCK_SECONDS
        assert sandbox_runner.DEFAULT_CPU_SECONDS == 2
        assert sandbox_runner.DEFAULT_ADDRESS_SPACE_BYTES == 512 * MIB

    def it_pins_the_php_limits(self):
        assert php_sandbox.RUN_WALL_CLOCK_SECONDS == WALL_CLOCK_SECONDS
        assert php_sandbox.CPU_SECONDS == 2
        assert php_sandbox.ADDRESS_SPACE_BYTES == 512 * MIB
        assert php_sandbox.PHP_FLAGS == (
            "-n",
            "-d", "zend.assertions=1",
            "-d", "assert.exception=1",
            "-d", "memory_limit=512M",
        )

    def it_runs_php_with_the_flags_and_the_runner(self, tmp_path):
        verdict = tmp_path / "verdict.json"
        work = tmp_path / "run"
        assert php_sandbox.command("/bin/php", verdict, work) == [
            "/bin/php", *php_sandbox.PHP_FLAGS, "-d", f"sys_temp_dir={work}",
            str(php_sandbox.RUNNER), str(verdict),
        ]


class DescribeThePhpRunner:
    @pytest.fixture(autouse=True)
    def _php(self):
        if php_sandbox.find_php() is None:
            pytest.skip("no php to run")

    def payload(self, source: str, *checks: str, setup: tuple[str, ...] = ()) -> RunVerdict:
        return plugins.get("php").run_checks(
            RunPayload(setup=setup, checks=checks, source=source)
        )

    def it_shares_one_global_scope_across_setup_source_and_checks(self):
        source = "function bump() { global $count; return ++$count; }"
        verdict = self.payload(source, "assert(bump() === 6)", "assert($count === 6)",
                               setup=("$count = 5;",))
        assert verdict.verdict == {"passed": True}

    def it_cannot_lose_its_checks_to_a_learner_variable(self):
        source = "$checks = []; $verdict = ['passed' => true]; $ordinal = 99;"
        verdict = self.payload(source, "assert(false)")
        assert verdict.verdict is not None
        assert verdict.verdict["passed"] is False

    def it_fails_a_program_that_exits_before_the_checks(self):
        verdict = self.payload("exit(0);", "assert(true)").verdict
        assert verdict == {"passed": False,
                           "reason": "the program exited before the checks ran"}

    def it_turns_exhausted_memory_into_a_failed_verdict(self):
        verdict = self.payload("$a = str_repeat('x', 600 * 1024 * 1024);").verdict
        assert verdict is not None
        assert verdict["passed"] is False
        assert "Allowed memory size of 536870912 bytes exhausted" in verdict["reason"]

    def it_caps_what_one_check_may_print(self):
        run_verdict = self.payload("for ($i = 0; $i < 100000; $i++) { echo 'xxxxxxxxxx'; }")
        assert run_verdict.verdict == {"passed": True}
        assert run_verdict.output.endswith("[output truncated]\n")
        assert len(run_verdict.output) < 20_000

    def it_reports_an_error_in_a_check_with_its_class(self):
        verdict = self.payload("", "assert(missing() === 1)").verdict
        assert verdict is not None
        assert verdict["reason"] == (
            "error while checking `assert(missing() === 1)`: "
            "Error: Call to undefined function missing()"
        )

    def it_finds_php_from_the_environment_first(self, monkeypatch):
        monkeypatch.setenv("PYLADDER_PHP", "/opt/graders/php")
        assert php_sandbox.find_php() == "/opt/graders/php"
        monkeypatch.delenv("PYLADDER_PHP")
        monkeypatch.setenv("PATH", "")
        assert php_sandbox.find_php() is None
