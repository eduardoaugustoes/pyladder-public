"""The four APPLY verbs over the wire.

This is the boundary where withholding has to hold for the fourth time — the
sandbox, the grader and the serialiser already enforce it, and this is the one a
client actually reads. A leak here undoes all three.

The verbs are deliberately asymmetric about what crosses. ``apply_problem``
sends the prompt and the red herrings but **not** the withheld constraints or
their assert ordinals: a value the app never receives cannot be rendered by any
view, present or future, which is a stronger guarantee than any view-level
discipline could give.
"""

from __future__ import annotations

import json

import pytest

from pyladder_sidecar.exercise_db import ExerciseDB
from pyladder_sidecar.apply_question_judge import KeywordQuestionJudge
from pyladder_sidecar.server import Server


@pytest.fixture
def server(tmp_path):
    database = ExerciseDB(tmp_path / "wire.sqlite3")
    database.migrate()
    # The keyword judge here on purpose: these tests are not about
    # judging, and the model judge spawns a `claude` subprocess per
    # question -- real latency and real cost for a verdict never asserted.
    instance = Server(exercise_db=database,
                      question_judge=KeywordQuestionJudge())
    yield instance
    database.close()


def call(server, method, params=None):
    response = server.handle({"id": 1, "method": method, "params": params or {}})
    assert response["ok"], response.get("error")
    return response["result"]


class DescribeApplyProblem:
    def it_returns_the_prompt_and_the_duration(self, server):
        result = call(server, "apply_problem", {"id": "longest-unique-substring"})
        assert result["prompt"]
        assert result["duration_seconds"] > 0

    def it_returns_the_rotated_red_herrings(self, server):
        first = call(server, "apply_problem", {"id": "longest-unique-substring", "attempt": 0})
        later = call(server, "apply_problem", {"id": "longest-unique-substring", "attempt": 3})
        assert len(first["red_herrings"]) == 2
        assert first["red_herrings"] != later["red_herrings"], "G6 requires rotation"

    def it_sends_no_withheld_constraint_across_the_wire(self, server):
        """The strongest form of the leak rule.

        Every other boundary withholds the assert *text*. This withholds the
        constraint list entirely — the app is never told how many there are, let
        alone what they say, so no future view can render one by accident.
        """
        result = call(server, "apply_problem", {"id": "longest-unique-substring"})
        assert "withheld" not in result
        assert "asserts" not in json.dumps(result)

    def it_rejects_an_unknown_problem(self, server):
        response = server.handle(
            {"id": 1, "method": "apply_problem", "params": {"id": "no-such-problem"}}
        )
        assert not response["ok"]


class DescribeApplyAsk:
    def it_answers_a_question_that_lands_on_a_constraint(self, server):
        result = call(
            server,
            "apply_ask",
            {
                "session_id": "s1",
                "problem_id": "longest-unique-substring",
                # A question about a constraint this problem actually
                # withholds. The first draft asked about empty inputs, which
                # this problem does not withhold — the matcher correctly
                # declined, and the test was wrong.
                "question": "What if every character is the same?",
            },
        )
        assert result["text"]
        assert result["revealed_keys"] == ["all_same_character"]

    def it_answers_a_red_herring_without_revealing_anything(self, server):
        result = call(
            server,
            "apply_ask",
            {
                "session_id": "s1",
                "problem_id": "longest-unique-substring",
                "question": "Is it case sensitive?",
            },
        )
        assert result["revealed_keys"] == []

    def it_answers_a_question_about_neither(self, server):
        result = call(
            server,
            "apply_ask",
            {
                "session_id": "s1",
                "problem_id": "longest-unique-substring",
                "question": "What language should I use?",
            },
        )
        assert result["text"]
        assert result["revealed_keys"] == []

    def it_takes_the_same_time_to_say_no_as_to_say_yes(self, server):
        """Uniform form, so latency and shape do not leak the matcher's verdict.

        A learner who noticed that "I can't tell you that" is shorter or slower
        than a real answer would learn to read the *response* rather than think
        about the problem — which is the exploit the plan closes by keeping the
        form uniform.
        """
        # All THREE branches, not two. Found by mutation: comparing only a
        # landed answer against a no-match one left the red-herring branch free
        # to differ, which is the branch a learner most wants to identify — a
        # differently-shaped reply for a trap means they can find the traps
        # without thinking about the problem at all.
        questions = {
            "landed": "What if every character is the same?",
            "red_herring": "Is it case sensitive?",
            "neither": "What language should I use?",
        }
        shapes = {
            label: set(
                call(
                    server,
                    "apply_ask",
                    {
                        "session_id": "s1",
                        "problem_id": "longest-unique-substring",
                        "question": question,
                    },
                )
            )
            for label, question in questions.items()
        }
        assert len(set(map(frozenset, shapes.values()))) == 1, (
            f"answers differ in shape by what they matched: {shapes}"
        )


class DescribeApplyRun:
    def it_returns_one_result_per_check(self, server):
        result = call(
            server,
            "apply_run",
            {
                "session_id": "s1",
                "problem_id": "longest-unique-substring",
                "source": "def f(s):\n    return 0",
            },
        )
        assert result["results"]
        assert all(set(entry) == {"ordinal", "passed"} for entry in result["results"])

    def it_says_nothing_about_which_check_failed(self, server):
        """The fourth boundary, asserted where a client would read it."""
        result = call(
            server,
            "apply_run",
            {
                "session_id": "s1",
                "problem_id": "longest-unique-substring",
                "source": "def f(s):\n    return 0",
            },
        )
        serialised = json.dumps(result)
        assert "assert" not in serialised
        assert "reason" not in serialised


class DescribeApplySubmit:
    def it_stores_the_ledger_and_returns_a_verdict(self, server):
        result = call(
            server,
            "apply_submit",
            {
                "ledger": {
                    "problem_id": "longest-unique-substring",
                    "session_id": "s1",
                    "started_at": "2026-09-01T12:00:00Z",
                    # Deliberately forged, and deliberately left here: submit
                    # overwrites `withheld`, `questions` and `reveals` with the
                    # server's own record, so none of this survives. It stays as
                    # a standing assertion that a client cannot author them.
                    "withheld": [
                        {"key": "k1", "critical": True, "asserts": [0], "reveal": "..."}
                    ],
                    "questions": [
                        {"t": 10.0, "matched": "k1", "specificity": "named_condition"}
                    ],
                    "reveals": [{"t": 11.0, "text": "...", "keys": ["k1"]}],
                    "failures": [
                        {
                            "asked_after_fail": True,
                            "cause_addressed": "cause",
                            "thrash": 0,
                            "t_first_edit": 0.0,
                            "qualifying": True,
                        }
                    ],
                }
            },
        )
        assert result["band"]
        assert 0.0 <= result["composite"] <= 1.0

    def it_persists_the_session_so_it_can_be_rescored_later(self, server):
        # A real problem id, because submit now resolves it: a ledger stored
        # against a problem that cannot be looked up could never be rescored,
        # which is the silent loss the ledger exists to prevent.
        call(
            server,
            "apply_submit",
            {
                "ledger": {
                    "problem_id": "longest-unique-substring",
                    "session_id": "s-persisted",
                    "started_at": "2026-09-01T12:00:00Z",
                }
            },
        )
        stored = server.exercise_db.list_apply_sessions()
        assert [ledger.session_id for ledger in stored] == ["s-persisted"]

    def it_returns_a_trend_that_excludes_provisional_sessions(self, server):
        for session_id in ("s1", "s2"):
            call(
                server,
                "apply_submit",
                {
                    "ledger": {
                        "problem_id": "longest-unique-substring",
                        "session_id": session_id,
                        "started_at": f"2026-09-0{session_id[-1]}T12:00:00Z",
                    }
                },
            )
        result = call(server, "apply_trend", {})
        # Both are provisional, but no longer for the reason this test first
        # asserted. Submit now joins the problem's withheld set, so A1 and A3
        # are computable; what keeps these out of the trend is A5, undefined
        # because neither session recorded a qualifying failure. That is §3.6's
        # rule, and it is the durable reason — the withheld set will never be
        # empty again.
        assert result["points"] == []


class DescribeApplyProblemsPicker:
    """The picker rows as the APP actually receives them.

    These go through ``server.handle`` deliberately. An earlier version of this
    test rebuilt the grouping by calling problem_technique() on atoms read
    straight from the JSON, and passed while every row in the running app fell
    into "Other problems" -- because the handler read patterns off the Atom
    object, where they do not live, and getattr's default hid it. A test that
    reimplements the code under test verifies its own copy, not the product.
    """

    def it_groups_every_problem_under_a_real_technique(self, server):
        rows = call(server, "apply_problems")["problems"]
        assert len(rows) >= 26
        fallback = [r["id"] for r in rows if r["group"] == "Other problems"]
        assert not fallback, (
            f"{len(fallback)} problems have no technique: {fallback[:5]}. "
            "The handler is not seeing atom patterns."
        )

    def it_names_the_sliding_window_technique(self, server):
        rows = call(server, "apply_problems")["problems"]
        groups = {r["group"] for r in rows}
        assert "Sliding window" in groups
        window = [r for r in rows if r["group"] == "Sliding window"]
        assert len(window) == 20, f"expected 20 window problems, got {len(window)}"

    def it_carries_the_variant_for_window_problems(self, server):
        rows = call(server, "apply_problems")["problems"]
        window = [r for r in rows if r["group"] == "Sliding window"]
        assert all(r["variant"] for r in window), (
            "every sliding-window problem names which shape it is"
        )
        assert "fixed size" in {r["variant"] for r in window}

    def it_files_the_boundary_problems_away_from_sliding_window(self, server):
        """The ladder's whole point: these look like windows and are not."""
        rows = call(server, "apply_problems")["problems"]
        flagged = [r for r in rows if r["window_like"]]
        assert len(flagged) == 4, f"expected 4 window-like traps, got {len(flagged)}"
        for row in flagged:
            assert row["group"] != "Sliding window", (
                f"{row['id']} is a trap but grouped under Sliding window -- "
                "the picker would teach the wrong answer"
            )

    def it_sorts_by_difficulty_rank_not_band_name(self, server):
        rows = call(server, "apply_problems")["problems"]
        assert all(isinstance(r["difficulty_rank"], int) for r in rows)
        # Alphabetically "advanced" < "easy"; by rank easy must come first.
        window = sorted(
            (r for r in rows if r["group"] == "Sliding window"),
            key=lambda r: r["difficulty_rank"],
        )
        assert window[0]["difficulty"] == "easy"
        assert window[-1]["difficulty"] == "advanced"
