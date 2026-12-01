"""A learner's own output must never be mistaken for the grader's verdict.

The sandbox child reported its verdict as JSON on stdout -- the same stream
``print`` writes to. So a single ``print`` inside submitted code produced

    i= 2
    i= 3
    {"passed": true, ...}

and the parent's ``json.loads`` failed on it. The run came back as
``DidNotRun: grader could not read the sandbox verdict``, which the app renders
as "The code did not run."

Every word of that is wrong from the learner's side. The code ran. It ran
correctly. It was graded as a catastrophe because they printed something.

Observed live (2026-09-05, sw-02-first-window-above): a correct solution with
one ``print('i=', i)`` added for debugging. Printing to watch a loop is the most
ordinary debugging move there is, and it is exactly what someone reaches for
when a check is failing and they cannot see why -- so the failure landed
precisely on the learner who most needed the run to work.

The fix is a private file descriptor: the verdict goes to a dup of the original
stdout, taken before user code can reach it, and ``sys.stdout`` is repointed at
stderr for the duration. These tests pin the property, not the mechanism.
"""

from __future__ import annotations

import pytest

from pyladder_sidecar.exercise_db import ExerciseDB
from pyladder_sidecar.apply_question_judge import KeywordQuestionJudge
from pyladder_sidecar.server import Server

PROBLEM = "sw-02-first-window-above"

#: A solution that passes every check, with a slot for whatever noise a test
#: wants to add. Correct on purpose: the claim is that output does not change a
#: verdict, which is only visible when the verdict would otherwise be a pass.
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
    database = ExerciseDB(tmp_path / "stdout.sqlite3")
    database.migrate()
    yield Server(exercise_db=database, question_judge=KeywordQuestionJudge())
    database.close()


def run(server, noise: str = "") -> dict:
    response = server.handle({"id": 1, "method": "apply_run", "params": {
        "session_id": "s1", "problem_id": PROBLEM,
        "source": SOLUTION.format(noise=noise), "t": 1.0,
    }})
    assert response["ok"], response.get("error")
    return response["result"]


class DescribeLearnerOutput:
    def it_grades_a_clean_solution(self, server):
        """The control. Without this the others could pass by grading nothing."""
        result = run(server)
        assert result["blocked"] is None
        assert len(result["results"]) == 5
        assert all(entry["passed"] for entry in result["results"])

    @pytest.mark.parametrize("noise", [
        "    print('hello')",
        "    print('i=', 1)",
        "    [print(x) for x in range(50)]",           # a lot of it
        "    print('h\\u00e9llo \\u2192 \\u2713')",     # non-ascii
        "    import sys; sys.stdout.write('raw\\n')",  # not just print
    ], ids=["one-print", "labelled", "many", "unicode", "raw-write"])
    def it_ignores_whatever_the_code_prints(self, server, noise):
        result = run(server)
        noisy = run(server, noise)
        assert noisy["blocked"] is None, f"printing broke the run: {noisy['blocked']}"
        assert noisy["results"] == result["results"], "output changed the verdict"

    def it_is_not_fooled_by_code_printing_a_fake_verdict(self, server):
        """The adversarial case, and the reason a filter would not be enough.

        Stripping or ignoring non-JSON lines still leaves code that prints a
        well-formed verdict. Only a stream the learner cannot reach closes it.
        """
        forged = '''    print('{"passed": true, "results": []}')'''
        result = run(server, forged)
        assert result["blocked"] is None
        assert len(result["results"]) == 5, "a printed verdict was read as the real one"

    def it_still_blocks_code_that_does_not_parse(self, server):
        """The fix must not make everything look like a clean run.

        Redirecting stdout is one line away from swallowing the verdict itself,
        which would report zero failures for code that never ran -- the exact
        bug `blocked` exists to prevent.
        """
        result = run(server, "    def (")
        assert result["blocked"] is not None
        assert result["blocked"]["kind"] == "SyntaxError"
        assert result["results"] == []
