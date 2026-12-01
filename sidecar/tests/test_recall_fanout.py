"""The sidecar half of shared RECALL (spec §5.1, C2).

The app asks every language for the next card and merges the heads, so each
sidecar must (1) answer empty, not raise, for a tag it does not hold, and
(2) send the key its own queue is ordered by. The merge itself lives in the
app (``RecallRouter``); its tests are ``swift test --filter RecallRouting``.

The fixture languages ``alpha`` and ``beta`` each hold one deck, and both
decks carry the tag ``fixture``.
"""

from __future__ import annotations

import importlib.util
import json
import shutil
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import ModuleType

import pytest

from pyladder_sidecar import plugins
from pyladder_sidecar.apply_question_judge import KeywordQuestionJudge
from pyladder_sidecar.exercise_db import ExerciseDB
from pyladder_sidecar.languages import load_registry
from pyladder_sidecar.server import Server

SIDECAR = Path(__file__).resolve().parents[1]
FIXTURES = SIDECAR / "tests" / "fixtures" / "languages"


def load_tool(name: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(f"fanout_{name}", SIDECAR / "tools" / f"{name}.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def registry(tmp_path: Path) -> Path:
    shutil.copytree(FIXTURES, tmp_path / "registry")
    return tmp_path / "registry" / "languages.json"


@pytest.fixture
def servers(registry: Path) -> dict[str, Server]:
    booted = {}
    for language in load_registry(registry).values():
        database = ExerciseDB(
            language.database, curriculum=language.curriculum, expected_language=language.id
        )
        database.migrate()
        booted[language.id] = Server(
            database, question_judge=KeywordQuestionJudge(), plugin=plugins.get(language.plugin)
        )
    return booted


def call(server: Server, method: str, **params) -> dict:
    response = server.handle({"id": "t1", "method": method, "params": params})
    assert response["ok"], response.get("error")
    return response["result"]


class DescribeASharedTag:
    def it_is_held_by_both_languages_each_from_its_own_deck(self, servers) -> None:
        alpha = call(servers["alpha"], "recall_next", tag="fixture")
        beta = call(servers["beta"], "recall_next", tag="fixture")

        assert alpha["card"]["deck"] == "alpha-deck"
        assert beta["card"]["deck"] == "beta-deck"
        assert alpha["remaining"] == beta["remaining"] == 2

    def it_sends_a_new_card_with_no_due_and_full_retrievability(self, servers) -> None:
        result = call(servers["alpha"], "recall_next", tag="fixture")

        assert result["due"] is None
        assert result["retrievability"] == 1.0

    def it_sends_the_stored_due_and_the_sort_key_of_a_reviewed_card(self, servers) -> None:
        """A card reviewed long ago is overdue, ranks first, and says so."""
        alpha = servers["alpha"]
        key = "alpha-deck/alpha-deck-card-2"
        long_ago = (datetime.now(UTC) - timedelta(days=60)).isoformat()
        call(alpha, "recall_review", card_key=key, grade=3, review_datetime=long_ago)

        result = call(alpha, "recall_next", tag="fixture")

        stored = alpha.exercise_db.card_memory_state(key)
        assert result["card"]["card_key"] == key
        assert result["due"] == stored["due"]
        assert 0.0 < result["retrievability"] < 1.0


class DescribeAnUnknownTag:
    @pytest.mark.parametrize("language", ["alpha", "beta"])
    def it_is_an_empty_queue_not_an_error(self, servers, language) -> None:
        result = call(servers[language], "recall_next", tag="held-by-nobody")

        assert result["card"] is None
        assert result["remaining"] == 0


class DescribeTheDeckNameValidator:
    def it_passes_the_fixture_registry(self, registry: Path) -> None:
        assert load_tool("validate_deck_names").main(["--registry", str(registry)]) == 0

    def it_passes_the_repository_registry(self) -> None:
        assert load_tool("validate_deck_names").main([]) == 0

    def it_fails_when_two_languages_declare_the_same_deck(self, registry: Path) -> None:
        clash = registry.parent / "beta" / "decks" / "clash.json"
        deck = json.loads((registry.parent / "alpha" / "decks" / "alpha-deck.json").read_text())
        clash.write_text(json.dumps(deck))
        tool = load_tool("validate_deck_names")

        assert tool.main(["--registry", str(registry)]) == 1
        owners = tool.clashes(registry)["alpha-deck"]
        assert sorted(language for language, _ in owners) == ["alpha", "beta"]
