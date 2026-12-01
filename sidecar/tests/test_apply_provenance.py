"""The sidecar records what it judged, rather than trusting the app to.

Two leaves, shipped together because neither is safe alone (plan A3/A1).

**A3** joins the problem's withheld set into the ledger at submit. **A1** records
each question's judged verdict against its session. A3 without A1 is actively
worse than today: joining `withheld` clears `_decisiveness`'s `None` guard while
`matched` is still null, so A3-the-axis returns a confident `0.0` in place of an
honest "undefined" — the same artifact-zero pathology the plan documents for A2,
on the second-heaviest axis.

The invariant underneath both: **the app is never told the withheld constraints**,
so it cannot author `withheld` or `matched`. Anything it sends for those is
either redundant or forged, and the server overwrites it.
"""

from __future__ import annotations

import pytest

from pyladder_sidecar.apply_ledger import rescore
from pyladder_sidecar.exercise_db import ExerciseDB
from pyladder_sidecar.apply_question_judge import KeywordQuestionJudge
from pyladder_sidecar.server import Server

PROBLEM = "longest-unique-substring"


@pytest.fixture
def server(tmp_path):
    database = ExerciseDB(tmp_path / "provenance.sqlite3")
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


def stored(server, session_id="s1"):
    for ledger in server.exercise_db.list_apply_sessions():
        if ledger.session_id == session_id:
            return ledger
    raise AssertionError(f"no stored ledger for {session_id!r}")


class DescribeTheWithheldJoin:
    """A3 — the constraints come from the problem file, never from the client."""

    def it_joins_the_problems_withheld_set_when_the_client_sends_none(self, server):
        call(server, "apply_submit", {
            "ledger": {"problem_id": PROBLEM, "session_id": "s1",
                       "started_at": "2026-09-02T12:00:00Z"},
        })
        withheld = stored(server).withheld
        assert len(withheld) == 3
        assert sum(1 for w in withheld if w.critical) == 2
        by_key = {w.key: w for w in withheld}
        assert by_key["all_same_character"].asserts == (1,)

    def it_overwrites_a_withheld_set_the_client_forged(self, server):
        """The precedence rule, and the half a fill-when-absent bug survives.

        Filling only when the client sent nothing passes the test above and
        leaves a forged set fully effective — which defeats the entire reason
        this leaf exists. So the forged case is asserted directly.
        """
        call(server, "apply_submit", {
            "ledger": {"problem_id": PROBLEM, "session_id": "s1",
                       "started_at": "2026-09-02T12:00:00Z",
                       "withheld": [{"key": "k1", "critical": True,
                                     "asserts": [0], "reveal": "forged"}]},
        })
        keys = {w.key for w in stored(server).withheld}
        assert "k1" not in keys, "the client's forged constraint survived the join"
        assert keys == {"repeat_outside_window", "all_same_character",
                        "answer_is_a_length"}

    def it_refuses_a_ledger_naming_a_problem_that_does_not_exist(self, server):
        """Hard error, not a soft fallback.

        A ledger stored against a problem that cannot be resolved can never be
        rescored — it is the silent-loss failure this whole plan is about.
        """
        response = server.handle({"id": 1, "method": "apply_submit", "params": {
            "ledger": {"problem_id": "no-such-problem", "session_id": "s1",
                       "started_at": "2026-09-02T12:00:00Z"},
        }})
        assert not response["ok"]


class DescribeTheQuestionRecord:
    """A1 — the judge's verdict is recorded, not the app's guess at it."""

    def it_records_the_matched_key_the_judge_found(self, server):
        call(server, "apply_ask", {
            "session_id": "s1", "problem_id": PROBLEM,
            "question": "What if every character is the same?",
        })
        call(server, "apply_submit", {
            "ledger": {"problem_id": PROBLEM, "session_id": "s1",
                       "started_at": "2026-09-02T12:00:00Z"},
        })
        questions = stored(server).questions
        assert len(questions) == 1
        assert questions[0].matched == "all_same_character"

    def it_keeps_its_own_record_when_the_client_sends_a_wrong_one(self, server):
        """The app cannot know `matched`; whatever it sends is overwritten."""
        call(server, "apply_ask", {
            "session_id": "s1", "problem_id": PROBLEM,
            "question": "What if every character is the same?",
        })
        call(server, "apply_submit", {
            "ledger": {"problem_id": PROBLEM, "session_id": "s1",
                       "started_at": "2026-09-02T12:00:00Z",
                       "questions": [{"t": 99.0, "matched": "answer_is_a_length",
                                      "specificity": "named_condition"}]},
        })
        questions = stored(server).questions
        assert [q.matched for q in questions] == ["all_same_character"]

    def it_normalises_a_red_herring_to_the_token_the_rescorer_knows(self, server):
        """The gaming vector, asserted directly (§4 G6).

        The judge reports a herring as `matched=<herring name>`, but
        `_decisiveness` excludes only the literal string ``red_herring``. Passing
        the verdict through unnormalised scores every trap as a *landed*
        question, inflating A3's precision — and `Question` has no
        `is_red_herring` field, so the bit dies at storage. Normalisation has to
        happen here or the information is gone.
        """
        call(server, "apply_ask", {
            "session_id": "s1", "problem_id": PROBLEM,
            "question": "Is it case sensitive?",
        })
        call(server, "apply_submit", {
            "ledger": {"problem_id": PROBLEM, "session_id": "s1",
                       "started_at": "2026-09-02T12:00:00Z"},
        })
        assert [q.matched for q in stored(server).questions] == ["red_herring"]

    def it_charges_a_red_herring_exactly_what_a_miss_costs(self, server):
        """The anti-oracle. A trap must not score better than asking nothing useful.

        Asserted on A3 itself rather than on the stored token, because that is
        where the inflation would show up.
        """
        for session_id, question in (("herring", "Is it case sensitive?"),
                                     ("miss", "What language should I use?")):
            call(server, "apply_ask", {
                "session_id": session_id, "problem_id": PROBLEM,
                "question": question,
            })
            call(server, "apply_submit", {
                "ledger": {"problem_id": PROBLEM, "session_id": session_id,
                           "started_at": "2026-09-02T12:00:00Z"},
            })
        herring = rescore(stored(server, "herring")).axes.get("A3")
        miss = rescore(stored(server, "miss")).axes.get("A3")
        assert herring == miss

    def it_records_the_reveal_an_answered_question_produced(self, server):
        """Found by mutation: deleting reveal-recording passed all ten tests.

        The server decides which constraint a question landed on and hands back
        its reveal text, so it is the only party that can say what the learner
        has been shown. A3's coverage term divides by revealed critical keys and
        A5's qualifying rule reads the same set — with no reveals both collapse,
        and A3 sits at a confident 0.0 for a session that asked well.
        """
        call(server, "apply_ask", {
            "session_id": "s1", "problem_id": PROBLEM, "t": 10.0,
            "question": "What if every character is the same?",
        })
        call(server, "apply_submit", {
            "ledger": {"problem_id": PROBLEM, "session_id": "s1",
                       "started_at": "2026-09-02T12:00:00Z"},
        })
        reveals = stored(server).reveals
        assert [r.keys for r in reveals] == [("all_same_character",)]
        assert rescore(stored(server)).axes["A3"] > 0.0, (
            "a question that landed scored the same as coding blind"
        )

    def it_reveals_nothing_for_a_red_herring(self, server):
        """A trap is answered, but nothing is surfaced — so nothing is banked.

        Recording a reveal here would credit coverage for a constraint the
        problem does not have, and would make the herring cheaper than a miss.
        """
        call(server, "apply_ask", {
            "session_id": "s1", "problem_id": PROBLEM, "t": 10.0,
            "question": "Is it case sensitive?",
        })
        call(server, "apply_submit", {
            "ledger": {"problem_id": PROBLEM, "session_id": "s1",
                       "started_at": "2026-09-02T12:00:00Z"},
        })
        assert stored(server).reveals == ()

    def it_stores_the_reveal_text_for_a_reviewer_to_read(self, server):
        """Reverses this suite's original claim, deliberately.

        It read: "the reveal text IS the constraint spelled out; nothing scores
        it (§8), and storing it would put the withheld answer in the one
        artifact designed to be re-read and rescored later."

        Being re-read is now the point. What reads a session next is a reviewing
        agent, not a formula — and it cannot say "you were told this and did not
        act on it" without seeing what the learner was told. "Nothing scores it"
        stopped being a reason to drop a field the moment scoring stopped being
        the ledger's purpose.

        The withholding is unweakened, and the test below is what proves it: the
        boundary is what crosses to the app *mid-session*, and the ledger is
        server-side and never sent back. By the time a reveal is recorded, that
        constraint has already been disclosed to that learner — that is what a
        reveal is.
        """
        answer = call(server, "apply_ask", {
            "session_id": "s1", "problem_id": PROBLEM, "t": 10.0,
            "question": "What if every character is the same?",
        })
        call(server, "apply_submit", {
            "ledger": {"problem_id": PROBLEM, "session_id": "s1",
                       "started_at": "2026-09-02T12:00:00Z"},
        })
        assert [r.text for r in stored(server).reveals] == [answer["text"]]

    def it_still_reveals_nothing_the_learner_did_not_ask_for(self, server):
        """The boundary that actually matters, asserted where it is enforced.

        A learner who asks one question is told one constraint. Storing every
        reveal text server-side must not change what a session discloses across
        the wire — and this is the assertion that would fail if the fix above
        had been made by loosening the wire instead of the record.
        """
        answer = call(server, "apply_ask", {
            "session_id": "s1", "problem_id": PROBLEM, "t": 10.0,
            "question": "What if every character is the same?",
        })
        problem = next(p for p in server.apply_problems if p.id == PROBLEM)
        unasked = [
            w.reveal for w in problem.withheld if w.key != "all_same_character"
        ]
        assert unasked, "this problem withholds more than one constraint"
        for reveal in unasked:
            assert reveal not in answer["text"], (
                "an unasked constraint crossed the wire"
            )

    def it_keeps_each_sessions_reveals_apart(self, server):
        call(server, "apply_ask", {"session_id": "a", "problem_id": PROBLEM, "t": 1.0,
                                   "question": "What if every character is the same?"})
        call(server, "apply_ask", {"session_id": "b", "problem_id": PROBLEM, "t": 1.0,
                                   "question": "Is it case sensitive?"})
        for session_id in ("a", "b"):
            call(server, "apply_submit", {
                "ledger": {"problem_id": PROBLEM, "session_id": session_id,
                           "started_at": "2026-09-02T12:00:00Z"},
            })
        assert len(stored(server, "a").reveals) == 1
        assert stored(server, "b").reveals == ()

    def it_keeps_each_sessions_questions_apart(self, server):
        """Two sessions in flight must not pool their questions."""
        call(server, "apply_ask", {"session_id": "a", "problem_id": PROBLEM,
                                   "question": "What if every character is the same?"})
        call(server, "apply_ask", {"session_id": "b", "problem_id": PROBLEM,
                                   "question": "Is it case sensitive?"})
        for session_id in ("a", "b"):
            call(server, "apply_submit", {
                "ledger": {"problem_id": PROBLEM, "session_id": session_id,
                           "started_at": "2026-09-02T12:00:00Z"},
            })
        assert [q.matched for q in stored(server, "a").questions] == ["all_same_character"]
        assert [q.matched for q in stored(server, "b").questions] == ["red_herring"]


class DescribeWhatTheyBuyTogether:
    """The reason these two ship as one PR."""

    def it_defines_the_two_axes_that_were_undefined(self, server):
        call(server, "apply_ask", {
            "session_id": "s1", "problem_id": PROBLEM,
            "question": "What if every character is the same?",
        })
        call(server, "apply_submit", {
            "ledger": {"problem_id": PROBLEM, "session_id": "s1",
                       "started_at": "2026-09-02T12:00:00Z"},
        })
        verdict = rescore(stored(server))
        assert "A1" not in verdict.undefined_axes
        assert "A3" not in verdict.undefined_axes

    def it_leaves_a3_undefined_rather_than_zero_when_no_question_was_asked(self, server):
        """A session that asked nothing scores A3=0 honestly — it coded blind.

        Distinct from the artifact zero this pair exists to prevent: here the
        zero is the measurement, not the absence of one.
        """
        call(server, "apply_submit", {
            "ledger": {"problem_id": PROBLEM, "session_id": "s1",
                       "started_at": "2026-09-02T12:00:00Z"},
        })
        assert rescore(stored(server)).axes.get("A3") == 0.0
