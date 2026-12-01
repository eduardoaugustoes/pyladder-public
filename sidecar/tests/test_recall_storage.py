"""The two RECALL tables must outlive a curriculum reseed.

``SCHEMA_VERSION`` gates a branch that DROPS and rebuilds ``atoms`` and
``memory_state`` (``exercise_db.py:547-548``). Anything created inside that gate
is destroyed the next time the constant moves. RECALL stores a learner's review
history, which no curriculum change should ever erase, so both tables are
created outside it — the pattern ``_ensure_apply_sessions_table`` already
follows (``exercise_db.py:258-281``).

**Survival alone does not prove position**, and that is the trap this file is
shaped around. ``CREATE TABLE IF NOT EXISTS`` never drops anything, so once a
table exists a reseed leaves it alone no matter which side of the gate created
it. ``test_apply_sessions.py:192-216`` records finding exactly that by mutation.
The assertion that actually bites is about *when* the table appears: drop it to
simulate a database predating the feature, then migrate a database already at
the current version. The gate short-circuits, so only an ungated helper can
bring the table back.

The other half is the foreign key. ``memory_state.atom_id`` is
``REFERENCES atoms(id) ON DELETE CASCADE`` (``exercise_db.py:556``), which is
why a version bump takes FSRS progress with it. RECALL cards are not atoms and
must not be keyed by one, so the absence of that reference is asserted rather
than assumed.
"""

from __future__ import annotations

from datetime import UTC

import pytest

from pyladder_sidecar.exercise_db import SCHEMA_VERSION, ExerciseDB

RECALL_TABLES = ("card_memory_state", "card_reviews")


@pytest.fixture
def database(tmp_path):
    db = ExerciseDB(tmp_path / "recall.sqlite3")
    db.migrate()
    yield db
    db.close()


def table_names(db: ExerciseDB) -> set[str]:
    return {
        row[0]
        for row in db.connection.execute("SELECT name FROM sqlite_master WHERE type='table'")
    }


def a_review(card_key: str = "backup/rpo", review_id: str = "r1") -> dict[str, object]:
    return {
        "review_id": review_id,
        "card_key": card_key,
        "ts": "2026-09-17T10:00:00",
        "grade": 3,
        "seconds": 4.5,
    }


class DescribeTheTables:
    def it_creates_both_tables(self, database):
        assert RECALL_TABLES[0] in table_names(database)
        assert RECALL_TABLES[1] in table_names(database)

    def it_does_not_bump_the_schema_version(self, database):
        """Bumping is what triggers the drop, so the constant is the tripwire."""
        assert database.schema_version() == SCHEMA_VERSION
        assert SCHEMA_VERSION == 3

    @pytest.mark.parametrize("table", RECALL_TABLES)
    def it_creates_the_table_before_the_version_gate(self, tmp_path, table):
        """Position, asserted directly — survival does not prove it.

        A database already at the current version short-circuits at the gate,
        so everything inside ``_create_schema`` is skipped. Only a helper that
        runs on every migrate can restore a dropped table.
        """
        database = ExerciseDB(tmp_path / f"{table}.sqlite3")
        database.migrate()

        database.connection.execute(f"DROP TABLE {table}")
        database.connection.commit()

        assert database.migrate() is False, "the gate should have short-circuited"
        assert table in table_names(database), (
            f"{table} was not restored by an ungated helper — it is being "
            "created inside the SCHEMA_VERSION gate, where a reseed destroys it"
        )
        database.close()

    @pytest.mark.parametrize("table", RECALL_TABLES)
    def it_has_no_foreign_key_to_atoms(self, database, table):
        """Keying a card by ``atom_id`` would inherit ON DELETE CASCADE and put
        review history behind the reseed that wipes ``memory_state``.

        The existence assertion is not redundant: ``PRAGMA foreign_key_list``
        returns an empty list for a table that does not exist, so without it
        this test passes before either table is written.
        """
        assert table in table_names(database), f"{table} does not exist"
        keys = list(database.connection.execute(f"PRAGMA foreign_key_list({table})"))
        assert keys == [], f"{table} has a foreign key: {keys}"


class DescribeSurvivingAReseed:
    def it_keeps_a_review_across_a_repeated_migration(self, database):
        database.record_card_review(a_review())
        database.migrate()
        assert len(database.list_card_reviews()) == 1

    def it_keeps_a_review_across_a_schema_version_bump(self, tmp_path):
        """The real threat, simulated: winding ``user_version`` back forces the
        gated branch — the one that drops and reseeds — to run on next migrate.
        """
        database = ExerciseDB(tmp_path / "reseed.sqlite3")
        database.migrate()
        database.record_card_review(a_review())
        database.upsert_card_memory_state(
            {
                "card_key": "backup/rpo",
                "stability": 3.5,
                "difficulty": 5.0,
                "last_review": "2026-09-17T10:00:00",
                "due": "2026-09-20T10:00:00",
            }
        )

        database.connection.execute("PRAGMA user_version = 0")
        database.migrate()

        assert len(database.list_card_reviews()) == 1, "review lost on reseed"
        state = database.card_memory_state("backup/rpo")
        assert state is not None, "card memory state lost on reseed"
        assert state["stability"] == 3.5, "learned stability reset by a reseed"
        database.close()


class DescribeReadingAndWriting:
    def it_reads_back_a_review(self, database):
        database.record_card_review(a_review())
        stored = database.list_card_reviews()[0]
        assert stored["card_key"] == "backup/rpo"
        assert stored["grade"] == 3
        assert stored["seconds"] == 4.5

    def it_keeps_every_review_of_one_card(self, database):
        """History is append-only: a card reviewed twice has two rows, because
        the review log is what a retention curve is computed from."""
        database.record_card_review(a_review(review_id="r1"))
        database.record_card_review(a_review(review_id="r2"))
        assert len(database.list_card_reviews()) == 2

    def it_upserts_memory_state_by_card_key(self, database):
        """State is current-value, unlike history: one row per card."""
        for stability in (1.0, 9.0):
            database.upsert_card_memory_state(
                {
                    "card_key": "backup/rpo",
                    "stability": stability,
                    "difficulty": 5.0,
                    "last_review": "2026-09-17T10:00:00",
                    "due": "2026-09-20T10:00:00",
                }
            )
        state = database.card_memory_state("backup/rpo")
        assert state is not None
        assert state["stability"] == 9.0

    def it_returns_none_for_an_unreviewed_card(self, database):
        assert database.card_memory_state("backup/never-seen") is None


class DescribeTheSchedulerBoundary:
    """What the stored shape has to mean to FSRS, pinned so it cannot drift.

    ``Scheduler.retrievability`` treats a row with ``last_review IS NULL`` as
    identical to a missing row — "never studied" (``scheduler.py:102-108``). A
    card cached by ``cardctl sync`` but not yet reviewed is exactly that shape,
    so the cache row must NOT be mistaken for a learned one.
    """

    def it_stores_a_cached_card_as_unreviewed(self, database):
        database.connection.execute(
            "INSERT INTO card_memory_state (card_key) VALUES ('backup/fresh')"
        )
        database.connection.commit()

        state = database.card_memory_state("backup/fresh")
        assert state is not None
        assert state["last_review"] is None, (
            "a cached-but-unreviewed card must read as never studied, or the "
            "scheduler will treat it as a memory that has decayed"
        )
        assert state["stability"] is None

    def it_is_treated_as_never_studied_by_the_scheduler(self, database):
        """The end-to-end meaning, not just the column value."""
        from datetime import datetime

        from pyladder_sidecar.exercise_db import MemoryState
        from pyladder_sidecar.scheduler import Scheduler

        database.connection.execute(
            "INSERT INTO card_memory_state (card_key) VALUES ('backup/fresh')"
        )
        database.connection.commit()
        row = database.card_memory_state("backup/fresh")
        assert row is not None

        # atom_id is a placeholder: the FSRS math never reads it
        # (scheduler.py:112-123). This is what lets a TEXT-keyed card ride
        # through a structure built for integer-keyed atoms.
        state = MemoryState(
            atom_id=0,
            stability=row["stability"],
            difficulty=row["difficulty"],
            last_review=row["last_review"],
            due=row["due"],
        )
        now = datetime(2026, 9, 17, 12, 0, 0, tzinfo=UTC)
        assert Scheduler().retrievability(state, now) == 1.0


class DescribeRecordingTheChosenOption:
    """What the learner clicked, kept beside the grade.

    The grade is the learner's own opinion of their recall. The click is a
    fact, and it is the only record of whether a multiple-choice answer was
    actually right — so it is stored, not recomputed from a card that may have
    been edited since.
    """

    def it_stores_the_option_and_whether_it_was_right(self, database):
        database.record_card_review(
            {**a_review(), "chosen_option": "Cold storage", "correct": False}
        )

        (row,) = database.list_card_reviews()

        assert row["chosen_option"] == "Cold storage"
        assert row["correct"] == 0

    def it_leaves_both_empty_for_a_card_with_no_options(self, database):
        database.record_card_review(a_review())

        (row,) = database.list_card_reviews()

        assert row["chosen_option"] is None
        assert row["correct"] is None

    def it_adds_the_columns_to_an_install_that_predates_them(self, tmp_path):
        """The shape of a real existing install, not a fresh file.

        A fresh database gets the new columns from ``CREATE TABLE`` whether or
        not any migration exists, so it cannot tell the two apart. Here the table
        is rebuilt in its old shape, with a review already in it, and the
        database is at the current version — so only an ungated step can add
        the columns, and the old review must survive it.
        """
        database = ExerciseDB(tmp_path / "old-install.sqlite3")
        database.migrate()
        database.connection.execute("DROP TABLE card_reviews")
        database.connection.execute(
            """
            CREATE TABLE card_reviews (
                review_id TEXT PRIMARY KEY,
                card_key  TEXT NOT NULL,
                ts        TEXT NOT NULL,
                grade     INTEGER NOT NULL,
                seconds   REAL
            )
            """
        )
        database.connection.execute(
            "INSERT INTO card_reviews VALUES ('old', 'backup/rpo', '2026-09-01', 3, NULL)"
        )
        database.connection.commit()

        assert database.migrate() is False, "the gate should have short-circuited"
        database.record_card_review(
            {**a_review(review_id="new"), "chosen_option": "Yes", "correct": True}
        )

        rows = {row["review_id"]: row for row in database.list_card_reviews()}
        assert rows["old"]["chosen_option"] is None, "the old review was lost or altered"
        assert rows["new"]["correct"] == 1
        database.close()
