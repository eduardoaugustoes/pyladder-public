"""PHP's ordering safety net (spec §7.4, plan S4.2, C14).

Nothing a PHP learner meets may lean on something not yet taught. Four checks,
each run against the real PHP curriculum (empty until S4.3, so they must pass
on nothing as well as on something) and against fixture curricula under
``tests/fixtures/php-ordering/``:

* ``sound`` is a small PHP curriculum that passes every check, so a green run
  on the real one cannot be green only because it is empty;
* every other fixture is ``sound`` with one deliberate defect, and is the red
  proof of exactly one check, with the message that check must print.

The checks: the concept graph (``tools/concept_graph.py``), line-pattern
coverage against PREREQUISITES, never ``ladder_order``
(``tools/audit_patterns.py``), and briefing blocks that run AND assert through
the PHP runner (``tools/verify_briefings.py``).
"""

from __future__ import annotations

import importlib.util
import shutil
from pathlib import Path
from types import ModuleType

import pytest

from pyladder_sidecar.languages import resolve

SIDECAR = Path(__file__).resolve().parents[1]
FIXTURES = SIDECAR / "tests" / "fixtures" / "php-ordering" / "languages.json"
needs_php = pytest.mark.skipif(shutil.which("php") is None, reason="php is not installed")


def tool(name: str, language: str = "php", registry: Path | None = None) -> ModuleType:
    """A fresh copy of a curriculum tool, pointed at ``language``."""
    spec = importlib.util.spec_from_file_location(
        f"ordering_{name}_{language}", SIDECAR / "tools" / f"{name}.py"
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    module._use(resolve(language, registry))
    return module


def fixture(name: str, tool_name: str) -> ModuleType:
    return tool(tool_name, f"php-{name}", FIXTURES)


def graph_problems(module: ModuleType) -> list[str]:
    return module.check(*module.load())


class DescribeTheConceptGraph:
    def it_finds_the_real_php_graph_sound(self):
        assert graph_problems(tool("concept_graph")) == []

    def it_finds_the_sound_fixture_sound(self):
        module = fixture("sound", "concept_graph")
        atoms, concepts, cards = module.load()
        assert (len(atoms), len(concepts), len(cards)) == (3, 2, 1)
        assert module.check(atoms, concepts, cards) == []

    def it_refuses_an_atom_needing_a_prerequisite_outside_its_concept_closure(self):
        assert graph_problems(fixture("atom-outside-closure", "concept_graph")) == [(
            "atom 2 echo-variable (variables): prerequisite 3 belongs to "
            "string-interpolation, outside variables and its prerequisite concepts []"
        )]

    def it_refuses_a_concept_missing_prerequisite_concepts(self):
        assert graph_problems(fixture("concept-without-prerequisites", "concept_graph")) == [
            "variables: does not declare prerequisite_concepts (use [] for none)"
        ]

    def it_refuses_a_twin_naming_another_concepts_atom(self):
        assert graph_problems(fixture("twin-other-concept", "concept_graph")) == [(
            "php-ordering-fixture.json card 'interpolation-twin': twin_of 'echo-variable' "
            "is an atom of variables, not of its concept string-interpolation"
        )]

    def it_refuses_a_contrast_naming_a_later_concept(self):
        assert graph_problems(fixture("contrast-names-later-concept", "concept_graph")) == [(
            "variables: python_contrast.false_friend refers to concept "
            "'string-interpolation', which is not variables or one of its prerequisite concepts"
        )]


class DescribeHowAReferenceIsDetected:
    @pytest.fixture
    def mentions(self):
        return tool("concept_graph").mentions

    def it_finds_a_concept_id_as_a_whole_token(self, mentions):
        assert mentions("as in string-interpolation, quotes matter", {"string-interpolation"}) == {
            "string-interpolation"
        }

    def it_ignores_an_id_inside_a_longer_token(self, mentions):
        ids = {"arrays", "string"}
        assert mentions("associative-arrays and strings and $string_value", ids) == set()

    def it_is_case_sensitive(self, mentions):
        assert mentions("Arrays", {"arrays"}) == set()

    def it_checks_a_twin_cards_text_and_composes(self):
        module = tool("concept_graph")
        concepts = [
            {"key": "a", "atoms": [1], "prerequisite_concepts": [], "composes": ["b"]},
            {"key": "b", "atoms": [2], "prerequisite_concepts": ["a"]},
        ]
        atoms = [{"id": 1, "rule": "one"}, {"id": 2, "rule": "two"}]
        cards = [("d.json", {"id": "c", "front": "unlike b", "back": "x",
                             "twin_of": "one", "concept": "a"})]
        assert module.check(atoms, concepts, cards) == [
            "a: composes refers to concept 'b', which is not a or one of its prerequisite concepts",
            "d.json card 'c': refers to concept 'b', which is not a or one of its prerequisite concepts",
        ]

    def it_requires_a_twin_to_declare_its_concept(self):
        module = tool("concept_graph")
        concepts = [{"key": "a", "atoms": [1], "prerequisite_concepts": []}]
        cards = [("d.json", {"id": "c", "front": "f", "back": "b", "twin_of": "one"})]
        assert module.check([{"id": 1, "rule": "one"}], concepts, cards) == [
            "d.json card 'c': a twin must declare the concept it belongs to"
        ]

    def it_requires_a_write_atom_beside_predict_atoms(self):
        # Owner decision Q5: predicting output does not count as writing code.
        module = tool("concept_graph")
        concepts = [{"key": "a", "atoms": [1], "prerequisite_concepts": []},
                    {"key": "b", "atoms": [2, 3], "prerequisite_concepts": []}]
        atoms = [{"id": 1, "rule": "one", "grader_type": "predict"},
                 {"id": 2, "rule": "two", "grader_type": "predict"},
                 {"id": 3, "rule": "three", "grader_type": "run"}]
        assert module.check(atoms, concepts, []) == [
            "a: every atom is a predict atom; a concept needs one that writes code"
        ]

    def it_reports_a_prerequisite_cycle(self):
        module = tool("concept_graph")
        concepts = [
            {"key": "a", "atoms": [], "briefing_only": True, "prerequisite_concepts": ["b"]},
            {"key": "b", "atoms": [], "briefing_only": True, "prerequisite_concepts": ["a"]},
        ]
        assert module.check([], concepts, []) == [
            "a: prerequisite_concepts form a cycle back to itself",
            "b: prerequisite_concepts form a cycle back to itself",
        ]


class DescribeLineCoverage:
    def it_finds_no_gap_in_the_real_php_curriculum(self):
        report = tool("audit_patterns").audit()
        assert report["forward_references"] == []
        assert report["atoms_without_concept"] == []

    def it_finds_no_gap_in_the_sound_fixture(self):
        report = fixture("sound", "audit_patterns").audit()
        assert report["patterns"] == 4
        assert report["forward_references"] == []
        assert not any(report["undeclared"].values())

    def it_refuses_a_line_pattern_used_before_a_prerequisite_teaches_it(self):
        # A3 writes `echo $name;`, first taught by A2 (ladder_order 200 < 300).
        # A3 depends only on A1, so a learner can reach A3 never having
        # written an echo. Ordering by ladder_order would call A2 "earlier"
        # and miss it; only the prerequisite chain catches it.
        report = fixture("pattern-before-taught", "audit_patterns").audit()
        assert report["unreached_specific"] == [{
            "atom": 3, "rule": "interpolate-name", "pattern": "echo $N;", "taught_by": 2,
        }]

    def it_harvests_php_as_a_set_of_line_patterns(self):
        audit = tool("audit_patterns")
        source = "$a = 1;\n$b = 2;\nif ($a) {\n    echo $a;\n}\n"
        assert audit.harvest(source, {}) == {"$N = INT;", "if ($N) {", "echo $N;"}

    def it_fills_placeholders_before_harvesting(self):
        audit = tool("audit_patterns")
        atom = {"name_pool": ["total"], "value_pool": ["7"]}
        assert audit.harvest("${name} = {value};", atom) == {"$N = INT;"}


@needs_php
class DescribeBriefingExecution:
    def it_verifies_every_block_of_the_sound_fixture(self):
        report = fixture("sound", "verify_briefings").verify()
        assert report["counts"] == {"verified": 2, "inert": 0, "broken": 0}

    def it_refuses_an_inert_briefing_block(self):
        report = fixture("inert-briefing", "verify_briefings").verify()
        inert = [b for b in report["blocks"] if b["grade"] != "verified"]
        assert [(b["concept"], b["heading"], b["grade"], b["detail"]) for b in inert] == [
            ("string-interpolation", "Interpolate", "inert", "runs but asserts nothing")
        ]


class DescribeTheCardConcept:
    def it_lets_a_deck_card_declare_its_concept(self):
        spec = importlib.util.spec_from_file_location(
            "ordering_validate_decks", SIDECAR / "tools" / "validate_decks.py"
        )
        assert spec is not None and spec.loader is not None
        validate = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(validate)
        raw = {"id": "t", "shape": "term", "front": "f", "back": "b",
               "twin_of": "one", "concept": "variables"}
        assert validate.check_card(raw, "t") == []
        assert validate.check_card({**raw, "concept": ""}, "t") == [
            "t: concept must be a non-empty concept id"
        ]

    def it_loads_the_fixture_deck_through_the_recall_loader(self):
        from pyladder_sidecar.recall.deck import load_all_decks

        decks = load_all_decks(resolve("php-sound", FIXTURES).curriculum.decks_dir())
        assert [card.twin_of for card in decks[0].cards] == ["interpolate-name"]


class DescribeThePhpContrastReferences:
    def it_refuses_a_php_contrast_naming_a_later_concept(self):
        module = fixture("contrast-names-later-concept", "concept_graph")
        atoms, concepts, cards = module.load()
        variables = next(c for c in concepts if c["key"] == "variables")
        variables["php_contrast"] = {"php": "$total = 7;", "false_friend": variables.pop("python_contrast")["false_friend"]}
        assert module.check(atoms, concepts, cards) == [(
            "variables: php_contrast.false_friend refers to concept "
            "'string-interpolation', which is not variables or one of its prerequisite concepts"
        )]
