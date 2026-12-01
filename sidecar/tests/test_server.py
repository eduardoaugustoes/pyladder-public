"""Tests for the line-JSON stdio protocol server (``pyladderd``).

Two layers are exercised:

* **In-process dispatch** — :class:`Server.handle` maps one request dict to one
  response dict against real units (a seeded :class:`ExerciseDB`, a real
  :class:`Scheduler`), so routing, id correlation, the ``next_atom → grade →
  review`` round-trip, and typed-error handling are checked without pipes.
* **Over-the-pipe** — the actual ``uv run pyladderd`` subprocess is driven over
  stdin/stdout: the readiness handshake arrives before any request, a full
  round-trip works, a malformed line returns a typed error instead of crashing,
  and stray text the server writes to *stderr* never corrupts the stdout framing.

The two layers together cover the protocol contract the SwiftUI ``SidecarClient``
depends on.
"""

from __future__ import annotations

import json
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest

from pyladder_sidecar.exercise_db import ExerciseDB
from pyladder_sidecar.scheduler import Grade
from pyladder_sidecar.server import PROTOCOL_VERSION, Server, ready_message

NOW = datetime(2026, 7, 7, 12, 0, 0, 0, timezone.utc)
NOW_ISO = NOW.isoformat()


@pytest.fixture
def exercise_db(tmp_path):
    database = ExerciseDB(tmp_path / "exercises.sqlite3")
    database.migrate()
    yield database
    database.close()


@pytest.fixture
def server(exercise_db):
    return Server(exercise_db)


def _first_due_atom(server):
    response = server.handle(
        {"id": "a1", "method": "next_atom", "params": {"now": NOW_ISO, "seed": 7}}
    )
    assert response["ok"], response
    return response["result"]


# The seeded ``comment-line`` rung (ladder rung 2) and a source that satisfies it.
# The grade → review round-trip needs an atom whose typed answer genuinely passes;
# this pins one gradeable atom independent of which rung the scheduler surfaces.
GRADEABLE_ATOM_ID = 2
GRADEABLE_SOURCE = "# a note"


def _grade_comment_line(server):
    # comment-line now grades EXACT content: the comment must say exactly the
    # bound value, so the answer and the binding must agree.
    return server.handle(
        {
            "id": "g",
            "method": "grade",
            "params": {
                "atom_id": GRADEABLE_ATOM_ID,
                "source": GRADEABLE_SOURCE,
                "bindings": {"name": "note", "value": "a note"},
            },
        }
    )


class DescribeReadyMessage:
    def it_announces_protocol_version_and_methods(self):
        message = ready_message()
        assert message["type"] == "ready"
        assert message["protocol_version"] == PROTOCOL_VERSION
        assert set(message["methods"]) == {
            "next_atom",
            "grade",
            "review",
            "record_attempt",
            "constellation",
            "stats",
            "lifetime",
            "atom_stats",
            "ladder",
        }

    def it_is_not_correlated_to_any_request(self):
        assert ready_message()["id"] is None


class DescribeNextAtom:
    def it_returns_a_generated_prompt_for_a_due_atom(self, server):
        result = _first_due_atom(server)
        assert result["atom_id"]
        assert result["prompt"]
        assert result["name"]
        assert "value" in result
        assert result["grader_type"] == "parse"
        assert result["seed"] == 7

    def it_names_the_topic_the_prompt_card_shows(self, server):
        # The same string the Progress screen groups "By topic", so the chip on
        # the prompt card and the row on Progress read identically.
        result = _first_due_atom(server)
        atom = server._require_atom(result["atom_id"])
        assert result["category"] == atom.category
        assert result["category"]

    def it_is_deterministic_for_a_fixed_seed(self, server):
        first = _first_due_atom(server)
        second = _first_due_atom(server)
        assert first == second

    def it_echoes_the_request_id(self, server):
        response = server.handle(
            {"id": "xyz", "method": "next_atom", "params": {"now": NOW_ISO, "seed": 1}}
        )
        assert response["id"] == "xyz"


class DescribeGrade:
    def it_passes_a_correct_answer(self, server):
        response = _grade_comment_line(server)
        assert response["ok"], response
        assert response["result"]["passed"] is True

    def it_fails_a_wrong_answer_without_erroring(self, server):
        atom = _first_due_atom(server)
        response = server.handle(
            {
                "id": "g2",
                "method": "grade",
                "params": {
                    "atom_id": atom["atom_id"],
                    "source": "totally = 'different'",
                    "bindings": {"name": atom["name"], "value": atom["value"]},
                },
            }
        )
        assert response["ok"], response
        assert response["result"]["passed"] is False
        assert response["result"]["reason"]

    def it_errors_typedly_for_an_unknown_atom(self, server):
        response = server.handle(
            {
                "id": "g3",
                "method": "grade",
                "params": {"atom_id": 9999, "source": "x = 1", "bindings": {}},
            }
        )
        assert response["ok"] is False
        assert response["error"]["type"] == "unknown_atom"


class DescribeReview:
    def it_advances_and_persists_memory_state(self, server, exercise_db):
        atom = _first_due_atom(server)
        response = server.handle(
            {
                "id": "r1",
                "method": "review",
                "params": {
                    "atom_id": atom["atom_id"],
                    "grade": int(Grade.GOOD),
                    "review_datetime": NOW_ISO,
                },
            }
        )
        assert response["ok"], response
        result = response["result"]
        assert result["due"]
        assert result["stability"] is not None
        assert result["next_interval_days"] >= 0
        assert result["is_lapse"] is False

        persisted = exercise_db.get_memory_state(atom["atom_id"])
        assert persisted.last_review is not None
        assert persisted.due == result["due"]

    def it_errors_typedly_for_an_unknown_atom(self, server):
        response = server.handle(
            {
                "id": "r2",
                "method": "review",
                "params": {
                    "atom_id": 9999,
                    "grade": int(Grade.GOOD),
                    "review_datetime": NOW_ISO,
                },
            }
        )
        assert response["ok"] is False
        assert response["error"]["type"] == "unknown_atom"


class DescribeRoundTrip:
    def it_flows_next_atom_to_grade_to_review(self, server, exercise_db):
        prompt = _first_due_atom(server)
        assert prompt["atom_id"]

        graded = _grade_comment_line(server)
        assert graded["result"]["passed"] is True

        reviewed = server.handle(
            {
                "id": "rt-review",
                "method": "review",
                "params": {
                    "atom_id": GRADEABLE_ATOM_ID,
                    "grade": int(Grade.GOOD),
                    "review_datetime": NOW_ISO,
                },
            }
        )
        assert reviewed["ok"]
        assert (
            exercise_db.get_memory_state(GRADEABLE_ATOM_ID).last_review is not None
        )


class DescribeImplausibleWpmIsNotRecorded:
    """A pasted attempt divides by a near-zero span and reports millions of WPM.
    That value used to be stored verbatim and win MAX(wpm) forever — the header
    read `6363772 best wpm`. The rate must be dropped, the attempt still kept."""

    def _record(self, server, wpm, attempt_id):
        return server.handle(
            {
                "id": attempt_id,
                "method": "record_attempt",
                "params": {
                    "attempt_id": attempt_id,
                    "atom_id": GRADEABLE_ATOM_ID,
                    "ts": NOW_ISO,
                    "source": GRADEABLE_SOURCE,
                    "bindings": {"name": "note", "value": "a note"},
                    "timing": {"wpm": wpm, "corrections": 0, "seconds": 1.0},
                },
            }
        )

    def it_drops_a_wpm_no_hand_could_produce(self, server, exercise_db):
        assert self._record(server, 6363772.0, "poisoned")["ok"]
        assert exercise_db.best_wpm() is None

    def it_keeps_a_fast_but_human_wpm(self, server, exercise_db):
        assert self._record(server, 150.0, "fast-but-real")["ok"]
        assert exercise_db.best_wpm() == 150.0


class DescribeLifetimeAndAtomStats:
    def it_returns_the_lifetime_read_model(self, server):
        response = server.handle(
            {"id": "lt", "method": "lifetime", "params": {"now": NOW_ISO}}
        )
        assert response["ok"], response
        result = response["result"]
        # Fresh DB: no history, but the full shape must be present.
        assert result["streak_days"] == 0
        assert result["mastered"] == 0
        assert result["best_wpm"] is None
        assert result["freeze_budget"] >= 1  # the flat base, always

    def it_returns_a_per_atom_stats_card(self, server):
        response = server.handle(
            {
                "id": "as",
                "method": "atom_stats",
                "params": {"atom_id": GRADEABLE_ATOM_ID, "now": NOW_ISO},
            }
        )
        assert response["ok"], response
        result = response["result"]
        assert result["atom_id"] == GRADEABLE_ATOM_ID
        assert result["reps"] == 0
        assert result["reviewed"] is False
        assert result["days_until_due"] is None

    def it_errors_typedly_for_atom_stats_on_an_unknown_atom(self, server):
        response = server.handle(
            {
                "id": "as-bad",
                "method": "atom_stats",
                "params": {"atom_id": 999999, "now": NOW_ISO},
            }
        )
        assert response["ok"] is False
        assert response["error"]["type"] == "unknown_atom"

    def it_returns_the_ladder_read_model(self, server):
        response = server.handle(
            {"id": "ld", "method": "ladder", "params": {"now": NOW_ISO}}
        )
        assert response["ok"], response
        rows = response["result"]["rows"]
        assert len(rows) > 0
        first = rows[0]
        # The lowest ladder_order, not a literal: the column is a sparse sort key
        # whose values change whenever the ladder is re-spaced. Asserting == 1
        # broke the moment gaps were introduced, for no behavioural reason.
        assert first["ladder_order"] == min(r["ladder_order"] for r in rows)
        assert {"atom_id", "rule", "concept", "tier", "difficulty", "state",
                "days_until_due"} <= set(first)
        # Rows come out grouped into tier bands, coarsest-first.
        rank = {"beginner": 0, "intermediate": 1, "advanced": 2}
        ranks = [rank[r["tier"]] for r in rows]
        assert ranks == sorted(ranks)


class DescribeMalformedRequests:
    def it_rejects_an_unknown_method_with_a_typed_error(self, server):
        response = server.handle({"id": "m1", "method": "teleport", "params": {}})
        assert response["ok"] is False
        assert response["error"]["type"] == "unknown_method"
        assert response["id"] == "m1"

    def it_rejects_a_request_missing_a_method(self, server):
        response = server.handle({"id": "m2", "params": {}})
        assert response["ok"] is False
        assert response["error"]["type"] == "invalid_request"

    def it_rejects_a_non_object_request(self, server):
        response = server.handle([1, 2, 3])
        assert response["ok"] is False
        assert response["error"]["type"] == "invalid_request"

    def it_rejects_missing_required_params_typedly(self, server):
        response = server.handle({"id": "m3", "method": "grade", "params": {}})
        assert response["ok"] is False
        assert response["error"]["type"] == "invalid_params"

    def it_never_lets_a_handler_exception_escape(self, server):
        # grade with a non-string source triggers ast.parse's TypeError deep in
        # the grader; the server must convert it to a typed error, not crash.
        atom = _first_due_atom(server)
        response = server.handle(
            {
                "id": "m4",
                "method": "grade",
                "params": {"atom_id": atom["atom_id"], "source": 12345, "bindings": {}},
            }
        )
        assert response["ok"] is False
        assert response["error"]["type"]
        assert response["error"]["message"]


# --- Over-the-pipe subprocess tests -----------------------------------------

REPO = Path(__file__).resolve().parents[1]


def _spawn(tmp_path):
    return subprocess.Popen(
        ["uv", "run", "pyladderd", "--db", str(tmp_path / "exercises.sqlite3")],
        cwd=str(REPO),
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        bufsize=1,
    )


def _send(process, request):
    process.stdin.write(json.dumps(request) + "\n")
    process.stdin.flush()


def _recv(process):
    line = process.stdout.readline()
    assert line, "server closed stdout unexpectedly"
    return json.loads(line)


class DescribeOverThePipe:
    def it_emits_a_readiness_handshake_before_any_request(self, tmp_path):
        process = _spawn(tmp_path)
        try:
            handshake = _recv(process)
            assert handshake["type"] == "ready"
            assert handshake["protocol_version"] == PROTOCOL_VERSION
        finally:
            process.stdin.close()
            process.wait(timeout=10)

    def it_completes_a_next_atom_grade_review_round_trip(self, tmp_path):
        process = _spawn(tmp_path)
        try:
            assert _recv(process)["type"] == "ready"

            _send(process, {"id": "1", "method": "next_atom",
                            "params": {"now": NOW_ISO, "seed": 7}})
            atom = _recv(process)
            assert atom["id"] == "1"
            assert atom["ok"]

            _send(process, {"id": "2", "method": "grade", "params": {
                "atom_id": GRADEABLE_ATOM_ID,
                "source": GRADEABLE_SOURCE,
                "bindings": {"name": "note", "value": "a note"},
            }})
            graded = _recv(process)
            assert graded["id"] == "2"
            assert graded["result"]["passed"] is True

            _send(process, {"id": "3", "method": "review", "params": {
                "atom_id": GRADEABLE_ATOM_ID,
                "grade": int(Grade.GOOD),
                "review_datetime": NOW_ISO,
            }})
            reviewed = _recv(process)
            assert reviewed["id"] == "3"
            assert reviewed["ok"]
            assert reviewed["result"]["due"]
        finally:
            process.stdin.close()
            process.wait(timeout=10)

    def it_returns_a_typed_error_for_a_malformed_line_without_crashing(self, tmp_path):
        process = _spawn(tmp_path)
        try:
            assert _recv(process)["type"] == "ready"

            process.stdin.write("this is not json\n")
            process.stdin.flush()
            error = _recv(process)
            assert error["ok"] is False
            assert error["error"]["type"] == "parse_error"
            assert error["id"] is None

            # The process is still alive and serving after the bad line.
            _send(process, {"id": "9", "method": "next_atom",
                            "params": {"now": NOW_ISO, "seed": 1}})
            recovered = _recv(process)
            assert recovered["id"] == "9"
            assert recovered["ok"]
        finally:
            process.stdin.close()
            process.wait(timeout=10)

    def it_keeps_stdout_framing_clean_when_the_server_logs_to_stderr(self, tmp_path):
        # A request that the server logs about (e.g. a typed error path) must put
        # exactly one JSON object on stdout; any diagnostics go to stderr only.
        process = _spawn(tmp_path)
        try:
            assert _recv(process)["type"] == "ready"

            _send(process, {"id": "e1", "method": "grade",
                            "params": {"atom_id": 9999, "source": "x = 1", "bindings": {}}})
            error = _recv(process)
            assert error["id"] == "e1"
            assert error["ok"] is False
            assert error["error"]["type"] == "unknown_atom"

            # stdout is still perfectly framed for the next request — one line in,
            # one parseable JSON object out, nothing interleaved.
            _send(process, {"id": "e2", "method": "next_atom",
                            "params": {"now": NOW_ISO, "seed": 3}})
            following = _recv(process)
            assert following["id"] == "e2"
            assert following["ok"]
        finally:
            process.stdin.close()
            process.wait(timeout=10)

    def it_shuts_down_cleanly_on_stdin_close(self, tmp_path):
        process = _spawn(tmp_path)
        try:
            assert _recv(process)["type"] == "ready"
        finally:
            process.stdin.close()
        assert process.wait(timeout=10) == 0
