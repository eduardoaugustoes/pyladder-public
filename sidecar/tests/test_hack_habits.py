"""A PHP habit is named on a failed Hack write (engine item E16, for Hack concepts).

A Hack concept's ``habits`` (``"from": "php"``) are the PHP forms a learner
carries into Hack: ``fn($x) =>``, ``use (&$n)``, ``int &$n``, ``[$a, $b] =``.
Habits are read by tree-sitter-php, which knows those PHP forms but not Hack's
own syntax: a ``vec<int>`` parameter, ``inout``, ``==>``, ``foo<>`` or
``<<__EntryPoint>>`` is an ERROR node. ``match_habit`` refuses any tree with
an error, so on a typical Hack answer no PHP habit could ever be named
(measured on atom 212's wrong answer, whose ``vec<int>`` parameter breaks the
parse).

``match_hack_habit`` reads the same tree but names a habit only through a node
whose own subtree has no error: the learner wrote every token of that node. A
spec that needs the whole tree to be right (``not``, a ``program``-wide check)
fails closed on a tree with errors. The server uses it only for a Hack atom
(``hhvm-run``, ``hh-typecheck``); a PHP atom keeps ``match_habit``.

tree-sitter parses in process, so none of these need docker.
"""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from pyladder_sidecar import plugins
from pyladder_sidecar.apply_question_judge import KeywordQuestionJudge
from pyladder_sidecar.exercise_db import ExerciseDB
from pyladder_sidecar.grader import GradeResult
from pyladder_sidecar.languages import default_registry_path, load_registry
from pyladder_sidecar.server import Server

php = plugins.get("php")

PHP_CONCEPTS = Path(__file__).resolve().parents[2] / "curriculum" / "languages" / "php" / "concepts.json"
HABITS = {
    concept["key"]: concept.get("habits", [])
    for concept in json.loads(PHP_CONCEPTS.read_text())["concepts"]
}


def node(node_type: str, *constraints: dict[str, Any]) -> dict[str, Any]:
    return {"kind": "node", "node": node_type, "constraints": list(constraints)}


ARROW_FN = {"id": "php-arrow-fn", "from": "php", "matcher": node("arrow_function"),
            "note": "fn is PHP's arrow function; Hack writes $x ==> $x * 2."}
USE_BY_REF = {"id": "use-by-reference", "from": "php",
              "matcher": node("anonymous_function_use_clause",
                              {"check": "has_child", "node": "by_ref"}),
              "note": "Hack has no use (&$n); write inout."}
REF_PARAM = {"id": "reference-parameter", "from": "php", "matcher": node("reference_modifier"),
             "note": "Hack has no &; mark the parameter inout."}
STRING_CALLABLE = {"id": "string-callable", "from": "php",
                   "matcher": node("encapsed_string", {"check": "value_is", "value": "strtoupper"}),
                   "note": "Pass strtoupper<>, not a string."}

HACK_LAMBDA = "function double_all(vec<int> $v): vec<int> {\n  return Vec\\map($v, fn($x) => $x * 2);\n}\n"
HACK_USE_REF = ("function count_up(vec<int> $v): int {\n  $n = 0;\n"
                "  $f = function($x) use (&$n) { $n++; };\n  return $n;\n}\n")
HACK_INOUT_CALL_REF = "function inc(inout int $n): void {\n  $n++;\n}\nfunction go(int $x): void {\n  inc(&$x);\n}\n"
HACK_ENTRY_LAMBDA = "<<__EntryPoint>>\nfunction main(): void {\n  $f = fn($x) => $x;\n}\n"
HACK_RIGHT = "function double_all(vec<int> $v): vec<int> {\n  return Vec\\map($v, $x ==> $x * 2);\n}\n"


class DescribeMatchingAHackAnswer:
    def it_names_a_php_arrow_function_beside_a_hack_generic(self):
        assert php.match_habit(HACK_LAMBDA, [ARROW_FN]) is None
        assert php.match_hack_habit(HACK_LAMBDA, [ARROW_FN]) == ARROW_FN

    def it_names_a_capture_by_reference_beside_a_hack_generic(self):
        assert php.match_hack_habit(HACK_USE_REF, [ARROW_FN, USE_BY_REF]) == USE_BY_REF

    def it_names_an_ampersand_argument_beside_an_inout_parameter(self):
        # `inc(&$x)` is PHP's call-site reference; the `inout int` before it
        # is an ERROR to tree-sitter-php.
        assert php.match_habit(HACK_INOUT_CALL_REF, [REF_PARAM]) is None
        assert php.match_hack_habit(HACK_INOUT_CALL_REF, [REF_PARAM]) == REF_PARAM

    def it_names_a_php_form_inside_an_entry_point(self):
        assert php.match_hack_habit(HACK_ENTRY_LAMBDA, [ARROW_FN]) == ARROW_FN

    def it_stays_quiet_on_the_hack_form(self):
        assert php.match_hack_habit(HACK_RIGHT, [ARROW_FN, USE_BY_REF, REF_PARAM]) is None

    def it_never_names_a_node_that_holds_an_error(self):
        # The function holds the `<int>` ERROR, so a function-wide habit cannot
        # say what the learner wrote inside it.
        any_function = {"id": "any-function", "matcher": node("function_definition"), "note": "n"}
        assert php.match_hack_habit(HACK_LAMBDA, [any_function]) is None

    def it_fails_a_not_spec_closed_on_a_tree_with_errors(self):
        # The arrow function could be hidden in an ERROR node, so "there is no
        # arrow function" is not something a recovered tree can say.
        no_arrow = {"id": "no-arrow", "matcher": {"kind": "not", "child": node("arrow_function")},
                    "note": "n"}
        assert php.match_hack_habit(HACK_RIGHT, [no_arrow]) is None
        assert php.match_hack_habit("function f(): int {\n  return 1;\n}\n", [no_arrow]) == no_arrow

    def it_matches_a_clean_source_as_match_habit_does(self):
        source = "function swap(int &$a, int &$b): void {\n  $t = $a;\n  $a = $b;\n  $b = $t;\n}\n"
        assert php.match_hack_habit(source, [REF_PARAM]) == php.match_habit(source, [REF_PARAM])
        assert php.match_hack_habit(source, [REF_PARAM]) == REF_PARAM

    def it_names_a_shipped_hack_habit_on_a_typed_answer(self):
        # hack-tuples' PHP habit, on an answer whose vec<int> parameter broke
        # the parse: before E16 for Hack no habit could be named here.
        source = ("function spread(vec<int> $xs): int {\n  [$lo, $hi] = min_max($xs);\n"
                  "  return $hi - $lo;\n}\n")
        assert php.match_habit(source, HABITS["hack-tuples"]) is None
        assert php.match_hack_habit(source, HABITS["hack-tuples"])["id"] == "bracket-destructuring"

    def it_names_a_string_callable_only_where_a_function_is_passed(self):
        # A string argument elsewhere (\explode's separator) is not a callable:
        # telling a learner who already wrote strtoupper<> to write it is wrong.
        habits = HABITS["hack-function-references"]
        passed_as_string = "function f(vec<string> $w): vec<string> {\n  return apply_each($w, 'strtoupper');\n}\n"
        other_string = ("function f(vec<string> $w): vec<string> {\n  \\explode(',', 'z');\n"
                        "  return apply_each($w, strtoupper<>);\n}\n")
        assert php.match_hack_habit(passed_as_string, habits)["id"] == "string-names-a-function"
        assert php.match_hack_habit(other_string, habits) is None


@pytest.fixture
def php_server(tmp_path: Path):
    language = load_registry(default_registry_path())["php"]
    database = ExerciseDB(tmp_path / "php.sqlite3", curriculum=language.curriculum,
                          expected_language="php")
    database.migrate()
    server = Server(database, question_judge=KeywordQuestionJudge(), plugin=plugins.get("php"))
    yield server
    database.close()


def failed_grade(server: Server, atom_id: int, source: str) -> dict[str, Any]:
    # The route's verdict is not under test (and a Hack one needs docker): only
    # which habit a failed grade names.
    server.grader.grade = lambda _request: GradeResult(passed=False, reason="failed")
    return server.handle({"id": 1, "method": "grade",
                          "params": {"atom_id": atom_id, "source": source}})["result"]


class DescribeTheGradeReply:
    def it_names_a_php_habit_on_a_hack_atom_whose_answer_uses_hack_syntax(self, php_server):
        source = ("function spread(vec<int> $xs): int {\n  [$lo, $hi] = min_max($xs);\n"
                  "  return $hi - $lo;\n}\n")
        reply = failed_grade(php_server, 212, source)
        assert reply["false_friend"]["id"] == "bracket-destructuring"
        assert reply["false_friend"]["from"] == "php"

    def it_keeps_a_php_atom_on_the_whole_tree_rule(self, php_server, monkeypatch):
        # Atom 57 is a PHP `run` atom: a source with an error names no habit.
        concept = php_server.concepts.concept_of(57)
        assert concept is not None
        monkeypatch.setattr(php_server.concepts, "concept_of",
                            lambda _atom_id: replace(concept, habits=[ARROW_FN]))
        reply = failed_grade(php_server, 57, HACK_LAMBDA)
        assert "false_friend" not in reply
