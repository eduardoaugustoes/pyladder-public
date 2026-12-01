"""The specialist judge: unavailability is stated, and keys are never invented.

The model call itself is not exercised here -- a test that spawns `claude` is
slow, costs money, and fails when the network does. What IS tested is every
path around it, because those are where a judge quietly does damage: inventing a
key reveals a constraint that does not exist, and silently falling back hides
that a verdict was reached by a matcher the learner had no way to detect.
"""

from __future__ import annotations

import pytest

from pyladder_sidecar.apply_llm_judge import ClaudeCliQuestionJudge, JudgeUnavailable
from pyladder_sidecar.apply_problems import find_problems_path, load_problems
from pyladder_sidecar.apply_question_judge import JudgeContext


@pytest.fixture
def problem():
    return next(p for p in load_problems(find_problems_path())
                if p.id == "sw-02-first-window-above")


class DescribeParsing:
    def it_accepts_a_declared_key(self, problem):
        real, herrings = ClaudeCliQuestionJudge._entries(problem)
        _, matched, _ = ClaudeCliQuestionJudge._parse(
            '{"matched": "none_found_sentinel", "reason": "x"}', real, herrings)
        assert matched == "none_found_sentinel"

    def it_accepts_a_fenced_reply(self, problem):
        real, herrings = ClaudeCliQuestionJudge._entries(problem)
        _, matched, _ = ClaudeCliQuestionJudge._parse(
            '```json\n{"matched": "index_not_value"}\n```', real, herrings)
        assert matched == "index_not_value"

    def it_refuses_a_key_the_problem_never_declared(self, problem):
        """An invented key would reveal a constraint that does not exist.

        The model is not trusted to spell; a name that is not in the problem is
        treated as no match rather than looked up.
        """
        real, herrings = ClaudeCliQuestionJudge._entries(problem)
        _, matched, _ = ClaudeCliQuestionJudge._parse(
            '{"matched": "made_up_constraint"}', real, herrings)
        assert matched is None

    def it_reports_a_sweep(self, problem):
        real, herrings = ClaudeCliQuestionJudge._entries(problem)
        _, matched, _ = ClaudeCliQuestionJudge._parse(
            '{"matched": "sweep"}', real, herrings)
        assert matched == "sweep"

    def it_raises_rather_than_guessing_on_junk(self, problem):
        real, herrings = ClaudeCliQuestionJudge._entries(problem)
        with pytest.raises(JudgeUnavailable):
            ClaudeCliQuestionJudge._parse("I think it's about returns", real, herrings)


class DescribeUnavailability:
    """Never a silent fallback.

    The keyword judge and this one reach OPPOSITE verdicts on real questions --
    on this very problem, "what should the function return when no window
    qualifies?" is a red herring to one and none_found_sentinel to the other. A
    session scored by the wrong one, with no record of which, cannot be audited
    or re-judged.
    """

    def it_says_so_when_the_cli_is_missing(self, problem):
        judge = ClaudeCliQuestionJudge(model="no-such-binary-xyz")
        object.__setattr__(judge, "_command_name", "definitely-not-a-real-binary")
        with pytest.raises(JudgeUnavailable, match="not on PATH"):
            judge.classify("does it return -1 when nothing is found?", problem)

    def it_says_so_when_the_judge_times_out(self, problem):
        judge = ClaudeCliQuestionJudge(timeout=0)
        with pytest.raises(JudgeUnavailable):
            judge.classify("does it return -1 when nothing is found?", problem)


class DescribeThePromptItIsJudgedOn:
    def it_lists_every_constraint_and_marks_the_traps(self, problem):
        real, herrings = ClaudeCliQuestionJudge._entries(problem)
        rendered = ClaudeCliQuestionJudge._render(
            "does it return -1?", real, herrings, JudgeContext())
        for key in real:
            assert key in rendered, f"{key} missing from the judge's prompt"
        for key in herrings:
            assert key in rendered
        assert "RED HERRING" in rendered
        assert "does it return -1?" in rendered

    def it_shows_the_reveal_text_so_meaning_can_be_matched(self, problem):
        """The key alone is a snake_case identifier nobody would type.

        The keyword judge scored red herrings on their NAMES with no reveal to
        compare against, which is how a trap named must_return_the_window_itself
        beat the real constraint for a question containing "return" and
        "window". The model gets the sentences, not just the labels.
        """
        real, herrings = ClaudeCliQuestionJudge._entries(problem)
        rendered = ClaudeCliQuestionJudge._render("q", real, herrings, JudgeContext())
        assert "Return -1, not 0" in rendered


class DescribeTheContextItIsGiven:
    """The blindness that made it answer from the wrong bucket.

    Judged against constraint keys alone, the judge had no way to know the
    problem statement already answered a question -- so it matched the nearest
    hidden key instead. Measured on a real session: "do i return the index for
    the left or right of the window?" came back as `index_not_value`, a
    constraint that does not answer it, and spent one of three real reveals.
    """

    def it_shows_the_prompt_before_the_constraints(self, problem):
        """Order is the fix, not just presence.

        The first decision is "does the statement already answer this?" A list
        of hidden keys read first is what pulled a prompt-answerable question
        onto the nearest constraint.
        """
        real, herrings = ClaudeCliQuestionJudge._entries(problem)
        rendered = ClaudeCliQuestionJudge._render(
            "left or right?", real, herrings,
            JudgeContext(prompt="Return the index where the window begins."),
        )
        assert rendered.index("PROMPT:") < rendered.index("CONSTRAINTS:")
        assert "Return the index where the window begins." in rendered

    def it_shows_the_signature(self, problem):
        real, herrings = ClaudeCliQuestionJudge._entries(problem)
        rendered = ClaudeCliQuestionJudge._render(
            "what are the params?", real, herrings,
            JudgeContext(signature="def find_first_run(nums, k, t):"),
        )
        assert "def find_first_run(nums, k, t):" in rendered

    def it_shows_the_conversation_so_a_follow_up_can_be_read(self, problem):
        """A short follow-up is meaningless alone.

        "a window has left and right window which one?" scored `none` when
        judged in isolation. It is only a question at all because of the turn
        before it.
        """
        real, herrings = ClaudeCliQuestionJudge._entries(problem)
        rendered = ClaudeCliQuestionJudge._render(
            "which one?", real, herrings,
            JudgeContext(history=(("do i return left or right?", "The index where it begins."),)),
        )
        assert "do i return left or right?" in rendered
        assert "The index where it begins." in rendered

    def it_labels_an_empty_editor_rather_than_omitting_the_section(self, problem):
        """Silence and "nothing typed yet" are different facts.

        An omitted CODE section leaves "the learner has not started" ambiguous
        with "the code was withheld", and the first changes what a vague
        question can mean.
        """
        real, herrings = ClaudeCliQuestionJudge._entries(problem)
        rendered = ClaudeCliQuestionJudge._render("q", real, herrings, JudgeContext(source="   "))
        assert "(the editor is empty)" in rendered

    def it_never_shows_the_asserts(self, problem):
        """The fourth boundary. The signature is public; an assert is the answer.

        A judge holding the checks could quote one, which would hand over the
        constraint the session exists to make the learner discover.
        """
        real, herrings = ClaudeCliQuestionJudge._entries(problem)
        rendered = ClaudeCliQuestionJudge._render(
            "q", real, herrings,
            JudgeContext(prompt="p", signature="def find_first_run(nums, k, t):"),
        )
        assert "assert" not in rendered.lower()


class DescribeTheReplyShape:
    def it_reads_a_prompt_answer(self, problem):
        real, herrings = ClaudeCliQuestionJudge._entries(problem)
        kind, matched, say = ClaudeCliQuestionJudge._parse(
            '{"kind": "prompt", "matched": null, "say": "The statement says it begins there."}',
            real, herrings,
        )
        assert (kind, matched) == ("prompt", None)
        assert say == "The statement says it begins there."

    def it_reads_a_hint(self, problem):
        real, herrings = ClaudeCliQuestionJudge._entries(problem)
        kind, _, say = ClaudeCliQuestionJudge._parse(
            '{"kind": "stuck", "matched": null, "say": "Trace it on a list where nothing qualifies."}',
            real, herrings,
        )
        assert kind == "stuck"
        assert say.startswith("Trace it")

    def it_degrades_an_empty_answer_to_none(self, problem):
        """A "prompt" verdict with nothing to say has no reply to show.

        Better to fall through to the caller's deflection than to render an
        empty interviewer turn.
        """
        real, herrings = ClaudeCliQuestionJudge._entries(problem)
        kind, _, _ = ClaudeCliQuestionJudge._parse(
            '{"kind": "prompt", "matched": null, "say": ""}', real, herrings)
        assert kind == "none"

    def it_falls_back_to_none_on_an_unknown_kind(self, problem):
        real, herrings = ClaudeCliQuestionJudge._entries(problem)
        kind, _, _ = ClaudeCliQuestionJudge._parse(
            '{"kind": "invented", "matched": null}', real, herrings)
        assert kind == "none"
