"""Python's ``parse`` strategy: walk the AST against an atom's matcher spec.

Moved out of ``grader`` (plan S1.3) unchanged. It does two things a bare
``ast.parse`` cannot:

1. It proves the typed source is *syntactically* valid Python (real grammar).
2. It walks the resulting AST and checks the atom's ``ast_matcher_spec`` against
   the **concrete generated values** — e.g. an assignment must not merely be an
   assignment, it must bind the *generated name* to the *generated constant*.
   Syntactically-valid-but-wrong answers therefore fail, which a syntax check
   alone would wave through.

The matcher spec is a declarative JSON tree keyed by ``kind``:

* ``{"kind": "node", "node": <ast class>, "constraints": [...]}`` — the source
  must contain, via :func:`ast.walk`, at least one node that is an instance of
  ``getattr(ast, node)`` and satisfies every constraint.
* ``{"kind": "comment"}`` — a source-level check that a ``#`` comment exists
  (comments are stripped from the AST, so this reads the typed text).
* ``{"kind": "all" | "any", "children": [spec, ...]}`` — boolean combinators.

Constraints are ``{"check": <tag>, ...}`` objects. Template checks
(``target_count``, ``value_is_constant``, ``min_args``, ``has_body``) come from
the seeded specs; concrete-value checks (``target_name_is``, ``value_equals``)
are synthesised from the prompt bindings so the grader validates the exact
generated answer, not just its shape. New node types and check tags are pure
interpreter additions — no schema change.
"""

from __future__ import annotations

import ast
import tokenize
from collections.abc import Callable
from io import StringIO
from typing import Any

from pyladder_sidecar.plugins.base import (
    substitute_placeholders as _substitute_placeholders,
)


def concretize(spec: dict[str, Any], bindings: dict[str, Any]) -> dict[str, Any]:
    """Pin a template spec to the prompt's concrete generated values.

    The seeded specs describe an atom's *shape* (an ``Assign`` with one target
    and a constant value). The PromptAssembler, though, generates a specific
    answer — ``total = 7`` — and a correct grade must reject ``count = 7`` or
    ``total = 9`` even though both are structurally assignments.

    Concretization has two layers, both driven by the bindings and never by the
    atom's identity:

    1. **Placeholder substitution.** ``{name}`` and ``{value}`` tokens embedded
       anywhere in the spec tree (e.g. ``{"target_name_is": "{name}"}`` or
       ``{"value_equals": "{value}"}``) are replaced with the drawn concretes.
       A string that is *only* a placeholder yields the binding's native type
       (so ``"{value}"`` with ``value=7`` becomes the int ``7``, not ``"7"``);
       a placeholder embedded in a larger string is textually interpolated.
    2. **Constraint synthesis.** For legacy shape-only specs that carry no
       placeholders, per-``node`` concrete-value constraints are appended so the
       same matched node must satisfy shape and value together.

    With empty ``bindings`` it is the identity transform (structure-only
    grading) and never mutates the input.
    """
    substituted = _substitute_placeholders(spec, bindings)
    return _append_concrete_constraints(substituted, bindings)


def concretize_run_spec(
    run_spec: dict[str, Any], bindings: dict[str, Any]
) -> dict[str, Any]:
    """Substitute ``{name}``/``{value}`` throughout a ``run_spec``.

    A ``run_spec`` is the executable form of an atom: a ``signature`` line plus
    ``asserts`` (and optional ``setup``) lines that embed the same ``{name}`` and
    ``{value}`` placeholders as the prompt. Grading a generated answer requires
    those lines to name the *drawn* function and argument, so this interpolates
    the bindings into every string the run_spec carries. With empty ``bindings``
    it is the identity transform and never mutates the input.
    """
    return _substitute_placeholders(run_spec, bindings)


def _append_concrete_constraints(
    spec: dict[str, Any], bindings: dict[str, Any]
) -> dict[str, Any]:
    kind = spec.get("kind")
    if kind in ("all", "any"):
        return {
            **spec,
            "children": [
                _append_concrete_constraints(child, bindings)
                for child in spec.get("children", [])
            ],
        }
    if kind != "node" or not bindings:
        return spec

    existing = list(spec.get("constraints", []))
    present = {
        constraint.get("check")
        for constraint in existing
        if isinstance(constraint, dict)
    }
    synthesized = _CONCRETE_CONSTRAINTS.get(spec.get("node"), _no_constraints)(bindings)
    # A spec that declares a tuple target has already committed to a shape where
    # the bound name is one of several unpacked elements, not the lone Name that
    # ``target_name_is`` tests; suppress that synthesized check so it cannot
    # reject a correct tuple-unpacking answer.
    suppressed = {"target_name_is"} if "target_is_tuple" in present else set()
    # Only add a synthesized constraint the spec has not already pinned itself:
    # an explicit spec that names its own ``target_name_is`` (curriculum atoms)
    # must not be double-checked, and — crucially — must not have a legacy
    # ``value_equals`` grafted on when the drawn value is a source fragment.
    extra = [
        constraint
        for constraint in synthesized
        if constraint["check"] not in present
        and constraint["check"] not in suppressed
    ]
    if not extra:
        return spec
    return {**spec, "constraints": existing + extra}


def _no_constraints(bindings: dict[str, Any]) -> list[dict[str, Any]]:
    return []


def _assign_constraints(bindings: dict[str, Any]) -> list[dict[str, Any]]:
    constraints: list[dict[str, Any]] = []
    name = bindings.get("name")
    # Only pin a single bound identifier. A tuple-unpacking atom draws a
    # multi-name value like ``"key, value"``; that is not a lone ``Name`` target,
    # so synthesising ``target_name_is`` for it would reject every correct answer.
    if isinstance(name, str) and name.isidentifier():
        constraints.append({"check": "target_name_is", "name": name})
    # A string ``value`` binding is a source fragment (``"1, 2"``, ``"len(x)"``,
    # ``"found or retry"``) drawn from a curriculum value_pool, not a single
    # literal to compare a lone ``ast.Constant`` against, so it is never a valid
    # ``value_equals`` target. Only synthesise the equality check for a native
    # literal value (int/float/bool), where it is meaningful.
    if "value" in bindings and not isinstance(bindings["value"], str):
        constraints.append({"check": "value_equals", "value": bindings["value"]})
    return constraints


def _named_definition_constraints(bindings: dict[str, Any]) -> list[dict[str, Any]]:
    if "name" not in bindings:
        return []
    return [{"check": "name_is", "name": bindings["name"]}]


_CONCRETE_CONSTRAINTS: dict[str, Callable[[dict[str, Any]], list[dict[str, Any]]]] = {
    "Assign": _assign_constraints,
    "FunctionDef": _named_definition_constraints,
    "ClassDef": _named_definition_constraints,
}


def _targets(node: ast.AST) -> list[ast.AST]:
    """The assignment targets of ``node`` (empty for non-assignment nodes)."""
    if isinstance(node, ast.Assign):
        return list(node.targets)
    return []


def _single_target_name(node: ast.AST) -> str | None:
    """The bound name when ``node`` assigns to exactly one bare ``Name``."""
    targets = _targets(node)
    if len(targets) == 1 and isinstance(targets[0], ast.Name):
        return targets[0].id
    return None


def _is_snake_case(name: str) -> bool:
    return name == name.lower() and name != name.upper() and name.isidentifier()


def _is_upper_snake_case(name: str) -> bool:
    return name == name.upper() and name != name.lower() and name.isidentifier()


def _operator_names(node: ast.AST) -> set[str]:
    """Class names of every operator (``op``/``ops``) carried anywhere in ``node``."""
    names: set[str] = set()
    for inner in ast.walk(node):
        op = getattr(inner, "op", None)
        if isinstance(op, ast.AST):
            names.add(type(op).__name__)
        for op in getattr(inner, "ops", []):
            names.add(type(op).__name__)
    return names


def _terminal_orelse(node: ast.AST) -> list[ast.AST]:
    """The final ``else`` body of an if/elif chain (empty when there is none).

    An ``elif`` is encoded as a lone ``If`` in ``orelse``; the terminal ``else``
    is the first ``orelse`` that is not just another ``If``, reached by walking
    the chain down.
    """
    while isinstance(node, ast.If):
        orelse = node.orelse
        if len(orelse) == 1 and isinstance(orelse[0], ast.If):
            node = orelse[0]
            continue
        return list(orelse)
    return []


def _call_arg(node: ast.AST, index: int) -> ast.AST | None:
    if not isinstance(node, ast.Call) or index >= len(node.args):
        return None
    return node.args[index]


def _subscript_index(node: ast.AST) -> ast.AST | None:
    if not isinstance(node, ast.Subscript):
        return None
    return node.slice


def _iter_is_range(node: ast.AST) -> bool:
    iterable = getattr(node, "iter", None)
    return (
        isinstance(iterable, ast.Call)
        and isinstance(iterable.func, ast.Name)
        and iterable.func.id == "range"
    )


_COMPREHENSIONS = (ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp)


def _comprehensions(node: ast.AST) -> list[ast.AST]:
    """Every comprehension/generator expression reachable from ``node``."""
    return [inner for inner in ast.walk(node) if isinstance(inner, _COMPREHENSIONS)]


def _comprehension_element(comprehension: ast.AST) -> ast.AST | None:
    """The produced element of a comprehension (``key`` for a DictComp)."""
    if isinstance(comprehension, ast.DictComp):
        return comprehension.key
    return getattr(comprehension, "elt", None)


def _calls_to_builtin(node: ast.AST, name: str) -> list[ast.Call]:
    """Every ``Call`` under ``node`` whose callee is the bare builtin ``name``."""
    return [
        inner
        for inner in ast.walk(node)
        if isinstance(inner, ast.Call)
        and isinstance(inner.func, ast.Name)
        and inner.func.id == name
    ]


def _calls_to_method(node: ast.AST, name: str) -> list[ast.Call]:
    """Every ``Call`` under ``node`` of the form ``<obj>.name(...)``."""
    return [
        inner
        for inner in ast.walk(node)
        if isinstance(inner, ast.Call)
        and isinstance(inner.func, ast.Attribute)
        and inner.func.attr == name
    ]


class SpecMatcher:
    """Interprets one matcher spec against a parsed source.

    The matcher holds everything a check needs — the typed source (for the
    source-level ``comment`` kind) and the parsed tree — so the recursive
    ``matches`` dispatch stays a thin key lookup. Concrete prompt values are
    already baked into the spec by :func:`concretize` before it arrives here.
    """

    def __init__(self, source: str, tree: ast.AST) -> None:
        self.source = source
        self.tree = tree

    def matches(self, spec: dict[str, Any]) -> bool:
        kind = spec.get("kind")
        handler = self._KIND_HANDLERS.get(kind)
        if handler is None:
            return False
        return handler(self, spec)

    def _match_node(self, spec: dict[str, Any]) -> bool:
        node_type = getattr(ast, spec["node"], None)
        if node_type is None:
            return False
        constraints = spec.get("constraints", [])
        return any(
            isinstance(node, node_type) and self._satisfies_all(node, constraints)
            for node in ast.walk(self.tree)
        )

    def _match_comment(self, spec: dict[str, Any]) -> bool:
        try:
            comments = [
                token.string
                for token in tokenize.generate_tokens(StringIO(self.source).readline)
                if token.type == tokenize.COMMENT
            ]
        except tokenize.TokenError:
            return False
        if not comments:
            return False
        # Precision: when the prompt says "write a comment that says X", the
        # comment's content must be EXACTLY X — not "contains X", not "X plus a
        # stray '!'". We strip the leading '#' and one optional space (formatting,
        # not content) and require an exact match. When the spec carries no
        # `says`, any comment satisfies it (the bare "a comment exists" atoms).
        expected = spec.get("says")
        if expected is None:
            return True
        for raw in comments:
            content = raw.lstrip("#")
            if content.startswith(" "):
                content = content[1:]
            if content == expected:
                return True
        return False

    def _match_all(self, spec: dict[str, Any]) -> bool:
        return all(self.matches(child) for child in spec.get("children", []))

    def _match_any(self, spec: dict[str, Any]) -> bool:
        return any(self.matches(child) for child in spec.get("children", []))

    def _satisfies_all(self, node: ast.AST, constraints: list[dict[str, Any]]) -> bool:
        return all(self._satisfies(node, constraint) for constraint in constraints)

    def _satisfies(self, node: ast.AST, constraint: dict[str, Any]) -> bool:
        check = self._CHECKS.get(constraint.get("check"))
        if check is None:
            return False
        return check(self, node, constraint)

    def _check_target_count(self, node: ast.AST, constraint: dict[str, Any]) -> bool:
        return isinstance(node, ast.Assign) and len(node.targets) == constraint["count"]

    def _check_value_is_constant(
        self, node: ast.AST, constraint: dict[str, Any]
    ) -> bool:
        value = getattr(node, "value", None)
        return isinstance(value, ast.Constant)

    def _check_min_args(self, node: ast.AST, constraint: dict[str, Any]) -> bool:
        args = getattr(node, "args", None)
        if not isinstance(args, ast.arguments):
            return False
        return len(args.args) >= constraint["count"]

    def _check_has_body(self, node: ast.AST, constraint: dict[str, Any]) -> bool:
        body = getattr(node, "body", None)
        return bool(body)

    def _check_target_name_is(self, node: ast.AST, constraint: dict[str, Any]) -> bool:
        if not isinstance(node, ast.Assign):
            return False
        expected = constraint["name"]
        return any(
            isinstance(target, ast.Name) and target.id == expected
            for target in node.targets
        )

    def _check_value_equals(self, node: ast.AST, constraint: dict[str, Any]) -> bool:
        value = getattr(node, "value", None)
        return isinstance(value, ast.Constant) and value.value == constraint["value"]

    def _check_name_is(self, node: ast.AST, constraint: dict[str, Any]) -> bool:
        return getattr(node, "name", None) == constraint["name"]

    def _check_constant_type_is(self, node: ast.AST, constraint: dict[str, Any]) -> bool:
        value = getattr(node, "value", None)
        # A negative literal like `-3` parses as UnaryOp(USub, Constant(3)), not a
        # bare Constant. Unwrap a unary +/- over a numeric constant so negatives in
        # a value pool grade as the int/float they represent.
        if isinstance(value, ast.UnaryOp) and isinstance(value.op, (ast.USub, ast.UAdd)):
            value = value.operand
        if not isinstance(value, ast.Constant):
            return False
        return type(value.value).__name__ == constraint["type"]

    def _check_target_is_name(self, node: ast.AST, constraint: dict[str, Any]) -> bool:
        targets = _targets(node)
        return bool(targets) and all(
            isinstance(target, ast.Name) for target in targets
        )

    def _check_target_is_tuple(self, node: ast.AST, constraint: dict[str, Any]) -> bool:
        targets = _targets(node)
        return len(targets) == 1 and isinstance(targets[0], ast.Tuple)

    def _check_target_is_valid_identifier(
        self, node: ast.AST, constraint: dict[str, Any]
    ) -> bool:
        name = _single_target_name(node)
        return name is not None and name.isidentifier()

    def _check_target_is_snake_case(self, node: ast.AST, constraint: dict[str, Any]) -> bool:
        name = _single_target_name(node)
        return name is not None and _is_snake_case(name)

    def _check_target_is_upper_snake_case(
        self, node: ast.AST, constraint: dict[str, Any]
    ) -> bool:
        name = _single_target_name(node)
        return name is not None and _is_upper_snake_case(name)

    def _check_unpack_target_count(self, node: ast.AST, constraint: dict[str, Any]) -> bool:
        targets = _targets(node)
        if len(targets) != 1 or not isinstance(targets[0], ast.Tuple):
            return False
        return len(targets[0].elts) == constraint["count"]

    def _check_value_node_is(self, node: ast.AST, constraint: dict[str, Any]) -> bool:
        expected = getattr(ast, constraint["node"], None)
        value = getattr(node, "value", None)
        return expected is not None and isinstance(value, expected)

    def _check_value_is_binop(self, node: ast.AST, constraint: dict[str, Any]) -> bool:
        return isinstance(getattr(node, "value", None), ast.BinOp)

    def _check_value_is_fstring(self, node: ast.AST, constraint: dict[str, Any]) -> bool:
        return isinstance(getattr(node, "value", None), ast.JoinedStr)

    def _check_value_is_tuple(self, node: ast.AST, constraint: dict[str, Any]) -> bool:
        return isinstance(getattr(node, "value", None), ast.Tuple)

    def _check_value_tuple_len(self, node: ast.AST, constraint: dict[str, Any]) -> bool:
        value = getattr(node, "value", None)
        return isinstance(value, ast.Tuple) and len(value.elts) == constraint["count"]

    def _check_value_tuple_elts_are_names(
        self, node: ast.AST, constraint: dict[str, Any]
    ) -> bool:
        value = getattr(node, "value", None)
        return isinstance(value, ast.Tuple) and all(
            isinstance(elt, ast.Name) for elt in value.elts
        )

    def _check_uses_comprehension(self, node: ast.AST, constraint: dict[str, Any]) -> bool:
        comprehensions = (
            ast.ListComp,
            ast.SetComp,
            ast.DictComp,
            ast.GeneratorExp,
        )
        return any(isinstance(inner, comprehensions) for inner in ast.walk(node))

    def _check_calls_builtin(self, node: ast.AST, constraint: dict[str, Any]) -> bool:
        func = getattr(node, "func", None)
        return isinstance(func, ast.Name) and func.id == constraint["name"]

    def _check_uses_operator(self, node: ast.AST, constraint: dict[str, Any]) -> bool:
        return constraint["operator"] in _operator_names(node)

    def _check_uses_operator_in(self, node: ast.AST, constraint: dict[str, Any]) -> bool:
        names = _operator_names(node)
        return any(operator in names for operator in constraint["operators"])

    def _check_has_elif(self, node: ast.AST, constraint: dict[str, Any]) -> bool:
        orelse = getattr(node, "orelse", None)
        return bool(orelse) and len(orelse) == 1 and isinstance(orelse[0], ast.If)

    def _check_has_orelse(self, node: ast.AST, constraint: dict[str, Any]) -> bool:
        return bool(getattr(node, "orelse", None))

    def _check_test_is_compare(self, node: ast.AST, constraint: dict[str, Any]) -> bool:
        return isinstance(getattr(node, "test", None), ast.Compare)

    def _check_first_body_stmt_is(self, node: ast.AST, constraint: dict[str, Any]) -> bool:
        body = getattr(node, "body", None)
        expected = getattr(ast, constraint["node"], None)
        return bool(body) and expected is not None and isinstance(body[0], expected)

    def _check_first_if_body_contains_return(
        self, node: ast.AST, constraint: dict[str, Any]
    ) -> bool:
        if not isinstance(node, ast.If):
            return False
        return any(isinstance(stmt, ast.Return) for stmt in node.body)

    def _check_orelse_terminal_has_body(
        self, node: ast.AST, constraint: dict[str, Any]
    ) -> bool:
        return bool(_terminal_orelse(node))

    def _check_imports_module(self, node: ast.AST, constraint: dict[str, Any]) -> bool:
        return isinstance(node, ast.Import) and any(
            alias.name == constraint["name"] for alias in node.names
        )

    def _check_imports_name(self, node: ast.AST, constraint: dict[str, Any]) -> bool:
        return isinstance(node, ast.ImportFrom) and any(
            alias.name == constraint["name"] for alias in node.names
        )

    def _check_import_from_module_is(
        self, node: ast.AST, constraint: dict[str, Any]
    ) -> bool:
        return isinstance(node, ast.ImportFrom) and node.module == constraint["name"]

    def _check_is_main_guard(self, node: ast.AST, constraint: dict[str, Any]) -> bool:
        """True when ``node`` is the entry-point guard ``if __name__ == "__main__":``.

        Verifies the whole idiom structurally — an ``If`` whose test compares the
        name ``__name__`` against the string constant ``"__main__"`` (in either
        order). A near-miss like ``if __name__ == "main":`` or ``if name == ...``
        fails, so the check confirms the concept, not a lookalike."""
        if not isinstance(node, ast.If):
            return False
        test = node.test
        if not isinstance(test, ast.Compare) or len(test.ops) != 1:
            return False
        if not isinstance(test.ops[0], ast.Eq):
            return False
        operands = [test.left, *test.comparators]
        has_dunder_name = any(
            isinstance(o, ast.Name) and o.id == "__name__" for o in operands
        )
        has_main_str = any(
            isinstance(o, ast.Constant) and o.value == "__main__" for o in operands
        )
        return has_dunder_name and has_main_str

    def _check_defined_at_module_level(
        self, node: ast.AST, constraint: dict[str, Any]
    ) -> bool:
        """True when the named function/class is defined at MODULE TOP LEVEL —
        not nested inside a guard, function, or other block. This is the
        when-NOT-to-use lesson: importable definitions must sit at module level so
        they survive ``import``; burying a ``def`` inside ``if __name__ ==
        "__main__":`` makes it vanish on import. Checks the module's direct body
        only, so a nested definition of the same name does not satisfy it."""
        target = constraint["name"]
        module = self.tree if isinstance(self.tree, ast.Module) else None
        if module is None:
            return False
        return any(
            isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
            and stmt.name == target
            for stmt in module.body
        )

    def _check_guard_body_calls(self, node: ast.AST, constraint: dict[str, Any]) -> bool:
        """True when the ``If`` guard's body calls the named function — i.e. the
        entry-point call is correctly placed INSIDE the guard, not at top level."""
        if not isinstance(node, ast.If):
            return False
        target = constraint["name"]
        for inner in ast.walk(node):
            if isinstance(inner, ast.Call):
                fn = inner.func
                if isinstance(fn, ast.Name) and fn.id == target:
                    return True
        return False

    def _check_has_defaults(self, node: ast.AST, constraint: dict[str, Any]) -> bool:
        args = getattr(node, "args", None)
        if not isinstance(args, ast.arguments):
            return False
        return bool(args.defaults) or any(
            default is not None for default in args.kw_defaults
        )

    def _check_has_vararg(self, node: ast.AST, constraint: dict[str, Any]) -> bool:
        args = getattr(node, "args", None)
        return isinstance(args, ast.arguments) and args.vararg is not None

    def _check_has_kwarg(self, node: ast.AST, constraint: dict[str, Any]) -> bool:
        args = getattr(node, "args", None)
        return isinstance(args, ast.arguments) and args.kwarg is not None

    def _check_has_kwonlyargs(self, node: ast.AST, constraint: dict[str, Any]) -> bool:
        args = getattr(node, "args", None)
        return isinstance(args, ast.arguments) and bool(args.kwonlyargs)

    def _check_returns_value(self, node: ast.AST, constraint: dict[str, Any]) -> bool:
        return any(
            isinstance(inner, ast.Return) and inner.value is not None
            for inner in ast.walk(node)
        )

    def _check_contains_node(self, node: ast.AST, constraint: dict[str, Any]) -> bool:
        expected = getattr(ast, constraint["node"], None)
        if expected is None:
            return False
        return any(isinstance(inner, expected) for inner in ast.walk(node))

    def _check_body_min_stmts(self, node: ast.AST, constraint: dict[str, Any]) -> bool:
        body = getattr(node, "body", None)
        return isinstance(body, list) and len(body) >= constraint["count"]

    def _check_call_arg_count(self, node: ast.AST, constraint: dict[str, Any]) -> bool:
        return isinstance(node, ast.Call) and len(node.args) == constraint["count"]

    def _check_call_arg_is_constant(self, node: ast.AST, constraint: dict[str, Any]) -> bool:
        return isinstance(_call_arg(node, constraint["index"]), ast.Constant)

    def _check_call_arg_is_name(self, node: ast.AST, constraint: dict[str, Any]) -> bool:
        arg = _call_arg(node, constraint["index"])
        return isinstance(arg, ast.Name) and arg.id == constraint["name"]

    def _check_subscript_index_equals(
        self, node: ast.AST, constraint: dict[str, Any]
    ) -> bool:
        index = _subscript_index(node)
        return isinstance(index, ast.Constant) and index.value == constraint["value"]

    def _check_subscript_index_is_constant(
        self, node: ast.AST, constraint: dict[str, Any]
    ) -> bool:
        index = _subscript_index(node)
        # `items[-1]` parses as UnaryOp(USub, Constant(1)), not a bare Constant,
        # so a negative index in a value pool would fail this check and reject a
        # CORRECT answer. Unwrap unary +/- exactly as _check_constant_type_is
        # does. A24's pool contains "-1", so this fired on real draws.
        if isinstance(index, ast.UnaryOp) and isinstance(index.op, (ast.USub, ast.UAdd)):
            index = index.operand
        return isinstance(index, ast.Constant)

    def _check_subscript_is_slice(self, node: ast.AST, constraint: dict[str, Any]) -> bool:
        return isinstance(_subscript_index(node), ast.Slice)

    def _check_fstring_interpolates_name(
        self, node: ast.AST, constraint: dict[str, Any]
    ) -> bool:
        target = node if isinstance(node, ast.JoinedStr) else getattr(node, "value", None)
        if not isinstance(target, ast.JoinedStr):
            return False
        return any(
            isinstance(part, ast.FormattedValue)
            and isinstance(part.value, ast.Name)
            and part.value.id == constraint["name"]
            for part in target.values
        )

    def _check_iter_is_range(self, node: ast.AST, constraint: dict[str, Any]) -> bool:
        return _iter_is_range(node)

    def _check_iter_is_not_range(self, node: ast.AST, constraint: dict[str, Any]) -> bool:
        iterable = getattr(node, "iter", None)
        return iterable is not None and not _iter_is_range(node)

    def _check_contains_comprehension(
        self, node: ast.AST, constraint: dict[str, Any]
    ) -> bool:
        return bool(_comprehensions(node))

    def _check_comprehension_has_if(
        self, node: ast.AST, constraint: dict[str, Any]
    ) -> bool:
        return any(
            any(generator.ifs for generator in comprehension.generators)
            for comprehension in _comprehensions(node)
        )

    def _check_comprehension_transforms(
        self, node: ast.AST, constraint: dict[str, Any]
    ) -> bool:
        """A comprehension whose produced element is not a bare loop variable.

        Distinguishes a mapping comprehension (``[x * 2 for x in xs]``) from an
        identity copy (``[x for x in xs]``): the element must be anything other
        than a lone ``Name``.
        """
        for comprehension in _comprehensions(node):
            element = _comprehension_element(comprehension)
            if element is not None and not isinstance(element, ast.Name):
                return True
        return False

    def _check_calls_builtin_anywhere(
        self, node: ast.AST, constraint: dict[str, Any]
    ) -> bool:
        return bool(_calls_to_builtin(node, constraint["name"]))

    def _check_calls_method(self, node: ast.AST, constraint: dict[str, Any]) -> bool:
        return bool(_calls_to_method(node, constraint["name"]))

    def _check_method_min_args(self, node: ast.AST, constraint: dict[str, Any]) -> bool:
        return any(
            len(call.args) >= constraint["count"]
            for call in _calls_to_method(node, constraint["name"])
        )

    def _check_has_keyword_arg(self, node: ast.AST, constraint: dict[str, Any]) -> bool:
        expected = constraint["name"]
        return any(
            keyword.arg == expected
            for inner in ast.walk(node)
            if isinstance(inner, ast.Call)
            for keyword in inner.keywords
        )

    def _check_uses_lambda(self, node: ast.AST, constraint: dict[str, Any]) -> bool:
        return any(isinstance(inner, ast.Lambda) for inner in ast.walk(node))

    def _check_value_target_has_starred(
        self, node: ast.AST, constraint: dict[str, Any]
    ) -> bool:
        targets = _targets(node)
        if len(targets) != 1 or not isinstance(targets[0], ast.Tuple):
            return False
        return any(isinstance(elt, ast.Starred) for elt in targets[0].elts)

    def _check_loop_target_is_tuple(
        self, node: ast.AST, constraint: dict[str, Any]
    ) -> bool:
        target = getattr(node, "target", None)
        return isinstance(target, ast.Tuple) and len(target.elts) == constraint["count"]

    def _check_with_binds_name(self, node: ast.AST, constraint: dict[str, Any]) -> bool:
        if not isinstance(node, ast.With):
            return False
        return any(item.optional_vars is not None for item in node.items)

    def _check_comment_exists(self, node: ast.AST, constraint: dict[str, Any]) -> bool:
        return self._match_comment({})

    _KIND_HANDLERS: dict[str, Callable[[SpecMatcher, dict[str, Any]], bool]] = {
        "node": _match_node,
        "comment": _match_comment,
        "all": _match_all,
        "any": _match_any,
    }

    _CHECKS: dict[str, Callable[[SpecMatcher, ast.AST, dict[str, Any]], bool]] = {
        "target_count": _check_target_count,
        "value_is_constant": _check_value_is_constant,
        "min_args": _check_min_args,
        "has_body": _check_has_body,
        "target_name_is": _check_target_name_is,
        "value_equals": _check_value_equals,
        "name_is": _check_name_is,
        "constant_type_is": _check_constant_type_is,
        "target_is_name": _check_target_is_name,
        "target_is_tuple": _check_target_is_tuple,
        "target_is_valid_identifier": _check_target_is_valid_identifier,
        "target_is_snake_case": _check_target_is_snake_case,
        "target_is_upper_snake_case": _check_target_is_upper_snake_case,
        "unpack_target_count": _check_unpack_target_count,
        "value_node_is": _check_value_node_is,
        "value_is_binop": _check_value_is_binop,
        "value_is_fstring": _check_value_is_fstring,
        "value_is_tuple": _check_value_is_tuple,
        "value_tuple_len": _check_value_tuple_len,
        "value_tuple_elts_are_names": _check_value_tuple_elts_are_names,
        "uses_comprehension": _check_uses_comprehension,
        "calls_builtin": _check_calls_builtin,
        "uses_operator": _check_uses_operator,
        "uses_operator_in": _check_uses_operator_in,
        "uses_any_operator": _check_uses_operator_in,
        "has_elif": _check_has_elif,
        "has_orelse": _check_has_orelse,
        "test_is_compare": _check_test_is_compare,
        "first_body_stmt_is": _check_first_body_stmt_is,
        "first_if_body_contains_return": _check_first_if_body_contains_return,
        "orelse_terminal_has_body": _check_orelse_terminal_has_body,
        "imports_module": _check_imports_module,
        "imports_name": _check_imports_name,
        "import_from_module_is": _check_import_from_module_is,
        "is_main_guard": _check_is_main_guard,
        "guard_body_calls": _check_guard_body_calls,
        "defined_at_module_level": _check_defined_at_module_level,
        "has_defaults": _check_has_defaults,
        "has_vararg": _check_has_vararg,
        "has_kwarg": _check_has_kwarg,
        "has_kwonlyargs": _check_has_kwonlyargs,
        "returns_value": _check_returns_value,
        "contains_node": _check_contains_node,
        "body_min_stmts": _check_body_min_stmts,
        "call_arg_count": _check_call_arg_count,
        "call_arg_is_constant": _check_call_arg_is_constant,
        "call_arg_is_name": _check_call_arg_is_name,
        "subscript_index_equals": _check_subscript_index_equals,
        "subscript_index_is_constant": _check_subscript_index_is_constant,
        "subscript_is_slice": _check_subscript_is_slice,
        "fstring_interpolates_name": _check_fstring_interpolates_name,
        "iter_is_range": _check_iter_is_range,
        "iter_is_not_range": _check_iter_is_not_range,
        "contains_comprehension": _check_contains_comprehension,
        "comprehension_has_if": _check_comprehension_has_if,
        "comprehension_transforms": _check_comprehension_transforms,
        "calls_builtin_anywhere": _check_calls_builtin_anywhere,
        "calls_method": _check_calls_method,
        "method_min_args": _check_method_min_args,
        "has_keyword_arg": _check_has_keyword_arg,
        "uses_lambda": _check_uses_lambda,
        "target_has_starred": _check_value_target_has_starred,
        "loop_target_is_tuple": _check_loop_target_is_tuple,
        "with_binds_name": _check_with_binds_name,
        "comment_exists": _check_comment_exists,
    }
