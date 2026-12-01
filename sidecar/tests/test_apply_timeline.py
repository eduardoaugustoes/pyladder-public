"""A verdict with no reasons, and a session that could not say when.

Two defects, found together because the second made the first unfixable.

**The reasons were computed and thrown away.** ``rescore`` produces a score per
axis; ``build_verdict`` kept only the composite. So a learner saw "Below bar"
and four words of caveat, while all four reasons sat one layer down. Nothing
about the session was unmeasured -- it was measured and discarded.

**Every row stored ``t=0.0``.** The app owns the session clock and never sent
it, so the server's ``params.get("t", 0.0)`` default won every time. A ledger
that cannot say WHEN anything happened cannot be read back as a timeline, and
the ordering is the part worth reading: two questions asked before any code is
written and the same two asked after four failed runs are opposite conduct with
identical totals.

These tests pin the shape of what comes back, not the numbers. The scoring
formulas have their own tests; this is about whether a finished session can be
read at all.
"""

from __future__ import annotations

import pytest

from pyladder_sidecar.apply_ledger import ApplyLedger, Question, Reveal, Run, Withheld
from pyladder_sidecar.apply_verdict import build_verdict, timeline


def ledger(**changes) -> ApplyLedger:
    base = ApplyLedger(
        problem_id="p1",
        session_id="s1",
        started_at="2026-09-06T06:00:00Z",
        withheld=(Withheld(key="sentinel", critical=True, asserts=(1,)),),
    )
    return base.replace(**changes)


class DescribeTheTimeline:
    def it_interleaves_questions_and_runs_by_time(self):
        """Sorted across both kinds, never concatenated.

        A list showing every question and then every run would destroy exactly
        the ordering this exists to show.
        """
        events = timeline(ledger(
            questions=(
                Question(t=60.0, matched=None, specificity="named_condition", text="first"),
                Question(t=200.0, matched="sentinel", specificity="named_condition", text="third"),
            ),
            runs=(
                Run(t=120.0, results=({"ordinal": 0, "passed": True},), source_sha="a"),
                Run(t=300.0, results=({"ordinal": 0, "passed": True},), source_sha="b"),
            ),
        ))
        assert [e.t for e in events] == [60.0, 120.0, 200.0, 300.0]
        assert [e.kind for e in events] == ["question", "run", "question", "run"]

    def it_counts_how_many_checks_passed(self):
        events = timeline(ledger(runs=(
            Run(t=10.0, source_sha="a", results=(
                {"ordinal": 0, "passed": True},
                {"ordinal": 1, "passed": False},
                {"ordinal": 2, "passed": True},
            )),
        )))
        assert (events[0].passed, events[0].total) == (2, 3)
        assert not events[0].blocked

    def it_marks_a_run_that_never_reached_the_checks(self):
        """Zero results is not zero failures.

        Rendering a blocked run as 0/0 reads as a clean sweep -- the same
        confusion that once displayed "every check passed" for a SyntaxError.
        """
        events = timeline(ledger(runs=(Run(t=10.0, results=(), source_sha="a"),)))
        assert events[0].blocked
        assert events[0].total == 0

    def it_carries_the_question_and_what_it_landed_on(self):
        events = timeline(ledger(questions=(
            Question(t=5.0, matched="sentinel", specificity="named_condition",
                     text="what if nothing qualifies?", kind="constraint"),
        )))
        assert events[0].text == "what if nothing qualifies?"
        assert events[0].matched == "sentinel"
        assert events[0].detail == "constraint"

    def it_distinguishes_a_free_answer_from_a_missed_question(self):
        """Both store ``matched=None``. Only ``kind`` separates them.

        A question answered from the problem statement is not a question that
        missed, and a reviewer reading the session back has no other way to
        tell.
        """
        events = timeline(ledger(questions=(
            Question(t=1.0, matched=None, specificity="named_condition",
                     text="is this the signature?", kind="prompt"),
            Question(t=2.0, matched=None, specificity="named_condition",
                     text="what colour is it?", kind="none"),
        )))
        assert events[0].detail == "prompt"
        assert events[1].detail == "none"

    def it_is_empty_for_a_session_that_did_nothing(self):
        assert timeline(ledger()) == []


class DescribeTheAxisScores:
    def it_reports_each_computed_axis(self):
        verdict = build_verdict(ledger(
            questions=(Question(t=1.0, matched="sentinel",
                                specificity="named_condition", text="q"),),
            runs=(Run(t=2.0, results=({"ordinal": 0, "passed": True},), source_sha="a"),),
        ))
        assert verdict.axes, "the axis scores were discarded again"
        assert all(0.0 <= score <= 1.0 for score in verdict.axes.values())

    def it_omits_an_axis_it_could_not_compute(self):
        """Undefined is not zero, and must never be reported as zero.

        An axis scored 0.0 says the learner did the thing badly; an axis that
        could not be computed says the session's shape gave it nothing to
        measure. Collapsing them would put a failing number on a problem that
        withheld nothing critical.
        """
        verdict = build_verdict(ledger(withheld=()))
        for name in verdict.undefined_axes:
            assert name not in verdict.axes, f"{name} is undefined and also scored"


class DescribeWhatASpentQuestionCosts:
    """A3 is F-beta over precision AND coverage, so both fixtures below reveal
    the critical key. Without a reveal, coverage is 0, the composite collapses
    to 0.0 whatever precision does, and a precision change is invisible."""

    REVEALED = (Reveal(t=1.0, text="return -1", keys=("sentinel",)),)

    def it_does_not_charge_precision_for_a_question_answered_from_the_prompt(self):
        """Asking "is this the signature you expect?" is ordinary conduct.

        A real interviewer answers it and moves on. Scoring it as a miss would
        train the learner to ask fewer questions, which is the opposite of what
        this axis exists to reward.
        """
        landed = Question(t=1.0, matched="sentinel",
                          specificity="named_condition", text="q", kind="constraint")
        free = Question(t=2.0, matched=None,
                        specificity="named_condition", text="signature?", kind="prompt")

        alone = build_verdict(ledger(questions=(landed,), reveals=self.REVEALED))
        with_free = build_verdict(
            ledger(questions=(landed, free), reveals=self.REVEALED)
        )
        assert with_free.axes["A3"] == alone.axes["A3"], (
            "a question the interviewer answered was charged against precision"
        )

    def it_still_charges_a_question_that_landed_on_nothing(self):
        landed = Question(t=1.0, matched="sentinel",
                          specificity="named_condition", text="q", kind="constraint")
        missed = Question(t=2.0, matched=None,
                          specificity="named_condition", text="?", kind="none")

        alone = build_verdict(ledger(questions=(landed,), reveals=self.REVEALED))
        with_miss = build_verdict(
            ledger(questions=(landed, missed), reveals=self.REVEALED)
        )
        assert with_miss.axes["A3"] < alone.axes["A3"]
