"""Three-way cards (engine item E11, the three-way half): Python, PHP, Hack.

A three-way card shows one idea written three times, in Python, PHP and Hack,
and asks what each prints. The learner types three results; each is graded on
its own against what that language's real runtime prints (python, php 8.6,
hhvm 6.33). The card stores the three programs, never their output: the
sidecar runs them (``recall/three_way.py``, through ``predict.run_snippet``),
so an author cannot type a wrong result and a card cannot drift from its code.

Wire: ``recall_next`` carries ``runs`` (field, label, code) and nothing that
answers them; ``recall_reveal`` adds ``results`` (what each runtime printed)
and, given ``typed``, ``field_correct``; ``recall_review`` takes ``typed`` and
records the review as right only when all three are.
"""

from __future__ import annotations

import importlib.util
import json
import subprocess
from datetime import datetime
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

from pyladder_sidecar import parallel
from pyladder_sidecar.apply_question_judge import KeywordQuestionJudge
from pyladder_sidecar.exercise_db import ExerciseDB
from pyladder_sidecar.plugins.hack import sandbox as hack_sandbox
from pyladder_sidecar.recall import three_way
from pyladder_sidecar.recall.deck import Card, Deck, load_all_decks
from pyladder_sidecar.recall.reveal import card_question, card_reveal
from pyladder_sidecar.server import Server

TOOLS = Path(__file__).resolve().parents[1] / "tools"
NOW = datetime(2026, 12, 1, 12, 0).astimezone()


def load_tool(name: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(f"three_way_{name}", TOOLS / f"{name}.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def docker_ready() -> bool:
    docker = hack_sandbox.find_docker()
    if docker is None:
        return False
    try:
        found = subprocess.run([docker, "image", "inspect", hack_sandbox.IMAGE], capture_output=True,
                               timeout=30, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return False
    return found.returncode == 0


needs_hhvm = pytest.mark.skipif(not docker_ready(), reason="no docker with the pinned hhvm image")

RUNS = {
    "python": "print(1 == '1')",
    "php": "var_dump(1 == '1');",
    "hack": "<<__EntryPoint>>\nfunction main(): void {\n  \\var_dump(1 == '1');\n}",
}
RAW = {
    "id": "tw-int-equals-string", "shape": "three-way",
    "front": "1 == '1' in each language. What does each print?",
    "back": "Python never converts; PHP 8 compares the numeric string as a number; Hack's == does not convert.",
    "runs": RUNS, "tags": ["three-way"],
}
PRINTED = {"python": "False", "php": "bool(true)", "hack": "bool(false)"}


class DescribeTheValidator:
    @pytest.fixture
    def check(self):
        return load_tool("validate_decks").check_card

    def it_accepts_a_three_way_card(self, check):
        assert check(RAW, "c") == []

    def it_needs_one_program_per_language(self, check):
        assert check({k: v for k, v in RAW.items() if k != "runs"}, "c") == [
            "c: three-way card needs runs: {python, php, hack}, each a non-empty program"]
        assert check({**RAW, "runs": {"python": "print(1)", "php": "echo 1;"}}, "c") == [
            "c: three-way card needs runs: {python, php, hack}, each a non-empty program"]
        assert check({**RAW, "runs": {**RUNS, "ruby": "p 1"}}, "c") == [
            "c: three-way card needs runs: {python, php, hack}, each a non-empty program"]
        assert check({**RAW, "runs": {**RUNS, "hack": "  "}}, "c") == [
            "c: three-way card needs runs: {python, php, hack}, each a non-empty program"]

    def it_refuses_choices_on_a_typed_card(self, check):
        assert check({**RAW, "options": ["a", "b", "c"], "answer": 0, "why": ["Correct.", "x", "y"]},
                     "c") == ["c: three-way card carries ['answer', 'options', 'why']"]

    def it_refuses_runs_on_another_shape(self, check):
        term = {"id": "t", "shape": "term", "front": "f", "back": "b", "runs": RUNS}
        assert check(term, "t") == ["t: term card carries ['runs']"]


class DescribeTheWire:
    def it_carries_the_programs_and_nothing_that_answers_them(self):
        card = Card.from_dict(RAW, "tw")
        question = card_question(card)
        assert question["runs"] == [
            {"field": "python", "label": "Python", "code": RUNS["python"]},
            {"field": "php", "label": "PHP", "code": RUNS["php"]},
            {"field": "hack", "label": "Hack", "code": RUNS["hack"]},
        ]
        payload = json.dumps(question)
        assert card.back not in payload
        assert all(printed not in payload for printed in PRINTED.values())
        assert "results" not in card_reveal(card)

    def it_carries_no_runs_for_any_other_card(self):
        card = Card.from_dict({"id": "t", "shape": "term", "front": "f", "back": "b"}, "d")
        assert card_question(card)["runs"] == []


class DescribeGrading:
    def it_grades_each_field_on_its_own_after_trimming(self):
        typed = {"python": " False\n", "php": "bool(false)", "hack": "bool(false)\r\n"}
        assert three_way.grade(typed, PRINTED) == {"python": True, "php": False, "hack": True}

    def it_refuses_typed_answers_for_other_fields(self):
        with pytest.raises(ValueError, match="python, php, hack"):
            three_way.grade({"python": "False", "php": "x"}, PRINTED)
        with pytest.raises(ValueError, match="python, php, hack"):
            three_way.grade({"python": "False", "php": "x", "hack": 1}, PRINTED)

    def it_runs_each_program_on_its_own_runtime(self, monkeypatch):
        ran: list[tuple[str, str | None, str]] = []

        def fake(plugin, snippet, runtime=None):
            ran.append((plugin.id, runtime, snippet))
            from pyladder_sidecar.plugins.base import RunVerdict
            return RunVerdict(verdict={"passed": True}, output=f"{plugin.id}/{runtime}\n")

        monkeypatch.setattr(three_way.predict, "run_snippet", fake)
        assert three_way.results(dict(RUNS)) == {
            "python": "python/None", "php": "php/None", "hack": "php/hhvm"}
        assert ran == [("python", None, RUNS["python"]), ("php", None, RUNS["php"]),
                       ("php", "hhvm", RUNS["hack"])]

    def it_refuses_a_program_that_fails_as_a_broken_card(self, monkeypatch):
        from pyladder_sidecar.plugins.base import RunVerdict

        monkeypatch.setattr(three_way.predict, "run_snippet",
                            lambda plugin, snippet, runtime=None: RunVerdict(
                                verdict={"passed": False, "reason": "boom"}, output=""))
        with pytest.raises(three_way.BrokenCard, match="python.*boom"):
            three_way.results(dict(RUNS))


@pytest.fixture
def server(tmp_path: Path, monkeypatch):
    database = ExerciseDB(tmp_path / "tw.sqlite3")
    database.migrate()
    instance = Server(database, question_judge=KeywordQuestionJudge(), clock=lambda: NOW)
    card = Card.from_dict(RAW, "tw")
    instance.recall_decks = [Deck(deck="tw", title="TW", sources=(), cards=(card,))]
    instance._recall_cards = {card.card_key: card}
    runs: list[dict[str, str]] = []

    def fake_results(programs):
        runs.append(programs)
        return dict(PRINTED)

    monkeypatch.setattr(three_way, "results", fake_results)
    instance.runs = runs  # type: ignore[attr-defined]
    yield instance
    database.close()


def call(server: Server, method: str, **params: Any) -> dict[str, Any]:
    response = server.handle({"id": method, "method": method, "params": params})
    assert response["ok"], response.get("error")
    return response["result"]


def error(server: Server, method: str, **params: Any) -> dict[str, Any]:
    response = server.handle({"id": method, "method": method, "params": params})
    assert not response["ok"]
    return response["error"]


class DescribeTheServer:
    def it_reveals_what_each_runtime_printed(self, server):
        reveal = call(server, "recall_reveal", card_key="tw/tw-int-equals-string")
        assert reveal["results"] == PRINTED
        assert "field_correct" not in reveal

    def it_marks_each_typed_field_at_reveal(self, server):
        typed = {"python": "False", "php": "bool(false)", "hack": "bool(false)"}
        reveal = call(server, "recall_reveal", card_key="tw/tw-int-equals-string", typed=typed)
        assert reveal["field_correct"] == {"python": True, "php": False, "hack": True}

    def it_runs_the_programs_once_per_card(self, server):
        call(server, "recall_reveal", card_key="tw/tw-int-equals-string")
        call(server, "recall_reveal", card_key="tw/tw-int-equals-string")
        assert len(server.runs) == 1

    def it_records_a_review_as_right_only_when_all_three_are(self, server):
        right = {"python": "False", "php": "bool(true)", "hack": "bool(false)"}
        reply = call(server, "recall_review", card_key="tw/tw-int-equals-string", grade=3,
                     typed=right, review_datetime=NOW.isoformat())
        assert reply["correct"] is True
        assert reply["field_correct"] == {"python": True, "php": True, "hack": True}
        later = NOW.replace(hour=13).isoformat()
        reply = call(server, "recall_review", card_key="tw/tw-int-equals-string", grade=1,
                     typed={**right, "hack": "bool(true)"}, review_datetime=later)
        assert reply["correct"] is False
        rows = server.exercise_db.list_card_reviews("tw/tw-int-equals-string")
        assert sorted(row["correct"] for row in rows) == [False, True]
        assert any(row["chosen_option"] == "Python: False · PHP: bool(true) · Hack: bool(true)"
                   for row in rows)

    def it_reviews_a_self_rated_three_way_card_with_no_verdict(self, server):
        reply = call(server, "recall_review", card_key="tw/tw-int-equals-string", grade=3,
                     review_datetime=NOW.isoformat())
        assert reply["correct"] is None

    def it_refuses_typed_answers_that_are_not_the_three_fields(self, server):
        found = error(server, "recall_review", card_key="tw/tw-int-equals-string", grade=3,
                      typed={"python": "False"})
        assert found["type"] == "invalid_params"

    def it_refuses_typed_answers_on_a_card_that_is_not_three_way(self, server):
        card = Card.from_dict({"id": "t", "shape": "term", "front": "f", "back": "b"}, "tw")
        server._recall_cards[card.card_key] = card
        found = error(server, "recall_review", card_key="tw/t", grade=3, typed=dict(PRINTED))
        assert found["type"] == "invalid_params"

    def it_reports_a_broken_card_as_an_error_not_a_verdict(self, server, monkeypatch):
        def broken(_programs):
            raise three_way.BrokenCard("python did not run: boom")

        monkeypatch.setattr(three_way, "results", broken)
        server._three_way_results.clear()
        found = error(server, "recall_reveal", card_key="tw/tw-int-equals-string")
        assert "python did not run" in found["message"]


class DescribeTheConceptGraph:
    def it_reads_the_programs_for_concept_mentions(self):
        graph = load_tool("concept_graph")
        assert "runs" in graph.CARD_TEXT_FIELDS
        card = {**RAW, "runs": {**RUNS, "python": "# see hack-vec\nprint(1)"}}
        assert "hack-vec" in {mention for text in graph._texts(card["runs"])
                              for mention in graph.mentions(text, {"hack-vec"})}


@needs_hhvm
class DescribeTheRealRuntimes:
    def it_prints_three_different_answers_for_one_idea(self):
        assert three_way.results(dict(RUNS)) == PRINTED

    def it_runs_every_shipped_three_way_card_on_all_three(self):
        from pyladder_sidecar.languages import resolve
        from pyladder_sidecar.recall.deck import find_decks_dir

        cards = []
        for language in ("python", "php"):
            decks = load_all_decks(find_decks_dir(resolve(language).curriculum))
            cards += [c for deck in decks for c in deck.cards if c.shape == three_way.SHAPE]
        # Each card runs three interpreters: run the cards on parallel threads,
        # then assert in deck order.
        printed = parallel.ordered_map(lambda card: three_way.results(dict(card.runs)), cards)
        for card, results in zip(cards, printed):
            assert set(results) == set(three_way.FIELDS), card.card_key
