import pytest

from pyladder_sidecar.exercise_db import Atom
from pyladder_sidecar.prompt_assembler import AssembledPrompt, PromptAssembler


def make_atom(
    *,
    rule="assign-number-to-variable",
    name_pool=("total", "count", "score", "n", "index"),
    value_pool=(0, 1, 7, 42, 100),
    atom_id=1,
    prompt_template="Assign the number {value} to a variable named {name}.",
):
    return Atom(
        id=atom_id,
        rule=rule,
        grader_type="parse",
        name_pool=list(name_pool),
        value_pool=list(value_pool),
        difficulty=1,
        ladder_order=0,
        prerequisites=[],
        ast_matcher_spec={"kind": "node", "node": "Assign"},
        prompt_template=prompt_template,
    )


@pytest.fixture
def prompt_assembler():
    return PromptAssembler()


class DescribeDeterminism:
    def it_returns_identical_output_for_the_same_seed(self, prompt_assembler):
        atom = make_atom()

        first = prompt_assembler.assemble(atom, seed=1234)
        second = prompt_assembler.assemble(atom, seed=1234)

        assert first == second

    def it_selects_the_same_name_and_value_for_the_same_seed(
        self, prompt_assembler
    ):
        atom = make_atom()

        first = prompt_assembler.assemble(atom, seed=99)
        second = prompt_assembler.assemble(atom, seed=99)

        assert first.name == second.name
        assert first.value == second.value

    def it_renders_the_same_prompt_string_for_the_same_seed(
        self, prompt_assembler
    ):
        atom = make_atom()

        first = prompt_assembler.assemble(atom, seed=7)
        second = prompt_assembler.assemble(atom, seed=7)

        assert first.prompt == second.prompt

    def it_is_stable_across_separate_assembler_instances(self):
        atom = make_atom()

        first = PromptAssembler().assemble(atom, seed=555)
        second = PromptAssembler().assemble(atom, seed=555)

        assert first == second

    def it_does_not_depend_on_global_random_state(self, prompt_assembler):
        import random

        atom = make_atom()

        random.seed(0)
        baseline = prompt_assembler.assemble(atom, seed=321)
        random.seed(999999)
        [random.random() for _ in range(50)]
        perturbed = prompt_assembler.assemble(atom, seed=321)

        assert baseline == perturbed


class DescribeVariety:
    def it_selects_different_names_across_seeds(self, prompt_assembler):
        atom = make_atom()

        selected_names = {
            prompt_assembler.assemble(atom, seed=seed).name
            for seed in range(50)
        }

        assert len(selected_names) > 1

    def it_selects_different_values_across_seeds(self, prompt_assembler):
        atom = make_atom()

        selected_values = {
            prompt_assembler.assemble(atom, seed=seed).value
            for seed in range(50)
        }

        assert len(selected_values) > 1

    def it_eventually_reaches_every_name_in_the_pool(self, prompt_assembler):
        atom = make_atom()

        selected_names = {
            prompt_assembler.assemble(atom, seed=seed).name
            for seed in range(500)
        }

        assert selected_names == set(atom.name_pool)

    def it_eventually_reaches_every_value_in_the_pool(self, prompt_assembler):
        atom = make_atom()

        selected_values = {
            prompt_assembler.assemble(atom, seed=seed).value
            for seed in range(500)
        }

        assert selected_values == set(atom.value_pool)

    def it_varies_selection_independently_per_atom(self, prompt_assembler):
        first_atom = make_atom(rule="assign-number-to-variable", atom_id=1)
        second_atom = make_atom(
            rule="a-simple-for-loop",
            name_pool=("item", "row", "value", "element", "i"),
            value_pool=("items", "rows", "values", "range(10)", "data"),
            atom_id=5,
        )

        first_selections = [
            prompt_assembler.assemble(first_atom, seed=seed).name
            for seed in range(20)
        ]
        second_selections = [
            prompt_assembler.assemble(second_atom, seed=seed).name
            for seed in range(20)
        ]

        assert first_selections != second_selections


class DescribeSelectionWithinPool:
    def it_always_selects_a_name_from_the_pool(self, prompt_assembler):
        atom = make_atom()

        for seed in range(100):
            selection = prompt_assembler.assemble(atom, seed=seed)
            assert selection.name in atom.name_pool

    def it_always_selects_a_value_from_the_pool(self, prompt_assembler):
        atom = make_atom()

        for seed in range(100):
            selection = prompt_assembler.assemble(atom, seed=seed)
            assert selection.value in atom.value_pool

    def it_handles_a_single_entry_pool(self, prompt_assembler):
        atom = make_atom(name_pool=("only",), value_pool=(42,))

        selection = prompt_assembler.assemble(atom, seed=17)

        assert selection.name == "only"
        assert selection.value == 42


class DescribeExpectedValues:
    def it_exposes_the_concrete_name_the_grader_needs(self, prompt_assembler):
        atom = make_atom()

        selection = prompt_assembler.assemble(atom, seed=3)

        assert selection.name in atom.name_pool

    def it_exposes_the_concrete_value_the_grader_needs(self, prompt_assembler):
        atom = make_atom()

        selection = prompt_assembler.assemble(atom, seed=3)

        assert selection.value in atom.value_pool

    def it_reports_the_source_atom_id(self, prompt_assembler):
        atom = make_atom(atom_id=42)

        selection = prompt_assembler.assemble(atom, seed=3)

        assert selection.atom_id == 42

    def it_reports_the_seed_used(self, prompt_assembler):
        atom = make_atom()

        selection = prompt_assembler.assemble(atom, seed=8675309)

        assert selection.seed == 8675309


class DescribePromptRendering:
    def it_mentions_the_selected_name_in_the_prompt(self, prompt_assembler):
        atom = make_atom(name_pool=("uniquename",), value_pool=(7,))

        selection = prompt_assembler.assemble(atom, seed=1)

        assert "uniquename" in selection.prompt

    def it_mentions_the_selected_value_in_the_prompt(self, prompt_assembler):
        atom = make_atom(name_pool=("total",), value_pool=(123456,))

        selection = prompt_assembler.assemble(atom, seed=1)

        assert "123456" in selection.prompt

    def it_renders_a_nonempty_prompt(self, prompt_assembler):
        atom = make_atom()

        selection = prompt_assembler.assemble(atom, seed=1)

        assert selection.prompt.strip() != ""

    def it_uses_the_atoms_prompt_template(self, prompt_assembler):
        atom = make_atom(
            name_pool=("rate",),
            value_pool=("100.0",),
            prompt_template=(
                "Assign the floating-point number {value} "
                "to a variable named {name}."
            ),
        )

        selection = prompt_assembler.assemble(atom, seed=1)

        assert selection.prompt == (
            "Assign the floating-point number 100.0 to a variable named rate."
        )

    def it_does_not_fall_back_to_the_generic_rule_template(self, prompt_assembler):
        atom = make_atom(rule="assign-float-literal")

        selection = prompt_assembler.assemble(atom, seed=1)

        assert "for:" not in selection.prompt
        assert atom.rule not in selection.prompt

    def it_falls_back_when_prompt_template_is_empty(self, prompt_assembler):
        atom = make_atom(rule="some-brand-new-rule", prompt_template="")

        selection = prompt_assembler.assemble(atom, seed=1)

        assert selection.prompt.strip() != ""
        assert selection.name in selection.prompt


class DescribeResultType:
    def it_returns_an_assembled_prompt(self, prompt_assembler):
        atom = make_atom()

        selection = prompt_assembler.assemble(atom, seed=1)

        assert isinstance(selection, AssembledPrompt)

    def it_returns_a_frozen_value_type(self, prompt_assembler):
        atom = make_atom()

        selection = prompt_assembler.assemble(atom, seed=1)

        with pytest.raises((AttributeError, TypeError)):
            selection.name = "mutated"

    def it_raises_on_an_empty_name_pool(self, prompt_assembler):
        atom = make_atom(name_pool=(), value_pool=(1,))

        with pytest.raises(ValueError):
            prompt_assembler.assemble(atom, seed=1)

    def it_raises_on_an_empty_value_pool(self, prompt_assembler):
        atom = make_atom(name_pool=("total",), value_pool=())

        with pytest.raises(ValueError):
            prompt_assembler.assemble(atom, seed=1)


class DescribePairedPools:
    """When an atom marks its pools as paired (``ast_matcher_spec['paired']``),
    the name and value are drawn at the SAME index so they stay a matched pair —
    e.g. a (module, name) import drill must never cross ``datetime`` with ``sqrt``.
    """

    def make_paired(self, atom_id=12):
        return Atom(
            id=atom_id,
            rule="import-from-module",
            grader_type="parse",
            name_pool=["math", "collections", "functools"],
            value_pool=["sqrt", "deque", "reduce"],
            difficulty=2,
            ladder_order=0,
            prerequisites=[],
            ast_matcher_spec={"paired": True},
            prompt_template="From the module {name}, import just the name {value}.",
        )

    def it_only_ever_pairs_aligned_entries(self, prompt_assembler):
        atom = self.make_paired()
        valid = {("math", "sqrt"), ("collections", "deque"), ("functools", "reduce")}
        seen = set()
        for seed in range(200):
            a = prompt_assembler.assemble(atom, seed=seed)
            seen.add((a.name, a.value))
        assert seen <= valid
        # over many seeds it should exercise more than one pair
        assert len(seen) > 1

    def it_stays_deterministic_for_a_seed(self, prompt_assembler):
        atom = self.make_paired()
        first = prompt_assembler.assemble(atom, seed=77)
        second = prompt_assembler.assemble(atom, seed=77)
        assert (first.name, first.value) == (second.name, second.value)

    def it_falls_back_to_independent_draw_when_not_paired(self, prompt_assembler):
        # A normal atom (no 'paired' marker) still draws name and value
        # independently — this guards against changing default behavior.
        atom = make_atom()
        a = prompt_assembler.assemble(atom, seed=5)
        assert a.name in atom.name_pool and a.value in atom.value_pool

    def it_raises_when_paired_pools_differ_in_length(self, prompt_assembler):
        atom = Atom(
            id=12,
            rule="import-from-module",
            grader_type="parse",
            name_pool=["math", "collections"],
            value_pool=["sqrt"],
            difficulty=2,
            ladder_order=0,
            prerequisites=[],
            ast_matcher_spec={"paired": True},
            prompt_template="From {name} import {value}.",
        )
        with pytest.raises(ValueError):
            prompt_assembler.assemble(atom, seed=1)
