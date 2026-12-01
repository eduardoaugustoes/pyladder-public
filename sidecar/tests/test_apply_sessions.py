"""The apply_sessions table — durable session ledgers that survive a reseed.

The dangerous half of this slice. ``_create_schema`` opens by dropping
``memory_state`` (``exercise_db.py:480``), so a table added on the wrong side of
the ``SCHEMA_VERSION`` gate destroys the learner's FSRS history — 393 rows that
cannot be reconstructed from anything. The table therefore lives in the
unconditional ``_ensure_*`` group at ``:197-200``, before the gate at ``:207``,
exactly like ``attempts`` and ``typing_drills``.

Every test here runs against a throwaway database in ``tmp_path``. Nothing in
this file may ever open the real one.
"""

from __future__ import annotations

import json

import pytest

from pyladder_sidecar.apply_ledger import (
    ApplyLedger,
    Edit,
    Question,
    Reveal,
    Run,
    Withheld,
)
from pyladder_sidecar.exercise_db import SCHEMA_VERSION, ExerciseDB


@pytest.fixture
def db(tmp_path):
    database = ExerciseDB(tmp_path / "t.sqlite3")
    database.migrate()
    yield database
    database.close()


def a_ledger(**over):
    base = ApplyLedger(
        problem_id="p1",
        session_id="s1",
        started_at="2026-09-01T12:00:00Z",
        withheld=(Withheld(key="k1", critical=True, asserts=(0, 2)),),
        questions=(Question(t=10.0, matched="k1", specificity="named_condition"),),
        reveals=(Reveal(t=11.0, text="inputs may be empty", keys=("k1",)),),
        edits=(Edit(t=15.0, net_chars=40, lines=(3, 4)),),
        runs=(
            Run(
                t=60.0,
                source_sha="deadbeef",
                results=({"ordinal": 0, "passed": True}, {"ordinal": 1, "passed": False}),
            ),
        ),
        submits=(120.0,),
        idle_after_last_reveal=45.0,
        response_mode="answer",
    )
    return base.replace(**over) if over else base


class DescribeTheRoundTrip:
    """C5 — a ledger written and read back is the same ledger.

    This is the oracle that catches a writer quietly dropping a field. The
    rescorer reads most of them, so a dropped field usually moves a score — but
    not always, which is the case below.
    """

    def it_returns_what_it_stored(self, db):
        db.record_apply_session(a_ledger())
        loaded = db.list_apply_sessions()
        assert len(loaded) == 1
        assert loaded[0] == a_ledger()

    def it_preserves_a_field_no_formula_reads(self, db):
        """``response_mode`` is the one field the rescorer never consumes.

        v4 §8 marks it "verdict disclosure; never live" — it exists so the
        verdict can say whether a question was answered, deflected, or stood on.
        Because no score moves when it is dropped, the round-trip is the *only*
        thing that would notice, which is precisely why it is asserted here
        rather than left to the scoring tests.
        """
        db.record_apply_session(a_ledger(response_mode="deflect"))
        assert db.list_apply_sessions()[0].response_mode == "deflect"

    def it_preserves_per_assert_run_results(self, db):
        """``run.results[]`` is what Slice 0 exists to produce.

        v4 §8 makes it the input to the A6 gate and the L1 failure count, so a
        ledger that loses it cannot report "2 of 7 checks failed" — the whole
        point of the feature.
        """
        db.record_apply_session(a_ledger())
        results = db.list_apply_sessions()[0].runs[0].results
        assert results == ({"ordinal": 0, "passed": True}, {"ordinal": 1, "passed": False})

    def it_preserves_the_ordinals_a_constraint_owns(self, db):
        db.record_apply_session(a_ledger())
        assert db.list_apply_sessions()[0].withheld[0].asserts == (0, 2)

    def it_replaces_a_session_rather_than_duplicating_it(self, db):
        """A session is written repeatedly as it progresses, not once at the end.

        The learner asks, edits, runs, asks again — each event extends the same
        ledger. Appending instead of replacing would leave the trend chart
        counting one session many times.
        """
        db.record_apply_session(a_ledger())
        db.record_apply_session(a_ledger(submits=(120.0, 300.0)))
        loaded = db.list_apply_sessions()
        assert len(loaded) == 1
        assert loaded[0].submits == (120.0, 300.0)

    def it_lists_sessions_for_one_problem(self, db):
        db.record_apply_session(a_ledger())
        db.record_apply_session(a_ledger(session_id="s2", problem_id="p2"))
        assert len(db.list_apply_sessions()) == 2
        assert len(db.list_apply_sessions(problem_id="p1")) == 1


class DescribeSurvivingAReseed:
    """The expensive failure — and the only test here that matters at 3am.

    ``memory_state`` is the learner's real review history. If the APPLY table is
    created inside ``_create_schema`` instead of alongside ``attempts``, a
    version bump drops it. Asserting on the APPLY rows alone would not catch
    that, so this asserts on ``memory_state`` too.
    """

    def it_keeps_sessions_across_a_repeated_migration(self, db):
        db.record_apply_session(a_ledger())
        db.migrate()
        assert len(db.list_apply_sessions()) == 1, "session lost on re-migration"

    def it_survives_a_schema_version_bump(self, tmp_path):
        """The real threat, simulated on a throwaway database.

        Winding ``user_version`` back forces the gated branch — the one that
        drops and reseeds — to run on the next migrate. This is what happens to
        every existing database the moment someone raises SCHEMA_VERSION, so it
        is the condition the table must be proven against, not a hypothetical.
        """
        database = ExerciseDB(tmp_path / "reseed.sqlite3")
        database.migrate()
        database.record_apply_session(a_ledger())

        database.connection.execute("PRAGMA user_version = 0")
        database.migrate()

        assert len(database.list_apply_sessions()) == 1, "session lost on reseed"
        assert database.list_apply_sessions()[0] == a_ledger()
        database.close()

    def it_confirms_a_bump_still_destroys_fsrs_progress(self, tmp_path):
        """Not a wish — a measurement, recorded so the guardrail keeps its teeth.

        The reseed drops ``memory_state`` and refills it with one blank row per
        atom, so a row *count* is unchanged and looks healthy while every
        learned stability is gone. This test pins the destruction that actually
        happens, so nobody reads the APPLY table's survival above as evidence
        that a version bump is safe generally. It is safe for this table only,
        and only because the table sits outside the gate.

        Nothing here can be fixed by this slice. It is why ``SCHEMA_VERSION``
        must never be bumped without a snapshot.
        """
        database = ExerciseDB(tmp_path / "fsrs.sqlite3")
        database.migrate()
        atom_id = database.connection.execute(
            "SELECT id FROM atoms LIMIT 1"
        ).fetchone()[0]
        database.connection.execute(
            "UPDATE memory_state SET stability = 2.5 WHERE atom_id = ?", (atom_id,)
        )
        database.connection.commit()

        database.connection.execute("PRAGMA user_version = 0")
        database.migrate()

        stability = database.connection.execute(
            "SELECT stability FROM memory_state WHERE atom_id = ?", (atom_id,)
        ).fetchone()[0]
        assert stability is None, (
            "a SCHEMA_VERSION bump no longer wipes FSRS progress — if this is "
            "deliberate, the guardrail and this test both need updating"
        )
        database.close()

    def it_creates_the_table_before_the_version_gate(self, tmp_path):
        """Position, asserted directly — because survival alone does not prove it.

        Found by mutation: moving the table inside ``_create_schema`` (the
        FSRS-destroying position) passed every other test here. ``CREATE TABLE
        IF NOT EXISTS`` never drops anything, so once the table exists a reseed
        leaves it alone no matter which side of the gate created it.

        What actually differs is *when* it appears. Everything at ``:196-205``
        runs on every migrate; ``_create_schema`` runs only when the version
        gate opens. So a database already at the current version — the state of
        every existing install — gets the table only if it is outside the gate.
        """
        database = ExerciseDB(tmp_path / "current.sqlite3")
        database.migrate()

        # Second migrate short-circuits at the gate and returns False. Drop the
        # table to simulate a database that predates this feature, then migrate
        # again: only an ungated helper can bring it back.
        database.connection.execute("DROP TABLE apply_sessions")
        database.connection.commit()

        assert database.migrate() is False, "the gate should have short-circuited"
        database.record_apply_session(a_ledger())
        assert len(database.list_apply_sessions()) == 1
        database.close()

    def it_does_not_bump_the_schema_version(self):
        """Pinned deliberately: bumping is what triggers the drop.

        A future edit that raises this constant would make every existing
        database reseed on next launch. The constant is the tripwire, so it is
        asserted rather than trusted.
        """
        assert SCHEMA_VERSION == 3


class DescribeTheWireBoundary:
    """``assert_results`` must reach storage, not stop at the dataclass.

    Slice 0 added ``GradeResult.assert_results`` and did not extend
    ``_grade_result_dict``, so the per-assert results existed in process and
    vanished at serialisation — the same shape as finding F2, one layer up.
    """

    def it_serialises_assert_results(self):
        from pyladder_sidecar.grader import AssertResult, GradeResult
        from pyladder_sidecar.server import _grade_result_dict

        result = GradeResult(
            passed=False,
            reason="",
            assert_results=(
                AssertResult(ordinal=0, passed=True),
                AssertResult(ordinal=1, passed=False),
            ),
        )
        payload = _grade_result_dict(result)
        assert payload["results"] == [
            {"ordinal": 0, "passed": True},
            {"ordinal": 1, "passed": False},
        ]

    def it_says_nothing_about_which_constraint_failed(self):
        """The wire is a disclosure boundary too.

        Slice 0's tests proved the sandbox and the grader withhold assert text.
        This is the third place the same claim has to hold, and the one a future
        client actually reads.
        """
        from pyladder_sidecar.grader import AssertResult, GradeResult
        from pyladder_sidecar.server import _grade_result_dict

        result = GradeResult(
            passed=False,
            reason="",
            assert_results=(AssertResult(ordinal=0, passed=False),),
        )
        for entry in _grade_result_dict(result)["results"]:
            assert set(entry) == {"ordinal", "passed"}

    def it_omits_the_key_entirely_for_a_normal_attempt(self):
        """334 live run atoms go through this serialiser on every submission.

        ``assert_results`` is None outside APPLY, and an unconditional key would
        put a null into every attempt's stored verdict. The existing keys are
        conditional for the same reason.
        """
        from pyladder_sidecar.grader import GradeResult
        from pyladder_sidecar.server import _grade_result_dict

        payload = _grade_result_dict(GradeResult(passed=True, reason=""))
        assert "results" not in payload

    def it_reaches_the_stored_attempt_verdict(self, db):
        """End to end: the column, not just the function.

        ``grade_verdict`` is json.dumps'd on write and json.loads'd on read with
        no schema on either side, so this confirms the widened payload actually
        survives the round trip rather than merely being produced.
        """
        db.record_attempt({
            "attempt_id": "a1",
            "atom_id": 1,
            "ts": "2026-09-01T12:00:00",
            "final_source": "def f(x): return x",
            "bindings": {},
            "grade_verdict": {
                "passed": False,
                "reason": "",
                "results": [{"ordinal": 0, "passed": False}],
            },
            "passed": False,
        })
        stored = db.list_attempts()[0]["grade_verdict"]
        assert stored["results"] == [{"ordinal": 0, "passed": False}]


class DescribeTheStoredShape:
    """The ledger is one JSON document, and that is a decision worth pinning."""

    def it_stores_the_ledger_as_one_json_document(self, db):
        """A column per field would need a migration for every formula change.

        v4 §8's field list exists because a named formula consumes each entry —
        so the list moves whenever the rubric does, and rescoring old sessions
        under a new rubric is the point (§8's offline invariant). A JSON document
        absorbs a new field without touching the schema; eleven columns would
        make every rubric revision a migration against live FSRS data.
        """
        db.record_apply_session(a_ledger())
        raw = db.connection.execute(
            "SELECT ledger FROM apply_sessions WHERE session_id = 's1'"
        ).fetchone()[0]
        assert json.loads(raw)["problem_id"] == "p1"

    def it_keeps_the_queryable_fields_as_columns(self, db):
        """Identity and time stay columns: they are what a listing filters on.

        Burying ``problem_id`` in the blob would make "sessions for this problem"
        a full scan and a JSON parse per row.
        """
        db.record_apply_session(a_ledger())
        columns = {
            row[1]
            for row in db.connection.execute("PRAGMA table_info(apply_sessions)")
        }
        assert {"session_id", "problem_id", "started_at", "ledger"} <= columns
