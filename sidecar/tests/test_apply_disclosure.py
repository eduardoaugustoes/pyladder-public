"""A verdict that names a band and never names what was hidden.

The session under review scored ``Below bar 0.00`` on four axes and told the
learner nothing else. Two of its three withheld constraints were critical, both
were missed, and the page never mentioned either. That is the whole lesson of
the session, computed and discarded.

Two defects, and they are the same defect twice.

**Nothing was disclosed.** §C19 says the verdict fully discloses at the end --
that is what makes a *second* attempt at the problem a different exercise, and
what turns a bad session into a thing you learned. Withholding after submit
withholds from nobody: the session is over, and the learner is left knowing they
did badly and not what they missed.

**Zero had no reason.** ``0.00`` and ``not scored`` are opposite facts, and on
the page they were equally silent. A learner reading four zeroes cannot tell an
axis they failed from an axis nothing measured, and cannot tell either from a
bug. Every one of those reasons is derivable from the ledger, so the page should
say it rather than leave a guess.

These tests pin the *reasons*, not the wording. The sentences will change; that
a zero comes with an explanation, and that a missed critical constraint is named
after submit, should not.
"""

from __future__ import annotations

from pyladder_sidecar.apply_ledger import ApplyLedger, Question, Reveal, Run, Withheld
from pyladder_sidecar.apply_verdict import axis_notes, build_verdict, disclosure

CRITICAL = Withheld(key="k_may_exceed_length", critical=True, asserts=(1,))
ALSO_CRITICAL = Withheld(key="values_may_be_negative", critical=True, asserts=(2,))
OPTIONAL = Withheld(key="answer_is_the_sum", critical=False, asserts=(3,))

REVEALS = {
    "k_may_exceed_length": "k may be larger than the array.",
    "values_may_be_negative": "Values may be negative.",
    "answer_is_the_sum": "Return the sum itself.",
}


def ledger(**changes) -> ApplyLedger:
    base = ApplyLedger(
        problem_id="sw-01",
        session_id="s1",
        started_at="2026-09-06T06:00:00Z",
        withheld=(CRITICAL, ALSO_CRITICAL, OPTIONAL),
    )
    return base.replace(**changes)


class DescribeWhatTheVerdictDiscloses:
    def it_names_every_withheld_constraint(self):
        """Including -- especially -- the ones never asked about.

        A disclosure listing only what was found is a scoreboard, not a
        disclosure. The missed ones are the entire teaching content.
        """
        entries = disclosure(ledger(), REVEALS)
        assert {entry.key for entry in entries} == {
            "k_may_exceed_length", "values_may_be_negative", "answer_is_the_sum"
        }

    def it_says_which_ones_the_learner_found(self):
        entries = disclosure(ledger(questions=(
            Question(t=10.0, matched="values_may_be_negative",
                     specificity="named_condition", text="can values be negative?"),
        )), REVEALS)
        found = {entry.key: entry.found for entry in entries}
        assert found == {
            "values_may_be_negative": True,
            "k_may_exceed_length": False,
            "answer_is_the_sum": False,
        }

    def it_does_not_count_a_red_herring_as_a_find(self):
        """The trap keys are not withheld constraints and must not mark one.

        A herring already costs A3 precision; letting it also tick a constraint
        as found would tell the learner they resolved something they never did.
        """
        entries = disclosure(ledger(questions=(
            Question(t=10.0, matched="red_herring",
                     specificity="named_condition", text="are inputs valid?"),
        )), REVEALS)
        assert not any(entry.found for entry in entries)

    def it_puts_the_critical_ones_first(self):
        """Order carries the finding.

        Sorted by key or by ledger order, the constraint that decided whether
        the session was solvable can land third, under an optional one.
        """
        entries = disclosure(ledger(), REVEALS)
        assert [entry.critical for entry in entries] == [True, True, False]

    def it_puts_missed_ones_before_found_ones_within_a_tier(self):
        entries = disclosure(ledger(questions=(
            Question(t=10.0, matched="k_may_exceed_length",
                     specificity="named_condition", text="what if k is huge?"),
        )), REVEALS)
        assert [entry.key for entry in entries[:2]] == [
            "values_may_be_negative", "k_may_exceed_length"
        ]

    def it_carries_the_sentence_the_interviewer_would_have_said(self):
        """The key is a snake_case identifier; the reveal is the lesson.

        ``k_may_exceed_length`` tells a learner roughly nothing they did not
        already fail to think of.
        """
        entries = disclosure(ledger(), REVEALS)
        by_key = {entry.key: entry.reveal for entry in entries}
        assert by_key["k_may_exceed_length"] == "k may be larger than the array."

    def it_survives_a_problem_whose_reveal_text_is_missing(self):
        """Degrade to the key, never to a crash.

        The reveals come from the authored problem, and a problem renamed or
        removed since the session was stored must still produce a page.
        """
        entries = disclosure(ledger(), {})
        assert all(entry.reveal == "" for entry in entries)
        assert len(entries) == 3


class DescribeWhyAnAxisScoredWhatItDid:
    def it_explains_a_zero_that_came_from_asking_nothing(self):
        """The session that prompted all this: 0 questions, 1 passing run.

        A1 and A3 are 0.00 because both measure asking, and the page said only
        ``0.00`` -- which reads as a broken scorer rather than as the finding.
        """
        target = ledger(runs=(
            Run(t=500.0, results=({"ordinal": 0, "passed": True},), source_sha="a"),
        ))
        notes = axis_notes(target, build_verdict(target))
        assert "no questions" in notes["A1"]
        assert "no questions" in notes["A3"]

    def it_gives_every_axis_a_reason(self):
        """Including the undefined ones. Silence is the defect being fixed."""
        target = ledger()
        notes = axis_notes(target, build_verdict(target))
        assert set(notes) == {"A1", "A2", "A3", "A5"}
        assert all(text.strip() for text in notes.values())

    def it_says_why_an_axis_was_not_scored_rather_than_that_it_was_not(self):
        """``not scored`` is the label; this is the reason behind it.

        A5 undefined because no run ever failed is a *good* session shape, and
        indistinguishable on the page from A5 undefined because the learner ran
        out of time -- unless the reason is stated.
        """
        target = ledger(runs=(
            Run(t=500.0, results=({"ordinal": 0, "passed": True},), source_sha="a"),
        ))
        verdict = build_verdict(target)
        assert "A5" in verdict.undefined_axes
        assert "no failing run" in axis_notes(target, verdict)["A5"]

    def it_counts_critical_coverage_when_questions_were_asked(self):
        """A1's reason is a fraction, because A1 is a fraction.

        "1 of 2 critical constraints resolved" is actionable in a way that
        "0.50" is not.
        """
        target = ledger(
            questions=(
                Question(t=10.0, matched="k_may_exceed_length",
                         specificity="named_condition", text="what if k is huge?"),
            ),
            reveals=(Reveal(t=10.0, text="k may be larger.", keys=("k_may_exceed_length",)),),
        )
        assert axis_notes(target, build_verdict(target))["A1"] == (
            "1 of 2 critical constraints resolved"
        )

    def it_does_not_blame_the_learner_for_an_axis_the_problem_dropped(self):
        """A1 undefined on a problem with nothing critical is not a zero.

        The learner did nothing wrong, and a note reading "no questions asked"
        on an axis that could never have been scored would say they did.
        """
        target = ApplyLedger(
            problem_id="p2", session_id="s2", started_at="2026-09-06T06:00:00Z",
            withheld=(OPTIONAL,),
        )
        verdict = build_verdict(target)
        assert "A1" in verdict.undefined_axes
        assert axis_notes(target, verdict)["A1"] == "this problem withheld nothing critical"
