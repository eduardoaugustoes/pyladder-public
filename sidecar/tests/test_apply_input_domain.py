"""A question about the calling convention, refused as if it were a secret.

The learner asked *"can t be a negative or zero?"* and was told **"That is not
something I can tell you."** Every check the problem runs passes t as 1, 5, 5,
100 or 5. The interviewer wrote those checks. They know the answer, and they
said they could not give it.

That is the `kind: "none"` fallback, and the defect is that "none" had two
meanings collapsed into one dismissal: *nobody has decided this* and *I am
refusing to say*. A candidate establishing the domain of an argument before
choosing an algorithm is doing the exact thing APPLY claims to train, and the
reply taught them to stop.

**Why this is not a leak.** §4's fourth boundary says asserts never cross, and
it still holds: an assert IS a withheld constraint. But the *domain an argument
is drawn from* is the calling convention, not a constraint -- no description of
what goes in implies `shrink_until_valid` or `count_every_subarray`, which are
facts about the algorithm. So the judge is given a described domain, never the
asserts: ranges and types, never a literal call, never an expected result, never
how many checks exist.

**Where it would have leaked, and does not.** On `sw-01-fixed-window-sum` the
critical withheld constraint IS `values_may_be_negative`. A domain line reading
"may include negatives" would hand over the whole session for free. So a
property that is somebody's withheld constraint is never described -- in either
direction, since "all positive" would rule it out just as surely as "may include
negatives" would give it away. Silence there is the point: the learner is meant
to ask, and asking is what the constraint rewards.
"""

from __future__ import annotations

import pytest

from pyladder_sidecar.apply_ledger import ApplyLedger, Question, Reveal, Withheld, rescore
from pyladder_sidecar.server import Server, _describe_domain, _nth_argument


class Atom:
    """Just enough of an atom to carry a run spec."""

    def __init__(self, asserts: list[str], signature: str = "def {name}(nums, t):"):
        self.run_spec = {"signature": signature, "asserts": asserts}


class Problem:
    def __init__(self, *withheld_keys: str):
        self.withheld = tuple(
            Withheld(key=key, critical=True, asserts=(0,)) for key in withheld_keys
        )


SUM_AT_MOST = [
    "assert f([1, 5], 1) == 1",
    "assert f([1, 2, 3, 4], 5) == 6",
    "assert f([10, 1, 1], 5) == 3",
    "assert f([1, 1, 1], 100) == 6",
    "assert f([], 5) == 0",
]


class DescribeSplittingACallIntoArguments:
    def it_keeps_a_list_argument_whole(self):
        """The bug a naive ``split(",")`` would introduce.

        ``[1, 2, 3], 5`` splits into four pieces, and the second parameter gets
        described using the first parameter's data.
        """
        assert _nth_argument("[1, 2, 3], 5", 0) == "[1, 2, 3]"
        assert _nth_argument("[1, 2, 3], 5", 1) == "5"

    def it_returns_nothing_past_the_end(self):
        assert _nth_argument("[1], 5", 4) == ""


class DescribeDescribingWhatAnArgumentReceives:
    def it_says_a_scalar_is_always_positive_when_it_is(self):
        """The question that started this: "can t be zero?"."""
        summary = _describe_domain(["1", "5", "5", "100", "5"])
        assert "never zero or negative" in summary

    def it_does_not_list_the_values_it_saw(self):
        """Describes, never transcribes.

        The literal inputs would let a learner count the checks and work
        backwards toward what each one is testing.
        """
        summary = _describe_domain(["1", "5", "100"])
        assert "100" not in summary
        assert "5" not in summary.replace(">= 1", "")

    def it_reports_a_list_of_positive_integers(self):
        summary = _describe_domain(["[1, 5]", "[1, 2, 3]", "[10, 1, 1]"])
        assert "list of integers" in summary
        assert "all positive" in summary

    def it_says_nothing_about_sign_when_sign_is_the_withheld_constraint(self):
        """The leak this gate exists to stop.

        `sw-01-fixed-window-sum` withholds `values_may_be_negative` as its
        critical constraint. Describing the sign at all -- in either direction
        -- answers the session's central question for free.
        """
        summary = _describe_domain(
            ["[1, -5, 2]", "[3, 4]"], frozenset({"values_may_be_negative"})
        )
        assert "negativ" not in summary
        assert "positive" not in summary
        assert "list of integers" in summary, "the type is still safe to state"

    def it_says_nothing_at_all_when_the_type_is_the_withheld_constraint(self):
        assert _describe_domain(["1", "5"], frozenset({"values_may_be_floats"})) == ""

    def it_never_mentions_whether_a_list_can_be_empty(self):
        """`empty_input` is a real withheld constraint on several problems.

        Mentioning it in either direction would answer them, so the emptiness
        of the input is simply never described.
        """
        summary = _describe_domain(["[1, 2]", "[]", "[3]"])
        assert "empty" not in summary


class DescribeWhatTheJudgeIsTold:
    def it_describes_every_parameter_of_the_signature(self):
        text = Server._input_domain(Atom(SUM_AT_MOST), "def f(nums, t):", Problem())
        assert text.startswith("nums:")
        assert "\nt:" in text

    def it_never_contains_an_expected_result(self):
        """The half of an assert that is the answer.

        ``== 6`` says how many subarrays the third case has, which is a fact
        about the algorithm, not about the inputs.
        """
        text = Server._input_domain(Atom(SUM_AT_MOST), "def f(nums, t):", Problem())
        assert "==" not in text
        assert "6" not in text

    def it_never_contains_a_literal_call(self):
        text = Server._input_domain(Atom(SUM_AT_MOST), "def f(nums, t):", Problem())
        assert "[1, 2, 3, 4]" not in text
        assert "assert" not in text

    def it_says_nothing_when_the_problem_has_no_checks(self):
        assert Server._input_domain(Atom([]), "def f(s):", Problem()) == ""

    def it_says_nothing_when_the_signature_takes_no_arguments(self):
        assert Server._input_domain(Atom(SUM_AT_MOST), "def f():", Problem()) == ""

    def it_withholds_the_sign_when_the_problem_withholds_it(self):
        """End to end, on the shape that would have leaked.

        Checked through the real entry point rather than the describer alone,
        because the gate is only useful if the withheld set actually reaches it.
        """
        atom = Atom(["assert f([1, -5], 2) == 1"], "def f(nums, k):")
        text = Server._input_domain(atom, "def f(nums, k):",
                                    Problem("values_may_be_negative"))
        assert "negativ" not in text.split("k:")[0], "the nums line leaked the sign"


class DescribeWhatAnInputQuestionCosts:
    def it_does_not_count_against_precision(self):
        """Same rule as `prompt` and `stuck`, for the same reason.

        Establishing the calling convention is ordinary interview conduct that
        reveals nothing. Scoring it as a miss would train the learner to ask
        fewer questions -- the opposite of what A3 is for.
        """
        landed = Question(t=10.0, matched="k1", specificity="named_condition",
                          kind="constraint", text="what if k is huge?")
        asked_about_inputs = Question(t=20.0, matched=None,
                                      specificity="named_condition",
                                      kind="input", text="can t be zero?")
        ledger = ApplyLedger(
            problem_id="p1", session_id="s1", started_at="2026-09-06T06:00:00Z",
            withheld=(Withheld(key="k1", critical=True, asserts=(1,)),),
            questions=(landed, asked_about_inputs),
            reveals=(Reveal(t=10.0, text="k may be large.", keys=("k1",)),),
        )
        assert rescore(ledger).axes["A3"] == pytest.approx(1.0), (
            "an input question was charged against precision"
        )
