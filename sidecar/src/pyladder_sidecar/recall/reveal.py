"""Split a card into the half the learner sees and the half they must produce.

The mode only works if the answer is absent from the question. APPLY reached the
same conclusion about its withheld constraints (``apply_problems.Withheld``,
``Sidecar.swift:109-113``): *a value the app never receives cannot be leaked by
any view*. That holds for views nobody has written yet, which no amount of
care inside a screen can promise.

**The question is built by naming what goes in, never by removing what must stay
out.** The difference matters on the day someone adds a field to ``Card``: an
allow-list ignores it until a human decides otherwise, whereas a
copy-then-delete would carry it to the learner and the test asserting on today's
field names would still pass.

Both halves are keyed by ``card_key`` so a reveal can be matched to the question
it answers without the caller tracking which card was in flight.
"""

from __future__ import annotations

from typing import Any

from pyladder_sidecar.recall import three_way
from pyladder_sidecar.recall.deck import Card


def card_question(card: Card) -> dict[str, Any]:
    """What the learner is shown: the prompt, and nothing that answers it.

    ``options`` travels because a multiple-choice card is unanswerable without
    it. The correct index does not — for that shape the index *is* the answer,
    and being a number it would survive any check that searched for answer text.
    """
    return {
        "card_key": card.card_key,
        "deck": card.deck,
        "shape": card.shape,
        "front": card.front,
        "options": list(card.options),
        "blank": card.blank,
        "tags": list(card.tags),
        # A three-way card's programs (E11): code the learner reads, never
        # what it prints, which the server finds by running it at reveal.
        "runs": three_way.question_runs(card.runs),
    }


def card_reveal(card: Card) -> dict[str, Any]:
    """The withheld half, released once the learner has committed.

    Full disclosure, on APPLY's reasoning: after the attempt, withholding
    withholds from nobody, and the explanation is the part worth reading.
    """
    return {
        "card_key": card.card_key,
        "back": card.back,
        "why": list(card.why),
        "answer": card.answer,
        "note": card.note,
    }
