"""Choose the next cards to review, weakest memory first.

``catalog.due_atoms`` is deliberately not reused. It orders a *ladder*, walking
prerequisites so a learner climbs in a legal sequence (``catalog.py:58-72``).
Cards have no prerequisites — a deck is a flat body of vocabulary — so that
ordering would invent a dependency structure and then obey it.

**Reviews come before new material**, which is the reverse of CODE. A card never
answered has retrievability 1.0 (``scheduler.py:105-108``), so ascending
retrievability naturally sinks untouched cards below every decaying one. This is
the mode's whole purpose: it exists to arrest forgetting before a conversation,
not to advance through a deck.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from pyladder_sidecar.recall.deck import Card
from pyladder_sidecar.recall.schedule import memory_state_for
from pyladder_sidecar.scheduler import Scheduler
from pyladder_sidecar.timeutil import to_aware_utc


def _is_due(state: dict[str, Any] | None, now: datetime) -> bool:
    """Whether a card is available to review at ``now``.

    Three shapes mean due, and they are genuinely one case: no stored row, a row
    with no ``due`` (what ``cardctl`` reconcile inserts — ``tools/cardctl.py``
    :107-112), and a row whose ``due`` has passed. The first two are cards
    awaiting a first review; treating a NULL ``due`` as "not due" would hide
    every freshly reconciled card behind a review that nothing would ever
    prompt.
    """
    if state is None:
        return True
    due = state.get("due")
    if due is None:
        return True
    # Through to_aware_utc, never a bare fromisoformat. Stored timestamps may
    # carry a Z, a numeric offset, or no zone at all on older rows
    # (``timeutil.py:1-10``), and comparing a naive one against an aware ``now``
    # raises TypeError. Because this predicate runs over every card, one such
    # row would take down recall_next and recall_decks together rather than
    # skipping a single card.
    return to_aware_utc(str(due)) <= now


def due_cards(
    cards: list[Card],
    states: dict[str, dict[str, Any]],
    *,
    now: datetime,
    scheduler: Scheduler | None = None,
) -> list[Card]:
    """Cards reviewable at ``now``, most-decayed first.

    The tiebreak on ``(tags, id)`` is not cosmetic. Never-reviewed cards all
    share retrievability 1.0, so without it their order would follow whatever
    the caller's iteration happened to produce and shuffle between runs — a
    learner could not stop mid-deck and resume where they were. Tag before id
    keeps a run of related vocabulary together.
    """
    return [card for _, card in ranked_due(cards, states, now=now, scheduler=scheduler)]


def ranked_due(
    cards: list[Card],
    states: dict[str, dict[str, Any]],
    *,
    now: datetime,
    scheduler: Scheduler | None = None,
) -> list[tuple[float, Card]]:
    """:func:`due_cards` with each card's retrievability, the first sort key.

    The app merges the heads of several sidecars' queues (spec §5.1), and it can
    only reproduce this order if it is sent the key the order is built from.
    """
    engine = scheduler or Scheduler()
    ranked = [
        (
            _retrievability(engine, states.get(card.card_key), now),
            card.tags,
            card.id,
            card,
        )
        for card in cards
        if _is_due(states.get(card.card_key), now)
    ]
    ranked.sort(key=lambda row: (row[0], row[1], row[2]))
    return [(row[0], row[3]) for row in ranked]


def _retrievability(engine: Scheduler, state: dict[str, Any] | None, now: datetime) -> float:
    """How well the card is still held, 1.0 if it has never been answered.

    A row with a ``last_review`` but no ``due`` has to be handled here rather
    than passed through. ``Scheduler._to_card`` branches only on
    ``last_review`` (``scheduler.py:113-123``) and then calls
    ``datetime.fromisoformat`` on ``due`` unguarded, so such a row raises
    ``TypeError`` — found by this module's tests, not in production.

    The row is reachable: ``_is_due`` counts a NULL ``due`` as due, and nothing
    stops a state row carrying a review timestamp without a schedule. Standing
    the card in as due *now* is the truthful reading — it has no future date, so
    it is owed a review at once — and it keeps the repair local instead of
    changing a scheduler that four other subjects depend on.
    """
    if state is None:
        return 1.0
    if state.get("due") is None:
        state = {**state, "due": now.isoformat()}
    else:
        # Normalized for the same reason ``_is_due`` normalizes: the scheduler
        # parses these two strings with a bare ``fromisoformat``
        # (``scheduler.py:118-122``), so a naive stored row reaches py-fsrs and
        # fails there instead of here.
        state = {**state, "due": to_aware_utc(str(state["due"])).isoformat()}
    if state.get("last_review") is not None:
        state = {**state, "last_review": to_aware_utc(str(state["last_review"])).isoformat()}
    return engine.retrievability(memory_state_for(state), now)


def twin_is_ready(attempts: list[tuple[str, bool]], now: datetime) -> bool:
    """Whether a reading twin may be served, given its atom's ``(ts, passed)`` attempts.

    Two conditions (spec §6 step 4): the atom has passed at least once, and its
    latest attempt is not on ``now``'s local calendar day, so reading what you
    just wrote is never the same session's echo. Timestamps are compared
    parsed, not as strings, because stored rows mix ``Z`` and offsets.
    """
    if not any(passed for _, passed in attempts):
        return False
    latest = max(to_aware_utc(ts) for ts, _ in attempts)
    return latest.astimezone().date() != now.astimezone().date()
