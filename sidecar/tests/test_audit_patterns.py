"""Tests for the pattern-coverage audit.

The audit's job is to answer, mechanically, "does every line this atom demands
have a concept behind it?" — so the tests are about the three defects it must
never miss and must never invent:

``forward-reference``  the line is first taught LATER than the atom needing it
``unattributed``       the teaching atom belongs to no concept
``undeclared``         the owning concept does not list the pattern it teaches

Each is built from a hand-made two-atom curriculum rather than the live one, so
a failure points at the rule rather than at today's data.
"""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path
from typing import ClassVar

import pytest

from pyladder_sidecar.languages import resolve

REPO = Path(__file__).resolve().parents[2]
_spec = importlib.util.spec_from_file_location(
    "audit_patterns", REPO / "sidecar" / "tools" / "audit_patterns.py"
)
audit_patterns = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(audit_patterns)

#: Every language with a live curriculum. The ratchets below are per language
#: (C14): Python keeps its measured debt, PHP starts at zero.
LANGUAGES = ["python", "php"]


def audit_for(language: str):
    """A fresh audit module reading ``language``'s curriculum through its plug-in."""
    spec = importlib.util.spec_from_file_location(
        f"audit_patterns_{language}", REPO / "sidecar" / "tools" / "audit_patterns.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    if language != "python":
        module._use(resolve(language))
    return module


def _atom(atom_id: int, order: int, correct: str, rule: str = "r") -> dict:
    return {
        "id": atom_id, "rule": f"{rule}{atom_id}", "ladder_order": order,
        "name_pool": ["f"], "value_pool": [""],
        "example": {"correct": correct},
    }


@pytest.fixture
def curriculum(tmp_path, monkeypatch):
    """Point the audit at a curriculum we control."""

    def write(atoms: list[dict], concepts: list[dict]) -> None:
        atoms_path = tmp_path / "atoms-live.json"
        concepts_path = tmp_path / "concepts.json"
        atoms_path.write_text(json.dumps(atoms))
        concepts_path.write_text(json.dumps(concepts))
        monkeypatch.setattr(audit_patterns, "CURRICULUM", atoms_path)
        monkeypatch.setattr(audit_patterns, "CONCEPTS", concepts_path)

    return write


class DescribeUnreachedPatterns:
    def it_reports_a_line_whose_teacher_is_not_a_prerequisite(self, curriculum):
        # A2 uses a deque that A1 introduces, but A2 does not depend on A1, so a
        # learner can reach A2 having never written the line.
        curriculum(
            [
                _atom(1, 100, "from collections import deque\nd = deque()"),
                _atom(2, 900, "from collections import deque\nq = deque()"),
            ],
            [{"key": "k", "atoms": [1, 2], "patterns": []}],
        )
        report = audit_patterns.audit()
        assert any(
            row["atom"] == 2 and row["taught_by"] == 1
            for row in report["forward_references"]
        )

    def it_is_silent_once_the_teacher_is_a_prerequisite(self, curriculum):
        atoms = [
            _atom(1, 100, "from collections import deque\nd = deque()"),
            _atom(2, 900, "from collections import deque\nq = deque()"),
        ]
        atoms[1]["prerequisites"] = [1]
        curriculum(atoms, [{"key": "k", "atoms": [1, 2], "patterns": []}])
        assert audit_patterns.audit()["forward_references"] == []

    def it_reads_a_predict_atoms_snippet_not_its_typed_output(self, curriculum):
        # A predict atom's answer is output; the deque it uses is in its snippet.
        reader = _atom(2, 900, "deque([1])")
        reader.update(grader_type="predict", run_spec={"snippet": "from collections import deque\nprint(deque([1]))"})
        curriculum(
            [_atom(1, 100, "from collections import deque\nd = deque()"), reader],
            [{"key": "k", "atoms": [1, 2], "patterns": []}],
        )
        report = audit_patterns.audit()
        assert any(
            row["atom"] == 2 and row["taught_by"] == 1
            for row in report["forward_references"]
        )

    def it_follows_prerequisites_transitively(self, curriculum):
        # A3 -> A2 -> A1: the line A1 teaches is reachable from A3.
        atoms = [
            _atom(1, 100, "from collections import deque\nd = deque()"),
            _atom(2, 200, "x = 1"),
            _atom(3, 300, "from collections import deque\nq = deque()"),
        ]
        atoms[1]["prerequisites"] = [1]
        atoms[2]["prerequisites"] = [2]
        curriculum(atoms, [{"key": "k", "atoms": [1, 2, 3], "patterns": []}])
        assert audit_patterns.audit()["forward_references"] == []

    def it_separates_ubiquitous_primitives_from_specific_gaps(self, curriculum):
        # `return N` is everywhere and owned by nothing; a gap report that leads
        # with it hides the finding worth acting on.
        atoms = [_atom(i, i * 100, "def f(a):\n    return a") for i in range(1, 6)]
        curriculum(atoms, [{"key": "k", "atoms": [1, 2, 3, 4, 5], "patterns": []}])
        report = audit_patterns.audit()
        assert report["forward_references"], "primitives should still be counted"
        assert report["unreached_specific"] == [], "but not listed as actionable"


class DescribeUnattributedPatterns:
    def it_reports_a_pattern_whose_teaching_atom_has_no_concept(self, curriculum):
        # A2 depends on A1, so the line IS reachable — but A1 sits in no concept,
        # so no briefing can ever introduce it.
        atoms = [
            _atom(1, 100, "from collections import deque\nd = deque()"),
            _atom(2, 900, "from collections import deque\nq = deque()"),
        ]
        atoms[1]["prerequisites"] = [1]
        curriculum(atoms, [{"key": "k", "atoms": [2], "patterns": []}])
        report = audit_patterns.audit()
        assert report["atoms_without_concept"] == [1]
        assert any(row["taught_by"] == 1 for row in report["unattributed"])

    def it_is_silent_once_every_teaching_atom_belongs_somewhere(self, curriculum):
        atoms = [
            _atom(1, 100, "from collections import deque\nd = deque()"),
            _atom(2, 900, "from collections import deque\nq = deque()"),
        ]
        atoms[1]["prerequisites"] = [1]
        curriculum(atoms, [{"key": "k", "atoms": [1, 2], "patterns": []}])
        assert audit_patterns.audit()["unattributed"] == []


class DescribeUndeclaredPatterns:
    def it_reports_patterns_a_concept_teaches_but_does_not_list(self, curriculum):
        curriculum(
            [_atom(1, 100, "d = 1")],
            [{"key": "k", "atoms": [1], "patterns": []}],
        )
        assert audit_patterns.audit()["undeclared"]["k"]

    def it_reports_a_pattern_used_by_only_one_atom(self, curriculum):
        # 64% of patterns appear in exactly one atom. Deriving "undeclared" from
        # cross-atom demand alone would exempt all of them.
        curriculum(
            [_atom(1, 100, "import functools")],
            [{"key": "k", "atoms": [1], "patterns": []}],
        )
        undeclared = audit_patterns.audit()["undeclared"]["k"]
        assert any("functools" in pattern for pattern in undeclared)

    def it_is_silent_once_the_concept_declares_them(self, curriculum):
        curriculum([_atom(1, 100, "d = 1")], [{"key": "k", "atoms": [1], "patterns": []}])
        taught = audit_patterns.audit()["teaches"]["k"]
        curriculum([_atom(1, 100, "d = 1")], [{"key": "k", "atoms": [1], "patterns": taught}])
        assert not audit_patterns.audit()["undeclared"].get("k")


class DescribeTheLiveCurriculum:
    """The audit must keep running against real data, and the debt must shrink.

    The live curriculum has genuine gaps -- atoms reaching for a line no
    prerequisite teaches. Asserting zero would be a fantasy that fails on day
    one; asserting nothing would let the debt grow silently. So these are
    ratchets: the recorded numbers are today's measured debt, and they may only
    go down. Lower them whenever a fix lands.
    """

    # Both rose by minting A380-A383 from the machinery that briefings were
    # hiding in `setup` (see docs/briefing-examples.md).
    #
    # SPECIFIC_GAPS 163 -> 164: A383 tempfile-named-write-read writes
    # `return f.name`, and the earliest atom containing that shape is A268
    # fast-slow-find-middle -- a linked-list drill. Naming it a prerequisite
    # would silence the audit and lie about what teaches what, so the gap is
    # recorded instead. It closes when an atom actually teaches attribute
    # access on a local.
    #
    # ATOMS_WITHOUT_CONCEPT 108 -> 112: `atomctl` does not assign a concept,
    # so every newly minted atom lands outside one until the concept split
    # lands.
    #
    # ATOMS_WITHOUT_CONCEPT 113 -> 117: A434-A437, the second-largest ladder
    # (None sentinel, Optional-is-not-callable, two-slot cascade, distinctness).
    # These carry `running-extremes` / `type-annotations` patterns. The first is
    # a loop shape and the second is a typing habit; neither is a construct
    # concepts.json keys on, and borrowing `min-max` would claim the atoms teach
    # the builtins they specifically forbid. Recorded rather than mislabelled.
    #
    # ATOMS_WITHOUT_CONCEPT 117 -> 118: A438 defensive-copy-on-init. Its
    # `defensive-copy` pattern is an ownership habit, not a Python construct;
    # concepts.json keys on constructs, and filing it under `dict` would claim
    # the atom teaches dicts rather than who owns the one you were handed.
    #
    # ATOMS_WITHOUT_CONCEPT 118 -> 122: A439-A442, the valid-palindrome-II ladder
    # (range check, both-branch verification, the composed problem, and the
    # flagless restatement). They carry `two-pointer`, which is a scan shape
    # rather than a Python construct -- the same gap A63/A64/A65 and the rest of
    # the two-pointer family already sit in. Filing them under `while-loop` or
    # `indexing` would claim they teach the mechanics their prerequisites
    # already cover, and hide what is actually new: that a locally-justified
    # greedy choice is wrong. Recorded rather than mislabelled, consistent with
    # how the existing two-pointer atoms are treated.
    #
    # ATOMS_WITHOUT_CONCEPT 122 -> 144: A453-A474, the four `Strings` chains
    # (boundaries, cutting, normalizing, testing-and-building). They carry the
    # `string-method` pattern, which is a LIBRARY SURFACE rather than a Python
    # construct -- concepts.json keys on constructs, and every candidate concept
    # would misreport them. Filing them under `binding-and-literals` would claim
    # they teach assignment; under `comparison-and-membership`, that they teach
    # `in`. What they actually teach is which of two nearly-identical methods is
    # the right one (removeprefix over lstrip, casefold over lower, rsplit over
    # split), and no existing concept is about that choice. Recorded rather than
    # mislabelled, consistent with how `two-pointer` and `sliding-window` are
    # treated above. It closes when `concepts.json` grows a string-methods
    # concept, which is a briefing-authoring job, not an atom-authoring one.
    #
    # SPECIFIC_GAPS 164 -> 160: this one went DOWN, and deliberately. A63 two-pointers-valid-palindrome folded case and filtered alphanumerics
    # while teaching neither; A452 parse-size-string cut strings apart with no
    # cutting atom behind it. Naming A453/A466/A471/A461/A459 as their
    # prerequisites closed those gaps against atoms that genuinely do teach the
    # lines, which is the fix the ratchet is meant to reward. Lowered to match.
    #
    # PHP (plan S4.2, C14): both start at ZERO and stay there. PHP is authored
    # in concept order from an empty curriculum, so no debt is inherited: an
    # atom reaching for a line no prerequisite teaches, or an atom outside
    # every concept, is a defect on the day it is written.
    SPECIFIC_GAPS: ClassVar[dict[str, int]] = {"python": 160, "php": 0}
    ATOMS_WITHOUT_CONCEPT: ClassVar[dict[str, int]] = {"python": 144, "php": 0}

    @pytest.mark.parametrize("language", LANGUAGES)
    def it_does_not_grow_the_number_of_specific_ordering_gaps(self, language):
        report = audit_for(language).audit()
        gaps = report["unreached_specific"]
        ceiling = self.SPECIFIC_GAPS[language]
        detail = "\n".join(
            f"  A{r['atom']} {r['rule']} needs `{r['pattern'][:44]}` from A{r['taught_by']}"
            for r in gaps[: ceiling + 5][-10:]
        )
        assert len(gaps) <= ceiling, (
            f"{language}: specific ordering gaps rose to {len(gaps)} (was {ceiling}). "
            f"A new atom needs a line no prerequisite teaches:\n{detail}"
        )

    @pytest.mark.parametrize("language", LANGUAGES)
    def it_does_not_grow_the_number_of_atoms_outside_every_concept(self, language):
        outside = audit_for(language).audit()["atoms_without_concept"]
        ceiling = self.ATOMS_WITHOUT_CONCEPT[language]
        assert len(outside) <= ceiling, (
            f"{language}: {len(outside)} atoms belong to no concept (was "
            f"{ceiling}); their patterns can never be briefed."
        )

    def it_produces_a_report_without_crashing_on_real_data(self):
        report = audit_patterns.audit()
        assert report["atoms"] > 0
        assert report["patterns"] > 0
        assert set(report["teaches"]), "no concept teaches anything — harvest broke"

    def it_keeps_a_ceiling_for_every_language_it_audits(self):
        assert set(self.SPECIFIC_GAPS) == set(self.ATOMS_WITHOUT_CONCEPT) == set(LANGUAGES)


class DescribeDeclaredPatterns:
    """The `patterns` field must stay equal to what the atoms actually demand.

    It is generated by `declare_patterns.py`, so drift means someone edited the
    declaration by hand or changed an atom's example without regenerating. Either
    way the concept's claim about what it teaches has stopped being true, which
    is the exact failure this field exists to prevent.
    """

    @pytest.mark.parametrize("language", LANGUAGES)
    def it_leaves_no_concept_undeclared(self, language):
        undeclared = audit_for(language).audit()["undeclared"]
        total = sum(len(v) for v in undeclared.values())
        detail = "\n".join(
            f"  {key}: {len(v)} patterns" for key, v in list(undeclared.items())[:10]
        )
        assert total == 0, (
            f"{language}: {total} patterns are taught but not declared. Re-run "
            f"`sidecar/tools/declare_patterns.py --language {language}`:\n{detail}"
        )

    @pytest.mark.parametrize("language", LANGUAGES)
    def it_gives_every_concept_a_non_empty_declaration(self, language):
        path = resolve(language).curriculum.concepts_path()
        data = json.loads(path.read_text())
        concepts = data if isinstance(data, list) else data.get("concepts", data)
        empty = [c["key"] for c in concepts if not c.get("patterns")]
        assert not empty, f"concepts declaring no patterns at all: {empty}"
