"""Bridge a ``card_memory_state`` row to the FSRS scheduler and back.

``Scheduler`` speaks ``MemoryState``, whose ``atom_id`` is an ``int``
(``exercise_db.py:62-70``). RECALL cards are keyed by TEXT — ``"<deck>/<id>"``
— because keying them by an atom id would put a learner's review history behind
``memory_state``'s ``ON DELETE CASCADE`` and a curriculum reseed would take it
(``exercise_db.py:259-281``).

Both facts are fixed, so the conversion happens here and nowhere else. The
alternative — widening ``MemoryState`` to carry either kind of key, or minting a
synthetic int per card — was rejected: the first spreads a RECALL concern
through the atom scheduler that every other caller then has to ignore, and the
second makes the FSRS result depend on a derived number, which is only safe for
as long as nobody reads it.

**Why a placeholder id is sound.** ``atom_id`` is opaque to the FSRS math:
``_to_card`` (``scheduler.py:113-123``) reads only ``last_review``,
``stability``, ``difficulty`` and ``due``, and ``review`` (``:97``) echoes the
id back untouched. So the scheduling function is entirely
``(stability, difficulty, last_review, due, grade, when)``. The ``0`` below is
carried through unread and dropped on the way out.

That is a claim about someone else's module, so it is pinned by a test rather
than trusted: two cards with identical memory and identical grades must schedule
identically (``tests/test_recall_schedule.py``). If a future scheduler change
started reading the id, that assertion fails instead of a learner quietly
getting intervals that depend on which deck a card sits in.
"""

from __future__ import annotations

from typing import Any

from pyladder_sidecar.exercise_db import MemoryState

UNREAD_ATOM_ID = 0


def memory_state_for(row: dict[str, Any]) -> MemoryState:
    """A stored card row as scheduling input.

    A row whose columns are NULL is a card nobody has answered yet — the shape
    ``cardctl`` inserts on reconcile (``tools/cardctl.py:107-112``) — and it
    passes straight through, because ``retrievability`` already treats a missing
    ``last_review`` as unreviewed (``scheduler.py:105-108``).
    """
    return MemoryState(
        atom_id=UNREAD_ATOM_ID,
        stability=row.get("stability"),
        difficulty=row.get("difficulty"),
        last_review=row.get("last_review"),
        due=row.get("due"),
    )


def state_row_for(card_key: str, memory_state: MemoryState) -> dict[str, Any]:
    """A scheduled result as a storage row, rekeyed by the card.

    The placeholder id is dropped here rather than persisted: the only durable
    identity a card has is its ``card_key``, and writing a ``0`` alongside it
    would invite a later reader to believe it meant something.
    """
    return {
        "card_key": card_key,
        "stability": memory_state.stability,
        "difficulty": memory_state.difficulty,
        "last_review": memory_state.last_review,
        "due": memory_state.due,
    }
