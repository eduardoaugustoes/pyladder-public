"""``Pyladder::uses(..., live: true)``: construct checks that ignore dead code.

A presence-only construct check is satisfied by a construct that never runs
(hostile reviews B15 258/263/271, B16 273/274/281/283). ``live: true`` limits a
check to the nodes ``plugins/php/reachability.php`` calls reachable. Each rule
of that analysis has a dead case and a live twin here, and the default (no
``live``) is unchanged, so no existing atom moves.
"""

from __future__ import annotations

import pytest

from pyladder_sidecar.plugins.base import RunPayload
from pyladder_sidecar.plugins.php import sandbox


@pytest.fixture
def live():
    """Whether a construct check with ``live: true`` finds ``node`` (where ``where``) in ``source``."""
    if sandbox.find_php() is None:
        pytest.skip("no php to run")

    def finds(source: str, node: str, where: str = "null", *, checks: tuple[str, ...] = (),
              setup: tuple[str, ...] = (), default: bool = False) -> bool:
        flag = "" if default else ", live: true"
        check = f"assert(Pyladder::uses('{node}', {where}{flag}));"
        verdict = sandbox.run(RunPayload(setup=setup, checks=(*checks, check), source=source)).verdict
        assert verdict is not None
        return bool(verdict["passed"])

    return finds


class DescribeConstantConditions:
    def it_ignores_a_branch_that_never_runs(self, live):
        assert not live("if (false) { $x = intdiv(7, 2); }", "Expr\\FuncCall")
        assert live("if (true) { $x = intdiv(7, 2); echo $x; }", "Expr\\FuncCall")

    def it_ignores_the_else_of_a_branch_that_always_runs(self, live):
        assert not live("if (1) { echo 1; } else { echo intdiv(7, 2); }", "Expr\\FuncCall")

    def it_ignores_a_loop_that_never_runs(self, live):
        assert not live("while (false) { echo intdiv(7, 2); }", "Expr\\FuncCall")

    def it_ignores_the_right_side_of_a_false_and(self, live):
        assert not live("$ok = false && intdiv(7, 2); echo $ok;", "Expr\\FuncCall")

    def it_keeps_a_condition_known_only_at_run_time(self, live):
        assert live("$n = 3; if ($n > 1) { echo intdiv($n, 2); }", "Expr\\FuncCall")


class DescribeCodeAfterLeaving:
    def it_ignores_statements_after_a_return(self, live):
        source = "function f() { return 1; echo intdiv(7, 2); }"
        assert not live(source, "Expr\\FuncCall", checks=("f();",))

    def it_ignores_statements_after_an_if_whose_branches_all_throw(self, live):
        source = ("function f($n) { if ($n) { throw new Exception('a'); } else { return 2; } "
                  "echo intdiv(7, 2); }")
        assert not live(source, "Expr\\FuncCall", "fn($c) => $c->name->toString() === 'intdiv'",
                        checks=("f(0);",))


class DescribeUncalledFunctions:
    def it_ignores_a_function_nothing_calls(self, live):
        source = "function helper($xs) { yield from $xs; }\nfunction f($xs) { return $xs; }"
        assert not live(source, "Expr\\YieldFrom", checks=("f([1]);",))

    def it_follows_calls_from_what_the_checks_call(self, live):
        source = ("function helper($xs) { yield from $xs; }\n"
                  "function f($xs) { return iterator_to_array(helper($xs), false); }")
        assert live(source, "Expr\\YieldFrom", checks=("f([1]);",))

    def it_does_not_count_a_call_with_only_constant_arguments(self, live):
        source = ("function helper($xs) { yield from $xs; }\n"
                  "function f($xs) { return array_merge(iterator_to_array(helper([]), false), $xs); }")
        assert not live(source, "Expr\\YieldFrom", checks=("f([1]);",))

    def it_counts_a_string_callable_as_a_call(self, live):
        source = ("function half(int $n): int { return intdiv($n, 2); }\n"
                  "function f(array $xs) { return array_map('half', $xs); }")
        assert live(source, "Expr\\FuncCall", "fn($c) => $c->name->toString() === 'intdiv'",
                    checks=("f([4]);",))

    def it_keeps_every_method_of_a_class(self, live):
        source = "class Box implements IteratorAggregate { public function getIterator(): Iterator { yield 1; } }"
        assert live(source, "Expr\\Yield_")


class DescribeThrownAwayValues:
    def it_ignores_an_assignment_nothing_reads(self, live):
        assert not live("function f($x) { $unused = $x instanceof Countable; return 1; }",
                        "Expr\\Instanceof_", checks=("f(1);",))
        assert live("function f($x) { $seen = $x instanceof Countable; return $seen; }",
                    "Expr\\Instanceof_", checks=("f(1);",))

    def it_ignores_a_discarded_call_to_a_pure_builtin(self, live):
        assert not live("function f() { memory_get_usage(); return 1; }", "Expr\\FuncCall",
                        checks=("f();",))

    def it_ignores_a_discarded_user_call_with_constant_arguments(self, live):
        source = ("function to_number(int|float $n) { return $n; }\n"
                  "function f($xs) { to_number('1'); return $xs; }")
        assert not live(source, "Expr\\FuncCall", "fn($c) => $c->name->toString() === 'to_number'",
                        checks=("f([1]);",))

    def it_keeps_a_discarded_user_call_that_is_given_a_variable(self, live):
        source = ("function record(ArrayObject $log): int { $log[] = 1; return count($log); }\n"
                  "function f() { $log = new ArrayObject(); record($log); return $log; }")
        assert live(source, "Expr\\FuncCall", "fn($c) => $c->name->toString() === 'record'",
                    checks=("f();",))

    def it_ignores_an_empty_foreach_by_reference(self, live):
        assert not live("function f(array $xs) { foreach ($xs as &$x) {} return $xs; }",
                        "Stmt\\Foreach_", checks=("f([1]);",))


class DescribeTheDefault:
    def it_leaves_checks_without_live_unchanged(self, live):
        assert live("if (false) { $x = intdiv(7, 2); }", "Expr\\FuncCall", default=True)

    def it_lets_an_audit_turn_live_on_for_every_check(self, live):
        assert not live("if (false) { $x = intdiv(7, 2); }", "Expr\\FuncCall", default=True,
                        setup=("\\Pyladder::$live = true;",))
