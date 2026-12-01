"""RECALL over the wire: four methods, routed and answering.

The mode is Python-only until it is reachable by JSON-RPC. These tests drive
``Server.handle`` rather than the handlers directly, because ``_METHODS`` is a
class-body dict of bare identifiers (``server.py:1648``) — a handler defined
below that literal, or simply never added to it, is invisible to ``handle`` while
every direct-call test stays green. Routing is therefore part of what is
asserted, not an assumption.

The reveal invariant is re-asserted here, at the boundary that actually ships it.
``tests/test_recall_reveal.py`` proves the payload builder withholds the answer;
this proves nothing puts it back on the way out.
"""

from __future__ import annotations

import json

import pytest

from pyladder_sidecar.exercise_db import ExerciseDB
from pyladder_sidecar.server import Server


@pytest.fixture
def server(tmp_path):
    """A server on an empty database, so every card is unreviewed and due."""
    database = ExerciseDB(tmp_path / "recall-wire.sqlite3")
    database.migrate()
    return Server(exercise_db=database, question_judge=object())


def call(server: Server, method: str, **params) -> dict:
    """Send a request the way the app does, and insist it succeeded."""
    response = server.handle({"id": "t1", "method": method, "params": params})
    assert response["ok"], response.get("error")
    return response["result"]


class DescribeRecallDecks:
    def it_lists_each_deck_with_its_due_count(self, server) -> None:
        result = call(server, "recall_decks")

        assert result["decks"], "no decks reached the wire"
        backup = next(d for d in result["decks"] if d["deck"] == "backup")
        assert backup["title"]
        assert backup["cards"] == backup["due"] > 0, "a fresh database owes every card"

    def it_counts_cards_by_tag(self, server) -> None:
        """Coverage by tag is what shows which part of a subject is thin."""
        backup = next(d for d in call(server, "recall_decks")["decks"] if d["deck"] == "backup")

        assert backup["tags"]
        assert sum(backup["tags"].values()) >= backup["cards"]


class DescribeRecallNext:
    def it_hands_back_a_card_the_learner_can_attempt(self, server) -> None:
        result = call(server, "recall_next")

        assert result["card"]["front"]
        assert result["card"]["card_key"]
        assert result["remaining"] > 0

    def it_never_sends_the_answer_with_the_question(self, server) -> None:
        """The invariant at the boundary that ships it.

        Asserted on the serialized response — not the builder's return — so a
        handler that helpfully merged the reveal in would be caught.
        """
        card = call(server, "recall_next")["card"]
        deck = next(d for d in server.recall_decks if d.deck == card["deck"])
        authored = next(c for c in deck.cards if c.card_key == card["card_key"])
        payload = json.dumps(card, ensure_ascii=False)

        assert authored.back not in payload
        for why in authored.why:
            assert why not in payload
        assert "answer" not in card

    def it_reports_nothing_due_rather_than_failing(self, server) -> None:
        """An empty queue is a normal state, not an error.

        Returning an error here would make "you are caught up" indistinguishable
        from a broken deck on the app side.
        """
        for card in (c for deck in server.recall_decks for c in deck.cards):
            call(server, "recall_review", card_key=card.card_key, grade=3)

        result = call(server, "recall_next")

        assert result["card"] is None
        assert result["remaining"] == 0


class DescribeRecallReveal:
    def it_returns_the_withheld_half_for_a_card(self, server) -> None:
        card_key = call(server, "recall_next")["card"]["card_key"]

        result = call(server, "recall_reveal", card_key=card_key)

        assert result["back"]
        assert result["card_key"] == card_key

    def it_rejects_a_card_key_that_names_no_card(self, server) -> None:
        response = server.handle(
            {"id": "t1", "method": "recall_reveal", "params": {"card_key": "no/such"}}
        )

        assert not response["ok"]


class DescribeRecallReview:
    def it_schedules_the_card_and_logs_the_review(self, server) -> None:
        card_key = call(server, "recall_next")["card"]["card_key"]

        result = call(server, "recall_review", card_key=card_key, grade=3)

        assert result["due"]
        assert server.exercise_db.card_memory_state(card_key)["due"] == result["due"]
        assert len(server.exercise_db.list_card_reviews(card_key)) == 1

    def it_takes_a_card_out_of_the_queue_once_reviewed(self, server) -> None:
        """A graded card must not come straight back.

        This is the end-to-end proof that the review reached storage and that
        selection reads it — the two halves S2 and S3 each only half-own.
        """
        before = call(server, "recall_next")
        call(server, "recall_review", card_key=before["card"]["card_key"], grade=3)

        after = call(server, "recall_next")

        assert after["card"]["card_key"] != before["card"]["card_key"]
        assert after["remaining"] == before["remaining"] - 1

    @pytest.mark.parametrize("grade", [1, 2, 3, 4])
    def it_accepts_every_rating_the_screen_offers(self, server, grade) -> None:
        """All four FSRS ratings, since the UI will show all four."""
        card_key = call(server, "recall_next")["card"]["card_key"]

        result = call(server, "recall_review", card_key=card_key, grade=grade)

        assert result["due"]

    def it_treats_a_replayed_review_as_the_same_review(self, server) -> None:
        """A retried request must not grade the card twice.

        FSRS is not idempotent: replaying one grade advanced ``due`` from +10
        minutes to +2 days while ``card_reviews`` still held a single row,
        because the log's key collapsed the duplicate and the schedule write
        above it did not. The two tables then disagreed about how many times the
        learner had answered — and the client that retried was the one that
        caused it.
        """
        card_key = call(server, "recall_next")["card"]["card_key"]
        timestamp = "2026-09-17T12:00:00+00:00"

        first = call(server, "recall_review", card_key=card_key, grade=3, review_datetime=timestamp)
        second = call(
            server, "recall_review", card_key=card_key, grade=3, review_datetime=timestamp
        )

        assert second["due"] == first["due"]
        assert second["stability"] == first["stability"]
        assert len(server.exercise_db.list_card_reviews(card_key)) == 1

    @pytest.mark.parametrize("seconds", [{"a": 1}, "abc", True, -1])
    def it_rejects_a_seconds_value_that_is_not_a_duration(self, server, seconds) -> None:
        """Rejected before either table is touched.

        An unvalidated value failed at the second write, leaving the schedule
        advanced with no review logged — and the client retried into the
        double-grade above. ``'abc'`` also stored as TEXT in a REAL column,
        which SQLite permits.
        """
        card_key = call(server, "recall_next")["card"]["card_key"]

        response = server.handle(
            {
                "id": "t1",
                "method": "recall_review",
                "params": {"card_key": card_key, "grade": 3, "seconds": seconds},
            }
        )

        assert not response["ok"]
        assert server.exercise_db.card_memory_state(card_key) is None
        assert server.exercise_db.list_card_reviews(card_key) == []

    def it_rejects_a_grade_outside_the_scale(self, server) -> None:
        card_key = call(server, "recall_next")["card"]["card_key"]

        response = server.handle(
            {
                "id": "t1",
                "method": "recall_review",
                "params": {"card_key": card_key, "grade": 7},
            }
        )

        assert not response["ok"]


class DescribeTagCoverage:
    """Which part of a deck is thin, and a way to act on it.

    A tag count alone says how much material exists, not how much of it is
    owed. Those are different questions and the second is the actionable one:
    a tag with 20 cards and nothing due needs no attention today, while one
    with 5 cards all due is where the next ten minutes should go.
    """

    def it_reports_how_many_cards_are_due_per_tag(self, server) -> None:
        backup = next(d for d in call(server, "recall_decks")["decks"] if d["deck"] == "backup")

        assert backup["tag_due"], "no per-tag due counts reached the wire"
        # Fresh database: every card is owed, so due per tag equals cards per tag.
        assert backup["tag_due"] == backup["tags"]

    def it_drops_a_tag_to_zero_due_once_its_cards_are_reviewed(self, server) -> None:
        """The count must follow the schedule, not the deck.

        Without this the lens would show the same numbers forever and tell the
        learner nothing about what they have already secured.
        """
        tag = "aws"
        for card in (c for deck in server.recall_decks for c in deck.cards if tag in c.tags):
            call(server, "recall_review", card_key=card.card_key, grade=3)

        backup = next(d for d in call(server, "recall_decks")["decks"] if d["deck"] == "backup")

        assert backup["tag_due"][tag] == 0
        assert backup["tags"][tag] > 0, "the card count must not move"


class DescribeTagFilter:
    """Practising one tag, which is what makes the coverage lens actionable."""

    def it_offers_only_cards_carrying_the_requested_tag(self, server) -> None:
        result = call(server, "recall_next", tag="aws")

        assert result["card"] is not None
        assert "aws" in result["card"]["tags"]

    def it_counts_only_the_filtered_cards_as_remaining(self, server) -> None:
        """`remaining` must narrow with the filter.

        Reporting the deck-wide total while serving one tag would tell the
        learner they have 133 cards left in a drill that ends after five.
        """
        everything = call(server, "recall_next")["remaining"]
        filtered = call(server, "recall_next", tag="aws")["remaining"]

        assert 0 < filtered < everything

    def it_reports_nothing_due_for_a_tag_that_is_finished(self, server) -> None:
        tag = "aws"
        for card in (c for deck in server.recall_decks for c in deck.cards if tag in c.tags):
            call(server, "recall_review", card_key=card.card_key, grade=3)

        result = call(server, "recall_next", tag=tag)

        assert result["card"] is None
        assert result["remaining"] == 0

    def it_reports_an_empty_queue_for_a_tag_no_card_carries(self, server) -> None:
        """RECALL is shared (spec §5.1, C2): the app asks every language for a
        tag, and the languages that do not hold it answer empty, not an error."""
        result = call(server, "recall_next", tag="no-such-tag")

        assert result["card"] is None
        assert result["remaining"] == 0


def a_card_with_options(server: Server):
    """The first authored card that offers options, and its correct index."""
    card = next(c for deck in server.recall_decks for c in deck.cards if c.options)
    return card, card.answer


class DescribeRecordingTheChosenOption:
    def it_marks_the_right_option_correct(self, server) -> None:
        card, answer = a_card_with_options(server)

        result = call(server, "recall_review", card_key=card.card_key, grade=3, chosen=answer)

        assert result["correct"] is True
        (row,) = server.exercise_db.list_card_reviews(card.card_key)
        assert row["chosen_option"] == card.options[answer]
        assert row["correct"] == 1

    def it_marks_a_wrong_option_wrong(self, server) -> None:
        """Correctness is decided here, from the authored card.

        The app shuffles the options, so it never knows which one is right —
        and a client that reported its own correctness could simply be wrong.
        """
        card, answer = a_card_with_options(server)
        wrong = (answer + 1) % len(card.options)

        result = call(server, "recall_review", card_key=card.card_key, grade=1, chosen=wrong)

        assert result["correct"] is False
        (row,) = server.exercise_db.list_card_reviews(card.card_key)
        assert row["chosen_option"] == card.options[wrong]

    def it_records_no_choice_when_none_was_made(self, server) -> None:
        card, _ = a_card_with_options(server)

        result = call(server, "recall_review", card_key=card.card_key, grade=1)

        assert result["correct"] is None
        (row,) = server.exercise_db.list_card_reviews(card.card_key)
        assert row["correct"] is None

    @pytest.mark.parametrize("chosen", [-1, 99, "0", True])
    def it_rejects_a_choice_that_names_no_option(self, server, chosen) -> None:
        card, _ = a_card_with_options(server)

        response = server.handle(
            {
                "id": "t1",
                "method": "recall_review",
                "params": {"card_key": card.card_key, "grade": 3, "chosen": chosen},
            }
        )

        assert not response["ok"]
        assert server.exercise_db.list_card_reviews(card.card_key) == []

    def it_rejects_a_choice_on_a_card_with_no_options(self, server) -> None:
        card = next(c for deck in server.recall_decks for c in deck.cards if not c.options)

        response = server.handle(
            {
                "id": "t1",
                "method": "recall_review",
                "params": {"card_key": card.card_key, "grade": 3, "chosen": 0},
            }
        )

        assert not response["ok"]


class DescribeRecallHistory:
    def it_is_empty_before_any_answer(self, server) -> None:
        result = call(server, "recall_history")

        assert result["answers"] == []
        assert all(row["answered"] == 0 for row in result["decks"])

    def it_lists_answers_newest_first_with_what_was_picked(self, server) -> None:
        card, answer = a_card_with_options(server)
        wrong = (answer + 1) % len(card.options)
        call(
            server, "recall_review", card_key=card.card_key, grade=1, chosen=wrong,
            review_datetime="2026-09-25T10:00:00+00:00",
        )
        call(
            server, "recall_review", card_key=card.card_key, grade=3, chosen=answer,
            review_datetime="2026-09-25T11:00:00+00:00",
        )

        answers = call(server, "recall_history")["answers"]

        assert [a["correct"] for a in answers] == [True, False]
        assert answers[1]["chosen"] == card.options[wrong]
        assert answers[1]["right"] == card.options[answer]
        assert answers[1]["front"] == card.front

    def it_counts_accuracy_per_deck(self, server) -> None:
        card, answer = a_card_with_options(server)
        wrong = (answer + 1) % len(card.options)
        call(
            server, "recall_review", card_key=card.card_key, grade=1, chosen=wrong,
            review_datetime="2026-09-25T10:00:00+00:00",
        )
        call(
            server, "recall_review", card_key=card.card_key, grade=3, chosen=answer,
            review_datetime="2026-09-25T11:00:00+00:00",
        )

        decks = {row["deck"]: row for row in call(server, "recall_history")["decks"]}

        assert decks[card.deck]["answered"] == 2
        assert decks[card.deck]["correct"] == 1

    def it_leaves_out_reviews_with_no_choice(self, server) -> None:
        """A self-rated card was never right or wrong, so it is not an answer."""
        card = next(c for deck in server.recall_decks for c in deck.cards if not c.options)
        call(server, "recall_review", card_key=card.card_key, grade=3)

        assert call(server, "recall_history")["answers"] == []
