"""Predicate-level tests for every AST check the 100-atom curriculum needs.

Each check is exercised in isolation via a synthetic ``parse`` atom whose
``ast_matcher_spec`` is a single ``node`` (or ``comment``) carrying exactly the
one constraint under test. Every check gets a satisfying snippet (asserts
``passed``) and a violating snippet (asserts ``not passed``), so a check that is
accidentally always-true or always-false cannot slip through.
"""

from pyladder_sidecar.exercise_db import Atom
from pyladder_sidecar.grader import GradeRequest, Grader


def _atom(spec: dict) -> Atom:
    return Atom(
        id=1,
        rule="synthetic",
        grader_type="parse",
        name_pool=[],
        value_pool=[],
        difficulty=1,
        ladder_order=0,
        prerequisites=[],
        ast_matcher_spec=spec,
        prompt_template="Synthetic drill for {name} = {value}.",
    )


def _node_spec(node: str, *constraints: dict) -> dict:
    return {"kind": "node", "node": node, "constraints": list(constraints)}


def grades(spec: dict, source: str) -> bool:
    return Grader().grade(GradeRequest(atom=_atom(spec), source=source)).passed


# --- constant_type_is -------------------------------------------------------


class DescribeConstantTypeIs:
    def it_accepts_the_named_type(self):
        spec = _node_spec("Assign", {"check": "constant_type_is", "type": "int"})
        assert grades(spec, "x = 42")

    def it_rejects_a_different_type(self):
        spec = _node_spec("Assign", {"check": "constant_type_is", "type": "int"})
        assert not grades(spec, "x = 3.14")

    def it_distinguishes_bool_from_int(self):
        spec = _node_spec("Assign", {"check": "constant_type_is", "type": "int"})
        assert not grades(spec, "x = True")

    def it_matches_bool_exactly(self):
        spec = _node_spec("Assign", {"check": "constant_type_is", "type": "bool"})
        assert grades(spec, "x = True")

    def it_matches_none(self):
        spec = _node_spec("Assign", {"check": "constant_type_is", "type": "NoneType"})
        assert grades(spec, "x = None")
        assert not grades(spec, "x = 0")


# --- target predicates ------------------------------------------------------


class DescribeTargetIsName:
    def it_accepts_a_bare_name_target(self):
        assert grades(_node_spec("Assign", {"check": "target_is_name"}), "x = 1")

    def it_rejects_a_tuple_target(self):
        assert not grades(_node_spec("Assign", {"check": "target_is_name"}), "a, b = 1, 2")


class DescribeTargetIsTuple:
    def it_accepts_a_tuple_target(self):
        assert grades(_node_spec("Assign", {"check": "target_is_tuple"}), "a, b = 1, 2")

    def it_rejects_a_name_target(self):
        assert not grades(_node_spec("Assign", {"check": "target_is_tuple"}), "x = 1")


class DescribeTargetIsValidIdentifier:
    def it_accepts_an_identifier_target(self):
        assert grades(_node_spec("Assign", {"check": "target_is_valid_identifier"}), "total = 1")

    def it_rejects_a_tuple_target(self):
        assert not grades(
            _node_spec("Assign", {"check": "target_is_valid_identifier"}), "a, b = 1, 2"
        )


class DescribeTargetIsSnakeCase:
    def it_accepts_snake_case(self):
        assert grades(_node_spec("Assign", {"check": "target_is_snake_case"}), "user_count = 1")

    def it_accepts_a_single_lowercase_word(self):
        assert grades(_node_spec("Assign", {"check": "target_is_snake_case"}), "total = 1")

    def it_rejects_camel_case(self):
        assert not grades(_node_spec("Assign", {"check": "target_is_snake_case"}), "userCount = 1")

    def it_rejects_upper_snake_case(self):
        assert not grades(_node_spec("Assign", {"check": "target_is_snake_case"}), "MAX = 1")


class DescribeTargetIsUpperSnakeCase:
    def it_accepts_upper_snake_case(self):
        assert grades(
            _node_spec("Assign", {"check": "target_is_upper_snake_case"}), "MAX_SIZE = 1"
        )

    def it_accepts_a_single_upper_word(self):
        assert grades(_node_spec("Assign", {"check": "target_is_upper_snake_case"}), "PI = 3")

    def it_rejects_lower_snake_case(self):
        assert not grades(
            _node_spec("Assign", {"check": "target_is_upper_snake_case"}), "max_size = 1"
        )


class DescribeUnpackTargetCount:
    def it_accepts_the_exact_count(self):
        spec = _node_spec("Assign", {"check": "unpack_target_count", "count": 2})
        assert grades(spec, "a, b = 1, 2")

    def it_rejects_a_wrong_count(self):
        spec = _node_spec("Assign", {"check": "unpack_target_count", "count": 2})
        assert not grades(spec, "a, b, c = 1, 2, 3")

    def it_rejects_a_non_tuple_target(self):
        spec = _node_spec("Assign", {"check": "unpack_target_count", "count": 2})
        assert not grades(spec, "x = 1")


# --- value node kind --------------------------------------------------------


class DescribeValueNodeIs:
    def it_accepts_a_list_value(self):
        assert grades(_node_spec("Assign", {"check": "value_node_is", "node": "List"}), "x = [1]")

    def it_rejects_a_non_list_value(self):
        assert not grades(
            _node_spec("Assign", {"check": "value_node_is", "node": "List"}), "x = 1"
        )

    def it_accepts_a_dict_value(self):
        assert grades(
            _node_spec("Assign", {"check": "value_node_is", "node": "Dict"}), "x = {'a': 1}"
        )

    def it_accepts_a_set_value(self):
        assert grades(
            _node_spec("Assign", {"check": "value_node_is", "node": "Set"}), "x = {1, 2}"
        )

    def it_accepts_an_ifexp_value(self):
        assert grades(
            _node_spec("Assign", {"check": "value_node_is", "node": "IfExp"}),
            "x = 1 if n else 2",
        )

    def it_accepts_a_compare_value(self):
        assert grades(
            _node_spec("Assign", {"check": "value_node_is", "node": "Compare"}), "x = a > b"
        )

    def it_accepts_a_subscript_value(self):
        assert grades(
            _node_spec("Assign", {"check": "value_node_is", "node": "Subscript"}), "x = a[0]"
        )

    def it_accepts_a_binop_value(self):
        assert grades(
            _node_spec("Assign", {"check": "value_node_is", "node": "BinOp"}), "x = a + b"
        )

    def it_accepts_a_tuple_value(self):
        assert grades(
            _node_spec("Assign", {"check": "value_node_is", "node": "Tuple"}), "x = (1, 2)"
        )

    def it_accepts_an_fstring_value(self):
        assert grades(
            _node_spec("Assign", {"check": "value_node_is", "node": "JoinedStr"}),
            'x = f"{a}"',
        )


class DescribeValueIsBinop:
    def it_accepts_a_binop(self):
        assert grades(_node_spec("Assign", {"check": "value_is_binop"}), "x = a + b")

    def it_rejects_a_constant(self):
        assert not grades(_node_spec("Assign", {"check": "value_is_binop"}), "x = 1")


class DescribeValueIsFstring:
    def it_accepts_an_fstring(self):
        assert grades(_node_spec("Assign", {"check": "value_is_fstring"}), 'x = f"hi {n}"')

    def it_rejects_a_plain_string(self):
        assert not grades(_node_spec("Assign", {"check": "value_is_fstring"}), 'x = "hi"')


class DescribeValueIsTuple:
    def it_accepts_a_tuple_value(self):
        assert grades(_node_spec("Assign", {"check": "value_is_tuple"}), "x = 1, 2")

    def it_rejects_a_list_value(self):
        assert not grades(_node_spec("Assign", {"check": "value_is_tuple"}), "x = [1, 2]")


class DescribeValueTupleLen:
    def it_accepts_the_exact_length(self):
        spec = _node_spec("Assign", {"check": "value_tuple_len", "count": 2})
        assert grades(spec, "x = (1, 2)")

    def it_rejects_a_wrong_length(self):
        spec = _node_spec("Assign", {"check": "value_tuple_len", "count": 2})
        assert not grades(spec, "x = (1, 2, 3)")


class DescribeValueTupleEltsAreNames:
    def it_accepts_a_tuple_of_names(self):
        assert grades(_node_spec("Assign", {"check": "value_tuple_elts_are_names"}), "x = a, b")

    def it_rejects_a_tuple_with_a_constant(self):
        assert not grades(
            _node_spec("Assign", {"check": "value_tuple_elts_are_names"}), "x = a, 2"
        )


# --- comprehensions / builtins / operators ---------------------------------


class DescribeUsesComprehension:
    def it_accepts_a_list_comprehension(self):
        assert grades(
            _node_spec("Assign", {"check": "uses_comprehension"}), "x = [i for i in items]"
        )

    def it_rejects_a_plain_list(self):
        assert not grades(_node_spec("Assign", {"check": "uses_comprehension"}), "x = [1, 2]")


class DescribeCallsBuiltin:
    def it_accepts_a_call_to_the_named_builtin(self):
        spec = _node_spec("Call", {"check": "calls_builtin", "name": "print"})
        assert grades(spec, "print('hi')")

    def it_rejects_a_call_to_a_different_function(self):
        spec = _node_spec("Call", {"check": "calls_builtin", "name": "print"})
        assert not grades(spec, "log('hi')")


class DescribeUsesOperator:
    def it_accepts_the_named_operator(self):
        spec = _node_spec("BinOp", {"check": "uses_operator", "operator": "Add"})
        assert grades(spec, "x = a + b")

    def it_rejects_a_different_operator(self):
        spec = _node_spec("BinOp", {"check": "uses_operator", "operator": "Add"})
        assert not grades(spec, "x = a * b")

    def it_matches_a_comparison_operator(self):
        spec = _node_spec("Compare", {"check": "uses_operator", "operator": "In"})
        assert grades(spec, "x = a in b")


class DescribeUsesOperatorIn:
    def it_accepts_any_of_the_listed_operators(self):
        spec = _node_spec(
            "BoolOp", {"check": "uses_operator_in", "operators": ["And", "Or", "Not"]}
        )
        assert grades(spec, "x = a and b")

    def it_rejects_when_no_listed_operator_is_present(self):
        spec = _node_spec(
            "BinOp", {"check": "uses_operator_in", "operators": ["And", "Or", "Not"]}
        )
        assert not grades(spec, "x = a + b")


# --- if / branch ------------------------------------------------------------


class DescribeHasElif:
    def it_accepts_an_if_with_elif(self):
        assert grades(_node_spec("If", {"check": "has_elif"}), "if a:\n    pass\nelif b:\n    pass")

    def it_rejects_an_if_with_plain_else(self):
        assert not grades(
            _node_spec("If", {"check": "has_elif"}), "if a:\n    pass\nelse:\n    pass"
        )

    def it_rejects_a_bare_if(self):
        assert not grades(_node_spec("If", {"check": "has_elif"}), "if a:\n    pass")


class DescribeHasOrelse:
    def it_accepts_an_if_with_else(self):
        assert grades(
            _node_spec("If", {"check": "has_orelse"}), "if a:\n    pass\nelse:\n    pass"
        )

    def it_rejects_a_bare_if(self):
        assert not grades(_node_spec("If", {"check": "has_orelse"}), "if a:\n    pass")


class DescribeTestIsCompare:
    def it_accepts_a_comparison_test(self):
        assert grades(_node_spec("If", {"check": "test_is_compare"}), "if a > b:\n    pass")

    def it_rejects_a_name_test(self):
        assert not grades(_node_spec("If", {"check": "test_is_compare"}), "if flag:\n    pass")


class DescribeFirstBodyStmtIs:
    def it_accepts_when_the_first_statement_matches(self):
        spec = _node_spec("FunctionDef", {"check": "first_body_stmt_is", "node": "If"})
        assert grades(spec, "def f():\n    if a:\n        pass")

    def it_rejects_when_the_first_statement_differs(self):
        spec = _node_spec("FunctionDef", {"check": "first_body_stmt_is", "node": "If"})
        assert not grades(spec, "def f():\n    x = 1")


class DescribeFirstIfBodyContainsReturn:
    def it_accepts_a_return_inside_the_if_body(self):
        spec = _node_spec("If", {"check": "first_if_body_contains_return"})
        assert grades(spec, "if a:\n    return 1")

    def it_rejects_an_if_body_without_a_return(self):
        spec = _node_spec("If", {"check": "first_if_body_contains_return"})
        assert not grades(spec, "if a:\n    x = 1")


class DescribeOrelseTerminalHasBody:
    def it_accepts_an_else_branch_with_a_body(self):
        spec = _node_spec("If", {"check": "orelse_terminal_has_body"})
        assert grades(spec, "if a:\n    pass\nelse:\n    x = 1")

    def it_rejects_a_bare_if(self):
        spec = _node_spec("If", {"check": "orelse_terminal_has_body"})
        assert not grades(spec, "if a:\n    pass")

    def it_follows_an_elif_chain_to_its_terminal_else(self):
        spec = _node_spec("If", {"check": "orelse_terminal_has_body"})
        assert grades(spec, "if a:\n    pass\nelif b:\n    pass\nelse:\n    x = 1")


# --- imports ----------------------------------------------------------------


class DescribeImportsModule:
    def it_accepts_the_named_module(self):
        spec = _node_spec("Import", {"check": "imports_module", "name": "math"})
        assert grades(spec, "import math")

    def it_rejects_a_different_module(self):
        spec = _node_spec("Import", {"check": "imports_module", "name": "math"})
        assert not grades(spec, "import os")


class DescribeImportsName:
    def it_accepts_the_named_import(self):
        spec = _node_spec("ImportFrom", {"check": "imports_name", "name": "pi"})
        assert grades(spec, "from math import pi")

    def it_rejects_a_different_name(self):
        spec = _node_spec("ImportFrom", {"check": "imports_name", "name": "pi"})
        assert not grades(spec, "from math import sqrt")


class DescribeImportFromModuleIs:
    def it_accepts_the_named_source_module(self):
        spec = _node_spec("ImportFrom", {"check": "import_from_module_is", "name": "math"})
        assert grades(spec, "from math import pi")

    def it_rejects_a_different_source_module(self):
        spec = _node_spec("ImportFrom", {"check": "import_from_module_is", "name": "math"})
        assert not grades(spec, "from os import path")


# --- function arguments -----------------------------------------------------


class DescribeHasDefaults:
    def it_accepts_a_parameter_with_a_default(self):
        assert grades(_node_spec("FunctionDef", {"check": "has_defaults"}), "def f(a=1): pass")

    def it_rejects_a_function_without_defaults(self):
        assert not grades(_node_spec("FunctionDef", {"check": "has_defaults"}), "def f(a): pass")


class DescribeHasVararg:
    def it_accepts_a_star_args_parameter(self):
        assert grades(_node_spec("FunctionDef", {"check": "has_vararg"}), "def f(*args): pass")

    def it_rejects_a_function_without_vararg(self):
        assert not grades(_node_spec("FunctionDef", {"check": "has_vararg"}), "def f(a): pass")


class DescribeHasKwarg:
    def it_accepts_a_double_star_kwargs_parameter(self):
        assert grades(_node_spec("FunctionDef", {"check": "has_kwarg"}), "def f(**kw): pass")

    def it_rejects_a_function_without_kwarg(self):
        assert not grades(_node_spec("FunctionDef", {"check": "has_kwarg"}), "def f(a): pass")


class DescribeHasKwonlyargs:
    def it_accepts_a_keyword_only_parameter(self):
        assert grades(
            _node_spec("FunctionDef", {"check": "has_kwonlyargs"}), "def f(*, key): pass"
        )

    def it_rejects_a_function_without_keyword_only_args(self):
        assert not grades(
            _node_spec("FunctionDef", {"check": "has_kwonlyargs"}), "def f(a): pass"
        )


class DescribeReturnsValue:
    def it_accepts_a_return_with_a_value(self):
        assert grades(_node_spec("FunctionDef", {"check": "returns_value"}), "def f():\n    return 1")

    def it_rejects_a_bare_return(self):
        assert not grades(
            _node_spec("FunctionDef", {"check": "returns_value"}), "def f():\n    return"
        )

    def it_rejects_a_function_with_no_return(self):
        assert not grades(
            _node_spec("FunctionDef", {"check": "returns_value"}), "def f():\n    x = 1"
        )


# --- structure --------------------------------------------------------------


class DescribeContainsNode:
    def it_accepts_when_the_node_type_appears_in_the_body(self):
        spec = _node_spec("FunctionDef", {"check": "contains_node", "node": "Return"})
        assert grades(spec, "def f():\n    return 1")

    def it_rejects_when_the_node_type_is_absent(self):
        spec = _node_spec("FunctionDef", {"check": "contains_node", "node": "Return"})
        assert not grades(spec, "def f():\n    x = 1")


class DescribeBodyMinStmts:
    def it_accepts_a_body_meeting_the_minimum(self):
        spec = _node_spec("FunctionDef", {"check": "body_min_stmts", "count": 2})
        assert grades(spec, "def f():\n    x = 1\n    y = 2")

    def it_rejects_a_body_below_the_minimum(self):
        spec = _node_spec("FunctionDef", {"check": "body_min_stmts", "count": 2})
        assert not grades(spec, "def f():\n    x = 1")


# --- calls ------------------------------------------------------------------


class DescribeCallArgCount:
    def it_accepts_the_exact_argument_count(self):
        spec = _node_spec("Call", {"check": "call_arg_count", "count": 1})
        assert grades(spec, "print('hi')")

    def it_rejects_a_wrong_argument_count(self):
        spec = _node_spec("Call", {"check": "call_arg_count", "count": 1})
        assert not grades(spec, "print('a', 'b')")


class DescribeCallArgIsConstant:
    def it_accepts_a_constant_argument_at_the_index(self):
        spec = _node_spec("Call", {"check": "call_arg_is_constant", "index": 0})
        assert grades(spec, "print('hi')")

    def it_rejects_a_non_constant_argument(self):
        spec = _node_spec("Call", {"check": "call_arg_is_constant", "index": 0})
        assert not grades(spec, "print(value)")


class DescribeCallArgIsName:
    def it_accepts_the_named_argument_at_the_index(self):
        spec = _node_spec("Call", {"check": "call_arg_is_name", "index": 0, "name": "value"})
        assert grades(spec, "print(value)")

    def it_rejects_a_different_name(self):
        spec = _node_spec("Call", {"check": "call_arg_is_name", "index": 0, "name": "value"})
        assert not grades(spec, "print(other)")


# --- subscript --------------------------------------------------------------


class DescribeSubscriptIndexEquals:
    def it_accepts_the_matching_index(self):
        spec = _node_spec("Subscript", {"check": "subscript_index_equals", "value": 0})
        assert grades(spec, "x = items[0]")

    def it_rejects_a_different_index(self):
        spec = _node_spec("Subscript", {"check": "subscript_index_equals", "value": 0})
        assert not grades(spec, "x = items[1]")


class DescribeSubscriptIndexIsConstant:
    def it_accepts_a_constant_index(self):
        assert grades(
            _node_spec("Subscript", {"check": "subscript_index_is_constant"}), "x = items[0]"
        )

    def it_rejects_a_slice(self):
        assert not grades(
            _node_spec("Subscript", {"check": "subscript_index_is_constant"}), "x = items[1:3]"
        )

    def it_accepts_a_negative_index(self):
        # `items[-1]` parses as UnaryOp(USub, Constant(1)), not a bare Constant.
        # A24's value_pool contains "-1", so before the unwrap a CORRECT learner
        # answer was rejected on every draw of that value.
        assert grades(
            _node_spec("Subscript", {"check": "subscript_index_is_constant"}), "x = items[-1]"
        )

    def it_still_rejects_a_variable_index(self):
        # The unwrap must not turn this into "any index at all".
        assert not grades(
            _node_spec("Subscript", {"check": "subscript_index_is_constant"}), "x = items[i]"
        )


class DescribeSubscriptIsSlice:
    def it_accepts_a_slice(self):
        assert grades(_node_spec("Subscript", {"check": "subscript_is_slice"}), "x = items[1:3]")

    def it_rejects_a_plain_index(self):
        assert not grades(_node_spec("Subscript", {"check": "subscript_is_slice"}), "x = items[0]")


# --- f-string interpolation -------------------------------------------------


class DescribeFstringInterpolatesName:
    def it_accepts_an_fstring_interpolating_the_name(self):
        spec = _node_spec("JoinedStr", {"check": "fstring_interpolates_name", "name": "user"})
        assert grades(spec, 'x = f"hello {user}"')

    def it_rejects_an_fstring_interpolating_a_different_name(self):
        spec = _node_spec("JoinedStr", {"check": "fstring_interpolates_name", "name": "user"})
        assert not grades(spec, 'x = f"hello {other}"')


# --- for-loop iterable ------------------------------------------------------


class DescribeIterIsRange:
    def it_accepts_a_range_iterable(self):
        assert grades(_node_spec("For", {"check": "iter_is_range"}), "for i in range(3):\n    pass")

    def it_rejects_a_non_range_iterable(self):
        assert not grades(_node_spec("For", {"check": "iter_is_range"}), "for i in items:\n    pass")


class DescribeIterIsNotRange:
    def it_accepts_a_non_range_iterable(self):
        assert grades(
            _node_spec("For", {"check": "iter_is_not_range"}), "for i in items:\n    pass"
        )

    def it_rejects_a_range_iterable(self):
        assert not grades(
            _node_spec("For", {"check": "iter_is_not_range"}), "for i in range(3):\n    pass"
        )


# --- comment_exists (node-level alias of the comment kind) ------------------


class DescribeCommentExists:
    def it_accepts_source_with_a_comment(self):
        assert grades({"kind": "comment", "checks": ["comment_exists"]}, "x = 1  # note")

    def it_rejects_source_without_a_comment(self):
        assert not grades({"kind": "comment", "checks": ["comment_exists"]}, "x = 1")


# --- is_main_guard / guard_body_calls (the __main__ entry-point idiom) -------


class DescribeIsMainGuard:
    SPEC = _node_spec("If", {"check": "is_main_guard"})

    def it_accepts_the_canonical_guard(self):
        assert grades(self.SPEC, "if __name__ == '__main__':\n    pass")

    def it_accepts_reversed_operands(self):
        assert grades(self.SPEC, "if '__main__' == __name__:\n    pass")

    def it_rejects_a_lookalike_string(self):
        assert not grades(self.SPEC, "if __name__ == '__main__x':\n    pass")

    def it_rejects_a_plain_name_not_the_dunder(self):
        assert not grades(self.SPEC, "if name == '__main__':\n    pass")

    def it_rejects_an_unrelated_if(self):
        assert not grades(self.SPEC, "if x == 1:\n    pass")


class DescribeGuardBodyCalls:
    SPEC = _node_spec(
        "If",
        {"check": "is_main_guard"},
        {"check": "guard_body_calls", "name": "main"},
    )

    def it_accepts_a_guard_that_calls_the_named_function(self):
        assert grades(self.SPEC, "if __name__ == '__main__':\n    main()")

    def it_rejects_a_guard_whose_body_does_not_call_it(self):
        assert not grades(self.SPEC, "if __name__ == '__main__':\n    print('x')")

    def it_rejects_a_top_level_call_outside_any_guard(self):
        assert not grades(self.SPEC, "main()")
