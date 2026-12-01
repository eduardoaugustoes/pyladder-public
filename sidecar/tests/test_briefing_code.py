"""Concept-briefing code must run, held to the same bar as an atom's example.

An atom cannot enter the curriculum without a correct/wrong pair the real grader
accepts. Briefings had no equivalent gate: their code was authored beside prose
and never executed, so 22 of 94 blocks raised ``NameError`` on sight — missing
imports, undefined names — while being shown to the learner as fact. A briefing
that cannot run is worse than none, because the learner copies it.

Two grades are enforced separately, because they fail differently:

* ``broken`` — the block raises. Never acceptable, so this is a flat assertion.
* ``inert``  — the block runs but asserts nothing, so it cannot be wrong because
  it claims nothing. Real debt, but not a lie; held as a ratchet that may only
  shrink.
"""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest

from pyladder_sidecar.languages import resolve

REPO = Path(__file__).resolve().parents[2]
_spec = importlib.util.spec_from_file_location(
    "verify_briefings", REPO / "sidecar" / "tools" / "verify_briefings.py"
)
verify_briefings = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(verify_briefings)

# Every block now runs AND asserts, so the ratchet is closed: a briefing that
# proves nothing is a regression, not inherited debt. Per language (C14): PHP
# blocks run through the PHP runner and start, and stay, at zero.
MAXIMUM_INERT_BLOCKS = {"python": 0, "php": 0}

LANGUAGES = ["python", "php"]


def verifier_for(language: str):
    """A fresh verifier that reads and runs ``language``'s briefings."""
    spec = importlib.util.spec_from_file_location(
        f"verify_briefings_{language}", REPO / "sidecar" / "tools" / "verify_briefings.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    if language != "python":
        module._use(resolve(language))
    return module


@pytest.fixture(scope="module", params=LANGUAGES)
def language(request) -> str:
    return request.param


@pytest.fixture(scope="module")
def report(language):
    return verifier_for(language).verify()


class DescribeGrading:
    def it_calls_a_raising_block_broken(self):
        grade, _ = verify_briefings.grade_block("undefined_name + 1")
        assert grade == "broken"

    def it_calls_a_block_without_assertions_inert(self):
        grade, _ = verify_briefings.grade_block("x = 1 + 1")
        assert grade == "inert"

    def it_calls_a_running_asserting_block_verified(self):
        grade, _ = verify_briefings.grade_block("x = 1 + 1\nassert x == 2")
        assert grade == "verified"

    def it_calls_a_failing_assertion_broken(self):
        # A block whose own assertion is false teaches the wrong thing.
        grade, _ = verify_briefings.grade_block("assert 1 == 2")
        assert grade == "broken"


class DescribeTheLiveBriefings:
    def it_shows_no_code_that_raises(self, report, language):
        broken = [b for b in report["blocks"] if b["grade"] == "broken"]
        detail = "\n".join(
            f"  {b['concept']}/{b['heading']}: {b['detail'][:70]}" for b in broken[:15]
        )
        assert not broken, (
            f"{language}: {len(broken)} briefing blocks raise on sight. The learner is shown "
            f"code that cannot work:\n{detail}"
        )

    def it_does_not_grow_the_number_of_blocks_that_prove_nothing(self, report, language):
        inert = report["counts"]["inert"]
        assert inert <= MAXIMUM_INERT_BLOCKS[language], (
            f"{language}: {inert} briefing blocks run but assert nothing (was "
            f"{MAXIMUM_INERT_BLOCKS[language]}). A block should fail if its concept were "
            f"misunderstood."
        )

    def it_finds_briefing_code_at_all(self, report, language):
        # PHP has no concepts until the P0-P2 content slice (plan S4.3).
        if language == "python":
            assert report["total"] > 0, "no briefing code found — the loader broke"


class DescribeWhichScreensAreGraded:
    """The gate must cover mastery screens, not just entry screens.

    It walked ``entry`` only. Mastery screens carry prose today — headline,
    earned, unlocks — so nothing was actually ungraded, and that is exactly why
    the hole was invisible: a ``code`` field added there would render to the
    learner and never run, and no test would have noticed.

    Asserting "mastery has no broken code" would pass vacuously against an empty
    structure. So this plants a block that MUST be caught.
    """

    def it_grades_code_planted_on_a_mastery_screen(self, tmp_path, monkeypatch):
        planted = {
            "key": "planted-concept",
            "entry": {"sections": []},
            "mastery": {"sections": [{"heading": "planted", "code": "nope + 1"}]},
        }
        path = tmp_path / "concepts.json"
        path.write_text(json.dumps([planted]))
        monkeypatch.setattr(verify_briefings, "CONCEPTS", path)

        report = verify_briefings.verify()
        assert report["total"] == 1, "mastery code was skipped entirely"
        assert report["blocks"][0]["screen"] == "mastery"
        assert report["blocks"][0]["grade"] == "broken"

    def it_reports_which_screen_each_block_came_from(self, report, language):
        assert all("screen" in block for block in report["blocks"])
