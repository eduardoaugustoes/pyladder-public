"""Tests for the APPLY per-assert grading path.

APPLY reports *how many* checks failed without revealing *which constraint* any
of them tests. That is one sentence with two halves, and each needs its own
oracle: the count is a positive claim (a fixture), the non-disclosure is a
negative one (a property).

The negative half is why this file exists rather than a few extra cases in
``test_run_grader.py``. A previous adversarial review showed that the obvious
test — ``assert "assert" not in json.dumps(result)`` — is satisfied by base64,
by hashing, by whitespace normalisation, and by a human-readable constraint
slug, every one of which still hands the learner the answer. So non-disclosure
is checked two ways: token-set disjointness catches encodings that decode, and a
key *allowlist* catches the ones that do not.

Everything here drives ``Grader.grade``, never ``sandbox_runner`` alone.
``execute_in_sandbox`` reads only ``passed``/``parse_error``/``reason`` from the
child's verdict and silently discards anything else, so a test that inspected
the subprocess output would pass while nothing reached the caller.
"""

from __future__ import annotations

import dataclasses
import json
import re
from typing import ClassVar

import pytest

from pyladder_sidecar import sandbox_runner
from pyladder_sidecar.exercise_db import Atom
from pyladder_sidecar.grader import Grader, GradeRequest


@pytest.fixture
def grader():
    return Grader()


def run_atom(run_spec, collect_all=True):
    """An APPLY-shaped run atom. ``collect_all`` is what gates the new path."""
    return Atom(
        id=1,
        rule="an-apply-problem",
        grader_type="run",
        name_pool=[],
        value_pool=[],
        difficulty=1,
        ladder_order=0,
        prerequisites=[],
        ast_matcher_spec={},
        prompt_template="Apply drill.",
        run_spec=run_spec,
    )


def request_for(atom, source, collect_all=False, **bindings):
    return GradeRequest(
        atom=atom, source=source, bindings=bindings, collect_all=collect_all
    )


# Seven independent asserts, two of which fail. Independent by construction: no
# assert can influence another, so the count means what it says. Ordinals 2 and
# 5 are the failures.
SEVEN_ASSERTS = {
    "signature": "def f(x):",
    "asserts": [
        "assert f(1) == 1",
        "assert f(2) == 2",
        "assert f(3) == 99",
        "assert f(4) == 4",
        "assert f(5) == 5",
        "assert f(6) == 99",
        "assert f(7) == 7",
    ],
}
IDENTITY = "def f(x):\n    return x"


class DescribeTheCount:
    """Artifact 1 — every assert runs, and the failures are named by position."""

    def it_returns_one_result_per_assert(self, grader):
        result = grader.grade(
            request_for(run_atom(SEVEN_ASSERTS), IDENTITY, collect_all=True)
        )
        assert result.assert_results is not None
        assert len(result.assert_results) == 7

    def it_marks_exactly_the_failing_ordinals(self, grader):
        result = grader.grade(
            request_for(run_atom(SEVEN_ASSERTS), IDENTITY, collect_all=True)
        )
        failed = [r.ordinal for r in result.assert_results if not r.passed]
        assert failed == [2, 5]

    def it_still_fails_overall_when_any_assert_fails(self, grader):
        result = grader.grade(
            request_for(run_atom(SEVEN_ASSERTS), IDENTITY, collect_all=True)
        )
        assert not result.passed

    def it_passes_overall_when_every_assert_holds(self, grader):
        spec = {
            "signature": "def f(x):",
            "asserts": ["assert f(1) == 1", "assert f(2) == 2"],
        }
        result = grader.grade(request_for(run_atom(spec), IDENTITY, collect_all=True))
        assert result.passed
        assert [r.passed for r in result.assert_results] == [True, True]


class DescribeANonAssertionException:
    """Artifact 2 — the runner has two early-return branches, not one.

    ``sandbox_runner`` returns on ``AssertionError`` *and* on any other
    ``BaseException``. A run-all path that handles only the first still aborts
    the whole run on a ``ZeroDivisionError``, silently reporting fewer checks
    than the problem has.
    """

    def it_records_a_crash_as_one_failed_check_and_keeps_going(self, grader):
        spec = {
            "signature": "def f(x):",
            "asserts": [
                "assert f(1) == 1",
                "assert f(2) == 2",
                "assert f(0) == 1 / 0",
                "assert f(4) == 4",
                "assert f(5) == 5",
            ],
        }
        result = grader.grade(request_for(run_atom(spec), IDENTITY, collect_all=True))
        assert len(result.assert_results) == 5
        assert [r.ordinal for r in result.assert_results if not r.passed] == [2]


class DescribeASetupFailure:
    """Artifact 2b — a failure before any assert runs yields ZERO results.

    Reporting "7 of 7 failed" for a syntax error would tell the learner that
    seven constraints exist, which is a disclosure the count is supposed to
    avoid. No check ran, so there is nothing to count.
    """

    def it_reports_no_results_when_the_source_does_not_parse(self, grader):
        result = grader.grade(
            request_for(run_atom(SEVEN_ASSERTS), "def f(x)\n    return x", collect_all=True)
        )
        assert not result.passed
        assert not result.assert_results


class DescribeNonDisclosure:
    """Artifact 3 — the hard one.

    The fixture is built so the assert text and the constraint slug share no
    vocabulary at all. A leak that smuggles the slug therefore passes the token
    test and must be caught by the allowlist instead — which is precisely why
    both checks exist.
    """

    # Every literal here is chosen to be un-confusable with an ordinal. Small
    # integers are excluded deliberately: a result legitimately carries
    # ``ordinal: 0``, and an assert containing a literal ``0`` would collide
    # with it, flagging a position as a leak. Positions are not vocabulary.
    QUANTISE: ClassVar[dict] = {
        "signature": "def quantise(x):",
        "asserts": [
            "assert quantise(731) == 42",
            "assert quantise(884) == 917",
        ],
    }
    SOURCE = "def quantise(x):\n    return 42"

    @staticmethod
    def tokens(text):
        """Identifiers and multi-digit literals, lowercased.

        Single digits are skipped so an ordinal cannot masquerade as leaked
        assert text; the fixture above keeps every meaningful literal wide
        enough to still be caught.
        """
        return {
            t.lower()
            for t in re.findall(r"[A-Za-z_][A-Za-z0-9_]*|\d{2,}", text)
        }

    def it_shares_no_vocabulary_with_the_asserts(self, grader):
        atom = run_atom(self.QUANTISE)
        result = grader.grade(request_for(atom, self.SOURCE, collect_all=True))

        serialised = json.dumps(
            dataclasses.asdict(result), sort_keys=True, default=str
        )
        leaked = self.tokens(serialised) & self.tokens(
            " ".join(self.QUANTISE["asserts"])
        )
        assert leaked == set(), f"the APPLY verdict leaks assert vocabulary: {leaked}"

    def it_exposes_only_an_ordinal_and_a_verdict_per_check(self, grader):
        """An allowlist, not a denylist.

        A denylist ("no assert text") is defeated by any encoding. A field that
        cannot exist cannot leak, whatever it contains — so this catches a
        hashed assert, a base64 blob, and a readable constraint slug alike.
        """
        atom = run_atom(self.QUANTISE)
        result = grader.grade(request_for(atom, self.SOURCE, collect_all=True))

        for entry in result.assert_results:
            assert set(dataclasses.asdict(entry)) == {"ordinal", "passed"}

    def it_leaves_the_human_reason_empty(self, grader):
        """``reason`` is the live leak path.

        It flows to ``GradeResult.reason`` -> ``grade.detail`` and is rendered to
        the learner in monospace at ``TypingSessionView.swift:690-691``. Keeping
        assert text out of ``assert_results`` while leaving it in ``reason``
        would suppress nothing at all.
        """
        atom = run_atom(self.QUANTISE)
        result = grader.grade(request_for(atom, self.SOURCE, collect_all=True))
        assert result.reason == ""

    def it_is_withheld_at_the_source_not_merely_filtered_downstream(self):
        """The child must not *produce* assert text, not just fail to deliver it.

        Every other test here reads ``GradeResult``, which the parent rebuilds
        field by field — so a child that smuggled a ``reason`` into each result
        would be silently stripped and those tests would stay green over a
        leaking sandbox. Discovered by mutation: adding a per-result ``reason``
        in ``_collect_every_check`` broke nothing.

        The sandbox writes its verdict to stdout, which is the boundary a future
        consumer might read directly, so non-disclosure has to hold there too.
        """
        payload = {
            "preamble": "",
            "source": self.SOURCE,
            "asserts": self.QUANTISE["asserts"],
            "collect_all": True,
        }
        verdict = sandbox_runner.evaluate(payload)

        assert set(verdict) == {"passed", "results"}
        for entry in verdict["results"]:
            assert set(entry) == {"ordinal", "passed"}

        leaked = self.tokens(json.dumps(verdict, sort_keys=True)) & self.tokens(
            " ".join(self.QUANTISE["asserts"])
        )
        assert leaked == set(), f"the sandbox verdict leaks assert vocabulary: {leaked}"


class DescribeTheDefaultPath:
    """Artifact 4 — the expensive failure.

    ``execute_in_sandbox`` is the single grading path for all 334 live run
    atoms. The APPLY flag must be invisible to every one of them.
    """

    def it_leaves_assert_results_unset_without_the_flag(self, grader):
        result = grader.grade(request_for(run_atom(SEVEN_ASSERTS), IDENTITY))
        assert result.assert_results is None

    def it_still_fails_fast_on_the_first_failing_assert(self, grader):
        """Fail-fast is not merely permitted here — it is required.

        Roughly a quarter of the live run atoms share a mutable object across
        their asserts (A183 chains 13 checks through one LRU cache). Once one
        fails, the object's state is undefined, so continuing would report a
        tail of consequences as if they were independent findings.
        """
        result = grader.grade(request_for(run_atom(SEVEN_ASSERTS), IDENTITY))
        assert not result.passed
        assert "f(3) == 99" in result.reason
        assert "f(6) == 99" not in result.reason

    def it_keeps_naming_the_failing_assert_for_atom_authors(self, grader):
        """``atomctl``'s gradeability gate reads this reason to tell an author
        which check rejected a known-correct answer. Suppression is APPLY-only."""
        result = grader.grade(request_for(run_atom(SEVEN_ASSERTS), IDENTITY))
        assert result.reason.startswith("assertion failed:")


class DescribeOrdinalsAgainstSetupLines:
    """Ordinals index the POST-SPLIT assert list, not raw ``run_spec``.

    ``build_run_payload`` routes every entry that does not start with ``assert``
    into the preamble. 196 of the 334 live run atoms have at least one such
    line, so indexing off the raw spec would be wrong for most of the
    curriculum — and wrong in a way that only shows up as a constraint mapped to
    the wrong check.
    """

    def it_numbers_from_the_first_assert_not_the_first_entry(self, grader):
        spec = {
            "signature": "def f(x):",
            "asserts": [
                "BASE = 10",            # setup -> preamble, not an ordinal
                "def helper(v):\n    return v",  # setup -> preamble
                "assert f(1) == 1",     # ordinal 0
                "assert f(2) == 99",    # ordinal 1  <- the failure
                "assert f(3) == 3",     # ordinal 2
            ],
        }
        result = grader.grade(request_for(run_atom(spec), IDENTITY, collect_all=True))
        assert len(result.assert_results) == 3
        assert [r.ordinal for r in result.assert_results if not r.passed] == [1]
