"""A fair question answered with a deflection, in words that leaked the answer.

The learner asked *"is this array sorted?"* on a problem whose prompt says only
"All values are positive". They were told: **"That is not something this problem
constrains."**

Two defects in one sentence.

**It is not an answer.** The interviewer knows the problem. They know whether
the array arrives sorted, because they wrote the checks. "No, assume arbitrary
order" is a real answer; "that is not something this problem constrains" tells
the candidate to stop asking. Sortedness is not a strange thing to wonder about
here -- it is exactly what a sliding-window candidate should establish before
choosing an approach, and being brushed off teaches them to stop establishing
things.

**It leaked the bucket.** One canned sentence for all six red herrings meant the
reply's *form* announced "you hit a planted trap". §4 makes every reply the same
shape precisely so a learner cannot read the form instead of thinking; a
constant string defeats that from the inside, and a learner who noticed would
farm it -- ask anything, and a verbatim repeat means "no constraint here".

The fix is to let the judge answer. It already has the prompt and already knows
the key is a herring, so it can say what IS true about the input instead of
refusing. Real constraints deliberately do NOT work this way: their sentence is
authored, decides whether the session is solvable, and must not be paraphrased
differently on every run.
"""

from __future__ import annotations

import pytest

from dataclasses import replace

from pyladder_sidecar.apply_problems import ApplyProblem, Withheld, load_problems
from pyladder_sidecar.apply_question_judge import ScriptedQuestionJudge, Verdict
from pyladder_sidecar.exercise_db import ExerciseDB
from pyladder_sidecar.server import Server

PROBLEM_ID = "sw-05-count-sum-at-most"
SORTED_Q = "is this array sorted?"
EMPTY_Q = "what if the input is empty?"

REAL_REVEAL = "The input may be empty; the answer is then 0."
HERRING_ANSWER = "No, assume the values come in arbitrary order."


def problem() -> ApplyProblem:
    """The authored problem, with only its withheld set narrowed.

    Built by ``replace`` off the real one rather than from scratch: a fixture
    problem needs an ``atom_id`` that resolves in the atom database, and
    inventing one made every test in this file fail on ``unknown_atom`` rather
    than on anything it was written to check.
    """
    real = next(p for p in load_problems() if p.id == PROBLEM_ID)
    return replace(
        real,
        withheld=(Withheld(key="empty_input", critical=False,
                           reveal=REAL_REVEAL, asserts=(1,)),),
    )


@pytest.fixture
def server(tmp_path):
    database = ExerciseDB(tmp_path / "herring.sqlite3")
    database.migrate()
    judge = ScriptedQuestionJudge({
        SORTED_Q: Verdict(matched="input_is_pre_sorted", specificity="named_condition",
                          is_red_herring=True, kind="constraint", answer=HERRING_ANSWER),
        EMPTY_Q: Verdict(matched="empty_input", specificity="named_condition",
                         kind="constraint"),
    })
    instance = Server(exercise_db=database, question_judge=judge)
    # A fixture problem rather than the authored one: these tests are about how
    # an answer is routed, and pinning them to a real problem's herring pool
    # would make them fail the day that problem is re-authored.
    instance.apply_problems = [problem()]
    yield instance
    database.close()


def ask(server, question):
    response = server.handle({"id": 1, "method": "apply_ask", "params": {
        "session_id": "s1", "problem_id": PROBLEM_ID, "question": question, "t": 10.0,
    }})
    assert response["ok"], response.get("error")
    return response["result"]


class DescribeAnsweringARedHerring:
    def it_says_what_is_true_instead_of_refusing_to_say(self, server):
        """The defect, stated as the behaviour that replaces it."""
        assert ask(server, SORTED_Q)["text"] == HERRING_ANSWER

    def it_does_not_deflect(self, server):
        """Pinned as a phrase, because the phrase is what shipped.

        A future judge is free to word the answer any way it likes; it is not
        free to go back to telling the candidate their question was out of
        scope.
        """
        text = ask(server, SORTED_Q)["text"].lower()
        for deflection in ("not something this problem constrains",
                           "does not matter", "is not relevant"):
            assert deflection not in text, f"the reply deflects: {text!r}"

    def it_still_spends_no_constraint(self, server):
        """Answering a trap must not turn it into a reveal.

        The whole point of a herring is that it costs a question and yields no
        withheld fact. A reply with content is not the same as a reply that
        disclosed something.
        """
        assert ask(server, SORTED_Q)["revealed_keys"] == []

    def it_falls_back_to_a_plain_answer_when_the_judge_supplies_none(self, server):
        """The model omits ``say`` sometimes; the fallback must not deflect.

        This is where the bad sentence would come back, and it would come back
        only on the runs where the model happened to be terse -- an
        intermittent regression nobody would reproduce on purpose.
        """
        server.question_judge = ScriptedQuestionJudge({
            SORTED_Q: Verdict(matched="input_is_pre_sorted",
                              specificity="named_condition", is_red_herring=True,
                              kind="constraint"),
        })
        text = ask(server, SORTED_Q)["text"]
        assert "not something this problem constrains" not in text
        assert text.strip()


class DescribeWhatARealConstraintStillDoes:
    def it_uses_the_authored_sentence_not_the_judges(self, server):
        """The asymmetry is deliberate and is the part most likely to be lost.

        A herring's answer can be improvised because nothing depends on its
        exact words. A withheld constraint's reveal decides whether the session
        is solvable, so it is authored once and must arrive verbatim -- a model
        paraphrasing it would quietly change what the problem requires from run
        to run.
        """
        answer = ask(server, EMPTY_Q)
        assert answer["text"] == REAL_REVEAL
        assert answer["revealed_keys"] == ["empty_input"]

    def it_ignores_a_judge_that_tries_to_reword_a_real_constraint(self, server):
        server.question_judge = ScriptedQuestionJudge({
            EMPTY_Q: Verdict(matched="empty_input", specificity="named_condition",
                             kind="constraint", answer="Sure, empty is fine I guess."),
        })
        assert ask(server, EMPTY_Q)["text"] == REAL_REVEAL


class DescribeWhatTheReplyMustNotLeak:
    def it_does_not_answer_every_trap_with_the_same_words(self, server):
        """The leak, tested directly.

        A constant string across all herrings lets a learner identify a trap by
        recognising the sentence -- and then mine the matcher rather than think
        about the problem, which is what §4's uniform reply shape exists to
        prevent.
        """
        server.question_judge = ScriptedQuestionJudge({
            "a": Verdict(matched="input_is_pre_sorted", specificity="named_condition",
                         is_red_herring=True, kind="constraint",
                         answer="No, assume arbitrary order."),
            "b": Verdict(matched="input_may_be_none", specificity="named_condition",
                         is_red_herring=True, kind="constraint",
                         answer="No, nums is always a list."),
        })
        assert ask(server, "a")["text"] != ask(server, "b")["text"]

    def it_keeps_the_reply_shape_identical_to_a_real_reveal(self, server):
        """Same keys on both branches, still.

        Content now varies by design; *form* must not, or the fix trades a
        recognisable sentence for a recognisable shape.
        """
        assert set(ask(server, SORTED_Q)) == set(ask(server, EMPTY_Q))
