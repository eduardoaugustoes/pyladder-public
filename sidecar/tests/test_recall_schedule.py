"""The card/FSRS boundary: a ``card_memory_state`` row is scheduling input only.

``Scheduler`` is typed against ``MemoryState``, whose ``atom_id`` is an ``int``
(``exercise_db.py:62-70``). RECALL cards are keyed by a TEXT ``card_key``, so
something has to bridge the two, and the plan's C2 binds *how*: convert at the
boundary with a placeholder id, never widen ``MemoryState`` and never mint a
synthetic int id per card.

That is safe because ``atom_id`` is opaque to the FSRS math — ``_to_card``
(``scheduler.py:113-123``) never reads it and ``review`` (``:97``) echoes it
back untouched.

That opacity is also why the obvious test here is a trap, and the file is shaped
around avoiding it. "Two cards, same memory, same grade, same schedule" passes
whatever this module writes into the field, so it cannot catch a derived id —
mutation confirmed it green. It is kept below as a guard on *the scheduler*, and
the binding C2 actually makes is asserted separately against the constructed
value.
"""

from __future__ import annotations

from datetime import UTC, datetime

from pyladder_sidecar.recall.schedule import (
    UNREAD_ATOM_ID,
    memory_state_for,
    state_row_for,
)
from pyladder_sidecar.scheduler import Grade, Scheduler

REVIEWED_AT = datetime(2026, 9, 17, 12, 0, tzinfo=UTC)


def _reviewed_row(card_key: str) -> dict[str, object]:
    """A card already seen once, so the scheduler takes its Review branch."""
    return {
        "card_key": card_key,
        "stability": 4.5,
        "difficulty": 6.25,
        "last_review": "2026-09-10T12:00:00+00:00",
        "due": "2026-09-17T12:00:00+00:00",
    }


class DescribeMemoryStateFor:
    def it_carries_the_four_scheduling_fields_across(self) -> None:
        state = memory_state_for(_reviewed_row("backup/rpo"))

        assert state.stability == 4.5
        assert state.difficulty == 6.25
        assert state.last_review == "2026-09-10T12:00:00+00:00"
        assert state.due == "2026-09-17T12:00:00+00:00"

    def it_reads_a_never_reviewed_card_as_having_no_memory(self) -> None:
        """A blank row is the unreviewed case, not a zeroed one.

        ``cardctl`` inserts a bare ``card_key`` row on reconcile
        (``tools/cardctl.py:111``), so NULL columns are the normal shape of a
        card nobody has answered yet — and ``retrievability`` keys off
        ``last_review is None`` to return 1.0 (``scheduler.py:105-108``).
        """
        state = memory_state_for({"card_key": "backup/rpo"})

        assert state.stability is None
        assert state.difficulty is None
        assert state.last_review is None
        assert state.due is None

    def it_uses_a_fixed_placeholder_rather_than_deriving_one_from_the_key(self) -> None:
        """C2's actual binding, asserted where it can fail.

        The obvious test here — two keys, same memory, same grade, assert the
        schedules match — is vacuous: ``atom_id`` is unread by the scheduler
        (``scheduler.py:113-123``), so that assertion holds no matter what this
        module puts in the field. Mutating the id to ``hash(card_key)`` left it
        green, which is the same loophole a prior judge found in APPLY slice 0.

        So this asserts the constructed value directly. A derived id is not a
        wrong *answer* today — it is a latent one, safe only while nobody reads
        the field, and the point of C2 is to not depend on that.
        """
        first = memory_state_for(_reviewed_row("backup/rpo"))
        second = memory_state_for(_reviewed_row("zzz-other-deck/some-other-card"))

        assert first.atom_id == second.atom_id == UNREAD_ATOM_ID

    def it_schedules_two_cards_identically_when_their_memory_is_identical(self) -> None:
        """The property C2 relies on, pinned against a scheduler change.

        This cannot fail through a defect in *this* module (see above). It is a
        regression guard on ``Scheduler``: if it ever started reading
        ``atom_id``, a learner's interval would depend on which deck a card sat
        in, and this fails instead.
        """
        scheduler = Scheduler()

        first = scheduler.review(
            memory_state_for(_reviewed_row("backup/rpo")),
            Grade.GOOD,
            review_datetime=REVIEWED_AT,
        )
        second = scheduler.review(
            memory_state_for(_reviewed_row("zzz-other-deck/some-other-card")),
            Grade.GOOD,
            review_datetime=REVIEWED_AT,
        )

        assert first.memory_state.stability == second.memory_state.stability
        assert first.memory_state.difficulty == second.memory_state.difficulty
        assert first.memory_state.due == second.memory_state.due
        assert first.next_interval_days == second.next_interval_days


class DescribeStateRowFor:
    def it_rekeys_the_scheduled_result_by_card_key(self) -> None:
        """The return trip: FSRS output goes back to storage under the card's key.

        ``upsert_card_memory_state`` (``exercise_db.py:574``) reads exactly these
        five keys, so this is the shape that must come back — with the
        placeholder id dropped rather than persisted.
        """
        scheduler = Scheduler()
        result = scheduler.review(
            memory_state_for(_reviewed_row("backup/rpo")),
            Grade.GOOD,
            review_datetime=REVIEWED_AT,
        )

        row = state_row_for("backup/rpo", result.memory_state)

        assert row["card_key"] == "backup/rpo"
        assert row["stability"] == result.memory_state.stability
        assert row["difficulty"] == result.memory_state.difficulty
        assert row["last_review"] == result.memory_state.last_review
        assert row["due"] == result.memory_state.due
        assert "atom_id" not in row
