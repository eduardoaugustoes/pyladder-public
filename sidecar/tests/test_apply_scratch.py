"""What a real interview gives you that APPLY did not: run it and look.

Before this, the only feedback a session offered was a count of failing checks.
That teaches guessing at the tests -- flip a condition, watch the number -- which
is the opposite of the reasoning the session exists to train, and it is *less*
than a real interview gives: every modern coding interview lets you run your
code, print, and try your own inputs.

Two things close it, and neither reveals anything withheld:

* ``apply_run`` now returns whatever the submission printed. That text is the
  learner's own; echoing it back discloses nothing about the hidden asserts.
* ``apply_scratch`` evaluates one expression the learner typed against their own
  code, with the asserts REMOVED from the payload -- not merely withheld from
  the reply. A scratch call cannot pass or fail a check because no check runs.

Deliberately absent: which ordinals failed. That is a search signal a real
interviewer never provides, and it would let a session be hill-climbed without
understanding the problem.
"""

from __future__ import annotations

import pytest

from pyladder_sidecar.apply_question_judge import KeywordQuestionJudge
from pyladder_sidecar.exercise_db import ExerciseDB
from pyladder_sidecar.server import MAX_OUTPUT_CHARS, Server

PROBLEM = "sw-02-first-window-above"

SOLUTION = """def find_first_run(nums, k, t):
{noise}
    if k <= 0 or k > len(nums):
        return -1
    total = sum(nums[:k])
    if total >= k * t:
        return 0
    for i in range(k, len(nums)):
        total += nums[i] - nums[i - k]
        if total >= k * t:
            return i - k + 1
    return -1
"""


@pytest.fixture
def server(tmp_path):
    database = ExerciseDB(tmp_path / "scratch.sqlite3")
    database.migrate()
    yield Server(exercise_db=database, question_judge=KeywordQuestionJudge())
    database.close()


def source(noise: str = "") -> str:
    return SOLUTION.format(noise=noise)


def run(server, noise: str = "") -> dict:
    response = server.handle({"id": 1, "method": "apply_run", "params": {
        "session_id": "s1", "problem_id": PROBLEM, "source": source(noise), "t": 1.0,
    }})
    assert response["ok"], response.get("error")
    return response["result"]


def scratch(server, expression: str, noise: str = "") -> dict:
    response = server.handle({"id": 1, "method": "apply_scratch", "params": {
        "problem_id": PROBLEM, "source": source(noise), "expression": expression,
    }})
    assert response["ok"], response.get("error")
    return response["result"]


class DescribeSeeingWhatTheCodePrinted:
    def it_returns_the_printed_text(self, server):
        result = run(server, "    print('at the top')")
        assert "at the top" in result["output"]

    def it_returns_empty_when_nothing_was_printed(self, server):
        assert run(server)["output"] == ""

    def it_keeps_the_tail_when_the_output_is_enormous(self, server):
        """A runaway trace is diagnosed by where it GOT TO, not where it began.

        A head-clip would show the same first hundred iterations on every run of
        every loop, which is the least informative slice available.
        """
        result = run(server, "    [print('x' * 100) for _ in range(5000)]")
        assert len(result["output"]) <= MAX_OUTPUT_CHARS + 200
        assert "earlier characters not shown" in result["output"]

    def it_still_reports_the_checks(self, server):
        """Output is additive. It must not displace the verdict."""
        result = run(server, "    print('noisy')")
        assert len(result["results"]) == 5
        assert all(entry["passed"] for entry in result["results"])


class DescribeTryingYourOwnInput:
    def it_evaluates_an_expression_against_the_submission(self, server):
        assert scratch(server, "find_first_run([1, 12], 2, 6)")["value"] == "0"

    def it_reports_an_exception_as_a_result_not_a_failure(self, server):
        """Finding out that your function raises on some input IS the answer.

        A learner who tries an input they suspect and sees the traceback has
        learned the thing they were trying to learn; treating that as a broken
        call would hide it behind an apology.
        """
        result = scratch(server, "find_first_run(None, 2, 5)")
        assert result["error"], "the exception was swallowed"
        assert not result["unavailable"]

    def it_separates_an_unrunnable_expression_from_one_that_raised(self, server):
        """Different facts, different fields.

        "your expression is not valid Python" and "your code raised on that
        input" are not the same message, and collapsing them would tell a
        learner their code is broken when their typing is.
        """
        result = scratch(server, "find_first_run([1, 2")
        assert result["unavailable"]
        assert not result["error"]

    def it_returns_what_the_expression_printed(self, server):
        result = scratch(server, "find_first_run([1, 12], 2, 6)", "    print('inside')")
        assert "inside" in result["output"]

    def it_rejects_an_empty_expression(self, server):
        response = server.handle({"id": 1, "method": "apply_scratch", "params": {
            "problem_id": PROBLEM, "source": source(), "expression": "   ",
        }})
        assert not response["ok"]


class DescribeWhatScratchStillWithholds:
    def it_runs_no_hidden_check_at_all(self, server):
        """The asserts are removed from the payload, not filtered from the reply.

        A path that ran them and hid the outcome could still leak through timing
        or through an error raised inside a check. This one has nothing to hide
        because nothing ran.
        """
        result = scratch(server, "find_first_run([1, 12], 2, 6)")
        assert set(result) == {"value", "error", "unavailable", "output"}
        assert "results" not in result
        assert "passed" not in result

    def it_says_nothing_about_correctness(self, server):
        """A right answer and a wrong one come back in the same shape.

        If a scratch call graded, a learner could binary-search the hidden
        checks with inputs instead of reasoning about the problem.
        """
        right = scratch(server, "find_first_run([1, 12], 2, 6)")
        wrong = scratch(server, "find_first_run([1, 12], 2, 999)")
        assert set(right) == set(wrong)
        assert right["value"] and wrong["value"]

    def it_is_not_recorded_as_a_run(self, server):
        """Exploration must not read as churn.

        A5's recovery window and the thrash measure both count runs. Scoring
        scratch calls as runs would put a penalty on the exact behaviour this
        feature exists to encourage.
        """
        run(server)
        for _ in range(5):
            scratch(server, "find_first_run([1, 12], 2, 6)")
        stored = server._apply_runs.get("s1", [])
        assert len(stored) == 1, "a scratch call was recorded as a run"
