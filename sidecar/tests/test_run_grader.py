"""Tests for the sandboxed run-strategy grader.

The run grader executes user-typed source in a resource-limited subprocess,
concatenates the atom's setup entries as a preamble, runs the submitted source,
then evaluates only the ``assert``-prefixed entries. These tests pin the four
behaviours the contract calls out: a correct answer passes, a wrong answer fails
on the falsifying assert, an infinite loop is killed by the timeout (never
hangs), and a preamble-heavy atom (class + helpers + asserts) executes setup
before checking asserts.
"""

from __future__ import annotations

import pytest

from pyladder_sidecar.exercise_db import Atom
from pyladder_sidecar.grader import GradeRequest, Grader


@pytest.fixture
def grader():
    return Grader()


def run_atom(run_spec):
    return Atom(
        id=1,
        rule="a-run-atom",
        grader_type="run",
        name_pool=[],
        value_pool=[],
        difficulty=1,
        ladder_order=0,
        prerequisites=[],
        ast_matcher_spec={},
        prompt_template="Run drill for {name} = {value}.",
        run_spec=run_spec,
    )


def request_for(atom, source, **bindings):
    return GradeRequest(atom=atom, source=source, bindings=bindings)


class DescribeCorrectAnswer:
    def it_passes_when_all_asserts_hold(self, grader):
        atom = run_atom(
            {
                "signature": "def double(x):",
                "asserts": [
                    "assert double(2) == 4",
                    "assert double(0) == 0",
                    "assert double(-3) == -6",
                ],
            }
        )
        source = "def double(x):\n    return x * 2"
        result = grader.grade(request_for(atom, source))
        assert result.passed
        assert result.reason == ""

    def it_substitutes_bindings_into_the_asserts(self, grader):
        atom = run_atom(
            {
                "signature": "def {name}({value}):",
                "asserts": [
                    "assert {name}([1, 1, 2]) == 1",
                    "assert {name}([9]) == 9",
                ],
            }
        )
        source = "def mode(items):\n    return max(set(items), key=items.count)"
        result = grader.grade(
            request_for(atom, source, name="mode", value="items")
        )
        assert result.passed


class DescribeWrongAnswer:
    def it_fails_and_names_the_falsifying_assert(self, grader):
        atom = run_atom(
            {
                "signature": "def double(x):",
                "asserts": [
                    "assert double(2) == 4",
                    "assert double(5) == 10",
                ],
            }
        )
        # Correct for 2 (double(2)==4) but wrong for 5: caps the result at 8, so
        # double(5) returns 8, not 10 -> the second assert is the falsifying one.
        source = "def double(x):\n    return min(x * 2, 8)"
        result = grader.grade(request_for(atom, source))
        assert not result.passed
        assert "double(5) == 10" in result.reason

    def it_fails_when_the_source_raises_inside_an_assert(self, grader):
        atom = run_atom(
            {
                "signature": "def f(x):",
                "asserts": ["assert f(1) == 1"],
            }
        )
        source = "def f(x):\n    return undefined_name"
        result = grader.grade(request_for(atom, source))
        assert not result.passed
        assert result.reason

    def it_fails_when_the_source_has_a_syntax_error(self, grader):
        atom = run_atom(
            {
                "signature": "def f(x):",
                "asserts": ["assert f(1) == 1"],
            }
        )
        source = "def f(x)\n    return x"
        result = grader.grade(request_for(atom, source))
        assert not result.passed
        assert result.reason


class DescribeInfiniteLoop:
    def it_times_out_gracefully_instead_of_hanging(self, grader):
        atom = run_atom(
            {
                "signature": "def spin():",
                "asserts": ["assert spin() == 1"],
            }
        )
        source = "def spin():\n    while True:\n        pass\n    return 1"
        result = grader.grade(request_for(atom, source))
        assert not result.passed
        assert "time" in result.reason.lower()

    def it_kills_a_loop_in_the_preamble_too(self, grader):
        atom = run_atom(
            {
                "signature": "def f():",
                "asserts": [
                    "while True: pass",
                    "assert f() == 1",
                ],
            }
        )
        source = "def f():\n    return 1"
        result = grader.grade(request_for(atom, source))
        assert not result.passed
        assert "time" in result.reason.lower()


class DescribePreambleHeavyAtom:
    def it_runs_class_and_helper_setup_before_asserting(self, grader):
        atom = run_atom(
            {
                "signature": "def reverse_list(head):",
                "asserts": [
                    "class Node:\n    def __init__(self, v, n=None):\n"
                    "        self.val = v; self.next = n",
                    "def _build(vals):\n    h = None\n"
                    "    for v in reversed(vals): h = Node(v, h)\n    return h",
                    "def _to_list(h):\n    out = []\n"
                    "    while h: out.append(h.val); h = h.next\n    return out",
                    "assert _to_list(reverse_list(_build([1,2,3,4,5]))) == [5,4,3,2,1]",
                    "assert _to_list(reverse_list(_build([1,2]))) == [2,1]",
                    "assert _to_list(reverse_list(_build([]))) == []",
                ],
            }
        )
        source = (
            "def reverse_list(head):\n"
            "    prev = None\n"
            "    while head:\n"
            "        nxt = head.next\n"
            "        head.next = prev\n"
            "        prev = head\n"
            "        head = nxt\n"
            "    return prev"
        )
        result = grader.grade(request_for(atom, source))
        assert result.passed

    def it_fails_a_preamble_heavy_atom_on_a_wrong_answer(self, grader):
        atom = run_atom(
            {
                "signature": "def reverse_list(head):",
                "asserts": [
                    "class Node:\n    def __init__(self, v, n=None):\n"
                    "        self.val = v; self.next = n",
                    "def _build(vals):\n    h = None\n"
                    "    for v in reversed(vals): h = Node(v, h)\n    return h",
                    "def _to_list(h):\n    out = []\n"
                    "    while h: out.append(h.val); h = h.next\n    return out",
                    "assert _to_list(reverse_list(_build([1,2,3]))) == [3,2,1]",
                ],
            }
        )
        # Identity function: does not reverse.
        source = "def reverse_list(head):\n    return head"
        result = grader.grade(request_for(atom, source))
        assert not result.passed


class DescribeSetupThatIsNotAssertButHasAssertInside:
    def it_treats_a_non_assert_prefixed_entry_as_preamble(self, grader):
        # The memoize-style entry starts with `calls=[0]` (not `assert`), so it
        # is preamble; the assert inside it still runs and must hold.
        atom = run_atom(
            {
                "signature": "def {name}(fn):",
                "asserts": [
                    "calls=[0]\n@{name}\ndef fib(n):\n    calls[0]+=1\n"
                    "    return n if n<2 else fib(n-1)+fib(n-2)\nassert fib(10)==55",
                    "assert calls[0]==11",
                ],
            }
        )
        source = (
            "def memoize(fn):\n"
            "    cache = {}\n"
            "    def wrapper(*a):\n"
            "        if a not in cache:\n"
            "            cache[a] = fn(*a)\n"
            "        return cache[a]\n"
            "    return wrapper"
        )
        result = grader.grade(request_for(atom, source, name="memoize"))
        assert result.passed


class DescribeModuleIntrospectingDecorators:
    """@dataclass and @cached_property resolve types via ``sys.modules`` under the
    submission's ``__name__``. The sandbox must register that namespace as a real
    module or such decorators raise ``AttributeError: 'NoneType' object has no
    attribute '__dict__'`` and reject every correct answer. This regression guards
    the sys.modules registration in ``_restricted_namespace``.
    """

    def it_grades_a_frozen_dataclass_used_as_a_dict_key(self, grader):
        atom = run_atom(
            {
                "signature": "class {name}:",
                "asserts": [
                    "k1 = {name}('gpt', 'hi')\nk2 = {name}('gpt', 'hi')",
                    "assert k1 == k2",
                    "assert len({k1, k2}) == 1",
                    "d = {k1: 'x'}\nassert d[k2] == 'x'",
                ],
            }
        )
        source = (
            "from dataclasses import dataclass\n"
            "@dataclass(frozen=True)\n"
            "class CacheKey:\n"
            "    model: str\n"
            "    prompt: str\n"
        )
        result = grader.grade(request_for(atom, source, name="CacheKey"))
        assert result.passed

    def it_grades_a_cached_property(self, grader):
        atom = run_atom(
            {
                "signature": "class {name}:",
                "asserts": [
                    "c = {name}()\n_ = c.v\n_ = c.v",
                    "assert c.v == 42",
                    "assert {name}.calls == 1",
                ],
            }
        )
        source = (
            "from functools import cached_property\n"
            "class Box:\n"
            "    calls = 0\n"
            "    @cached_property\n"
            "    def v(self):\n"
            "        Box.calls += 1\n"
            "        return 42\n"
        )
        result = grader.grade(request_for(atom, source, name="Box"))
        assert result.passed


class DescribeMissingRunSpec:
    def it_fails_gracefully_when_the_atom_has_no_run_spec(self, grader):
        atom = Atom(
            id=1,
            rule="broken",
            grader_type="run",
            name_pool=[],
            value_pool=[],
            difficulty=1,
            ladder_order=0,
            prerequisites=[],
            ast_matcher_spec={},
            prompt_template="Broken run drill.",
            run_spec=None,
        )
        result = grader.grade(request_for(atom, "x = 1"))
        assert not result.passed
        assert result.reason
