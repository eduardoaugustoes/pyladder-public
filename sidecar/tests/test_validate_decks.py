"""Tests for the RECALL deck validator.

Nothing in a deck is executable, so no grader can catch a wrong card — the
learner self-rates against a revealed answer. Structural defects are the only
class a tool can catch, which makes each gate the deck's only mechanical
defence and makes a silently-passing gate worse than no gate.

So every test here builds a deck that is clean except for ONE defect, and
asserts two things: the gate fires, and it fires for THAT card. A gate proven
only by "the deck failed" would pass even if it were reporting the wrong row.

The gates, and why each exists:

``option length spread``   the correct option visibly longer than its
                          distractors — a formatting tell that scores the card
                          without teaching anything
``answer index``          out of range, or explanations that do not line up
``option count``          fewer than three, where a lucky guess and knowing are
                          indistinguishable
``cloze coherence``       a blank absent from its back is unanswerable; a blank
                          present in its front gives itself away
``uniqueness``            a duplicate id or front doubles a fact's queue weight
``field discipline``      derived or unknown fields, which get silently dropped
``answer position``       corpus-wide: answers clustered at one index make the
                          deck scoreable without reading the options

The position gate carries its own history. ``validate_concepts.py`` records it
firing once before on authored quiz content, and it fired twice more while this
deck was written — a first draft with every answer at index 1, and a rebalanced
draft still at 68%. It is the one gate no per-card rule can replace, so it is
tested at the boundary rather than only well past it.
"""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
_spec = importlib.util.spec_from_file_location(
    "validate_decks", REPO / "sidecar" / "tools" / "validate_decks.py"
)
validate_decks = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(validate_decks)


def a_card(card_id: str = "c1", **overrides) -> dict:
    """A clean three-option card. Override one field to build one defect."""
    card = {
        "id": card_id,
        "shape": "distinction",
        "front": f"Front for {card_id}?",
        "back": "The answer, stated plainly.",
        "options": ["Option one here", "Option two here", "Option three er"],
        "answer": 0,
        "why": ["Correct. Because.", "No, because that.", "No, because this."],
    }
    card.update(overrides)
    return card


@pytest.fixture
def deck(tmp_path):
    """Write a deck to disk and return the problems the validator reports."""

    def check(cards: list[dict], show_answers: bool = False) -> list[str]:
        path = tmp_path / "deck.json"
        path.write_text(json.dumps({"deck": "d", "title": "T", "cards": cards}))
        return validate_decks.check_deck(path, show_answers)

    return check


class DescribeACleanDeck:
    def it_reports_nothing(self, deck):
        assert deck([a_card("c1"), a_card("c2", front="Another front?")]) == []


class DescribeOptionLengthSpread:
    def it_rejects_a_correct_option_longer_than_its_distractors(self, deck):
        problems = deck(
            [a_card(options=["x", "Option two here", "Option three er"], answer=1)]
        )
        assert any("length spread" in p and "'c1'" in p for p in problems)

    def it_allows_a_spread_at_the_threshold(self, deck):
        # Exactly MAX_OPTION_LENGTH_SPREAD apart: the boundary is inclusive, so a
        # deck sitting on it is not rejected.
        short = "a" * 10
        longest = "b" * (10 + validate_decks.MAX_OPTION_LENGTH_SPREAD)
        assert deck([a_card(options=[short, longest, "c" * 10], answer=0)]) == []


class DescribeAnswerIndex:
    def it_rejects_an_index_past_the_last_option(self, deck):
        assert any("out of range" in p for p in deck([a_card(answer=3)]))

    def it_rejects_explanations_that_do_not_line_up_with_options(self, deck):
        problems = deck([a_card(why=["Correct. Because.", "Only two."])])
        assert any("2 explanations for 3 options" in p for p in problems)


class DescribeOptionCount:
    def it_rejects_a_two_option_card(self, deck):
        problems = deck(
            [a_card(options=["Option one here", "Option two here"],
                    why=["Correct. Because.", "No, because that."])]
        )
        assert any("minimum is 3" in p for p in problems)

    def it_rejects_duplicate_options(self, deck):
        same = "Option one here"
        assert any("duplicate options" in p for p in deck([a_card(options=[same, same, same])]))


class DescribeClozeCoherence:
    def it_rejects_a_blank_that_is_not_in_the_back(self, deck):
        card = a_card(shape="cloze", blank="absent", options=None, answer=None, why=None)
        del card["options"], card["answer"], card["why"]
        assert any("is not in its back" in p for p in deck([card]))

    def it_rejects_a_blank_that_appears_in_its_own_front(self, deck):
        card = a_card(
            shape="cloze",
            front="The answer is plainly what?",
            back="The answer, stated plainly.",
            blank="plainly",
        )
        del card["options"], card["answer"], card["why"]
        assert any("appears in its own front" in p for p in deck([card]))

    def it_accepts_a_blank_present_in_the_back_and_absent_from_the_front(self, deck):
        card = a_card(shape="cloze", front="Stated how?", blank="plainly")
        del card["options"], card["answer"], card["why"]
        assert deck([card]) == []


class DescribeShapeCoherence:
    def it_rejects_a_distinction_with_no_options(self, deck):
        card = a_card()
        del card["options"], card["answer"], card["why"]
        assert any("distinction without options" in p for p in deck([card]))

    def it_rejects_an_unknown_shape(self, deck):
        assert any("unknown shape" in p for p in deck([a_card(shape="riddle")]))


class DescribeUniqueness:
    def it_rejects_a_duplicate_id(self, deck):
        problems = deck([a_card("c1"), a_card("c1", front="Different front?")])
        assert any("duplicate id" in p for p in problems)

    def it_rejects_a_duplicate_front(self, deck):
        # Distinct ids, one shared front: two cards for one fact, which would
        # double its weight in the review queue.
        shared = "The same question, asked twice?"
        problems = deck([a_card("c1", front=shared), a_card("c2", front=shared)])
        assert any("duplicate front" in p and "'c2'" in p for p in problems)


class DescribeFieldDiscipline:
    def it_rejects_a_derived_field(self, deck):
        assert any("derived field 'created'" in p for p in deck([a_card(created="2026-09-17")]))

    def it_rejects_an_unknown_field(self, deck):
        assert any("unknown fields" in p for p in deck([a_card(difficulty=3)]))

    def it_rejects_a_card_missing_a_required_field(self, deck):
        card = a_card()
        del card["back"]
        assert any("missing required ['back']" in p for p in deck([card]))


class DescribeAnswerPosition:
    """The corpus-wide gate — the one no per-card rule can replace."""

    def _spread(self, answers: list[int]) -> list[dict]:
        """Cards differing only in which index holds the answer.

        The `Correct.` marker moves with the index, so these decks are clean
        except for the position distribution under test.
        """
        cards = []
        for i, answer in enumerate(answers):
            why = ["No, because that." for _ in range(3)]
            why[answer] = "Correct. Because."
            cards.append(a_card(f"c{i}", front=f"Front {i}?", answer=answer, why=why))
        return cards

    def it_rejects_every_answer_sharing_one_index(self, deck):
        problems = deck(self._spread([1, 1, 1, 1]))
        assert any("position alone scores the deck" in p for p in problems)

    def it_allows_a_balanced_spread(self, deck):
        assert deck(self._spread([0, 1, 2, 0, 1, 2])) == []

    def it_stays_silent_below_four_questions(self, deck):
        # Three cards at one index is not evidence of a tell; the threshold
        # exists so a deck cannot fail before it has enough questions to judge.
        assert deck(self._spread([1, 1, 1])) == []

    def it_fires_just_past_the_share_threshold(self, deck):
        # 7 of 10 is 70%, the first whole-card step past 60% at this size.
        problems = deck(self._spread([1] * 7 + [0, 2, 0]))
        assert any("(70%)" in p for p in problems)

    def it_allows_a_share_at_the_threshold(self, deck):
        # Exactly 60% — the gate rejects only what exceeds it.
        assert deck(self._spread([1] * 6 + [0, 0, 2, 2])) == []


class DescribeMalformedInput:
    """A validator that throws reports nothing, which is the failure it prevents.

    Deck JSON is authored by hand and by agents, so every field is untrusted.
    These run with ``show_answers`` on, because review output indexes into the
    very fields a malformed deck corrupts.
    """

    @pytest.mark.parametrize(
        "cards",
        [
            pytest.param(["not an object"], id="card-is-text"),
            pytest.param([None], id="card-is-null"),
            pytest.param([a_card(front=None)], id="front-is-null"),
            pytest.param([a_card(options={"a": 1})], id="options-is-an-object"),
            pytest.param([a_card(options=[1, 2, 3])], id="options-are-numbers"),
            pytest.param([a_card(why="not a list")], id="why-is-text"),
            pytest.param(
                [{"id": "a", "shape": "cloze", "front": "f", "back": "b", "blank": 7}],
                id="blank-is-a-number",
            ),
        ],
    )
    def it_reports_rather_than_throwing(self, deck, cards):
        assert deck(cards, show_answers=True) != []

    def it_accepts_a_bare_list_of_cards(self, tmp_path):
        # apply-problems.json ships as a bare list, and validate_concepts.py
        # tolerates the shape — rejecting it here would disagree with siblings.
        path = tmp_path / "bare.json"
        path.write_text(json.dumps([a_card("c1")]))
        assert validate_decks.check_deck(path, show_answers=False) == []

    def it_rejects_a_boolean_answer(self, deck):
        # `isinstance(True, int)` is True, so an unguarded index check would read
        # a JSON `true` as index 1 and mark the wrong option correct.
        problems = deck([a_card(answer=True)])
        assert any("boolean, not an index" in p for p in problems)

    def it_locates_a_malformed_card_by_position(self, deck):
        # A card with no usable id still has to be findable by whoever fixes it.
        assert any("card #1" in p for p in deck([a_card("c1"), "broken"]))


class DescribeTheCorrectPrefix:
    """The convention that makes the answer index checkable against the why.

    Without it, reordering options while leaving the index behind passes every
    other gate and teaches the wrong option — which is how this deck nearly
    shipped a broken card.
    """

    def it_rejects_an_index_the_explanations_do_not_mark(self, deck):
        problems = deck([a_card(answer=1)])
        assert any("the index and the explanations disagree" in p for p in problems)

    def it_rejects_two_explanations_claiming_correctness(self, deck):
        problems = deck([a_card(why=["Correct. One.", "Correct. Two.", "No."])])
        assert any("marks [0, 1]" in p for p in problems)

    def it_rejects_a_card_marking_nothing_correct(self, deck):
        problems = deck([a_card(why=["No.", "Nor this.", "Nor that."])])
        assert any("marks nothing" in p for p in problems)


class DescribeShapeSpecificFields:
    def it_rejects_multiple_choice_payload_on_a_prose_shape(self, deck):
        problems = deck([a_card(shape="name")])
        assert any("name card carries ['answer', 'options', 'why']" in p for p in problems)

    def it_rejects_a_blank_on_a_shape_that_does_not_render_one(self, deck):
        assert any("carries ['blank']" in p for p in deck([a_card(blank="x")]))


class DescribeTheCommandLine:
    def it_reports_usage_with_no_arguments(self, capsys):
        assert validate_decks.main(["validate_decks.py"]) == 2

    def it_rejects_an_unknown_flag_rather_than_ignoring_it(self, capsys, tmp_path):
        # A dropped `--showanswers` would otherwise report a clean pass and show
        # nothing, which reads as the deck being fine.
        path = tmp_path / "d.json"
        path.write_text(json.dumps({"cards": [a_card()]}))
        assert validate_decks.main(["validate_decks.py", "--showanswers", str(path)]) == 2

    def it_exits_zero_on_a_clean_deck(self, tmp_path):
        path = tmp_path / "d.json"
        path.write_text(json.dumps({"cards": [a_card()]}))
        assert validate_decks.main(["validate_decks.py", str(path)]) == 0

    def it_exits_one_on_a_defective_deck(self, tmp_path):
        path = tmp_path / "d.json"
        path.write_text(json.dumps({"cards": [a_card(answer=9)]}))
        assert validate_decks.main(["validate_decks.py", str(path)]) == 1

    def it_prints_each_answer_beside_its_explanation(self, capsys, tmp_path):
        path = tmp_path / "d.json"
        path.write_text(json.dumps({"cards": [a_card()]}))
        validate_decks.main(["validate_decks.py", "--show-answers", str(path)])
        printed = capsys.readouterr().out
        assert "Option one here" in printed and "Correct. Because." in printed


class DescribeTheLiveDeck:
    def it_passes_every_gate(self):
        """The shipped deck is the validator's own regression fixture."""
        path = REPO / "curriculum" / "decks" / "backup.json"
        assert validate_decks.check_deck(path, show_answers=False) == []
