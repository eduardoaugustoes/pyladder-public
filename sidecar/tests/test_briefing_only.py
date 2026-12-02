"""Engine item E21: a briefing-only concept, with no atoms, that others can lean on.

A concept such as ``meta-php-hack-history-briefing`` (design #73) opens the
Hack track with a "why this exists" briefing and no write atoms. Nothing
serves it, so:

* its entry briefing fires with the first atom served from any concept that
  lists it, directly or transitively, in ``prerequisite_concepts``, and comes
  in ``concept_state``'s ``briefings``, before that concept's own ``entry``;
* it completes (its mastery event is recorded, never announced) once that
  briefing has been shown and each RECALL card declaring it as ``concept``
  has been reviewed at least once;
* the curriculum tools accept it: no atoms, and a prerequisite of others.
"""

from __future__ import annotations

import importlib.util
import json
from datetime import datetime
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

from pyladder_sidecar.apply_question_judge import KeywordQuestionJudge
from pyladder_sidecar.concepts import MASTERY, Concept, ConceptTracker, load_concepts
from pyladder_sidecar.curriculum_root import default_root
from pyladder_sidecar.exercise_db import ExerciseDB
from pyladder_sidecar.server import Server

NOW = datetime(2026, 12, 1, 12, 0).astimezone()
TOOLS = Path(__file__).resolve().parents[1] / "tools"
CARD = "php-hack/why-hack"

HISTORY = Concept(key="hack-history", title="Why Hack", atoms=[], briefing_only=True,
                  entry={"headline": "Why Hack exists"}, mastery={"headline": "read"})
FILES = Concept(key="hack-files", title="Hack files", atoms=[1],
                prerequisite_concepts=["hack-history"], entry={"headline": "Hack files"})
TYPECHECKER = Concept(key="hack-typechecker", title="hh_client", atoms=[2],
                      prerequisite_concepts=["hack-files"], entry={"headline": "hh_client"})
PHP = Concept(key="php-exceptions", title="Exceptions", atoms=[3], entry={"headline": "throw"})


@pytest.fixture
def database(tmp_path: Path):
    db = ExerciseDB(tmp_path / "briefing.sqlite3")
    db.migrate()
    yield db
    db.close()


@pytest.fixture
def server(database: ExerciseDB):
    instance = Server(database, question_judge=KeywordQuestionJudge(), clock=lambda: NOW)
    instance.concepts = ConceptTracker(database, instance.concept_store,
                                       [PHP, HISTORY, FILES, TYPECHECKER],
                                       cards_by_concept={"hack-history": [CARD]})
    return instance


def state(server: Server, **params: Any) -> dict[str, Any]:
    response = server.handle({"id": 1, "method": "concept_state",
                              "params": {"now": NOW.isoformat(), **params}})
    assert response["ok"], response.get("error")
    return response["result"]


def review(database: ExerciseDB, card_key: str) -> None:
    database.record_card_review({"review_id": f"r-{card_key}", "card_key": card_key,
                                 "ts": NOW.isoformat(), "grade": 3})


class DescribeServingTheBriefing:
    def it_fires_before_the_first_atom_of_a_concept_that_leans_on_it(self, server):
        reply = state(server, atom_id=1)
        assert [b["key"] for b in reply["briefings"]] == ["hack-history"]
        assert reply["briefings"][0]["kind"] == "entry"
        assert reply["briefings"][0]["headline"] == "Why Hack exists"
        assert reply["entry"]["key"] == "hack-files"

    def it_fires_once(self, server):
        state(server, atom_id=1)
        assert state(server, atom_id=1)["briefings"] == []

    def it_follows_prerequisites_transitively(self, server):
        reply = state(server, atom_id=2)
        assert [b["key"] for b in reply["briefings"]] == ["hack-history"]

    def it_stays_out_of_concepts_that_do_not_lean_on_it(self, server):
        assert state(server, atom_id=3)["briefings"] == []
        assert state(server, atom_id=999)["briefings"] == []

    def it_fires_nothing_on_a_read(self, server):
        assert state(server)["briefings"] == []
        assert state(server, atom_id=1)["briefings"] != []

    def it_marks_the_concept_row(self, server):
        rows = {row["key"]: row for row in state(server)["concepts"]}
        assert rows["hack-history"]["briefing_only"] is True
        assert rows["hack-history"]["total"] == 0
        assert rows["hack-files"]["briefing_only"] is False


class DescribeCompletion:
    def it_waits_for_the_briefing_and_every_card(self, server, database):
        review(database, CARD)
        state(server)
        assert not server.concept_store.has_fired("hack-history", MASTERY)
        state(server, atom_id=1)
        assert server.concept_store.has_fired("hack-history", MASTERY)

    def it_waits_for_a_card_not_yet_seen(self, server, database):
        state(server, atom_id=1)
        assert not server.concept_store.has_fired("hack-history", MASTERY)
        review(database, CARD)
        state(server)
        assert server.concept_store.has_fired("hack-history", MASTERY)

    def it_completes_on_reading_when_no_card_names_it(self, database, server):
        tracker = ConceptTracker(database, server.concept_store, [HISTORY, FILES])
        tracker.briefings_due(1, NOW)
        assert tracker.check_mastery(NOW, triggered_by=1) == []
        assert server.concept_store.has_fired("hack-history", MASTERY)

    def it_is_recorded_never_announced(self, server, database):
        review(database, CARD)
        assert state(server, atom_id=1)["awards"] == []


class DescribeTheCurriculumShape:
    def it_reads_the_two_fields_from_the_concepts_file(self, tmp_path):
        path = tmp_path / "concepts.json"
        path.write_text(json.dumps({"concepts": [
            {"key": "h", "title": "t", "atoms": [], "briefing_only": True,
             "prerequisite_concepts": []},
            {"key": "f", "title": "t", "atoms": [1], "prerequisite_concepts": ["h"]},
        ]}))
        history, files = load_concepts(path)
        assert history.briefing_only and history.atoms == []
        assert files.prerequisite_concepts == ["h"] and not files.briefing_only

    def it_finds_no_briefing_only_concept_in_python(self):
        assert not any(c.briefing_only for c in load_concepts(default_root().concepts_path()))

    def it_reads_a_cards_concept(self):
        from pyladder_sidecar.recall.deck import Card

        card = Card.from_dict({"id": "c", "shape": "flip", "front": "f", "back": "b",
                               "concept": "hack-history"}, deck="d")
        assert card.concept == "hack-history"


def load_tool(name: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(f"briefing_{name}", TOOLS / f"{name}.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def concept_entry(key: str, atoms: list[int], **extra: Any) -> dict[str, Any]:
    return {
        "key": key, "title": key, "atoms": atoms, **extra,
        "entry": {"headline": "h", "why": "w", "source": {"url": "https://docs.python.org/3/"},
                  "sections": [{"heading": "s", "body": "b"}],
                  "questions": [{"q": "q?", "options": ["aa", "bb"], "why": ["x", "y"],
                                 "answer": 0}]},
        "mastery": {"headline": "m", "earned": "e"},
    }


class DescribeTheTools:
    def it_lets_validate_concepts_accept_a_briefing_only_concept(self):
        validate = load_tool("validate_concepts")
        assert validate.check([concept_entry("h", [], briefing_only=True)], {}, {}) == []

    def it_still_refuses_an_ordinary_concept_with_no_atoms(self):
        validate = load_tool("validate_concepts")
        assert validate.check([concept_entry("h", [])], {}, {}) == ["h: claims no atoms"]

    def it_refuses_atoms_on_a_briefing_only_concept(self):
        validate = load_tool("validate_concepts")
        found = validate.check([concept_entry("h", [1], briefing_only=True)], {1: {}}, {})
        assert found == ["h: is briefing_only but claims atoms [1]"]

    def it_lets_concept_graph_take_it_as_a_prerequisite(self):
        graph = load_tool("concept_graph")
        concepts = [
            {"key": "h", "atoms": [], "briefing_only": True, "prerequisite_concepts": []},
            {"key": "f", "atoms": [1], "prerequisite_concepts": ["h"]},
        ]
        atoms = [{"id": 1, "rule": "r", "grader_type": "hhvm-run", "prerequisites": []}]
        assert graph.check(atoms, concepts, []) == []

    def it_lets_concept_graph_refuse_an_atomless_concept_that_is_not_a_briefing(self):
        graph = load_tool("concept_graph")
        concepts = [{"key": "h", "atoms": [], "prerequisite_concepts": []}]
        assert graph.check([], concepts, []) == [
            "h: has no atoms; only a briefing_only concept may have none"]
