"""The answer must not travel with the question.

RECALL asks the learner to produce a phrase from memory. If the payload that
carries the prompt also carries the answer, the exercise is gone — not because
any screen would show it, but because it *could*, and because the sidecar's
replies are readable by anything holding the pipe.

APPLY settled this already: withheld constraints never cross the wire
(``Sidecar.swift:109-113``, ``apply_problems.Withheld``), on the principle that
**a value the app never receives cannot be leaked by any view**, present or
future. That is stronger than view-level discipline, which every new screen has
to re-earn.

**Why these tests assert on values, not keys.** ``assert "back" not in payload``
is satisfied by renaming the key, which leaves the text in flight and the test
green — the loophole a prior judge found in APPLY slice 0
(``docs/superpowers/plans/2026-09-01-apply-slice-0-artifacts.md``). So the
assertion here serializes the payload and looks for the *strings themselves*.

**And why over every card, not an example.** One leaking card out of 133 is a
bug an example-based test finds only by luck. The corpus is small enough to walk
in full, so it is walked in full.
"""

from __future__ import annotations

import json

import pytest

from pyladder_sidecar.recall.deck import load_all_decks
from pyladder_sidecar.recall.reveal import card_question, card_reveal

ANSWER_KEYS = ("back", "why", "answer")


@pytest.fixture(scope="module")
def every_card():
    """Every authored card, so the property is checked against real content."""
    return [card for deck in load_all_decks() for card in deck.cards]


class DescribeCardQuestion:
    def it_never_carries_an_answer_string_for_any_authored_card(self, every_card) -> None:
        """The load-bearing property, over the whole corpus.

        Serialized and searched for the answer's own text: a renamed key still
        fails, which is the point.
        """
        assert every_card, "no decks loaded — the property would be vacuous"

        for card in every_card:
            payload = json.dumps(card_question(card), ensure_ascii=False)
            assert card.back not in payload, f"{card.card_key} leaked its back"
            for why in card.why:
                assert why not in payload, f"{card.card_key} leaked a why"

    def it_never_carries_an_answer_key_for_any_authored_card(self, every_card) -> None:
        """Belt to the braces above: the index must not travel either.

        For a multiple-choice card the correct index alone is the whole answer,
        and it is a number — so it would survive any search for answer *text*.
        """
        for card in every_card:
            payload = card_question(card)
            for key in ANSWER_KEYS:
                assert key not in payload, f"{card.card_key} carried '{key}'"

    def it_carries_no_field_that_identifies_the_correct_option(self, every_card) -> None:
        """The index, under ANY key name — the hole the two tests above leave.

        Measured, not supposed: ``options[answer] != back`` for all 64
        multiple-choice cards in the corpus, so the value search above cannot
        see a leaked index, and the key check is defeated by renaming the field.
        An adversarial review shipped the index as ``correct_index`` and all 18
        tests passed.

        So this asserts over *values* with no key privileged: no field of the
        question may equal the answer index, and no field may equal the correct
        option's text. ``blank`` is exempted — a cloze card's blank is authored
        prompt text, not a derived answer.

        The guard is deliberately broader than today's leak. Anything a future
        handler adds that happens to encode which option is right fails here,
        whatever it is called.
        """
        for card in every_card:
            if card.answer is None:
                continue
            correct_option = card.options[card.answer] if card.options else None
            for key, value in card_question(card).items():
                if key == "blank":
                    continue
                assert value != card.answer, f"{card.card_key} leaked the index as {key!r}"
                if correct_option is not None:
                    assert value != correct_option, (
                        f"{card.card_key} leaked the correct option as {key!r}"
                    )

    def it_carries_what_the_learner_needs_to_attempt_the_card(self, every_card) -> None:
        """Withholding is only correct if the question is still answerable.

        A payload stripped so far that the learner cannot attempt it would pass
        every assertion above, so the useful half is pinned too.
        """
        for card in every_card:
            payload = card_question(card)
            assert payload["card_key"] == card.card_key
            assert payload["front"] == card.front
            assert payload["shape"] == card.shape
            assert payload["tags"] == list(card.tags)
            assert payload["options"] == list(card.options)


class DescribeCardReveal:
    def it_returns_the_half_the_question_withheld(self, every_card) -> None:
        """After the learner has committed, everything is disclosed.

        The same reasoning as APPLY's post-submit disclosure: withholding after
        the attempt withholds from nobody, and the answer is the teaching
        content.
        """
        for card in every_card:
            payload = card_reveal(card)
            assert payload["card_key"] == card.card_key
            assert payload["back"] == card.back
            assert payload["why"] == list(card.why)
            assert payload["answer"] == card.answer
