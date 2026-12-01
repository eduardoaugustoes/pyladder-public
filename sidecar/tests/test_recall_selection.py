"""Which card comes next, and in what order.

RECALL deliberately does NOT reuse ``catalog.due_atoms``. That ordering is
climb-first for a ladder — it walks prerequisites (``catalog.py:58-72``) — and
cards have no prerequisites, so applying it would impose a dependency order on
material that has none.

The ordering RECALL wants is the opposite of CODE's: **reviews before new
material**. A card you have never seen has retrievability 1.0 by definition
(``scheduler.py:105-108``), so sorting by retrievability ascending puts the
half-forgotten cards first and the untouched ones last. That is the intent —
the mode exists to stop knowledge decaying, not to march through a deck.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from pyladder_sidecar.recall.deck import Card
from pyladder_sidecar.recall.selection import due_cards

NOW = datetime(2026, 9, 17, 12, 0, tzinfo=UTC)


def _card(card_id: str, *, deck: str = "backup", tags: tuple[str, ...] = ("rpo",)) -> Card:
    return Card(
        id=card_id,
        deck=deck,
        shape="recall",
        front=f"front {card_id}",
        back=f"back {card_id}",
        options=(),
        answer=None,
        why=(),
        blank=None,
        tags=tags,
        note=None,
    )


def _state(
    card_key: str,
    *,
    due: datetime | None,
    stability: float = 4.0,
    reviewed_days_ago: float = 7,
) -> dict[str, object]:
    """A reviewed card's stored state.

    ``reviewed_days_ago`` is separate from ``due`` on purpose. Retrievability is
    a function of elapsed time since the last review and the card's stability —
    ``due`` never enters it (``scheduler.py:102-110``). A fixture that varies
    only ``due`` produces cards that are ordered differently but decay
    identically, which is how the first draft of these tests asserted an order
    the scheduler had no way to produce.
    """
    return {
        "card_key": card_key,
        "stability": stability,
        "difficulty": 6.0,
        "last_review": (NOW - timedelta(days=reviewed_days_ago)).isoformat(),
        "due": due.isoformat() if due is not None else None,
    }


class DescribeDueCards:
    def it_offers_reviews_before_material_never_seen(self) -> None:
        """Overdue, then due-now, then never-reviewed.

        The plan's oracle: the untouched card sorts last because its
        retrievability is 1.0, not because of any tiebreak.

        The two reviewed cards are separated by *when they were last reviewed*,
        not by their due dates — see ``_state``. Naming them "overdue" and
        "due-now" describes the schedule the learner sees; what actually orders
        them is the longer decay behind the first.
        """
        overdue = _card("overdue")
        due_now = _card("due-now")
        unseen = _card("unseen")
        states = {
            "backup/overdue": _state(
                "backup/overdue", due=NOW - timedelta(days=10), reviewed_days_ago=30
            ),
            "backup/due-now": _state("backup/due-now", due=NOW, reviewed_days_ago=3),
        }

        selected = due_cards([overdue, due_now, unseen], states, now=NOW)

        assert [card.id for card in selected] == ["overdue", "due-now", "unseen"]

    def it_excludes_a_card_that_is_not_due_yet(self) -> None:
        """A card due tomorrow is absent entirely, not merely last.

        Showing it early would shorten the interval FSRS just chose, which is
        the one thing a scheduler must not have done behind its back.
        """
        tomorrow = _card("tomorrow")
        states = {"backup/tomorrow": _state("backup/tomorrow", due=NOW + timedelta(days=1))}

        assert due_cards([tomorrow], states, now=NOW) == []

    def it_treats_a_state_row_with_no_due_date_as_due(self) -> None:
        """``cardctl`` reconcile inserts a bare row (``tools/cardctl.py:107-112``).

        That row exists but carries no schedule, so it is a card awaiting its
        first review — indistinguishable, for selection, from one with no row
        at all. Reading a NULL ``due`` as "not due" would hide every freshly
        reconciled card until someone reviewed it, which nothing would prompt.
        """
        reconciled = _card("reconciled")
        states = {"backup/reconciled": _state("backup/reconciled", due=None)}

        assert [card.id for card in due_cards([reconciled], states, now=NOW)] == ["reconciled"]

    def it_ranks_a_reviewed_card_that_has_no_due_date(self) -> None:
        """A ``last_review`` with a NULL ``due`` must not crash the ranking.

        ``Scheduler._to_card`` branches on ``last_review`` alone
        (``scheduler.py:113-123``) and then parses ``due`` unguarded, so this
        row raises ``TypeError`` inside the scheduler. It is reachable — a NULL
        ``due`` counts as due here — so selection stands the card in as due now
        rather than letting an exception reach the wire.
        """
        stranded = _card("stranded")
        states = {"backup/stranded": _state("backup/stranded", due=None, reviewed_days_ago=30)}

        selected = due_cards([stranded], states, now=NOW)

        assert [card.id for card in selected] == ["stranded"]

    def it_reads_a_stored_timestamp_that_carries_no_timezone(self) -> None:
        """Older rows have no zone, and one of them must not fell the queue.

        ``timeutil.to_aware_utc`` exists for exactly this (``timeutil.py:1-10``)
        and three siblings already route through it
        (``constellation.py:108``, ``lifetime.py:246``, ``stability.py``). A bare
        ``fromisoformat`` here raised ``TypeError: can't compare offset-naive and
        offset-aware datetimes``, and since the predicate runs over every card,
        one such row took down ``recall_next`` and ``recall_decks`` together
        rather than skipping a single card.
        """
        naive = _card("naive")
        states = {
            "backup/naive": {
                "card_key": "backup/naive",
                "stability": 4.0,
                "difficulty": 6.0,
                "last_review": "2026-09-10T12:00:00",
                "due": "2026-09-16T12:00:00",
            }
        }

        assert [card.id for card in due_cards([naive], states, now=NOW)] == ["naive"]

    def it_breaks_a_retrievability_tie_by_tag_then_id(self) -> None:
        """Ties must be ordered, not arbitrary.

        Three never-reviewed cards all sit at retrievability 1.0. Without an
        explicit tiebreak the order would follow dict iteration and change
        between runs, so a learner could not resume where they left off.
        """
        cards = [
            _card("zeta", tags=("rto",)),
            _card("alpha", tags=("rto",)),
            _card("beta", tags=("backup-window",)),
        ]

        selected = due_cards(cards, {}, now=NOW)

        assert [card.id for card in selected] == ["beta", "alpha", "zeta"]

    def it_orders_a_more_decayed_card_ahead_of_a_fresher_one(self) -> None:
        """Both overdue, so only retrievability separates them.

        The weaker memory is the one worth the learner's next minute.
        """
        decayed = _card("decayed")
        fresher = _card("fresher")
        states = {
            "backup/decayed": _state(
                "backup/decayed", due=NOW - timedelta(days=30), stability=1.0
            ),
            "backup/fresher": _state(
                "backup/fresher", due=NOW - timedelta(days=1), stability=50.0
            ),
        }

        selected = due_cards([fresher, decayed], states, now=NOW)

        assert [card.id for card in selected] == ["decayed", "fresher"]
