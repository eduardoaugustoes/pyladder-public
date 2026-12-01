import pytest

from pyladder_sidecar.exercise_db import Atom
from pyladder_sidecar.grader import (
    GradeRequest,
    Grader,
    ParseError,
    concretize,
    concretize_run_spec,
)


@pytest.fixture
def grader():
    return Grader()


def _synthetic_atom(rule, spec, ladder_order):
    """A grader-dialect atom used to exercise the Grader in isolation.

    The Grader interprets the canonical ``kind``/``constraints`` matcher dialect;
    these synthetic atoms carry that dialect directly so the grader tests stay
    decoupled from whatever the seeded curriculum ladder happens to contain.
    """
    return Atom(
        id=ladder_order,
        rule=rule,
        grader_type="parse",
        name_pool=[],
        value_pool=[],
        difficulty=1,
        ladder_order=ladder_order,
        prerequisites=[],
        ast_matcher_spec=spec,
        prompt_template="Synthetic drill for {name} = {value}.",
    )


@pytest.fixture
def atoms_by_rule():
    specs = {
        "assign-number-to-variable": {
            "kind": "node",
            "node": "Assign",
            "constraints": [
                {"check": "target_count", "count": 1},
                {"check": "value_is_constant"},
            ],
        },
        "define-function-with-a-parameter": {
            "kind": "node",
            "node": "FunctionDef",
            "constraints": [
                {"check": "min_args", "count": 1},
                {"check": "has_body"},
            ],
        },
        "define-a-class-skeleton": {
            "kind": "node",
            "node": "ClassDef",
            "constraints": [{"check": "has_body"}],
        },
        "write-a-comment": {"kind": "comment"},
        "a-simple-for-loop": {
            "kind": "node",
            "node": "For",
            "constraints": [{"check": "has_body"}],
        },
        "a-ternary-expression": {"kind": "node", "node": "IfExp"},
    }
    return {
        rule: _synthetic_atom(rule, spec, order)
        for order, (rule, spec) in enumerate(specs.items(), start=1)
    }


def request_for(atom, source, **bindings):
    return GradeRequest(atom=atom, source=source, bindings=bindings)


class DescribeDispatch:
    def it_selects_the_parse_strategy_by_grader_type(self, grader, atoms_by_rule):
        atom = atoms_by_rule["assign-number-to-variable"]
        result = grader.grade(request_for(atom, "total = 7", name="total", value=7))
        assert result.passed

    def it_never_hardcodes_atom_identity_only_grader_type(self, grader):
        # A synthetic atom with an unknown rule but grader_type=parse must still
        # grade purely from its spec, proving the dispatcher ignores the rule name.
        from pyladder_sidecar.exercise_db import Atom

        unknown = Atom(
            id=999,
            rule="a-rule-the-dispatcher-has-never-heard-of",
            grader_type="parse",
            name_pool=[],
            value_pool=[],
            difficulty=1,
            ladder_order=99,
            prerequisites=[],
            ast_matcher_spec={
                "kind": "node",
                "node": "Assign",
                "constraints": [{"check": "value_is_constant"}],
            },
            prompt_template="Assign {value} to {name}.",
        )
        assert grader.grade(request_for(unknown, "x = 1")).passed

    def it_dispatches_the_run_strategy_to_the_sandbox(self, grader, atoms_by_rule):
        from dataclasses import replace

        atom = replace(
            atoms_by_rule["assign-number-to-variable"],
            grader_type="run",
            run_spec={"asserts": ["assert total == 7"]},
        )
        assert grader.grade(request_for(atom, "total = 7")).passed
        assert not grader.grade(request_for(atom, "total = 9")).passed

    def it_fails_gracefully_on_an_unknown_grader_type(self, grader, atoms_by_rule):
        from dataclasses import replace

        atom = replace(atoms_by_rule["assign-number-to-variable"], grader_type="quantum")
        result = grader.grade(request_for(atom, "total = 7"))
        assert not result.passed
        assert "quantum" in result.reason


class DescribeSyntax:
    def it_rejects_syntactically_invalid_python(self, grader, atoms_by_rule):
        atom = atoms_by_rule["assign-number-to-variable"]
        result = grader.grade(request_for(atom, "total = = 7", name="total", value=7))
        assert not result.passed
        assert "syntax" in result.reason

    def it_does_not_pass_on_syntax_alone(self, grader, atoms_by_rule):
        # Syntactically perfect Python, but not the required structure.
        atom = atoms_by_rule["a-simple-for-loop"]
        result = grader.grade(request_for(atom, "x = 1"))
        assert not result.passed


class DescribeAssignNumberToVariable:
    def it_accepts_the_generated_answer(self, grader, atoms_by_rule):
        atom = atoms_by_rule["assign-number-to-variable"]
        result = grader.grade(request_for(atom, "count = 42", name="count", value=42))
        assert result.passed

    def it_rejects_a_wrong_variable_name(self, grader, atoms_by_rule):
        atom = atoms_by_rule["assign-number-to-variable"]
        result = grader.grade(request_for(atom, "total = 42", name="count", value=42))
        assert not result.passed

    def it_rejects_a_wrong_value(self, grader, atoms_by_rule):
        atom = atoms_by_rule["assign-number-to-variable"]
        result = grader.grade(request_for(atom, "count = 9", name="count", value=42))
        assert not result.passed

    def it_rejects_a_non_constant_value(self, grader, atoms_by_rule):
        atom = atoms_by_rule["assign-number-to-variable"]
        result = grader.grade(request_for(atom, "count = 41 + 1", name="count", value=42))
        assert not result.passed

    def it_rejects_a_completely_wrong_node(self, grader, atoms_by_rule):
        atom = atoms_by_rule["assign-number-to-variable"]
        result = grader.grade(request_for(atom, "def count(): pass", name="count", value=42))
        assert not result.passed

    def it_grades_structure_only_without_bindings(self, grader, atoms_by_rule):
        atom = atoms_by_rule["assign-number-to-variable"]
        assert grader.grade(request_for(atom, "anything = 5")).passed


class DescribeDefineFunctionWithAParameter:
    def it_accepts_a_function_with_a_parameter(self, grader, atoms_by_rule):
        atom = atoms_by_rule["define-function-with-a-parameter"]
        source = "def greet(name):\n    return name"
        assert grader.grade(request_for(atom, source, name="greet", value="name")).passed

    def it_rejects_a_function_with_no_parameters(self, grader, atoms_by_rule):
        atom = atoms_by_rule["define-function-with-a-parameter"]
        source = "def greet():\n    return 1"
        assert not grader.grade(request_for(atom, source, name="greet", value="name")).passed

    def it_rejects_a_wrong_function_name(self, grader, atoms_by_rule):
        atom = atoms_by_rule["define-function-with-a-parameter"]
        source = "def process(name):\n    return name"
        assert not grader.grade(request_for(atom, source, name="greet", value="name")).passed

    def it_rejects_a_bare_variable_assignment(self, grader, atoms_by_rule):
        atom = atoms_by_rule["define-function-with-a-parameter"]
        assert not grader.grade(request_for(atom, "greet = 1", name="greet")).passed


class DescribeDefineAClassSkeleton:
    def it_accepts_a_class_with_a_body(self, grader, atoms_by_rule):
        atom = atoms_by_rule["define-a-class-skeleton"]
        source = "class Account:\n    pass"
        assert grader.grade(request_for(atom, source, name="Account")).passed

    def it_rejects_a_wrong_class_name(self, grader, atoms_by_rule):
        atom = atoms_by_rule["define-a-class-skeleton"]
        source = "class Widget:\n    pass"
        assert not grader.grade(request_for(atom, source, name="Account")).passed

    def it_rejects_a_function_instead_of_a_class(self, grader, atoms_by_rule):
        atom = atoms_by_rule["define-a-class-skeleton"]
        source = "def Account():\n    pass"
        assert not grader.grade(request_for(atom, source, name="Account")).passed


class DescribeWriteAComment:
    def it_accepts_source_containing_a_comment(self, grader, atoms_by_rule):
        atom = atoms_by_rule["write-a-comment"]
        assert grader.grade(request_for(atom, "# TODO fix later")).passed

    def it_accepts_a_trailing_comment(self, grader, atoms_by_rule):
        atom = atoms_by_rule["write-a-comment"]
        assert grader.grade(request_for(atom, "x = 1  # note")).passed

    def it_rejects_source_with_no_comment(self, grader, atoms_by_rule):
        atom = atoms_by_rule["write-a-comment"]
        assert not grader.grade(request_for(atom, "x = 1")).passed

    def it_does_not_treat_a_hash_in_a_string_as_a_comment(self, grader, atoms_by_rule):
        atom = atoms_by_rule["write-a-comment"]
        assert not grader.grade(request_for(atom, 'x = "# not a comment"')).passed


class DescribeASimpleForLoop:
    def it_accepts_a_for_loop_with_a_body(self, grader, atoms_by_rule):
        atom = atoms_by_rule["a-simple-for-loop"]
        source = "for item in items:\n    print(item)"
        assert grader.grade(request_for(atom, source)).passed

    def it_rejects_a_while_loop(self, grader, atoms_by_rule):
        atom = atoms_by_rule["a-simple-for-loop"]
        source = "while True:\n    break"
        assert not grader.grade(request_for(atom, source)).passed

    def it_rejects_a_plain_assignment(self, grader, atoms_by_rule):
        atom = atoms_by_rule["a-simple-for-loop"]
        assert not grader.grade(request_for(atom, "item = items")).passed


class DescribeATernaryExpression:
    def it_accepts_a_conditional_expression(self, grader, atoms_by_rule):
        atom = atoms_by_rule["a-ternary-expression"]
        source = "result = 'positive' if n > 0 else 'negative'"
        assert grader.grade(request_for(atom, source)).passed

    def it_rejects_a_plain_if_statement(self, grader, atoms_by_rule):
        atom = atoms_by_rule["a-ternary-expression"]
        source = "if n > 0:\n    result = 'positive'"
        assert not grader.grade(request_for(atom, source)).passed

    def it_rejects_a_plain_assignment(self, grader, atoms_by_rule):
        atom = atoms_by_rule["a-ternary-expression"]
        assert not grader.grade(request_for(atom, "result = 'positive'")).passed


class DescribeSpecCombinators:
    def it_matches_an_all_combinator_when_every_child_matches(self, grader):
        from pyladder_sidecar.exercise_db import Atom

        atom = Atom(
            id=1, rule="r", grader_type="parse", name_pool=[], value_pool=[],
            difficulty=1, ladder_order=0, prerequisites=[],
            prompt_template="Match {name} against {value}.",
            ast_matcher_spec={
                "kind": "all",
                "children": [
                    {"kind": "node", "node": "Assign", "constraints": []},
                    {"kind": "comment"},
                ],
            },
        )
        assert grader.grade(request_for(atom, "x = 1  # yes")).passed
        assert not grader.grade(request_for(atom, "x = 1")).passed

    def it_matches_an_any_combinator_when_one_child_matches(self, grader):
        from pyladder_sidecar.exercise_db import Atom

        atom = Atom(
            id=1, rule="r", grader_type="parse", name_pool=[], value_pool=[],
            difficulty=1, ladder_order=0, prerequisites=[],
            prompt_template="Match {name} against {value}.",
            ast_matcher_spec={
                "kind": "any",
                "children": [
                    {"kind": "node", "node": "For", "constraints": []},
                    {"kind": "node", "node": "While", "constraints": []},
                ],
            },
        )
        assert grader.grade(request_for(atom, "while True:\n    break")).passed
        assert not grader.grade(request_for(atom, "x = 1")).passed


class DescribeConcretize:
    def it_is_the_identity_transform_without_bindings(self, atoms_by_rule):
        spec = atoms_by_rule["assign-number-to-variable"].ast_matcher_spec
        assert concretize(spec, {}) == spec

    def it_appends_concrete_constraints_for_assignments(self, atoms_by_rule):
        spec = atoms_by_rule["assign-number-to-variable"].ast_matcher_spec
        pinned = concretize(spec, {"name": "total", "value": 7})
        checks = [c["check"] for c in pinned["constraints"]]
        assert "target_name_is" in checks
        assert "value_equals" in checks

    def it_does_not_mutate_the_original_spec(self, atoms_by_rule):
        spec = atoms_by_rule["assign-number-to-variable"].ast_matcher_spec
        original_constraint_count = len(spec["constraints"])
        concretize(spec, {"name": "total", "value": 7})
        assert len(spec["constraints"]) == original_constraint_count


class DescribeConcretizePlaceholders:
    def it_substitutes_a_bare_name_placeholder_in_a_constraint(self):
        spec = {
            "kind": "node",
            "node": "Assign",
            "constraints": [{"check": "target_name_is", "name": "{name}"}],
        }
        pinned = concretize(spec, {"name": "total", "value": 7})
        assert pinned["constraints"][0]["name"] == "total"

    def it_preserves_the_value_type_for_a_bare_value_placeholder(self):
        spec = {
            "kind": "node",
            "node": "Assign",
            "constraints": [{"check": "value_equals", "value": "{value}"}],
        }
        pinned = concretize(spec, {"name": "total", "value": 7})
        substituted = pinned["constraints"][0]["value"]
        assert substituted == 7
        assert isinstance(substituted, int)

    def it_substitutes_placeholders_embedded_in_larger_strings(self):
        spec = {"kind": "node", "node": "Call", "label": "call to {name} with {value}"}
        pinned = concretize(spec, {"name": "greet", "value": "x"})
        assert pinned["label"] == "call to greet with x"

    def it_substitutes_recursively_through_combinators_and_lists(self):
        spec = {
            "kind": "all",
            "children": [
                {
                    "kind": "node",
                    "node": "Assign",
                    "constraints": [{"check": "target_name_is", "name": "{name}"}],
                },
                {
                    "kind": "any",
                    "children": [
                        {"kind": "node", "node": "Name", "id": "{name}"},
                    ],
                },
            ],
        }
        pinned = concretize(spec, {"name": "score", "value": 3})
        first = pinned["children"][0]["constraints"][0]["name"]
        nested = pinned["children"][1]["children"][0]["id"]
        assert first == "score"
        assert nested == "score"

    def it_leaves_strings_without_placeholders_untouched(self):
        # A "Name" node carries no legacy constraint synthesis, so the only
        # transform in play is placeholder substitution — and with no
        # placeholders present it is a no-op.
        spec = {"kind": "node", "node": "Name", "id": "literal_identifier"}
        assert concretize(spec, {"name": "total", "value": 7}) == spec

    def it_matches_a_templated_spec_for_a_fixed_seeds_bindings(self, grader):
        from pyladder_sidecar.exercise_db import Atom

        atom = Atom(
            id=42,
            rule="assign-the-drawn-number",
            grader_type="parse",
            name_pool=[],
            value_pool=[],
            difficulty=1,
            ladder_order=0,
            prerequisites=[],
            ast_matcher_spec={
                "kind": "node",
                "node": "Assign",
                "constraints": [
                    {"check": "target_count", "count": 1},
                    {"check": "target_name_is", "name": "{name}"},
                    {"check": "value_equals", "value": "{value}"},
                ],
            },
            prompt_template="Assign {value} to {name}.",
        )
        assert grader.grade(request_for(atom, "total = 7", name="total", value=7)).passed
        assert not grader.grade(request_for(atom, "count = 7", name="total", value=7)).passed
        assert not grader.grade(request_for(atom, "total = 9", name="total", value=7)).passed


class DescribeConcretizeRunSpec:
    def it_substitutes_placeholders_in_the_signature(self):
        run_spec = {"signature": "def {name}({value}):", "asserts": []}
        concrete = concretize_run_spec(run_spec, {"name": "mode", "value": "items"})
        assert concrete["signature"] == "def mode(items):"

    def it_substitutes_placeholders_in_every_assert_line(self):
        run_spec = {
            "signature": "def {name}({value}):",
            "asserts": [
                "assert {name}([1, 1, 2]) == 1",
                "assert {name}([7]) == 7",
            ],
        }
        concrete = concretize_run_spec(run_spec, {"name": "mode", "value": "items"})
        assert concrete["asserts"] == [
            "assert mode([1, 1, 2]) == 1",
            "assert mode([7]) == 7",
        ]

    def it_substitutes_placeholders_in_setup_lines_when_present(self):
        run_spec = {
            "signature": "def {name}({value}):",
            "setup": ["{value} = [1, 2, 3]"],
            "asserts": ["assert {name}({value}) == 6"],
        }
        concrete = concretize_run_spec(run_spec, {"name": "total", "value": "nums"})
        assert concrete["setup"] == ["nums = [1, 2, 3]"]
        assert concrete["asserts"] == ["assert total(nums) == 6"]

    def it_is_the_identity_transform_without_bindings(self):
        run_spec = {"signature": "def {name}({value}):", "asserts": ["assert {name}(1)"]}
        assert concretize_run_spec(run_spec, {}) == run_spec

    def it_matches_a_templated_run_spec_for_a_fixed_seeds_bindings(self):
        from pyladder_sidecar.prompt_assembler import PromptAssembler
        from pyladder_sidecar.exercise_db import Atom

        atom = Atom(
            id=57,
            rule="counter-most-common",
            grader_type="run",
            name_pool=["most_common", "mode", "top_item"],
            value_pool=["items", "data", "seq"],
            difficulty=6,
            ladder_order=57,
            prerequisites=[],
            ast_matcher_spec={},
            prompt_template=(
                "Define {name} over {value} returning the most common element."
            ),
        )
        prompt = PromptAssembler().assemble(atom, seed=1)
        run_spec = {
            "signature": "def {name}({value}):",
            "asserts": ["assert {name}([1, 1, 2]) == 1"],
        }
        concrete = concretize_run_spec(
            run_spec, {"name": prompt.name, "value": prompt.value}
        )
        assert concrete["signature"] == f"def {prompt.name}({prompt.value}):"
        assert concrete["asserts"] == [f"assert {prompt.name}([1, 1, 2]) == 1"]


class DescribeStructuredVerdict:
    """The verdict must pinpoint a bad character and distinguish error kinds —
    the visibility that turns a mystery fail into a diagnosable one."""

    def it_pinpoints_an_invalid_character(self, grader, atoms_by_rule):
        atom = atoms_by_rule["assign-number-to-variable"]
        # A smart quote (U+201C) is the classic bad char from autocorrect.
        result = grader.grade(request_for(atom, "check = “x”"))
        assert not result.passed
        assert result.parse_error is not None
        assert result.parse_error.kind == "SyntaxError"
        assert "U+201C" in result.parse_error.msg
        assert result.parse_error.offset is not None  # the column is located

    def it_distinguishes_indentation_from_syntax(self, grader, atoms_by_rule):
        atom = atoms_by_rule["assign-number-to-variable"]
        result = grader.grade(request_for(atom, "  check = n != 10"))
        assert not result.passed
        assert result.parse_error is not None
        assert result.parse_error.kind == "IndentationError"

    def it_locates_a_syntax_error_in_a_RUN_atom_not_just_a_parse_atom(self, grader, atoms_by_rule):
        # Regression: a run atom used to report a bare "syntax error: invalid
        # syntax" with no line, because the sandbox dropped the location.
        atom = Atom(
            id=900, rule="run-syntax-probe", grader_type="run",
            name_pool=["f"], value_pool=[""], difficulty=1, ladder_order=900,
            prerequisites=[], ast_matcher_spec={},
            prompt_template="Define f().",
            run_spec={"signature": "def f():", "asserts": ["assert f() == 1"]},
        )
        broken = "def f():\n    return x = 1\n"
        result = grader.grade(request_for(atom, broken))
        assert not result.passed
        assert result.parse_error is not None
        assert result.parse_error.lineno == 2
        assert "line 2" in result.reason

    def it_points_the_caret_at_the_offending_character(self):
        error = ParseError(
            kind="SyntaxError", msg="invalid syntax",
            lineno=7, offset=24, text="        return self._t = t",
        )
        # Indent is stripped from the line, so the caret must shift with it —
        # otherwise a tab-indented line marks a column far past the real one.
        assert error.caret_view() == "return self._t = t\n               ^"

    def it_has_no_caret_view_without_a_location(self):
        assert ParseError(kind="SyntaxError", msg="bad").caret_view() is None

    def it_names_indentation_errors_distinctly_in_the_summary(self):
        indent = ParseError(kind="IndentationError", msg="unexpected indent", lineno=3)
        assert indent.summary() == "indentation error (line 3): unexpected indent"

    def it_reports_shape_matched_on_a_valid_but_wrong_shape(self, grader, atoms_by_rule):
        atom = atoms_by_rule["assign-number-to-variable"]
        # Parses fine, wrong shape (bare expression, no assignment).
        result = grader.grade(request_for(atom, "n != 10"))
        assert result.shape_matched is False
        assert result.parse_error is None


class DescribeCommentContent:
    """Precision: 'write a comment that says X' means the comment must say
    EXACTLY X — the extra-'!' bug. A bare {"kind":"comment"} still accepts any."""

    def _comment_atom(self, says):
        return _synthetic_atom("says-comment", {"kind": "comment", "says": says}, 99)

    def it_requires_exact_comment_content(self, grader):
        atom = self._comment_atom("this is a comment")
        assert grader.grade(request_for(atom, "# this is a comment")).passed
        # An extra '!' the prompt didn't ask for must FAIL.
        assert not grader.grade(request_for(atom, "# this is a comment!")).passed
        assert not grader.grade(request_for(atom, "# something else")).passed

    def it_tolerates_the_formatting_space_after_hash(self, grader):
        atom = self._comment_atom("note")
        assert grader.grade(request_for(atom, "# note")).passed
        assert grader.grade(request_for(atom, "#note")).passed

    def it_accepts_the_exact_text_as_a_trailing_comment(self, grader):
        atom = self._comment_atom("done")
        assert grader.grade(request_for(atom, "x = 1  # done")).passed

    def it_still_accepts_any_comment_when_no_says_given(self, grader):
        atom = _synthetic_atom("any-comment", {"kind": "comment"}, 98)
        assert grader.grade(request_for(atom, "# anything at all")).passed
