"""The RECALL deck loader: it must delegate its gates, not copy them.

The live deck is validated in CI by ``sidecar/tools/validate_decks.py``. A
loader that re-implements those rules would drift from it silently — passing a
card the tool rejects, or rejecting one it accepts — and the learner would meet
the difference mid-review. So the loader's job is to *call* the validator, and
the test for that is a mutation whose error message names the validator's own
gate. A second copy of the rules would word it differently.

The other half is the same reason ``apply_problems`` validates on load
(``apply_problems.py:302-306``): a malformed card is not a crash, it is a
review that teaches the wrong thing.
"""

from __future__ import annotations

import dataclasses
import json
from pathlib import Path

import pytest

from pyladder_sidecar.recall.deck import (
    Card,
    Deck,
    DeckValidationError,
    find_decks_dir,
    load_all_decks,
    load_deck,
)


def a_card(card_id: str = "c1", **overrides: object) -> dict[str, object]:
    """A minimal card that passes every gate, for a test to break one at a time."""
    card: dict[str, object] = {
        "id": card_id,
        "shape": "distinction",
        "front": f"Front for {card_id}?",
        "back": f"Back for {card_id}.",
        "options": ["Option one", "Option two", "Option tre"],
        "answer": 0,
        "why": ["Correct. Because.", "No, because.", "No, becausa."],
        "tags": ["t"],
    }
    card.update(overrides)
    return card


def a_deck(*cards: dict[str, object], **overrides: object) -> dict[str, object]:
    deck: dict[str, object] = {
        "deck": "testdeck",
        "title": "A test deck",
        "sources": [],
        "cards": list(cards) if cards else [a_card()],
    }
    deck.update(overrides)
    return deck


def write_deck(tmp_path: Path, deck: dict[str, object], name: str = "testdeck.json") -> Path:
    path = tmp_path / name
    path.write_text(json.dumps(deck), encoding="utf-8")
    return path


class DescribeLoadingACleanDeck:
    def it_loads_the_live_decks(self):
        """The deck that actually ships, loaded through the real path walk.

        The count is asserted as a floor, not a literal. Pinning it exactly
        made every card edit a test failure — it broke the moment ten
        questionnaire-technique cards were cut, reporting a deliberate
        curation decision as a defect. What this test is for is that the real
        deck parses through the real path walk; the floor catches a deck that
        silently loads empty or half, which is the failure that matters.
        """
        decks = {d.deck: d for d in load_all_decks()}
        assert set(decks) == {"backup"}
        assert len(decks["backup"].cards) >= 100

    def it_reads_the_deck_header(self, tmp_path):
        deck = load_deck(write_deck(tmp_path, a_deck()))
        assert isinstance(deck, Deck)
        assert deck.deck == "testdeck"
        assert deck.title == "A test deck"

    def it_reads_a_card(self, tmp_path):
        card = load_deck(write_deck(tmp_path, a_deck())).cards[0]
        assert isinstance(card, Card)
        assert card.id == "c1"
        assert card.shape == "distinction"
        assert card.options == ("Option one", "Option two", "Option tre")
        assert card.answer == 0

    def it_freezes_the_dataclasses(self, tmp_path):
        """Frozen like ``ApplyProblem`` (apply_problems.py:73): a card handed to
        the wire must not be mutable by whatever holds it."""
        deck = load_deck(write_deck(tmp_path, a_deck()))
        with pytest.raises(dataclasses.FrozenInstanceError):
            deck.cards[0].answer = 2  # type: ignore[misc]


class DescribeDelegatingToTheValidator:
    """The oracle the plan names: mutate a card so exactly one gate fires, and
    assert the raised message is the validator's own wording."""

    def it_raises_the_validators_words_for_a_bad_answer_index(self, tmp_path):
        path = write_deck(tmp_path, a_deck(a_card(answer=7)))
        with pytest.raises(DeckValidationError) as caught:
            load_deck(path)
        assert "answer index 7 out of range" in str(caught.value)

    def it_raises_the_validators_words_for_too_few_options(self, tmp_path):
        card = a_card(options=["One", "Two"], why=["Correct. A.", "No, b."])
        with pytest.raises(DeckValidationError) as caught:
            load_deck(write_deck(tmp_path, a_deck(card)))
        assert "minimum is 3" in str(caught.value)

    def it_raises_the_validators_words_for_a_misplaced_correct_prefix(self, tmp_path):
        """The gate that exists because a card once shipped pointing at the
        wrong option while passing every other check."""
        card = a_card(why=["No, because.", "Correct. Because.", "No, becausa."])
        with pytest.raises(DeckValidationError) as caught:
            load_deck(write_deck(tmp_path, a_deck(card)))
        assert "disagree about which option is right" in str(caught.value)

    def it_raises_for_a_duplicate_id(self, tmp_path):
        deck = a_deck(a_card("dup"), a_card("dup", front="A different front?"))
        with pytest.raises(DeckValidationError) as caught:
            load_deck(write_deck(tmp_path, deck))
        assert "duplicate id" in str(caught.value)

    def it_reports_the_corpus_wide_answer_position_gate(self, tmp_path):
        """Not a per-card rule, so a loader validating card-by-card would miss
        it. This is the gate that fired three times while the deck was authored.
        """
        cards = [a_card(f"c{n}") for n in range(5)]
        with pytest.raises(DeckValidationError) as caught:
            load_deck(write_deck(tmp_path, a_deck(*cards)))
        assert "position alone scores the deck" in str(caught.value)


class DescribeMalformedFiles:
    def it_raises_for_unreadable_json(self, tmp_path):
        path = tmp_path / "broken.json"
        path.write_text("{not json", encoding="utf-8")
        with pytest.raises(DeckValidationError):
            load_deck(path)

    def it_raises_for_a_deck_with_no_cards(self, tmp_path):
        with pytest.raises(DeckValidationError) as caught:
            load_deck(write_deck(tmp_path, a_deck(cards=[])))
        assert "no cards" in str(caught.value)

    def it_raises_when_the_deck_name_is_missing(self, tmp_path):
        deck = a_deck()
        del deck["deck"]
        with pytest.raises(DeckValidationError) as caught:
            load_deck(write_deck(tmp_path, deck))
        assert "deck" in str(caught.value)


class DescribeTheCardKey:
    """``<deck>/<card id>`` is the storage key, so it is the loader's business
    to mint it — a caller doing the concatenation would let two callers disagree.
    """

    def it_is_the_deck_name_and_the_card_id(self, tmp_path):
        card = load_deck(write_deck(tmp_path, a_deck())).cards[0]
        assert card.card_key == "testdeck/c1"

    def it_is_unique_across_the_live_deck(self):
        cards = [c for d in load_all_decks() for c in d.cards]
        assert len({c.card_key for c in cards}) == len(cards)


class DescribeFindingTheDecksDir:
    def it_walks_up_to_the_curriculum(self):
        """Same walk as ``apply_problems.find_problems_path`` (:286-300): the
        sidecar runs from wherever the app launched it, so neither the CWD nor
        an installed package path can be assumed."""
        found = find_decks_dir()
        assert found.is_dir()
        assert found.name == "decks"
        assert (found / "backup.json").is_file()
