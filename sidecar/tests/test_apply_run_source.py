"""Every run keeps the code it ran, not just a hash of it.

``Run`` stored ``source_sha`` and nothing else. A sha proves two runs were
identical and answers no other question — and the questions APPLY still has to
answer are all about the *difference* between consecutive runs.

Specifically A5's ``cause_addressed``: after a failing run, did the next edit
address the cause, add an unrelated guard, or thrash? Every design for that
classifier — heuristic, AST diff, or a judge — reads the two sources. None can
read a sha. So a session recorded without its sources is permanently
unrescorable on that axis, and unlike a rubric change that is not something a
later decision can undo. §8's whole premise is that stored sessions can be
rescored under a revised rubric; a field that was never captured breaks it.

That makes this cheap now and impossible later, which is the only reason it
ships ahead of the classifier that will consume it.

The sha stays. It is what the anti-leak boundary and the "did anything change"
checks read, and recomputing it from source at every comparison would be
slower and would drift if the hashing ever moved.
"""

from __future__ import annotations

import hashlib

import pytest

from pyladder_sidecar.apply_ledger import (
    ApplyLedger,
    Run,
    ledger_from_dict,
    ledger_to_dict,
)
from pyladder_sidecar.exercise_db import ExerciseDB
from pyladder_sidecar.apply_question_judge import KeywordQuestionJudge
from pyladder_sidecar.server import Server

PROBLEM = "longest-unique-substring"


@pytest.fixture
def server(tmp_path):
    database = ExerciseDB(tmp_path / "runsource.sqlite3")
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


def stored_runs(server, session_id):
    ledger = next(
        entry for entry in server.exercise_db.list_apply_sessions()
        if entry.session_id == session_id
    )
    return ledger.runs


class DescribeWhatARunKeeps:
    def it_keeps_the_source_that_was_run(self, server):
        source = "def longest_unique(s):\n    return 0\n"
        call(server, "apply_run", {
            "session_id": "s1", "problem_id": PROBLEM, "source": source,
        })
        assert stored_runs(server, "s1")[0].source == source

    def it_keeps_the_sha_as_well_as_the_source(self, server):
        """Both, not one replacing the other.

        The sha is what the "did anything change between these runs" checks
        read; recomputing it at each comparison would be slower and would drift
        the day the hashing moves.
        """
        source = "def longest_unique(s):\n    return 0\n"
        call(server, "apply_run", {
            "session_id": "s1", "problem_id": PROBLEM, "source": source,
        })
        run = stored_runs(server, "s1")[0]
        assert run.source_sha == hashlib.sha256(source.encode("utf-8")).hexdigest()
        assert run.source == source

    def it_keeps_each_run_separately_so_a_diff_can_be_taken(self, server):
        """The point of storing sources at all.

        A classifier for ``cause_addressed`` compares consecutive attempts. One
        source per run, in order, is the minimum that makes that possible.
        """
        first = "def longest_unique(s):\n    return 0\n"
        second = "def longest_unique(s):\n    return len(set(s))\n"
        for source in (first, second):
            call(server, "apply_run", {
                "session_id": "s1", "problem_id": PROBLEM, "source": source,
            })
        assert [run.source for run in stored_runs(server, "s1")] == [first, second]

    def it_records_an_empty_submission_as_empty_rather_than_missing(self, server):
        """A learner who runs nothing has run something, and it is evidence.

        Storing ``None`` here would make "ran an empty editor" indistinguishable
        from "recorded before sources were kept", and the rescorer would have to
        guess which.
        """
        call(server, "apply_run", {
            "session_id": "s1", "problem_id": PROBLEM, "source": "",
        })
        assert stored_runs(server, "s1")[0].source == ""


class DescribeStoringAndRereadingIt:
    def it_survives_a_round_trip_through_storage(self):
        source = "def f():\n    return 1\n"
        ledger = ApplyLedger(
            problem_id="p1",
            session_id="s1",
            started_at="2026-09-02T12:00:00Z",
            runs=(Run(t=1.0, source_sha="abc", source=source, results=()),),
        )
        assert ledger_from_dict(ledger_to_dict(ledger)).runs[0].source == source

    def it_reads_a_session_stored_before_sources_were_kept(self):
        """Every session recorded to date has runs with no ``source`` key.

        They must still load — a rescore that crashed on the existing history
        would destroy exactly what the ledger exists to preserve. They come back
        with an empty source, which the classifier reads as "cannot classify"
        rather than as "the learner submitted nothing".
        """
        old = {
            "problem_id": "p1",
            "session_id": "s1",
            "started_at": "2026-09-02T12:00:00Z",
            "runs": [{"t": 1.0, "source_sha": "abc", "results": []}],
        }
        assert ledger_from_dict(old).runs[0].source == ""


class DescribeWhatTheSourceMustNotReach:
    def it_does_not_send_the_source_back_across_the_wire(self, server):
        """Recorded server-side, never echoed.

        The run reply is the boundary that must stay minimal: it carries
        ordinals and verdicts and nothing else, so no future view can render
        something it was never given. The learner's own source going back out
        is harmless in itself, and it widens a reply this codebase deliberately
        keeps narrow.
        """
        result = call(server, "apply_run", {
            "session_id": "s1", "problem_id": PROBLEM,
            "source": "def longest_unique(s):\n    return 0\n",
        })
        assert all(set(entry) == {"ordinal", "passed"} for entry in result["results"])
        # Two deliberate widenings, and both are things the learner already has.
        #
        # `blocked` says the source never compiled. Not a withheld constraint,
        # and nothing about what the asserts check. Without it an empty result
        # list was indistinguishable from a clean sweep, and the app showed
        # "every check passed" for a SyntaxError.
        #
        # `output` is whatever their code printed -- their own text, echoed. A
        # real interview lets you run your code and read its output, and
        # tracing a loop with `print` is how anyone finds out what it is doing.
        #
        # Still no source, no assert text, no reason per check, and above all no
        # per-ordinal detail beyond pass/fail: which checks failed is a search
        # signal a real interviewer never gives.
        assert set(result) == {"results", "blocked", "output"}
        if result["blocked"] is not None:
            assert set(result["blocked"]) == {"kind", "message", "line"}

    def it_echoes_only_what_the_code_itself_printed(self, server):
        """The output field carries the learner's text, never the grader's.

        The sandbox verdict travels on a private descriptor precisely so these
        two streams cannot mix; this pins the visible half of that.
        """
        result = call(server, "apply_run", {
            "session_id": "s1", "problem_id": PROBLEM,
            "source": "def longest_unique(s):\n    print('mine')\n    return 0\n",
        })
        assert "mine" in result["output"]
        assert "passed" not in result["output"], "the verdict leaked into the output"
        assert "assert" not in result["output"], "an assert leaked into the output"

    def it_does_not_let_a_client_author_the_source_it_claims_to_have_run(self, server):
        """Same rule the sha already follows: the server records what it ran.

        A submitted ledger's runs are overwritten from the server's own record,
        so a client cannot present code it never executed as the code that
        produced a verdict.
        """
        call(server, "apply_run", {
            "session_id": "s1", "problem_id": PROBLEM,
            "source": "def longest_unique(s):\n    return 0\n",
        })
        call(server, "apply_submit", {"ledger": {
            "problem_id": PROBLEM,
            "session_id": "s1",
            "started_at": "2026-09-02T12:00:00Z",
            "runs": [{
                "t": 1.0, "source_sha": "forged",
                "source": "def longest_unique(s):\n    return 999\n",
                "results": [],
            }],
        }})
        assert [run.source for run in stored_runs(server, "s1")] == [
            "def longest_unique(s):\n    return 0\n"
        ]
