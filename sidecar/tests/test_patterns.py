"""Tests for line-shape normalisation — merging lines that teach the same thing.

The module earns its keep only if it gets BOTH directions right, so the tests
are organised around that tension rather than around functions:

* two lines differing only in a name the learner chose must MERGE, else a
  per-concept pattern list is unwritable — every atom would contribute its own
  private rows and the list would just be the corpus again
* two lines differing in the machinery they use must NOT merge, else the list
  says a concept covers something it never taught

Most of these cases are real pairs from the curriculum, not invented ones.
"""

from __future__ import annotations

import pytest

from pyladder_sidecar.patterns import is_kept, patterns, patterns_by_atom, taught_by

ATOM = {"name_pool": ["f"], "value_pool": [""]}


def one(source: str) -> str:
    """The pattern of the OUTERMOST statement in a snippet.

    A compound statement contributes its own pattern plus one per nested
    statement; these cases are about the outer line, so take that.
    """
    import ast

    from pyladder_sidecar.patterns import _shape, resolve

    return _shape(ast.parse(resolve(source, ATOM)).body[0])


class DescribeLinesThatMustMerge:
    def it_merges_two_classes_that_differ_only_by_name(self):
        assert one("class Router:\n    pass") == one("class Counter2:\n    pass")

    def it_merges_calls_whose_arguments_are_learner_names(self):
        assert one("total = sum(items)") == one("acc = sum(values)")

    def it_merges_literals_of_the_same_type(self):
        # An atom drawing a different value from its pool must not shift pattern.
        assert one("x = 7") == one("count = 42")

    def it_merges_methods_that_differ_only_by_name(self):
        assert one("def area(self):\n    return 1") == one("def size(self):\n    return 1")

    def it_ignores_what_is_nested_inside_a_class(self):
        # The body is stripped: inner statements are patterns in their own right,
        # so `class C:` does not fork once per distinct body.
        assert one("class A:\n    x = 1") == one("class B:\n    y = 2")


class DescribeLinesThatMustNotMerge:
    def it_separates_defaultdict_factories(self):
        # The factory IS the lesson of A114 vs A128 — merging them would claim a
        # concept teaching defaultdict(int) also covers defaultdict(list).
        assert one("d = defaultdict(int)") != one("d = defaultdict(list)")

    def it_separates_a_protocol_base_from_an_abc_base(self):
        assert one("class A(Protocol):\n    pass") != one("class A(ABC):\n    pass")

    def it_separates_a_decorated_class_from_a_plain_one(self):
        assert one("class A:\n    pass") != one("@dataclass\nclass A:\n    pass")

    def it_separates_the_binding_decorators(self):
        assert one("@property\ndef x(self):\n    return 1") != one(
            "@classmethod\ndef x(cls):\n    return 1"
        )

    def it_separates_a_dunder_from_an_ordinary_method(self):
        # Dunders survive normalisation: __lt__ is the lesson, `compare` is not.
        assert one("def __lt__(self, other):\n    return True") != one(
            "def compare(self, other):\n    return True"
        )

    def it_separates_literal_types(self):
        assert one("x = 1") != one("x = 'a'")


class DescribeTheKeptVocabulary:
    @pytest.mark.parametrize("name", ["sum", "len", "int", "list", "enumerate"])
    def it_keeps_builtins(self, name):
        # Regression: reading dir(__builtins__) inside a module yields dict
        # methods and misses every real builtin, which silently abstracted `sum`
        # and `len` away while preserving `items`.
        assert is_kept(name)

    @pytest.mark.parametrize("name", ["defaultdict", "runtime_checkable", "dataclass"])
    def it_keeps_stdlib_machinery(self, name):
        assert is_kept(name)

    @pytest.mark.parametrize("name", ["__lt__", "__init__", "__enter__"])
    def it_keeps_dunders(self, name):
        assert is_kept(name)

    @pytest.mark.parametrize("name", ["counts", "items", "router", "tmp"])
    def it_does_not_keep_names_a_learner_chose(self, name):
        assert not is_kept(name)


class DescribeHarvestingAcrossAtoms:
    def it_returns_nothing_for_source_that_does_not_parse(self):
        assert patterns("def broken(:", ATOM) == set()

    def it_resolves_placeholders_so_a_templated_answer_parses(self):
        atom = {"name_pool": ["handler"], "value_pool": [""]}
        assert patterns("def {name}(x):\n    return x", atom)

    def it_credits_the_earliest_atom_with_teaching_a_pattern(self):
        atoms = [
            {"id": 2, "ladder_order": 200, "name_pool": ["f"], "value_pool": [""],
             "example": {"correct": "class Late:\n    pass"}},
            {"id": 1, "ladder_order": 100, "name_pool": ["f"], "value_pool": [""],
             "example": {"correct": "class Early:\n    pass"}},
        ]
        by_atom = patterns_by_atom(atoms)
        shape = one("class Early:\n    pass")
        assert taught_by(atoms, by_atom)[shape] == 1

    def it_tolerates_an_atom_with_no_example(self):
        atoms = [{"id": 1, "ladder_order": 100, "name_pool": ["f"], "value_pool": [""]}]
        assert patterns_by_atom(atoms) == {1: set()}
