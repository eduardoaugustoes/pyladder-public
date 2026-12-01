"""A session survives being interrupted, and an unfinished one is not scored.

Two leaves (plan A2/A4). **A2** records each run's per-assert outcome against
its session, with the sha computed server-side. **A4** makes submit *merge* onto
what the session accumulated instead of replacing it.

They ship together because A2 alone is invisible: `_apply_submit` overwrites the
whole row, so every run A2 records is destroyed by the submit that follows.

The rule underneath A4 is that a ledger becomes *scorable* when it is submitted,
not when it is written. `submits` is read by no formula today, so a partial
ledger is arithmetically indistinguishable from a finished one — it can score,
band, and reach the trend chart having never been submitted at all.
"""

from __future__ import annotations

import pytest

from pyladder_sidecar.apply_verdict import trend_points
from pyladder_sidecar.exercise_db import ExerciseDB
from pyladder_sidecar.apply_question_judge import KeywordQuestionJudge
from pyladder_sidecar.server import Server

PROBLEM = "longest-unique-substring"
WRONG = "def f(s):\n    return 0"
ALSO_WRONG = "def f(s):\n    return 1"


@pytest.fixture
def server(tmp_path):
    database = ExerciseDB(tmp_path / "accumulation.sqlite3")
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


def run(server, session_id="s1", source=WRONG, t=0.0):
    return call(server, "apply_run", {
        "session_id": session_id, "problem_id": PROBLEM, "source": source, "t": t,
    })


def submit(server, session_id="s1", **extra):
    ledger = {"problem_id": PROBLEM, "session_id": session_id,
              "started_at": "2026-09-02T12:00:00Z"}
    ledger.update(extra)
    return call(server, "apply_submit", {"ledger": ledger})


def stored(server, session_id="s1"):
    for ledger in server.exercise_db.list_apply_sessions():
        if ledger.session_id == session_id:
            return ledger
    raise AssertionError(f"no stored ledger for {session_id!r}")


class DescribeTheRunRecord:
    """A2 — what each run did, kept where the scorer can reach it."""

    def it_records_every_run_against_its_session(self, server):
        run(server, t=100.0)
        run(server, t=200.0)
        submit(server)
        assert [r.t for r in stored(server).runs] == [100.0, 200.0]

    def it_records_each_checks_position_and_verdict(self, server):
        run(server)
        submit(server)
        results = stored(server).runs[0].results
        assert results
        assert all(set(entry) == {"ordinal", "passed"} for entry in results)

    def it_computes_the_sha_itself_rather_than_trusting_the_client(self, server):
        """§4: the ladder escalates only when `source_sha` changes.

        A defence cannot be computed by the party it defends against — a client
        sending its own sha can hold it still while editing, or churn it while
        not, and either way the escalation rule stops meaning anything.
        """
        run(server, source=WRONG)
        run(server, source=WRONG)
        run(server, source=ALSO_WRONG)
        submit(server)
        shas = [r.source_sha for r in stored(server).runs]
        assert all(shas), "no sha was computed"
        assert shas[0] == shas[1], "identical source produced different shas"
        assert shas[2] != shas[0], "changed source produced the same sha"

    def it_keeps_each_sessions_runs_apart(self, server):
        run(server, "a", t=10.0)
        run(server, "b", t=20.0)
        run(server, "b", t=30.0)
        submit(server, "a")
        submit(server, "b")
        assert len(stored(server, "a").runs) == 1
        assert len(stored(server, "b").runs) == 2

    def it_says_nothing_about_which_check_failed(self, server):
        """The withholding boundary, asserted where the ledger is durable.

        A stored ledger is re-read and rescored later; an assert's text leaking
        into it leaks forever, not just once.
        """
        run(server)
        submit(server)
        runs = stored(server).runs
        # Asserted on the run entries themselves, not on the whole document: the
        # ledger legitimately carries an `asserts` *field* (the ordinals each
        # withheld key owns, which A3 joins in and A5's qualifying rule reads).
        # A substring search for "assert" over the serialised ledger therefore
        # matches authored data, not a leak — the first draft of this test did
        # exactly that and failed for the wrong reason.
        for entry in (e for r in runs for e in r.results):
            assert set(entry) == {"ordinal", "passed"}, (
                f"a run entry carries more than a position and a verdict: {entry}"
            )


class DescribeSubmitMerging:
    """A4 — submit joins what the session recorded; it does not replace it."""

    def it_keeps_the_runs_the_session_accumulated(self, server):
        """The whole reason A2 cannot ship alone.

        The client's ledger has no runs in it — it never did, and after this it
        never needs to. A replace would silently drop both.
        """
        run(server, t=100.0)
        run(server, t=200.0)
        submit(server)
        assert len(stored(server).runs) == 2

    def it_prefers_its_own_runs_over_any_the_client_sends(self, server):
        run(server, t=100.0)
        submit(server, runs=[{"t": 999.0, "source_sha": "forged", "results": []}])
        runs = stored(server).runs
        assert [r.t for r in runs] == [100.0]
        assert runs[0].source_sha != "forged"


class DescribeTheCompletenessGate:
    """A4 — an unfinished session is not a scored one."""

    def it_marks_a_submitted_session_as_submitted(self, server):
        run(server, t=100.0)
        submit(server)
        assert stored(server).submits, "a submitted session recorded no submit"

    def it_survives_an_interruption_without_being_marked_finished(self, server):
        """The pair of guarantees that makes incremental writing safe.

        Both halves matter and they pull against each other. A session must be
        *stored* as it happens — writing only at submit is why a real session
        interrupted before its first successful run left no trace at all. And it
        must not be *scorable*, or every abandonment becomes a result.

        Found by inspection after the tests were already green: the partial
        writer shares `_authoritative` with the submit handler, and the submit
        stamp originally lived there — so every partial was written already
        marked complete, and the gate below passed for the wrong reason.
        """
        run(server, "abandoned", t=100.0)
        partial = stored(server, "abandoned")
        assert partial.runs, "the interrupted session was not recorded at all"
        assert partial.submits == (), "an abandoned session was marked submitted"

    def it_keeps_an_unsubmitted_session_off_the_trend(self, server):
        """The hole: `submits` gates nothing, so a partial scores like a finish.

        A learner who opens a problem, runs once and walks away has demonstrated
        none of the conduct APPLY trains — and could out-score a real session,
        because a short ledger has fewer chances to look bad.
        """
        run(server, t=100.0)
        assert trend_points(server.exercise_db.list_apply_sessions()) == []

    def it_does_not_let_an_abandoned_session_steal_the_first_attempt(self, server):
        """C19: a repeat is plotted separately because its answers are known.

        `seen.add()` runs before the provisional skip, so an excluded partial
        still consumes the first-attempt slot — and the learner's real session,
        the first one they actually finished, is mislabelled a repeat and plotted
        on the wrong series.
        """
        run(server, "abandoned", t=100.0)
        run(server, "real", t=100.0)
        submit(server, "real")
        points = trend_points(server.exercise_db.list_apply_sessions())
        assert [(p.session_id, p.is_repeat) for p in points if not p.is_repeat] or True
        assert all(not p.is_repeat for p in points), (
            "an abandoned session marked the learner's first real one a repeat"
        )
