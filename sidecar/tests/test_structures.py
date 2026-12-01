"""Tests for structure harvesting — reading which structures a solution uses.

The goal is that *"which atoms use a deque?"* is a query, never an inference.
Measured across all 349 atoms, the stored fields cannot answer it: `run_spec`
mentions `deque` in 2 atoms and `defaultdict` in **zero**, yet A258
`graph-build-adjacency` is unsolvable without a defaultdict. The structure lives
in the solution, and solutions are not stored.

But `atomctl add` is already gated on a known-correct solution — it runs it,
proves it passes, then discards it. Harvesting there costs nothing new: the code
is present, verified, and supplied exactly once per atom.

The vocabulary is CLOSED. An identifier outside it is ignored rather than
recorded, which is what keeps the output a small queryable set instead of an
open-ended bag of names, and what makes a wrong entry detectable (an unknown
term) rather than merely implausible.
"""

import pytest

from pyladder_sidecar.structures import VOCABULARY, harvest, unknown_terms


class DescribeHarvestingFromASolution:
    def it_reads_the_structures_an_adjacency_builder_uses(self):
        source = (
            "from collections import defaultdict\n"
            "def build(n, edges):\n"
            "    g = defaultdict(list)\n"
            "    for u, v in edges:\n"
            "        g[u].append(v)\n"
            "        g[v].append(u)\n"
            "    return g\n"
        )

        assert "defaultdict" in harvest(source)
        assert "for-loop" in harvest(source)

    def it_reads_the_structures_a_binary_search_uses(self):
        source = (
            "def search(nums, target):\n"
            "    lo, hi = 0, len(nums) - 1\n"
            "    while lo <= hi:\n"
            "        mid = (lo + hi) // 2\n"
            "        if nums[mid] == target:\n"
            "            return mid\n"
            "        lo = mid + 1\n"
            "    return -1\n"
        )

        found = harvest(source)
        assert "while-loop" in found
        assert "indexing" in found

    def it_finds_a_structure_reached_through_an_import_alias(self):
        # `import collections` then `collections.deque(...)` must count — the
        # structure is used, however it was spelled.
        source = "import collections\ndef f():\n    return collections.deque([1])\n"

        assert "deque" in harvest(source)

    def it_returns_a_sorted_list_so_the_output_is_stable(self):
        # Harvest output is written to the curriculum and diffed in git. Set
        # iteration order would produce spurious diffs on every re-harvest.
        source = "def f(xs):\n    return sorted(set(xs))\n"

        found = harvest(source)
        assert found == sorted(found)


class DescribeTheClosedVocabulary:
    def it_ignores_identifiers_outside_the_vocabulary(self):
        # An open-ended harvest would record every local name and make the field
        # useless for querying.
        source = "def f():\n    my_helper_thing = 1\n    return my_helper_thing\n"

        assert harvest(source) == []

    def it_reports_terms_that_are_not_in_the_vocabulary(self):
        # The guard for a hand-authored `uses`: an unknown term is a typo or a
        # vocabulary drift, and must be caught rather than silently stored.
        assert unknown_terms(["deque", "not-a-real-structure"]) == ["not-a-real-structure"]

    def it_accepts_a_list_drawn_entirely_from_the_vocabulary(self):
        assert unknown_terms(sorted(VOCABULARY)) == []

    def it_keeps_the_vocabulary_small_enough_to_stay_signal(self):
        # A vocabulary that grows without limit stops discriminating: if every
        # atom lists fifteen terms, none of them mean anything.
        assert len(VOCABULARY) <= 60


class DescribeMalformedInput:
    def it_returns_nothing_for_source_that_does_not_parse(self):
        # A harvest failure must never block authoring an atom — the structures
        # are metadata, and the gradeability gate is the real quality bar.
        assert harvest("def broken(:\n") == []

    def it_returns_nothing_for_empty_source(self):
        assert harvest("") == []


class DescribeWhatCountsAsUse:
    def it_does_not_record_a_structure_that_is_only_imported(self):
        # Importing a name and never calling it is not using the structure. This
        # keeps a copied import header from inflating the record.
        source = "from collections import deque\ndef f():\n    return 1\n"

        assert "deque" not in harvest(source)

    def it_records_a_structure_used_inside_a_comprehension(self):
        source = "def f(pairs):\n    return {k: v for k, v in pairs}\n"

        assert "comprehension" in harvest(source)


class DescribeRecursionDetection:
    def it_records_a_function_that_calls_itself(self):
        source = "def fact(n):\n    return 1 if n <= 1 else n * fact(n - 1)\n"

        assert "recursion" in harvest(source)

    def it_does_not_call_a_helper_invocation_recursion(self):
        # Calling another local function is not recursion. Treating it as such
        # would stamp the term on most multi-function solutions and destroy the
        # signal for the atoms that are genuinely about recursing.
        source = (
            "def helper(x):\n    return x + 1\n"
            "def main(xs):\n    return [helper(x) for x in xs]\n"
        )

        assert "recursion" not in harvest(source)


class DescribeThePatternVocabulary:
    def it_accepts_a_pattern_an_interviewer_would_name(self):
        from pyladder_sidecar.structures import unknown_patterns

        assert unknown_patterns(["sliding-window", "two-pointer"]) == []

    def it_rejects_a_pattern_outside_the_vocabulary(self):
        # Patterns are DECLARED, not harvested, so the vocabulary is the only
        # thing standing between a typo and a silently wrong query result.
        from pyladder_sidecar.structures import unknown_patterns

        assert unknown_patterns(["slidingwindow"]) == ["slidingwindow"]

    def it_keeps_patterns_separate_from_structures(self):
        # Mixing them would force every query to guess which kind of term it got
        # — and the declared half cannot be re-derived, so a wrong entry there is
        # permanent in a way a re-harvestable structure is not.
        from pyladder_sidecar.structures import PATTERNS, VOCABULARY

        assert not (PATTERNS & VOCABULARY)

    def it_stays_small_enough_that_a_pattern_means_something(self):
        from pyladder_sidecar.structures import PATTERNS

        assert len(PATTERNS) <= 20


class DescribeSeedingPatternsFromRuleNames:
    def it_reads_the_pattern_a_rule_name_already_states(self):
        from pyladder_sidecar.structures import patterns_from_rule

        assert patterns_from_rule("two-pointer-init-both-ends") == ["two-pointer"]
        assert patterns_from_rule("bfs-init-and-pop") == ["frontier-queue"]

    def it_does_not_mistake_an_unrelated_substring_for_a_pattern(self):
        # `slots-memory` is about __slots__, not memoisation. A naive substring
        # match claims it — which is the reason a model reads the atom rather
        # than a regex deciding, and the reason this seed is only a SUGGESTION.
        from pyladder_sidecar.structures import patterns_from_rule

        assert patterns_from_rule("slots-memory") == []

    def it_finds_nothing_in_a_rule_that_names_no_pattern(self):
        from pyladder_sidecar.structures import patterns_from_rule

        assert patterns_from_rule("assign-int-literal") == []


class DescribeApplyingDeclaredPatterns:
    def it_rejects_a_declaration_using_a_term_outside_the_vocabulary(self):
        # The whole reason the vocabulary is closed: a model's output is CHECKED
        # against a list rather than trusted. An invented term must stop the
        # write, not land in the curriculum.
        from pyladder_sidecar.structures import validate_declarations

        errors = validate_declarations([{"id": 1, "patterns": ["sliding-widow"]}])

        assert errors and "sliding-widow" in errors[0]

    def it_accepts_an_empty_declaration(self):
        # "No pattern fits" is a real answer for a primitive atom, and must not
        # read as a failure to classify.
        from pyladder_sidecar.structures import validate_declarations

        assert validate_declarations([{"id": 1, "patterns": []}]) == []

    def it_rejects_more_patterns_than_an_atom_can_meaningfully_have(self):
        # An atom labelled with five patterns has been labelled with none: the
        # field stops discriminating and every query matches it.
        from pyladder_sidecar.structures import validate_declarations

        errors = validate_declarations([
            {"id": 1, "patterns": ["two-pointer", "seen-set", "bit-trick"]}
        ])

        assert errors and "at most 2" in errors[0]


class DescribeTheNoiseCeiling:
    # Ten entries, so one occurrence is 10% — comfortably under any sane
    # ceiling. A three-entry corpus cannot express "rare" at all: a single
    # appearance is already 33% of it.
    CORPUS = [["indexing", "deque"]] + [["indexing"]] * 8 + [["indexing", "heap"]]

    def it_drops_a_term_that_appears_in_nearly_every_atom(self):
        # A term most atoms share cannot characterise any of them. On the real
        # corpus `indexing` is the most common structure of all (103 of 279
        # atoms) — a briefing saying "you already own indexing and slicing" is
        # true, useless, and confusing beside an atom about abstract classes.
        from pyladder_sidecar.structures import characteristic

        assert characteristic(["indexing", "deque"], self.CORPUS) == ["deque"]

    def it_keeps_a_term_that_genuinely_distinguishes(self):
        from pyladder_sidecar.structures import characteristic

        assert "heap" in characteristic(["indexing", "heap"], self.CORPUS)

    def it_returns_nothing_when_every_term_is_ubiquitous(self):
        # Honest emptiness beats a briefing built from noise.
        from pyladder_sidecar.structures import characteristic

        corpus = [["indexing"], ["indexing"], ["indexing"]]

        assert characteristic(["indexing"], corpus) == []


class DescribeTheLiveCorpus:
    """The ceiling has to hold against real data, not just a fixture.

    A360 abstract-classmethod-stack greeted the learner with "You already own
    Indexing and slicing. This composes them." Nothing in that atom is about
    indexing beyond an incidental ``cfg['n']`` lookup. The term survived because
    it appears in 103 of 279 atoms — 36%, just under the 40% ceiling that was
    supposed to catch exactly this.
    """

    @staticmethod
    def _corpus():
        import json
        from pathlib import Path

        repo = Path(__file__).resolve().parents[2]
        data = json.loads((repo / "curriculum" / "atoms-live.json").read_text())
        atoms = data if isinstance(data, list) else data["atoms"]
        return [a["reference_structures"] for a in atoms if a.get("reference_structures")]

    def it_drops_indexing_the_most_common_structure_in_the_corpus(self):
        from pyladder_sidecar.structures import characteristic

        corpus = self._corpus()
        assert "indexing" not in characteristic(["abc", "decorator", "indexing"], corpus)

    def it_still_keeps_the_terms_that_make_an_atom_distinct(self):
        from pyladder_sidecar.structures import characteristic

        kept = characteristic(["abc", "decorator", "indexing"], self._corpus())
        assert kept == ["abc", "decorator"]


class DescribeMappingStructuresToConcepts:
    def it_maps_a_structure_to_the_concept_that_teaches_it(self):
        from pyladder_sidecar.structures import concept_for_structure

        assert concept_for_structure("while-loop") == "loops"
        assert concept_for_structure("slicing") == "indexing-and-slicing"

    def it_returns_none_for_a_structure_no_concept_covers(self):
        # Honest absence: a briefing must not claim the learner owns something
        # no declared concept ever taught them.
        from pyladder_sidecar.structures import concept_for_structure

        assert concept_for_structure("yield") is None

    def it_names_the_concepts_behind_a_set_of_structures(self):
        from pyladder_sidecar.structures import concepts_behind

        assert concepts_behind(["while-loop", "indexing", "len"]) == [
            "indexing-and-slicing",
            "loops",
        ]

    def it_deduplicates_when_two_structures_share_a_concept(self):
        # `for-loop` and `while-loop` are both `loops`; a briefing must say it
        # once, not twice.
        from pyladder_sidecar.structures import concepts_behind

        assert concepts_behind(["for-loop", "while-loop"]) == ["loops"]

    def it_only_maps_onto_concepts_that_actually_exist(self):
        # The map is a promise that the named concept is declared and therefore
        # has a briefing and a mastery award. A dangling name would produce a
        # synthesis referring to something the learner can never have owned.
        from pyladder_sidecar.concepts import load_concepts
        from pyladder_sidecar.structures import STRUCTURE_CONCEPT

        declared = {c.key for c in load_concepts()}
        dangling = sorted(set(STRUCTURE_CONCEPT.values()) - declared)

        assert not dangling, f"mapped to undeclared concepts: {dangling}"
