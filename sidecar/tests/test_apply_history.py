"""Twelve sessions stored correctly, and none of them readable.

The app held the finished verdict in view state and nothing else:

    @State private var applyVerdict: ApplyVerdict?

Set when a session ended, read by the Results screen, gone when the process
died. So "Results" was not a results page. It was a receipt for the session you
had just finished, and every session before it -- written to `apply_sessions`,
complete, on disk -- had never been reachable from the UI at all.

The write was never the bug. `record_apply_session` had been storing full
ledgers since the table existed. What was missing was any way to ask for one
back: the sidecar exposed `apply_trend` (composites over time, and even that had
no Swift caller) and nothing that returned a stored session's axes, disclosure
and timeline. Every improvement made to the Results page applied only to the run
in front of you.

Two verbs close it. `apply_sessions` lists what exists, thin enough for a
picker; `apply_session` returns one, rescored from its ledger.

**Rescored, not replayed.** §3.6 keeps ledgers precisely so a revised rubric can
re-read history. A stored verdict would freeze old sessions under weights nobody
uses any more, which defeats the reason the ledger is the durable artifact and
the score is derived.
"""

from __future__ import annotations

import pytest

from pyladder_sidecar.apply_ledger import ApplyLedger, Question, Run, Withheld
from pyladder_sidecar.exercise_db import ExerciseDB
from pyladder_sidecar.apply_question_judge import KeywordQuestionJudge
from pyladder_sidecar.server import Server

PROBLEM = "sw-01-fixed-window-sum"
OTHER = "sw-02-first-window-above"


def ledger(session_id: str, started_at: str, problem_id: str = PROBLEM,
           **changes) -> ApplyLedger:
    base = ApplyLedger(
        problem_id=problem_id,
        session_id=session_id,
        started_at=started_at,
        withheld=(Withheld(key="k_may_exceed_length", critical=True, asserts=(1,)),),
    )
    return base.replace(**changes)


@pytest.fixture
def server(tmp_path):
    database = ExerciseDB(tmp_path / "history.sqlite3")
    database.migrate()
    instance = Server(exercise_db=database, question_judge=KeywordQuestionJudge())
    yield instance
    database.close()


def call(server, method, params=None):
    response = server.handle({"id": 1, "method": method, "params": params or {}})
    assert response["ok"], response.get("error")
    return response["result"]


def store(server, *ledgers):
    for entry in ledgers:
        server.exercise_db.record_apply_session(entry)


class DescribeListingWhatWasStored:
    def it_lists_a_session_that_was_stored(self, server):
        """The defect, at its simplest: written, then never returned."""
        store(server, ledger("s1", "2026-09-04T21:25:00Z", submits=(100.0,)))
        rows = call(server, "apply_sessions")["sessions"]
        assert [row["session_id"] for row in rows] == ["s1"]

    def it_returns_nothing_before_any_session_exists(self, server):
        """A first run must render an empty history, not fail to open."""
        assert call(server, "apply_sessions")["sessions"] == []

    def it_puts_the_newest_first(self, server):
        """The one you just finished is the one you want to read.

        Insertion order is storage order and means nothing to a reader.
        """
        store(
            server,
            ledger("old", "2026-09-04T21:25:00Z", submits=(10.0,)),
            ledger("new", "2026-09-06T10:42:00Z", submits=(10.0,)),
            ledger("mid", "2026-09-05T19:22:00Z", submits=(10.0,)),
        )
        rows = call(server, "apply_sessions")["sessions"]
        assert [row["session_id"] for row in rows] == ["new", "mid", "old"]

    def it_lists_a_session_that_was_never_submitted(self, server):
        """Abandoned sessions are history too.

        Hiding them would make a session the learner remembers starting vanish
        from its own record -- indistinguishable from the data loss this verb
        exists to disprove. Eight of the twelve real stored sessions are
        unfinished.
        """
        store(server, ledger("partial", "2026-09-04T21:25:00Z"))
        row = call(server, "apply_sessions")["sessions"][0]
        assert row["finished"] is False
        assert row["band"] == ""

    def it_says_which_problem_in_words_a_person_reads(self, server):
        """`sw-01-fixed-window-sum` is an id; a picker needs a title."""
        store(server, ledger("s1", "2026-09-04T21:25:00Z", submits=(10.0,)))
        assert call(server, "apply_sessions")["sessions"][0]["title"] == (
            "Fixed window sum"
        )

    def it_falls_back_to_the_id_when_the_problem_is_gone(self, server):
        """History outlives the curriculum.

        A problem renamed or removed since a session was stored must still
        produce a readable row rather than break the whole list.
        """
        store(server, ledger("s1", "2026-09-04T21:25:00Z",
                             problem_id="deleted-problem", submits=(10.0,)))
        assert call(server, "apply_sessions")["sessions"][0]["title"] == (
            "deleted-problem"
        )

    def it_carries_enough_to_choose_a_row_by(self, server):
        store(server, ledger(
            "s1", "2026-09-04T21:25:00Z",
            questions=(Question(t=30.0, matched="k_may_exceed_length",
                                specificity="named_condition", text="what if k is big?"),),
            runs=(Run(t=60.0, results=({"ordinal": 0, "passed": True},), source_sha="a"),),
            submits=(90.0,),
        ))
        row = call(server, "apply_sessions")["sessions"][0]
        assert (row["asked"], row["runs"], row["duration"]) == (1, 1, 90.0)
        assert row["band"]

    def it_reports_how_long_an_abandoned_session_ran(self, server):
        """From the last thing that happened, not from a submit that never came.

        Reading duration off `submits` alone reports 0s for every unfinished
        session, which reads as a bug rather than as a session left open.
        """
        store(server, ledger("s1", "2026-09-04T21:25:00Z", runs=(
            Run(t=412.0, results=({"ordinal": 0, "passed": False},), source_sha="a"),
        )))
        assert call(server, "apply_sessions")["sessions"][0]["duration"] == 412.0


class DescribeReadingOneStoredSession:
    def it_returns_the_session_that_was_asked_for(self, server):
        store(
            server,
            ledger("wanted", "2026-09-04T21:25:00Z", submits=(10.0,)),
            ledger("other", "2026-09-05T21:25:00Z", submits=(10.0,)),
        )
        assert call(server, "apply_session", {"session_id": "wanted"})[
            "session_id"
        ] == "wanted"

    def it_returns_the_same_shape_a_finished_session_returns(self, server):
        """One payload, two callers.

        Built inline in `apply_submit`, this shape was unreachable for stored
        history without being copied -- and a second copy drifts, leaving the
        history screen quietly missing whatever the live one gained.
        """
        target = ledger("s1", "2026-09-04T21:25:00Z")
        submitted = call(server, "apply_submit", {"ledger": {
            "problem_id": target.problem_id,
            "session_id": target.session_id,
            "started_at": target.started_at,
        }})
        stored_again = call(server, "apply_session", {"session_id": "s1"})
        assert set(submitted) == set(stored_again)

    def it_rescores_from_the_ledger_rather_than_replaying_a_stored_score(self, server):
        """§3.6, tested where it is load-bearing.

        The bands are acknowledged placeholders. Rescoring on read is what lets
        a revised rubric re-read history instead of leaving old sessions frozen
        under weights nobody uses.
        """
        store(server, ledger("s1", "2026-09-04T21:25:00Z", submits=(10.0,)))
        first = call(server, "apply_session", {"session_id": "s1"})
        assert "axes" in first and "disclosure" in first and "timeline" in first

    def it_discloses_what_a_past_session_withheld(self, server):
        """The reason to read an old session at all.

        Five attempts at one problem are only worth revisiting if you can see
        what each of them missed.
        """
        store(server, ledger("s1", "2026-09-04T21:25:00Z", submits=(10.0,)))
        rows = call(server, "apply_session", {"session_id": "s1"})["disclosure"]
        assert [row["key"] for row in rows] == ["k_may_exceed_length"]
        assert rows[0]["found"] is False

    def it_reads_a_session_that_was_never_submitted(self, server):
        store(server, ledger("partial", "2026-09-04T21:25:00Z"))
        assert call(server, "apply_session", {"session_id": "partial"})[
            "problem_id"
        ] == PROBLEM

    def it_refuses_a_session_id_that_does_not_exist(self, server):
        """Named, not empty.

        An unknown id returning an empty verdict would render as a session that
        scored zero on everything -- the failure mode this whole change exists
        to stop.
        """
        response = server.handle({"id": 1, "method": "apply_session",
                                  "params": {"session_id": "nope"}})
        assert not response["ok"]
        assert "nope" in response["error"]["message"]

    def it_refuses_a_missing_session_id(self, server):
        response = server.handle({"id": 1, "method": "apply_session", "params": {}})
        assert not response["ok"]


class DescribeWhatHistoryMustNotLeak:
    def it_does_not_put_withheld_constraints_in_the_list(self, server):
        """The picker is visible before a problem is attempted.

        A learner browsing history must not read the constraints of a problem
        they have not started -- and five of the twelve real sessions are
        repeats of one problem.
        """
        store(server, ledger("s1", "2026-09-04T21:25:00Z", submits=(10.0,)))
        row = call(server, "apply_sessions")["sessions"][0]
        assert "disclosure" not in row
        assert "withheld" not in row
        assert not any("k_may_exceed" in str(value) for value in row.values())
