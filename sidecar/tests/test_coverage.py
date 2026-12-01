"""Tests for joining an atom's required lines to the concepts accountable for them.

The join exists because the live briefing trigger cannot answer the question it
should. It fires on static membership — first atom served from a concept's
``atoms`` list — so A165 showed nothing: its concept had been briefed weeks
earlier on a different atom, while the four lines A165 introduces
(``@total_ordering``, ``__eq__``, ``__lt__``, ``import functools``) had no lesson
behind them at all.

So the cases here are about the three ways a required line resolves:

* it is declared by some concept, which is therefore accountable
* the atom is the FIRST to demand it, so no earlier concept could have taught it
* nothing declares it, which is a curriculum hole rather than a lookup miss
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from pyladder_sidecar.coverage import CoverageIndex
from pyladder_sidecar.patterns import patterns

REPO = Path(__file__).resolve().parents[2]
NEUTRAL = {"name_pool": ["f"], "value_pool": [""]}


def _atom(atom_id: int, order: int, correct: str) -> dict:
    return {
        "id": atom_id, "rule": f"r{atom_id}", "ladder_order": order,
        "name_pool": ["f"], "value_pool": [""],
        "example": {"correct": correct},
    }


def _one(source: str) -> str:
    found = patterns(source, NEUTRAL)
    assert len(found) == 1, found
    return found.pop()


class DescribeResolvingAnAtomToConcepts:
    def it_credits_the_concept_that_declares_the_pattern(self):
        deque_line = "from collections import deque"
        atoms = [_atom(1, 100, f"{deque_line}\nd = deque()"),
                 _atom(2, 200, f"{deque_line}\nq = deque()")]
        concepts = [{"key": "containers", "atoms": [1],
                     "patterns": [_one(deque_line)]}]
        coverage = CoverageIndex(atoms, concepts).coverage(2)
        assert "containers" in coverage.required
        assert _one(deque_line) in coverage.required["containers"]

    def it_marks_a_line_this_atom_is_first_to_demand_as_self_taught(self):
        # Nothing earlier can have introduced it, so no concept is at fault.
        atoms = [_atom(1, 100, "import functools")]
        concepts = [{"key": "k", "atoms": [1], "patterns": []}]
        coverage = CoverageIndex(atoms, concepts).coverage(1)
        assert coverage.self_taught
        assert not coverage.required

    def it_reports_a_line_no_concept_declares_as_unattributed(self):
        atoms = [_atom(1, 100, "import functools"),
                 _atom(2, 200, "import functools")]
        concepts = [{"key": "k", "atoms": [1], "patterns": []}]  # declares nothing
        coverage = CoverageIndex(atoms, concepts).coverage(2)
        assert coverage.unattributed
        assert not coverage.required

    def it_lists_every_concept_an_atom_depends_on(self):
        atoms = [
            _atom(1, 100, "from collections import deque"),
            _atom(2, 200, "import functools"),
            _atom(3, 300, "from collections import deque\nimport functools"),
        ]
        concepts = [
            {"key": "containers", "atoms": [1],
             "patterns": [_one("from collections import deque")]},
            {"key": "functional", "atoms": [2], "patterns": [_one("import functools")]},
        ]
        assert CoverageIndex(atoms, concepts).coverage(3).concepts == [
            "containers", "functional"
        ]


class DescribeWhatTheLearnerIsOwed:
    def it_omits_concepts_already_briefed(self):
        atoms = [_atom(1, 100, "from collections import deque"),
                 _atom(2, 200, "from collections import deque")]
        concepts = [{"key": "containers", "atoms": [1],
                     "patterns": [_one("from collections import deque")]}]
        index = CoverageIndex(atoms, concepts)
        assert index.owed_concepts(2, briefed=set())
        assert index.owed_concepts(2, briefed={"containers"}) == {}

    def it_names_the_lines_that_make_a_concept_owed(self):
        atoms = [_atom(1, 100, "from collections import deque"),
                 _atom(2, 200, "from collections import deque")]
        concepts = [{"key": "containers", "atoms": [1],
                     "patterns": [_one("from collections import deque")]}]
        owed = CoverageIndex(atoms, concepts).owed_concepts(2, briefed=set())
        assert owed["containers"] == [_one("from collections import deque")]


@pytest.fixture(scope="module")
def index():
    atoms = json.loads((REPO / "curriculum" / "atoms-live.json").read_text())
    atoms = atoms if isinstance(atoms, list) else atoms["atoms"]
    concepts = json.loads((REPO / "curriculum" / "concepts.json").read_text())
    concepts = concepts if isinstance(concepts, list) else concepts.get("concepts", concepts)
    return CoverageIndex(atoms, concepts), atoms


class DescribeTheLiveCurriculum:
    def it_resolves_every_atom_without_raising(self, index):
        resolver, atoms = index
        for atom in atoms:
            resolver.coverage(atom["id"])

    def it_shows_a165_introduces_its_own_ordering_machinery(self, index):
        """The atom that started this: it teaches itself, with no lesson before it."""
        resolver, _ = index
        coverage = resolver.coverage(165)
        joined = " ".join(coverage.self_taught)
        assert "total_ordering" in joined
        assert "__lt__" in joined
        assert "__eq__" in joined
