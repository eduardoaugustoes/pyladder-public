#!/usr/bin/env python3
"""cardctl — reconcile the RECALL card cache against the decks in git.

Doctrine, inherited verbatim from ``atomctl`` (:4-9): the JSON in git is the
SOURCE OF TRUTH, the DB is a CACHE, and ``sync`` refuses to run if the schema
version would trigger a destructive reseed.

What that means concretely here, and it is the one thing to get right: the two
RECALL tables have different relationships to the curriculum.

``card_memory_state`` IS a cache. It holds one scheduling row per card that
currently exists, so a card deleted from a deck loses its row — nothing will
ever schedule it again, and leaving the row would keep a retired card in the
due queue forever.

``card_reviews`` is NOT a cache. It records that the learner sat down and
answered, which no edit to the curriculum can un-happen. Sync never deletes
from it. A retention curve computed a year from now reads reviews of cards
that no longer exist, and that is correct.

Sync is reconciliation, not a rebuild: a card that still exists keeps its
learned stability. Rebuilding would silently reset scheduling for every card on
every sync, which looks like nothing at all going wrong.

Usage:  cardctl.py sync [--db PATH] [--decks DIR]
Exit 0 on success, 1 on refusal or error, 2 on usage error.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "sidecar" / "src"))

from pyladder_sidecar.exercise_db import SCHEMA_VERSION, ExerciseDB
from pyladder_sidecar.recall.deck import load_all_decks

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _language


class SyncRefused(Exception):
    """Sync declined to touch the database. Nothing was written."""


def _has_recall_tables(database: ExerciseDB) -> bool:
    """Whether the card tables exist — the difference between a database that
    is version-skewed and one that has simply never been migrated."""
    found = database.connection.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name='card_memory_state'"
    ).fetchone()
    return found is not None


def sync(database: ExerciseDB, decks_dir: Path | None = None) -> dict[str, int]:
    """Reconcile the card cache with the decks on disk.

    Returns counts for the caller to print. Raises ``SyncRefused`` before any
    write if the schema version is skewed, and ``DeckValidationError`` (from the
    loader) if a deck would not pass CI — a bad card must not be able to reach
    the learner by way of the cache.
    """
    # Version guard FIRST, before the decks are even read: the refusal must be
    # about the database, and reading a deck cannot change whether it is safe
    # to write. Same guard as atomctl (:667-680).
    version = int(database.connection.execute("PRAGMA user_version").fetchone()[0])
    if version != SCHEMA_VERSION:
        # Two different situations reach here and they need different advice.
        # An unmigrated database (version 0, no tables) is not skew — it has
        # simply never been opened by the app. Telling its owner to "resolve
        # the version skew" sends them looking for a problem that is not there.
        unmigrated = version == 0 and not _has_recall_tables(database)
        remedy = (
            "this database has never been migrated — launch PyLadder once to "
            "create it, then sync"
            if unmigrated
            else "syncing now would risk a reseed; resolve the version skew first"
        )
        raise SyncRefused(
            f"schema version mismatch (db user_version={version}, "
            f"code SCHEMA_VERSION={SCHEMA_VERSION}) — {remedy}. NOTHING was written."
        )

    # Validation happens here, before any write, so a deck CI would reject
    # cannot be half-imported.
    decks = load_all_decks(decks_dir)
    live_keys = {card.card_key for deck in decks for card in deck.cards}

    cached_keys = {state["card_key"] for state in database.list_card_memory_states()}

    added = live_keys - cached_keys
    retired = cached_keys - live_keys

    # Counted BEFORE the delete, because afterwards the evidence is gone.
    # A retired card that was never reviewed costs nothing; one with learned
    # stability loses real scheduling progress, and a RENAME is indistinguishable
    # from a deletion here. The caller reports this rather than letting it pass
    # as a bare "1 retired".
    retired_with_progress = sum(
        1
        for state in database.list_card_memory_states()
        if state["card_key"] in retired and state["last_review"] is not None
    )

    with database.connection:
        for card_key in sorted(added):
            # A blank row: unreviewed. `card_memory_state` returning NULL
            # stability is what marks a card as never seen, and the scheduler
            # reads that rather than inventing a zeroed state.
            database.connection.execute(
                "INSERT OR IGNORE INTO card_memory_state (card_key) VALUES (?)",
                (card_key,),
            )
        for card_key in sorted(retired):
            # The cache row goes; the reviews do NOT. This asymmetry is the
            # whole point of two tables.
            database.connection.execute(
                "DELETE FROM card_memory_state WHERE card_key = ?", (card_key,)
            )

    return {
        "decks": len(decks),
        "cards": len(live_keys),
        "added": len(added),
        "retired": len(retired),
        "retired_with_progress": retired_with_progress,
    }


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="cardctl", description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    sync_parser = sub.add_parser("sync", help="reconcile the card cache with the decks")
    sync_parser.add_argument("--db", type=Path, default=None, help="path to the exercise DB")
    sync_parser.add_argument("--decks", type=Path, default=None, help="path to curriculum/decks")
    _language.add_arguments(sync_parser)

    args = parser.parse_args(argv[1:])

    if args.db is None:
        print("--db is required: cardctl will not guess which database to write", file=sys.stderr)
        return 2
    language = _language.from_args(args)
    try:
        _language.checked(args.db, language)
    except SystemExit as refusal:
        print(refusal.code, file=sys.stderr)
        return 1
    decks = args.decks or (language.curriculum.decks_dir() if _language.explicit(args) else None)

    database = ExerciseDB(args.db, curriculum=language.curriculum, expected_language=language.id)
    try:
        # The guard runs BEFORE migrate, not after. `migrate()` performs the
        # destructive reseed and then sets user_version to current, so calling
        # it first repairs the very skew the guard exists to detect — the
        # command would report success having done exactly what it refuses.
        # Found by smoke-testing the CLI while every unit test was green,
        # because they call `sync` directly. atomctl avoids this by reading the
        # version in a subprocess and never migrating.
        counts = sync(database, decks_dir=decks)
    except SyncRefused as refusal:
        print(f"refused: {refusal}", file=sys.stderr)
        return 1
    except Exception as exc:  # noqa: BLE001 — the CLI boundary reports, never traces
        print(f"error: {exc}", file=sys.stderr)
        return 1
    finally:
        database.close()

    print(
        f"synced: {counts['cards']} cards across {counts['decks']} deck(s) "
        f"({counts['added']} added, {counts['retired']} retired from the cache)"
    )
    print("history: card_reviews untouched — reviews outlive the curriculum")
    if counts["retired_with_progress"]:
        # Loud, and on stderr: this is the one outcome here that loses
        # something the learner earned.
        print(
            f"WARNING: {counts['retired_with_progress']} retired card(s) had "
            "learned scheduling state, which is now gone. If a card was RENAMED "
            "rather than removed, restore its old id and re-sync — the reviews "
            "are still in card_reviews.",
            file=sys.stderr,
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
