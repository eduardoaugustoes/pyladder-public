"""PHP's ``parse`` strategy: tree-sitter-php trees against an atom's matcher spec.

The spec shape is the Python plug-in's, so curriculum authors learn one format:

* ``{"kind": "node", "node": <tree-sitter type>, "constraints": [...]}`` -- the
  source must contain at least one node of that type (``binary_expression``,
  ``arrow_function``, ``anonymous_function_use_clause``, ...) that satisfies
  every constraint.
* ``{"kind": "comment", "says"?: str}`` -- a ``//``, ``#`` or ``/* */`` comment
  exists; with ``says``, one whose text (markers and one space stripped) is
  exactly that.
* ``{"kind": "all" | "any", "children": [spec, ...]}`` -- boolean combinators.
* ``{"kind": "not", "child": spec}`` -- the child spec does not match. Bindings
  are substituted into it but no concrete checks are appended, since a pinned
  name would widen what "not" accepts.

An unknown kind, node type or check tag never matches: a typo fails closed.

Check tags (``{"check": <tag>, ...}``), evaluated against the matched node:

* ``operator_is {operator}`` -- the node's ``operator`` field is exactly
  ``operator`` (``"=="`` and ``"==="`` are different operators).
* ``name_is {name}`` -- the name the node binds or calls. A ``variable_name``
  gives its name, a node with a ``name`` field (function, class, method,
  parameter, member access) gives that, an assignment gives its left side, a
  call gives its callee. Compared without a leading ``$`` on either side, so a
  binding ``count`` matches ``$count``.
* ``value_is {value}`` -- the node's value (an assignment's right side, a
  ``const_element``'s value, otherwise the node itself) is the literal
  ``value``: ``7`` matches ``7``, ``True`` matches ``true``, and a string
  matches either the source text verbatim or a string literal with that
  content.
* ``has_child {node, field?, constraints?}`` -- a direct child of type ``node``
  (in field ``field`` when given) that satisfies every nested constraint.
  ``use (&$x)`` is an ``anonymous_function_use_clause`` with a ``by_ref`` child.
* ``contains {node, constraints?}`` -- a descendant of type ``node``, at any
  depth, that satisfies every nested constraint.
* ``lacks {node, constraints?}`` -- the opposite of ``contains``: no descendant
  of type ``node`` satisfies the nested constraints.
* ``uses_function {name}`` -- a call to the function ``name`` inside the node,
  the node itself included. PHP function names are case-insensitive, so the
  match is too.
* ``count_at_least {node, count}`` -- at least ``count`` descendants of type
  ``node`` (the node itself not counted).
* ``comment_exists`` -- the source has a comment.
* ``argument {index, constraints?}`` -- the call's argument number ``index``
  (0 first) exists and satisfies every nested constraint, checked against the
  ``argument`` node (so ``has_child`` reaches its expression):
  ``implode($parts, "-")`` has a ``variable_name`` in argument 0.
* ``text_contains {text}`` -- the node's own source text contains ``text``
  (for a string literal: the format ``"Total: {:.2f}"`` contains ``{``).

Binding concretisation mirrors Python's two layers (:func:`concretize`):
``{name}``/``{value}`` placeholders anywhere in the spec are filled, a bare
placeholder keeping the binding's native type; then a ``node`` spec of type
``assignment_expression`` gains ``name_is``/``value_is`` from the bindings, and
``function_definition``/``class_declaration``/``method_declaration`` gain
``name_is``, unless the spec already pins that tag itself.
"""

from __future__ import annotations

import threading
from collections.abc import Callable, Iterator
from functools import cache
from typing import Any, ClassVar

import tree_sitter_php
from tree_sitter import Language, Node, Parser, Tree

from pyladder_sidecar.plugins.base import ParseError, substitute_placeholders


@cache
def _language() -> Language:
    # ``language_php_only`` parses PHP with or without a leading ``<?php``:
    # learners type statements, and the full grammar would read a tagless
    # source as inline HTML text.
    return Language(tree_sitter_php.language_php_only())


#: One parser per thread: a tree-sitter parser keeps state while it parses, and
#: the sweeps grade on several threads at once.
_parsers = threading.local()


def _parser() -> Parser:
    parser: Parser | None = getattr(_parsers, "parser", None)
    if parser is None:
        parser = _parsers.parser = Parser(_language())
    return parser


def parse(source: str) -> Tree:
    return _parser().parse(source.encode("utf-8"))


def walk(node: Node) -> Iterator[Node]:
    """``node`` and every descendant, in document order."""
    yield node
    for child in node.children:
        yield from walk(child)


def text(node: Node | None) -> str:
    if node is None or node.text is None:
        return ""
    return node.text.decode("utf-8")


def parse_error(source: str, tree: Tree) -> ParseError | None:
    """The first ERROR or MISSING node as a ``ParseError``, or None when clean.

    ``lineno`` and ``offset`` are 1-based, as Python reports them, so the
    existing ``summary``/``caret_view`` work unchanged.
    """
    if not tree.root_node.has_error:
        return None
    broken = next(
        node for node in walk(tree.root_node) if node.is_error or node.is_missing
    )
    row, column = broken.start_point
    lines = source.splitlines()
    line = lines[row] if row < len(lines) else ""
    # tree-sitter counts bytes; the caret counts characters.
    offset = len(line.encode("utf-8")[:column].decode("utf-8", "replace")) + 1
    if broken.is_missing:
        message = f"missing '{broken.type}'"
    else:
        message = f"unexpected '{text(broken).splitlines()[0] if text(broken) else broken.type}'"
    return ParseError(kind="ParseError", msg=message, lineno=row + 1, offset=offset, text=line)


def concretize(spec: dict[str, Any], bindings: dict[str, Any]) -> dict[str, Any]:
    """Pin a template spec to the prompt's drawn ``{name}``/``{value}``."""
    return _append_concrete_constraints(substitute_placeholders(spec, bindings), bindings)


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
    present = {c.get("check") for c in existing if isinstance(c, dict)}
    synthesized: list[dict[str, Any]] = []
    node_type = spec.get("node")
    named = node_type in _NAMED_DEFINITIONS or node_type == "assignment_expression"
    if named and isinstance(bindings.get("name"), str):
        synthesized.append({"check": "name_is", "name": bindings["name"]})
    if node_type == "assignment_expression" and "value" in bindings:
        synthesized.append({"check": "value_is", "value": bindings["value"]})
    extra = [c for c in synthesized if c["check"] not in present]
    if not extra:
        return spec
    return {**spec, "constraints": existing + extra}


_NAMED_DEFINITIONS = frozenset({"function_definition", "class_declaration", "method_declaration"})


def _name_of(node: Node | None) -> str | None:
    """The name ``node`` binds or calls, without its ``$``."""
    if node is None:
        return None
    if node.type == "variable_name":
        return text(node).lstrip("$")
    if node.type in ("name", "qualified_name"):
        return text(node)
    for field in ("name", "left", "function"):
        inner = node.child_by_field_name(field)
        if inner is not None:
            return _name_of(inner)
    if node.type in ("simple_parameter", "variadic_parameter", "property_element", "by_ref"):
        return _name_of(next((c for c in node.children if c.type == "variable_name"), None))
    return None


_LITERALS = frozenset({
    "integer", "float", "string", "encapsed_string", "boolean", "null", "heredoc", "nowdoc",
})


def _value_node(node: Node) -> Node:
    if node.type == "assignment_expression":
        right = node.child_by_field_name("right")
        return right if right is not None else node
    if node.type == "const_element":
        literal = [c for c in node.named_children if c.type != "name"]
        return literal[-1] if literal else node
    return node


def _string_content(node: Node) -> str | None:
    if node.type not in ("string", "encapsed_string"):
        return None
    parts = [c for c in node.named_children if c.type != "string_content"]
    if parts:
        # An interpolated string has no single literal content.
        return None
    return "".join(text(c) for c in node.named_children)


def _php_literal(value: Any) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if value is None:
        return "null"
    return str(value)


class SpecMatcher:
    """Interprets one matcher spec against a parsed PHP source.

    ``clean_only`` reads a tree that has errors (a Hack answer, whose own
    syntax tree-sitter-php cannot parse; engine item E16): a ``node`` spec
    matches only a node whose subtree holds no error, so every token of it is
    what the learner wrote, and a ``not`` spec fails closed, because what it
    says is absent may sit inside an ERROR node.
    """

    def __init__(self, source: str, tree: Tree, *, clean_only: bool = False) -> None:
        self.source = source
        self.tree = tree
        self.clean_only = clean_only

    def matches(self, spec: dict[str, Any] | None) -> bool:
        if not isinstance(spec, dict):
            return False
        handler = self._KIND_HANDLERS.get(spec.get("kind", ""))
        return handler is not None and handler(self, spec)

    def _match_node(self, spec: dict[str, Any]) -> bool:
        constraints = spec.get("constraints", [])
        return any(
            node.type == spec.get("node")
            and not (self.clean_only and node.has_error)
            and self._satisfies_all(node, constraints)
            for node in walk(self.tree.root_node)
        )

    def _comments(self) -> list[str]:
        return [text(n) for n in walk(self.tree.root_node) if n.type == "comment"]

    def _match_comment(self, spec: dict[str, Any]) -> bool:
        comments = self._comments()
        expected = spec.get("says")
        if expected is None:
            return bool(comments)
        for raw in comments:
            content = raw
            if content.startswith("/*"):
                content = content[2:].removesuffix("*/").strip()
            else:
                content = content.removeprefix("//").removeprefix("#")
                content = content.removeprefix(" ")
            if content.rstrip() == expected:
                return True
        return False

    def _match_all(self, spec: dict[str, Any]) -> bool:
        return all(self.matches(child) for child in spec.get("children", []))

    def _match_any(self, spec: dict[str, Any]) -> bool:
        return any(self.matches(child) for child in spec.get("children", []))

    def _match_not(self, spec: dict[str, Any]) -> bool:
        child = spec.get("child")
        if self.clean_only and self.tree.root_node.has_error:
            return False
        return isinstance(child, dict) and not self.matches(child)

    def _satisfies_all(self, node: Node, constraints: list[dict[str, Any]]) -> bool:
        return all(self._satisfies(node, constraint) for constraint in constraints)

    def _satisfies(self, node: Node, constraint: dict[str, Any]) -> bool:
        check = self._CHECKS.get(constraint.get("check", ""))
        return check is not None and check(self, node, constraint)

    def _check_operator_is(self, node: Node, constraint: dict[str, Any]) -> bool:
        operator = node.child_by_field_name("operator")
        return operator is not None and text(operator) == constraint.get("operator")

    def _check_name_is(self, node: Node, constraint: dict[str, Any]) -> bool:
        name = _name_of(node)
        return name is not None and name == str(constraint.get("name", "")).lstrip("$")

    def _check_value_is(self, node: Node, constraint: dict[str, Any]) -> bool:
        target = _value_node(node)
        expected = constraint.get("value")
        if isinstance(expected, str):
            return text(target) == expected or _string_content(target) == expected
        if target.type not in _LITERALS:
            return False
        return text(target).lower() == _php_literal(expected).lower()

    def _check_has_child(self, node: Node, constraint: dict[str, Any]) -> bool:
        field = constraint.get("field")
        if field is not None:
            children = node.children_by_field_name(field)
        else:
            children = node.children
        return any(self._is_wanted(child, constraint) for child in children)

    def _check_contains(self, node: Node, constraint: dict[str, Any]) -> bool:
        return any(self._is_wanted(inner, constraint) for inner in walk(node) if inner != node)

    def _check_lacks(self, node: Node, constraint: dict[str, Any]) -> bool:
        return not self._check_contains(node, constraint)

    def _is_wanted(self, node: Node, constraint: dict[str, Any]) -> bool:
        return node.type == constraint.get("node") and self._satisfies_all(
            node, constraint.get("constraints", [])
        )

    def _check_uses_function(self, node: Node, constraint: dict[str, Any]) -> bool:
        wanted = str(constraint.get("name", "")).lower()
        return any(
            inner.type == "function_call_expression"
            and text(inner.child_by_field_name("function")).lower() == wanted
            for inner in walk(node)
        )

    def _check_count_at_least(self, node: Node, constraint: dict[str, Any]) -> bool:
        found = sum(
            1 for inner in walk(node) if inner != node and inner.type == constraint.get("node")
        )
        return found >= int(constraint.get("count", 1))

    def _check_comment_exists(self, node: Node, constraint: dict[str, Any]) -> bool:
        return bool(self._comments())

    def _check_argument(self, node: Node, constraint: dict[str, Any]) -> bool:
        arguments = node.child_by_field_name("arguments")
        if arguments is None:
            return False
        found = [child for child in arguments.named_children if child.type == "argument"]
        index = constraint.get("index")
        if not isinstance(index, int) or not 0 <= index < len(found):
            return False
        return self._satisfies_all(found[index], constraint.get("constraints", []))

    def _check_text_contains(self, node: Node, constraint: dict[str, Any]) -> bool:
        wanted = constraint.get("text")
        return isinstance(wanted, str) and bool(wanted) and wanted in text(node)

    _KIND_HANDLERS: ClassVar[dict[str, Callable[[SpecMatcher, dict[str, Any]], bool]]] = {
        "node": _match_node,
        "comment": _match_comment,
        "all": _match_all,
        "any": _match_any,
        "not": _match_not,
    }

    _CHECKS: ClassVar[dict[str, Callable[[SpecMatcher, Node, dict[str, Any]], bool]]] = {
        "operator_is": _check_operator_is,
        "name_is": _check_name_is,
        "value_is": _check_value_is,
        "has_child": _check_has_child,
        "contains": _check_contains,
        "lacks": _check_lacks,
        "uses_function": _check_uses_function,
        "count_at_least": _check_count_at_least,
        "comment_exists": _check_comment_exists,
        "argument": _check_argument,
        "text_contains": _check_text_contains,
    }
