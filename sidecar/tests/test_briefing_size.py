"""A briefing screen shows the example barely necessary to explain its content.

Briefing code was held to one bar — it must run and assert — and that bar had a
side effect nobody asked for. To make a status-triage block executable offline
it needs a fake HTTP session; to make a pagination block executable it needs a
fake server. Those fakes ran, so they passed, and they went on screen. The
result was blocks where six lines taught the lesson and twenty-eight lines were
scaffolding the learner had to read past to find it.

``setup`` separates the two halves. It runs with the block, so the assertion
stays honest, but the learner never reads it. What stays in ``code`` is the
lesson.

The budget here is a ratchet on the visible half only. It exists because the
pressure that produced the original blocks has not gone away: the next author
who needs a fake to make a block run will reach for the same place.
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

# Ratchets, measured from the trimmed corpus. They may fall; they may not rise.
#
# RETIRED: MAXIMUM_VISIBLE_LINES, a budget on the corpus TOTAL. It could not
# distinguish the failure it was written to catch (a block grew a fake HTTP
# session) from the thing it should have welcomed (a concept earned a fourth
# section) — both only made one number go up. So every honest addition demanded
# a raise, and the file accumulated ~85 lines of per-raise justification proving
# each rise was legitimate: sliding-window +20 at 4.25 lines a block,
# which-scope +49 at 9.8, properties +23 at 5.75, each one noting the MEAN fell
# while the total rose. When a ratchet needs that much argument to stay useful,
# it is measuring the wrong unit. The reasoning is preserved in git history.
#
# MAXIMUM_CONCEPT_LINES replaces it, measuring per CONCEPT instead. A briefing
# that runs long is not a briefing with too much code — it is a concept that was
# never split, and that is a curriculum defect a line budget cannot express.
# Recorded at today's worst so it passes now and falls as the historic concepts
# are split; the top of the list is the work queue:
#   97  function-wrapping-decorators   91  agent-loop-reliability
#   75  deterministic-teardown         68  backoff-politeness
#   64  retry-status-triage            64  raising-failure-early
# Median concept is 19 lines, so these are 3-5x the norm.
#
# Neither is the target. The target is ~12 visible lines a block, and 23 is not
# 12: `function-signatures` shows three signature forms as a paired contrast,
# and splitting the pair destroys the comparison that IS the lesson. Recording
# the honest number keeps that debt visible rather than asserting a limit the
# corpus does not meet.
#
#
# Per language (C14). PHP has no briefing yet, so nothing was measured: it
# starts at the target the docstring names (~12 visible lines a block) and at
# Python's single-block ceiling, never above Python's ceilings. The P0-P2
# content slice (plan S4.3) may lower them; nothing may raise them.
MAXIMUM_CONCEPT_LINES = {"python": 97, "php": 97}
MAXIMUM_LONGEST_BLOCK = {"python": 28, "php": 28}
# The real target the docstring names: ~12 visible lines a block. The corpus
# now meets it on average. This may fall; it may not rise.
MAXIMUM_MEAN_BLOCK_LINES = {"python": 12.0, "php": 12.0}

LANGUAGES = ["python", "php"]


@pytest.fixture(scope="module", params=LANGUAGES)
def language(request) -> str:
    return request.param


@pytest.fixture(scope="module")
def sections(language):
    data = json.loads(resolve(language).curriculum.concepts_path().read_text())
    concepts = data if isinstance(data, list) else data.get("concepts", data)
    return [
        (concept["key"], section)
        for concept in concepts
        for section in concept.get("entry", {}).get("sections", [])
        if section.get("code")
    ]


class DescribeTheVisibleExample:
    def it_keeps_the_assertion_on_screen(self, sections):
        """The assert IS the claim. Hiding it in setup makes the block a demo."""
        hidden = [
            f"{key}/{section.get('heading', '')[:40]}"
            for key, section in sections
            if "assert" in section.get("setup", "") and "assert" not in section["code"]
        ]
        assert not hidden, (
            "these blocks assert only in setup, so the learner reads code that "
            f"proves nothing on screen:\n  " + "\n  ".join(hidden[:10])
        )

    def it_does_not_grow_the_largest_single_briefing(self, sections, language):
        """One CONCEPT's screen. A big one is teaching more than one thing.

        This replaced a corpus-total budget. The total could not tell the two
        apart: adding a concept and bloating a concept both just made the number
        go up, so every honest addition needed the ceiling raised, and the raise
        was indistinguishable from the failure it was meant to catch.

        Per concept, the signal is clean. A briefing that runs long is not a
        briefing with too much code in it — it is a concept that never got
        split. `agent-loop-reliability` carries retries, iteration caps, tool
        dispatch AND load-shedding under one headline; that is four questions
        sharing a screen, and the size is what makes it visible.
        """
        ceiling = MAXIMUM_CONCEPT_LINES[language]
        per_concept: dict[str, int] = {}
        for key, section in sections:
            per_concept[key] = per_concept.get(key, 0) + len(
                section["code"].strip().splitlines()
            )
        largest = max(per_concept.items(), key=lambda kv: kv[1], default=("", 0))
        over = sorted(
            ((v, k) for k, v in per_concept.items() if v > ceiling),
            reverse=True,
        )
        detail = "\n  ".join(f"{k}: {v} lines" for v, k in over)
        assert largest[1] <= ceiling, (
            f"{largest[0]} shows {largest[1]} lines across its sections (ratchet "
            f"{ceiling}). A briefing this long is teaching more "
            f"than one thing — split the concept rather than trimming the "
            f"lesson:\n  {detail}"
        )

    def it_does_not_grow_the_average_block(self, sections, language):
        """The metric that separates a fatter block from an extra section."""
        counts = [len(s["code"].strip().splitlines()) for _, s in sections]
        mean = sum(counts) / len(counts) if counts else 0.0
        assert mean <= MAXIMUM_MEAN_BLOCK_LINES[language], (
            f"the average block now shows {mean:.1f} lines (ratchet "
            f"{MAXIMUM_MEAN_BLOCK_LINES[language]}). Adding a section is free here; "
            f"padding a section is not. Scaffolding belongs in `setup`."
        )

    def it_does_not_grow_the_longest_single_block(self, sections, language):
        longest = max(
            ((len(s["code"].strip().splitlines()), f"{k}/{s.get('heading','')[:40]}")
             for k, s in sections),
            default=(0, ""),
        )
        assert longest[0] <= MAXIMUM_LONGEST_BLOCK[language], (
            f"{longest[1]} shows {longest[0]} lines (ratchet "
            f"{MAXIMUM_LONGEST_BLOCK[language]}). A screen this long is not an example."
        )


class DescribeSetup:
    @pytest.fixture
    def sections(self):
        """Python's: its blocks run in the plain interpreter, and it is the
        corpus the setup split landed in."""
        data = json.loads((REPO / "curriculum" / "concepts.json").read_text())
        concepts = data if isinstance(data, list) else data.get("concepts", data)
        return [
            (concept["key"], section)
            for concept in concepts
            for section in concept.get("entry", {}).get("sections", [])
            if section.get("code")
        ]

    def it_still_runs_every_block_with_its_setup(self, sections):
        """setup+code is what executes; code alone may legitimately not."""
        with_setup = [(k, s) for k, s in sections if s.get("setup")]
        assert with_setup, "no concept uses setup — the split never landed"
        for key, section in with_setup:
            runnable = f"{section['setup']}\n{section['code']}"
            grade, detail = verify_briefings.grade_block(runnable)
            assert grade == "verified", f"{key}: {detail}"
