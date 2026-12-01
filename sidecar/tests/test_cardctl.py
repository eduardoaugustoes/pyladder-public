"""``cardctl sync`` — the only DB-touching RECALL verb.

It inherits ``atomctl``'s doctrine verbatim (``sidecar/tools/atomctl.py:4-9``):
the JSON in git is the source of truth, the DB is a CACHE, and sync refuses to
run if the schema version would trigger a destructive reseed.

The distinction this file exists to pin is between the two RECALL tables.
``card_memory_state`` is a cache keyed by the curriculum — a card deleted from
the deck should lose its scheduling row, because nothing will ever schedule it
again. ``card_reviews`` is not a cache. It is the record that the learner sat
and answered, and no edit to the curriculum may erase it. Storing both in one
table would make this distinction unexpressible, which is why there are two.
"""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest

from pyladder_sidecar.exercise_db import ExerciseDB
from pyladder_sidecar.recall.deck import DeckValidationError

REPO = Path(__file__).resolve().parents[2]

_spec = importlib.util.spec_from_file_location(
    "cardctl", REPO / "sidecar" / "tools" / "cardctl.py"
)
assert _spec is not None and _spec.loader is not None
cardctl = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(cardctl)


def a_card(card_id: str, answer: int = 0) -> dict[str, object]:
    rotation = [
        ["Correct. Because.", "No, because.", "No, becausa."],
        ["No, because.", "Correct. Because.", "No, becausa."],
        ["No, because.", "No, becausa.", "Correct. Because."],
    ]
    return {
        "id": card_id,
        "shape": "distinction",
        "front": f"Front for {card_id}?",
        "back": f"Back for {card_id}.",
        "options": ["Option one", "Option two", "Option tre"],
        "answer": answer,
        "why": rotation[answer],
        "tags": ["t"],
    }


def write_deck(directory: Path, *card_ids: str, name: str = "testdeck") -> Path:
    """A deck whose answers rotate, so the corpus-wide position gate passes."""
    cards = [a_card(cid, answer=n % 3) for n, cid in enumerate(card_ids)]
    path = directory / f"{name}.json"
    path.write_text(
        json.dumps({"deck": name, "title": "A test deck", "sources": [], "cards": cards}),
        encoding="utf-8",
    )
    return path


@pytest.fixture
def database(tmp_path):
    db = ExerciseDB(tmp_path / "cards.sqlite3")
    db.migrate()
    yield db
    db.close()


def a_review(card_key: str, review_id: str = "r1") -> dict[str, object]:
    return {
        "review_id": review_id,
        "card_key": card_key,
        "ts": "2026-09-17T10:00:00",
        "grade": 3,
        "seconds": 4.0,
    }


class DescribeSync:
    def it_caches_a_row_per_card(self, tmp_path, database):
        decks = tmp_path / "decks"
        decks.mkdir()
        write_deck(decks, "a", "b", "c")

        cardctl.sync(database, decks_dir=decks)

        keys = {s["card_key"] for s in database.list_card_memory_states()}
        assert keys == {"testdeck/a", "testdeck/b", "testdeck/c"}

    def it_is_idempotent(self, tmp_path, database):
        decks = tmp_path / "decks"
        decks.mkdir()
        write_deck(decks, "a", "b", "c")

        cardctl.sync(database, decks_dir=decks)
        cardctl.sync(database, decks_dir=decks)

        assert len(database.list_card_memory_states()) == 3

    def it_does_not_reset_learned_state_for_a_card_that_still_exists(self, tmp_path, database):
        """The cache is reconciled, not rebuilt. A second sync that zeroed
        stability would silently erase scheduling progress for every card."""
        decks = tmp_path / "decks"
        decks.mkdir()
        write_deck(decks, "a", "b", "c")
        cardctl.sync(database, decks_dir=decks)

        database.upsert_card_memory_state(
            {
                "card_key": "testdeck/a",
                "stability": 7.5,
                "difficulty": 5.0,
                "last_review": "2026-09-17T10:00:00",
                "due": "2026-09-25T10:00:00",
            }
        )
        cardctl.sync(database, decks_dir=decks)

        state = database.card_memory_state("testdeck/a")
        assert state is not None
        assert state["stability"] == 7.5, "sync reset a live card's learned state"


class DescribeDeletingACardFromTheJSON:
    """The plan's oracle: the cache follows the curriculum, history does not."""

    def it_drops_the_cache_row(self, tmp_path, database):
        decks = tmp_path / "decks"
        decks.mkdir()
        write_deck(decks, "a", "b", "c")
        cardctl.sync(database, decks_dir=decks)

        write_deck(decks, "a", "b")
        cardctl.sync(database, decks_dir=decks)

        keys = {s["card_key"] for s in database.list_card_memory_states()}
        assert keys == {"testdeck/a", "testdeck/b"}
        assert database.card_memory_state("testdeck/c") is None

    def it_keeps_the_review_history(self, tmp_path, database):
        """History outlives the curriculum — that is what makes these tables
        durable rather than derived. A learner who answered a card that was
        later retired still answered it."""
        decks = tmp_path / "decks"
        decks.mkdir()
        write_deck(decks, "a", "b", "c")
        cardctl.sync(database, decks_dir=decks)
        database.record_card_review(a_review("testdeck/c"))

        write_deck(decks, "a", "b")
        cardctl.sync(database, decks_dir=decks)

        history = database.list_card_reviews("testdeck/c")
        assert len(history) == 1, "sync deleted a review of a retired card"
        assert history[0]["grade"] == 3


class DescribeRetiringAReviewedCard:
    """Retiring a card the learner had actually learned is not routine churn.

    The cache row carries the learned stability, so dropping it destroys
    scheduling progress. The reviews survive, so it is recoverable in
    principle — but a rename looks exactly like a deletion here, and a silent
    count of "1 retired" gives the author no reason to look. atomctl's doctrine
    is to be loud before doing something destructive, so sync counts the
    retired cards that had been reviewed, separately from those that had not.
    """

    def it_counts_a_retired_card_that_was_never_reviewed_as_harmless(self, tmp_path, database):
        decks = tmp_path / "decks"
        decks.mkdir()
        write_deck(decks, "a", "b", "c")
        cardctl.sync(database, decks_dir=decks)

        write_deck(decks, "a", "b")
        counts = cardctl.sync(database, decks_dir=decks)

        assert counts["retired"] == 1
        assert counts["retired_with_progress"] == 0

    def it_reports_a_retired_card_that_had_learned_state(self, tmp_path, database):
        decks = tmp_path / "decks"
        decks.mkdir()
        write_deck(decks, "a", "b", "c")
        cardctl.sync(database, decks_dir=decks)
        database.upsert_card_memory_state(
            {
                "card_key": "testdeck/c",
                "stability": 9.9,
                "difficulty": 5.0,
                "last_review": "2026-09-01T00:00:00",
                "due": "2026-10-01T00:00:00",
            }
        )

        write_deck(decks, "a", "b")
        counts = cardctl.sync(database, decks_dir=decks)

        assert counts["retired_with_progress"] == 1, (
            "a card with learned stability was retired without being counted — "
            "a rename would destroy progress and look like routine churn"
        )

    def it_still_keeps_the_reviews(self, tmp_path, database):
        """Loud about the loss, but the underlying history is still not deleted."""
        decks = tmp_path / "decks"
        decks.mkdir()
        write_deck(decks, "a", "b", "c")
        cardctl.sync(database, decks_dir=decks)
        database.record_card_review(a_review("testdeck/c"))

        write_deck(decks, "a", "b")
        cardctl.sync(database, decks_dir=decks)

        assert len(database.list_card_reviews("testdeck/c")) == 1


class DescribeTheVersionGuard:
    """Inherited from ``atomctl`` (:667-680): refuse rather than risk a reseed."""

    def it_refuses_when_the_schema_version_is_skewed(self, tmp_path, database):
        decks = tmp_path / "decks"
        decks.mkdir()
        write_deck(decks, "a", "b", "c")

        database.connection.execute("PRAGMA user_version = 0")
        database.connection.commit()

        with pytest.raises(cardctl.SyncRefused) as caught:
            cardctl.sync(database, decks_dir=decks)
        assert "schema version" in str(caught.value)

    def it_writes_nothing_when_it_refuses(self, tmp_path, database):
        decks = tmp_path / "decks"
        decks.mkdir()
        write_deck(decks, "a", "b", "c")
        database.connection.execute("PRAGMA user_version = 0")
        database.connection.commit()

        with pytest.raises(cardctl.SyncRefused):
            cardctl.sync(database, decks_dir=decks)

        assert database.list_card_memory_states() == []


class DescribeTheCommandLine:
    """``main`` must enforce the same refusal ``sync`` does.

    Found by smoke-testing the real CLI after the unit tests above were green:
    ``main`` called ``migrate()`` first, which RUNS the destructive reseed and
    then sets ``user_version`` to current — so by the time the guard read the
    version there was no skew left to find, and the command reported success
    having done exactly what it exists to refuse. Every test above passed
    throughout, because they call ``sync`` directly and never go through
    ``main``. ``atomctl`` never had this bug: it reads the version in a
    subprocess and never migrates.
    """

    def it_refuses_a_skewed_database_instead_of_migrating_it(self, tmp_path, capsys):
        db_path = tmp_path / "skewed.sqlite3"
        database = ExerciseDB(db_path)
        database.migrate()
        database.connection.execute("PRAGMA user_version = 0")
        database.connection.commit()
        database.close()

        decks = tmp_path / "decks"
        decks.mkdir()
        write_deck(decks, "a", "b", "c")

        code = cardctl.main(
            ["cardctl", "sync", "--db", str(db_path), "--decks", str(decks)]
        )

        assert code == 1, "the CLI reported success on a database it should refuse"
        assert "refused" in capsys.readouterr().err

        after = ExerciseDB(db_path)
        assert after.schema_version() == 0, (
            "the CLI migrated a skewed database — the reseed it exists to "
            "refuse is exactly what it performed"
        )
        after.close()

    def it_syncs_a_current_database(self, tmp_path, capsys):
        db_path = tmp_path / "current.sqlite3"
        database = ExerciseDB(db_path)
        database.migrate()
        database.close()

        decks = tmp_path / "decks"
        decks.mkdir()
        write_deck(decks, "a", "b", "c")

        code = cardctl.main(
            ["cardctl", "sync", "--db", str(db_path), "--decks", str(decks)]
        )

        assert code == 0
        assert "3 cards" in capsys.readouterr().out

    def it_rejects_a_missing_db_argument(self, capsys):
        assert cardctl.main(["cardctl", "sync"]) == 2

    def it_tells_an_unmigrated_database_apart_from_a_skewed_one(self, tmp_path, capsys):
        """Both refuse, but for different reasons, so they give different advice.

        A database that has never been opened by the app is at version 0 with
        no tables. Telling its owner to 'resolve the version skew' sends them
        hunting a problem that does not exist; the fix is to launch the app.
        """
        decks = tmp_path / "decks"
        decks.mkdir()
        write_deck(decks, "a", "b", "c")

        code = cardctl.main(
            ["cardctl", "sync", "--db", str(tmp_path / "never-opened.sqlite3"),
             "--decks", str(decks)]
        )

        assert code == 1
        assert "never been migrated" in capsys.readouterr().err


class DescribeABadDeck:
    def it_refuses_to_sync_an_invalid_deck(self, tmp_path, database):
        """Validation is the loader's, so a deck CI would reject never reaches
        the cache — the DB cannot become the way a bad card ships."""
        decks = tmp_path / "decks"
        decks.mkdir()
        path = write_deck(decks, "a", "b", "c")
        deck = json.loads(path.read_text())
        deck["cards"][0]["answer"] = 9
        path.write_text(json.dumps(deck), encoding="utf-8")

        with pytest.raises(DeckValidationError) as caught:
            cardctl.sync(database, decks_dir=decks)
        assert "answer index 9 out of range" in str(caught.value)

        assert database.list_card_memory_states() == []
