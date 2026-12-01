"""Engine item E16, first half: a PHP answer runs inside ``namespace Learner;``.

Design decision D20: never define a global function whose name a new PHP
release could take. PHP 8.6 added a native ``clamp()``, so an answer that
defines ``clamp`` in the global namespace dies with exit 255 ("Cannot redeclare
function clamp()"), which no grade can explain. ``run_payload`` therefore asks
for the namespace by default; an atom opts out with ``run_spec.namespace:
false``. Setup and checks run in the same namespace, so a check calls the
learner's function by its short name, and they import ``Pyladder`` and
``PhpParser`` so the tree API keeps working. A predict snippet is shown to the
learner as a whole program and is never wrapped.
"""

from __future__ import annotations

import pytest

from pyladder_sidecar import plugins
from pyladder_sidecar.exercise_db import Atom
from pyladder_sidecar.grader import Grader, GradeRequest
from pyladder_sidecar.plugins.base import LEARNER_NAMESPACE, RunPayload, run_payload
from pyladder_sidecar.plugins.php import sandbox


@pytest.fixture
def run():
    if sandbox.find_php() is None:
        pytest.skip("no php to run")

    def grade(source: str, *checks: str, setup: tuple[str, ...] = (),
              namespace: str | None = LEARNER_NAMESPACE) -> dict:
        payload = RunPayload(setup=setup, checks=checks, source=source, namespace=namespace)
        verdict = sandbox.run(payload).verdict
        assert verdict is not None
        return verdict

    return grade


class DescribeRunPayload:
    def it_asks_for_the_learner_namespace_by_default(self):
        payload = run_payload({"setup": [], "checks": ["assert(true);"]}, "", {})
        assert payload.namespace == LEARNER_NAMESPACE

    def it_lets_an_atom_opt_out(self):
        payload = run_payload({"checks": [], "namespace": False}, "", {})
        assert payload.namespace is None

    def it_refuses_a_namespace_that_is_not_a_boolean(self):
        with pytest.raises(TypeError, match="namespace"):
            run_payload({"checks": [], "namespace": "App"}, "", {})

    def it_leaves_a_bare_payload_in_the_global_namespace(self):
        assert RunPayload(setup=(), checks=(), source="").namespace is None


class DescribeTheWrap:
    def it_lets_an_answer_define_a_function_php_now_ships(self, run):
        source = "function clamp(int $x): int { return min(max($x, 0), 9); }"
        assert run(source, "assert(clamp(12) === 9);")["passed"]

    def it_puts_the_answer_in_the_learner_namespace(self, run):
        assert run("function f() { return __NAMESPACE__; }", "assert(f() === 'Learner');")["passed"]
        assert run("function f() { return __NAMESPACE__; }", "assert(f() === '');",
                   namespace=None)["passed"]

    def it_runs_setup_in_the_same_namespace(self, run):
        setup = ("final class Box { public function __construct(public int $n) {} }",)
        assert run("$b = new Box(3);", "assert($b->n === 3);", setup=setup)["passed"]

    def it_keeps_the_tree_api_and_parser_names_in_checks(self, run):
        check = ("assert(Pyladder::uses('Expr\\FuncCall', fn($c) => $c->name instanceof "
                 "PhpParser\\Node\\Name && $c->name->toLowerString() === 'strlen'));")
        assert run("$n = strlen('ab');", check)["passed"]

    def it_lets_global_functions_fall_back(self, run):
        assert run("$n = strtoupper('ab');", "assert($n === 'AB');")["passed"]

    def it_keeps_strict_types_as_the_first_statement(self, run):
        source = "declare(strict_types=1);\nfunction f(int $x): int { return $x; }"
        assert run(source, "assert(f(2) === 2);")["passed"]
        check = "assert(Pyladder::uses('Stmt\\Declare_'));"
        assert run("<?php\ndeclare(strict_types=1);\n$a = 1;", check)["passed"]

    def it_wraps_after_an_opening_tag(self, run):
        assert run("<?php\nfunction f() { return __NAMESPACE__; }", "assert(f() === 'Learner');")["passed"]

    def it_leaves_an_answer_that_declares_its_own_namespace(self, run):
        source = "namespace App\\Util;\nfunction f() { return __NAMESPACE__; }"
        assert run(source, "assert(\\App\\Util\\f() === 'App\\Util');")["passed"]
        bracketed = "namespace App\\Util {\n    function f() { return __NAMESPACE__; }\n}"
        assert run(bracketed, "assert(\\App\\Util\\f() === 'App\\Util');")["passed"]

    def it_leaves_an_answer_with_text_before_its_opening_tag(self):
        if sandbox.find_php() is None:
            pytest.skip("no php to run")
        source = "\n\n<?php function f() { return __NAMESPACE__; }"
        ran = sandbox.run(RunPayload(setup=(), checks=("assert(f() === '');",), source=source,
                                     namespace=LEARNER_NAMESPACE))
        assert ran.verdict == {"passed": True}
        assert ran.output == "\n"

    def it_keeps_the_line_of_a_syntax_error(self, run):
        verdict = run("$x = 1\n$y = 2;", "assert(true);")
        assert verdict["parse_error"]["lineno"] == 2
        verdict = run("<?php\n$x = 1\n$y = 2;", "assert(true);")
        assert verdict["parse_error"]["lineno"] == 3
        source = "declare(strict_types=1);\n$x = 1\n$y = 2;"
        assert run(source, "assert(true);")["parse_error"]["lineno"] == 3
        assert run(source, "assert(true);", namespace=None)["parse_error"]["lineno"] == 3


class DescribePredict:
    def it_never_wraps_the_snippet(self):
        if sandbox.find_php() is None:
            pytest.skip("no php to run")
        atom = Atom(
            id=1, rule="r", grader_type="predict", name_pool=["x"], value_pool=["1"],
            difficulty=1, ladder_order=1, prerequisites=[], ast_matcher_spec={},
            prompt_template="p", run_spec={"snippet": "echo __NAMESPACE__ === '' ? 'global' : 'ns';"},
        )
        result = Grader(plugins.get("php")).grade(GradeRequest(atom=atom, source="global"))
        assert result.passed, result.reason
