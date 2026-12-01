"""What the judge is allowed to see, and what it must never see.

The judge used to receive a question and a list of constraint keys. Nothing
else: not the problem statement printed above the editor, not the signature,
not the turn before, not the code being written. Every one of those is already
on the learner's screen, so withholding them protected nothing -- and their
absence is what made the judge answer from the wrong bucket.

Measured on a real session (sw-02-first-window-above, 2026-09-04):

* "do i return the index for the left or right of the window?" matched
  ``index_not_value`` -- a constraint that does not answer it -- and spent one
  of the problem's three real reveals.
* "a window has left and right window which one?", the rephrase, matched
  nothing. Alone it is barely a sentence; it is a question only because of the
  turn before it.

So these tests assert the *inputs*, not the verdicts. A model's answer is not
reproducible in a suite; what it was shown is, and that is the part that was
broken.
"""

from __future__ import annotations

import pytest

from pyladder_sidecar.apply_question_judge import JudgeContext, Verdict
from pyladder_sidecar.exercise_db import ExerciseDB
from pyladder_sidecar.server import Server

PROBLEM = "longest-unique-substring"


class RecordingJudge:
    """Answers nothing, keeps everything it was handed."""

    def __init__(self) -> None:
        self.seen: list[tuple[str, JudgeContext | None]] = []

    def classify(self, question, problem, context=None) -> Verdict:
        self.seen.append((question, context))
        return Verdict(matched=None, specificity="named_condition", judge="recording")

    @property
    def last(self) -> JudgeContext:
        assert self.seen, "the judge was never called"
        context = self.seen[-1][1]
        assert context is not None, "the server passed no context at all"
        return context


@pytest.fixture
def judge():
    return RecordingJudge()


@pytest.fixture
def server(tmp_path, judge):
    database = ExerciseDB(tmp_path / "judge-context.sqlite3")
    database.migrate()
    instance = Server(exercise_db=database, question_judge=judge)
    yield instance
    database.close()


def ask(server, question, source="", session_id="s1", t=10.0):
    response = server.handle({"id": 1, "method": "apply_ask", "params": {
        "session_id": session_id, "problem_id": PROBLEM,
        "question": question, "source": source, "t": t,
    }})
    assert response["ok"], response.get("error")
    return response["result"]


class DescribeWhatTheJudgeIsGiven:
    def it_gets_the_problem_statement(self, server, judge):
        ask(server, "left or right?")
        assert judge.last.prompt, "the judge saw no prompt"

    def it_gets_the_same_prompt_the_learner_sees(self, server, judge):
        """Symbol-substituted, not the raw template.

        The name is drawn per attempt from the atom's pool, so a judge holding
        the ``{name}`` template would be reading a different problem statement
        from the one on screen.
        """
        shown = server.handle({"id": 1, "method": "apply_problem",
                               "params": {"id": PROBLEM}})["result"]
        ask(server, "left or right?")
        assert judge.last.prompt == shown["prompt"]

    def it_gets_the_signature(self, server, judge):
        ask(server, "what does it take?")
        assert judge.last.signature.startswith("def ")
        assert "{name}" not in judge.last.signature, "the template was never bound"

    def it_gets_the_code_in_the_editor(self, server, judge):
        ask(server, "which one?", source="def f(s):\n    return 0")
        assert "return 0" in judge.last.source

    def it_gets_the_conversation_so_far(self, server, judge):
        """Oldest first, questions AND answers.

        A follow-up is read against what was actually said back, not merely
        against what was asked -- a rephrase happens precisely when the answer
        did not land.
        """
        ask(server, "do i return left or right?")
        ask(server, "which one?")
        assert len(judge.last.history) == 1, "the second ask saw no history"
        asked, answered = judge.last.history[0]
        assert asked == "do i return left or right?"
        assert answered, "the answer was dropped from the history"

    def it_starts_with_no_history_on_the_first_question(self, server, judge):
        ask(server, "first question")
        assert judge.last.history == ()

    def it_keeps_sessions_apart(self, server, judge):
        """History is per session, or one learner's transcript leaks into another's."""
        ask(server, "in session one", session_id="s1")
        ask(server, "in session two", session_id="s2")
        assert judge.last.history == ()


class DescribeWhatTheJudgeIsNeverGiven:
    def it_never_gets_the_asserts(self, server, judge):
        """The fourth boundary holds.

        The signature is public -- it is the first line of the prompt. An assert
        IS the constraint the learner is meant to discover, so a judge that
        could quote one could hand over the answer.
        """
        ask(server, "anything?", source="def f(s): return 0")
        context = judge.last
        blob = f"{context.prompt}\n{context.signature}\n{context.source}"
        assert "assert " not in blob
