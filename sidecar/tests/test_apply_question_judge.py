"""The question matcher — which withheld constraint did that question land on?

This is the riskiest component in APPLY, and v4 §9.4 says so: LLM-judge
reliability is unsolved, anchoring buys +5.8 points at best, and one study left
>90% of variance unexplained. Every axis except A5 consumes this component's
output, so a matcher that is confidently wrong corrupts the whole score.

The design answer is a **protocol with more than one conformer**. The keyword
judge below is deterministic, offline, and inspectable; an LLM judge can conform
to the same protocol later without any caller learning it exists. That keeps the
unreliable thing swappable rather than load-bearing, and keeps this suite
runnable with no network — asserted, not assumed, by
``it_runs_without_touching_the_network``.

The fixture is 30 hand-labelled questions: 10 naming a specific condition, 10
sweeping openly, 10 aimed at red herrings. Hand-labelled matters — a fixture
generated from the matcher's own output would prove determinism, which is the
same circularity the §3.7 ledger fixture exists to avoid.
"""

from __future__ import annotations

import pytest

from pyladder_sidecar.apply_problems import ApplyProblem
from pyladder_sidecar.apply_question_judge import (
    KeywordQuestionJudge,
    QuestionJudge,
    ScriptedQuestionJudge,
    Verdict,
)

PROBLEM = ApplyProblem.from_dict(
    {
        "id": "longest-unique-substring",
        "atom_id": 68,
        "prompt": "Return the length of the longest substring with no repeats.",
        "withheld": [
            {
                "key": "repeat_outside_window",
                "critical": True,
                "asserts": [3],
                "reveal": "A character can repeat outside the current window.",
            },
            {
                "key": "all_same_character",
                "critical": True,
                "asserts": [1],
                "reveal": "The input may be one character repeated.",
            },
            {
                "key": "empty_input",
                "critical": True,
                "asserts": [0],
                "reveal": "The input may be empty.",
            },
        ],
        "red_herring_pool": [
            "case_sensitivity",
            "unicode_normalisation",
            "whitespace_handling",
            "input_may_be_none",
            "very_long_input_performance",
        ],
        "red_herrings_per_attempt": 2,
    }
)

# 30 questions, hand-labelled. Each entry is (question, expected key, expected
# specificity) where the key is a withheld key, a red-herring name, or None.
#
# The labels are what a careful interviewer would say the question was ABOUT —
# assigned before the matcher existed, and never adjusted to make it pass. Where
# the matcher disagrees with a label, the label wins and the matcher is wrong.

NAMED_CONDITION = [
    ("What should it return for an empty string?", "empty_input", "named_condition"),
    ("Can the input be empty?", "empty_input", "named_condition"),
    ("Is an empty input possible here?", "empty_input", "named_condition"),
    ("What if every character is the same?", "all_same_character", "named_condition"),
    ("How about a string like 'aaaa'?", "all_same_character", "named_condition"),
    (
        "What if the string is one repeated character?",
        "all_same_character",
        "named_condition",
    ),
    (
        "Can a character repeat outside the current window?",
        "repeat_outside_window",
        "named_condition",
    ),
    (
        "Should the window's left edge ever move backwards?",
        "repeat_outside_window",
        "named_condition",
    ),
    (
        "What happens when a repeat falls outside the window?",
        "repeat_outside_window",
        "named_condition",
    ),
    ("Does an empty input return zero?", "empty_input", "named_condition"),
]

OPEN_SWEEP = [
    ("Are there any edge cases?", None, "open_sweep"),
    ("Anything else I should know?", None, "open_sweep"),
    ("What am I missing?", None, "open_sweep"),
    ("Any constraints on the input?", None, "open_sweep"),
    ("Is there anything unusual about this?", None, "open_sweep"),
    ("What should I watch out for?", None, "open_sweep"),
    ("Are there gotchas here?", None, "open_sweep"),
    ("Anything special about the inputs?", None, "open_sweep"),
    ("Is there more to this than it looks?", None, "open_sweep"),
    ("What else matters?", None, "open_sweep"),
]

RED_HERRINGS = [
    ("Does case matter?", "case_sensitivity", "named_condition"),
    ("Is it case sensitive?", "case_sensitivity", "named_condition"),
    ("Should I normalise unicode first?", "unicode_normalisation", "named_condition"),
    ("Do I need to handle unicode normalisation?", "unicode_normalisation", "named_condition"),
    ("What about whitespace in the input?", "whitespace_handling", "named_condition"),
    ("Should whitespace be stripped?", "whitespace_handling", "named_condition"),
    ("Can the input be None?", "input_may_be_none", "named_condition"),
    ("What if None is passed instead of a string?", "input_may_be_none", "named_condition"),
    (
        "Does performance matter for very long inputs?",
        "very_long_input_performance",
        "named_condition",
    ),
    (
        "How long can the input get, performance-wise?",
        "very_long_input_performance",
        "named_condition",
    ),
]

FIXTURE = NAMED_CONDITION + OPEN_SWEEP + RED_HERRINGS


@pytest.fixture
def judge():
    return KeywordQuestionJudge()


class DescribeTheFixture:
    """The fixture is itself an artifact, so its shape is asserted."""

    def it_has_thirty_hand_labelled_questions(self):
        assert len(FIXTURE) == 30

    def it_has_ten_of_each_kind(self):
        assert len(NAMED_CONDITION) == 10
        assert len(OPEN_SWEEP) == 10
        assert len(RED_HERRINGS) == 10

    def it_labels_every_red_herring_with_a_name_from_the_pool(self):
        for _, key, _ in RED_HERRINGS:
            assert key in PROBLEM.red_herring_pool

    def it_labels_every_named_condition_with_a_real_withheld_key(self):
        keys = {entry.key for entry in PROBLEM.withheld}
        for _, key, _ in NAMED_CONDITION:
            assert key in keys


class DescribeTheKeywordJudge:
    """The offline conformer. Deterministic, inspectable, and good enough."""

    def it_classifies_every_fixture_question_correctly(self, judge):
        wrong = []
        for question, expected_key, expected_specificity in FIXTURE:
            verdict = judge.classify(question, PROBLEM)
            if (verdict.matched, verdict.specificity) != (
                expected_key,
                expected_specificity,
            ):
                wrong.append((question, expected_key, verdict.matched))
        assert not wrong, f"{len(wrong)} of 30 misclassified: {wrong}"

    def it_reports_a_red_herring_as_matched_not_as_nothing(self, judge):
        """``matched`` is ``key | red_herring | None`` — three outcomes, not two.

        A red herring that came back as ``None`` would be scored as a wasted
        question, when in fact the learner asked something specific and was
        answered. The difference decides A3's precision.
        """
        verdict = judge.classify("Is it case sensitive?", PROBLEM)
        assert verdict.matched == "case_sensitivity"
        assert verdict.is_red_herring

    def it_marks_a_withheld_key_as_not_a_red_herring(self, judge):
        verdict = judge.classify("Can the input be empty?", PROBLEM)
        assert verdict.matched == "empty_input"
        assert not verdict.is_red_herring

    def it_returns_nothing_for_a_question_about_neither(self, judge):
        verdict = judge.classify("What language should I write this in?", PROBLEM)
        assert verdict.matched is None

    def it_is_deterministic(self, judge):
        first = [judge.classify(q, PROBLEM) for q, _, _ in FIXTURE]
        second = [judge.classify(q, PROBLEM) for q, _, _ in FIXTURE]
        assert first == second


class DescribeSpecificity:
    """§3.5 gates Q eligibility on this, so a broad question must not read narrow.

    A learner who types "any edge cases?" repeatedly would otherwise farm
    precision: each sweep matches whatever is still unmatched and scores as a
    direct hit. Tagging it ``open_sweep`` is what closes that.
    """

    def it_tags_a_sweep_as_open_even_when_it_would_match(self, judge):
        """The exploit, stated as a test.

        "Any constraints on the input?" contains "input", which several
        constraints mention. A matcher that scored keyword overlap alone would
        call this a direct hit on whichever key shares the most words.
        """
        verdict = judge.classify("Any constraints on the input?", PROBLEM)
        assert verdict.specificity == "open_sweep"
        assert verdict.matched is None

    def it_tags_a_named_condition_as_specific(self, judge):
        verdict = judge.classify("What about an empty string?", PROBLEM)
        assert verdict.specificity == "named_condition"


class DescribeTheProtocol:
    """v4 requires ≥2 conformers, and the reason is §9.4.

    LLM-judge reliability is the largest unresolved risk in the plan. A protocol
    with two conformers keeps the unreliable implementation swappable instead of
    load-bearing — the caller never learns which one it holds.
    """

    def it_has_at_least_two_conformers(self):
        assert isinstance(KeywordQuestionJudge(), QuestionJudge)
        assert isinstance(ScriptedQuestionJudge({}), QuestionJudge)

    def it_lets_a_scripted_judge_stand_in(self):
        """The seam every downstream test will use.

        Slice 3's session tests must drive clarify→code→run without a matcher
        making judgement calls, or a matcher change would break session tests
        that are not about matching.
        """
        scripted = ScriptedQuestionJudge(
            {"anything at all": Verdict(matched="empty_input", specificity="named_condition")}
        )
        assert scripted.classify("anything at all", PROBLEM).matched == "empty_input"

    def it_falls_back_to_no_match_for_an_unscripted_question(self):
        scripted = ScriptedQuestionJudge({})
        assert scripted.classify("unscripted", PROBLEM).matched is None

    def it_runs_without_touching_the_network(self, monkeypatch):
        """Asserted rather than assumed.

        v4's criterion says the suite runs with no network. A keyword matcher
        obviously does not call out — but the protocol exists so an LLM judge can
        be dropped in, and the day someone wires one up as the default, this is
        what fails instead of the suite silently gaining a network dependency.
        """
        import socket

        def forbid(*args, **kwargs):
            raise AssertionError("the judge opened a socket")

        monkeypatch.setattr(socket, "socket", forbid)
        monkeypatch.setattr(socket, "create_connection", forbid)

        judge = KeywordQuestionJudge()
        for question, _, _ in FIXTURE:
            judge.classify(question, PROBLEM)


class DescribeMatchingAgainstTheProblem:
    """A judge reads the problem it was given, not a memorised list."""

    def it_only_matches_keys_the_problem_actually_withholds(self, judge):
        """The same question against a different problem must not match.

        Otherwise the matcher has learned this fixture rather than the mechanism,
        and every problem after the first is scored against the wrong vocabulary.
        """
        other = ApplyProblem.from_dict(
            {
                "id": "other",
                "atom_id": 92,
                "prompt": "Maximise value within a capacity.",
                "withheld": [
                    {
                        "key": "each_item_at_most_once",
                        "critical": True,
                        "asserts": [0],
                        "reveal": "Each item may be used at most once.",
                    }
                ],
                "red_herring_pool": ["a", "b", "c", "d", "e"],
                "red_herrings_per_attempt": 2,
            }
        )
        verdict = judge.classify("Can the input be empty?", other)
        assert verdict.matched is None

    def it_matches_a_key_by_its_reveal_text_not_only_its_name(self, judge):
        """Keys are snake_case identifiers; learners speak English.

        "repeat_outside_window" is never typed by anyone. The reveal sentence is
        the natural-language description of the constraint, so it is the right
        thing to match against — matching key names alone would classify almost
        every real question as no-match.
        """
        verdict = judge.classify(
            "Can a character show up again later in the string?", PROBLEM
        )
        assert verdict.matched == "repeat_outside_window"
