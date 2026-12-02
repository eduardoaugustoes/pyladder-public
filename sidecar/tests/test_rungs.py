"""Engine item E13: rungs and the pre-read.

The course design gives every PHP atom a rung, ``r1`` completion, ``r3`` write
from a short spec, ``r5`` trap or combination, ``r7`` capstone fragment
(design §3.0, draft §6 E13), and every concept a transfer class: ``T`` the
Python habit transfers, ``F`` false friend, ``N`` new idea, ``X`` exotic.

* A rung is the atom's ``difficulty`` (1, 3, 5 or 7). A language opts in with
  ``"rungs": true`` in ``languages.json``; atomctl then refuses any other
  difficulty. Python does not opt in, and its 1-10 difficulties stay as they are.
* In a rungs language, a never-reviewed r5 atom is held back until every r3 atom
  of its concept has a stability of at least 3 days. Reviews of an r5 atom
  already met are never held back.
* An F, N or X concept names one predict card, ``pre_read``, that is served
  before its first atom: ``concept_state`` returns it while no atom of the
  concept and not the card itself has been reviewed.
"""

from __future__ import annotations

import importlib.util
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

from pyladder_sidecar.apply_question_judge import KeywordQuestionJudge
from pyladder_sidecar.catalog import Catalog
from pyladder_sidecar.concepts import Concept, ConceptTracker, load_concepts
from pyladder_sidecar.curriculum_root import CurriculumRoot
from pyladder_sidecar.exercise_db import Atom, ExerciseDB, MemoryState
from pyladder_sidecar.languages import load_registry, resolve
from pyladder_sidecar.recall.deck import Card
from pyladder_sidecar.rungs import (
    PRE_READ_CLASSES,
    R5_AFTER_R3_STABILITY_DAYS,
    RUNGS,
    TRANSFER_CLASSES,
    RungGate,
    rung_problem,
)
from pyladder_sidecar.scheduler import Scheduler
from pyladder_sidecar.server import Server

NOW = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)
TOOLS = Path(__file__).resolve().parents[1] / "tools"


def load_tool(name: str, language: str | None = None) -> ModuleType:
    spec = importlib.util.spec_from_file_location(f"rungs_{name}", TOOLS / f"{name}.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    if name == "atomctl" and language is not None:
        module._use(resolve(language), None)
    elif language is not None:
        module._use(resolve(language))
    return module


def atom(atom_id: int, difficulty: int) -> Atom:
    return Atom(id=atom_id, rule=f"r{atom_id}", grader_type="run", name_pool=["x"],
                value_pool=[1], difficulty=difficulty, ladder_order=atom_id * 100,
                prerequisites=[], ast_matcher_spec={}, prompt_template="p")


def reviewed(atom_id: int, stability: float) -> MemoryState:
    return MemoryState(atom_id=atom_id, stability=stability, difficulty=5.0,
                       last_review=(NOW - timedelta(days=1)).isoformat(),
                       due=(NOW + timedelta(days=30)).isoformat())


class DescribeTheVocabulary:
    def it_names_the_four_rungs_and_classes_of_the_design(self):
        assert RUNGS == (1, 3, 5, 7)
        assert TRANSFER_CLASSES == ("T", "F", "N", "X")
        assert PRE_READ_CLASSES == ("F", "N", "X")
        assert R5_AFTER_R3_STABILITY_DAYS == 3.0

    @pytest.mark.parametrize("difficulty", [1, 3, 5, 7])
    def it_accepts_a_rung(self, difficulty):
        assert rung_problem(difficulty) is None

    @pytest.mark.parametrize("difficulty", [None, 0, 2, 4, 6, 8, 10, "5", 5.0, True])
    def it_refuses_anything_else(self, difficulty):
        assert rung_problem(difficulty) == (
            f"difficulty {difficulty!r} is not a rung; use 1, 3, 5 or 7 (r1, r3, r5, r7)"
        )


class DescribeTheLanguageFlag:
    def it_puts_php_on_rungs_and_leaves_python_off(self):
        registry = load_registry()
        assert registry["php"].curriculum.rungs is True
        assert registry["python"].curriculum.rungs is False

    def it_defaults_to_off_for_a_root_built_by_hand(self, tmp_path):
        assert CurriculumRoot(root=tmp_path).rungs is False

    def it_holds_every_shipped_php_atom_to_a_rung(self):
        atoms = json.loads(resolve("php").curriculum.atoms_path().read_text())
        assert [a["id"] for a in atoms if rung_problem(a.get("difficulty"))] == []


class DescribeAtomctl:
    """``add`` and ``replace`` refuse a non-rung difficulty in a rungs language."""

    @pytest.fixture
    def atomctl(self, tmp_path, monkeypatch):
        module = load_tool("atomctl", "php")
        monkeypatch.setattr(module, "DB", tmp_path / "php.sqlite3")
        monkeypatch.setattr(module, "promise_gap", lambda atom: (True, []))
        monkeypatch.setattr(module, "gate", lambda atom, c, w: (True, []))
        monkeypatch.setattr(module, "check_vocabulary", lambda *a, **k: None)
        monkeypatch.setattr(module, "complexity_problems", lambda c: [])
        atoms_json = tmp_path / "atoms.json"
        atoms_json.write_text(json.dumps([{
            "id": 1, "rule": "r1", "ladder_order": 100, "grader_type": "run",
            "difficulty": 1, "run_spec": {"checks": ["true"]},
            "example": {"correct": "ok", "wrong": "bad"},
        }]))
        monkeypatch.setattr(module, "ATOMS_JSON", atoms_json)
        return module

    def spec(self, tmp_path: Path, **extra: Any) -> str:
        path = tmp_path / "spec.json"
        path.write_text(json.dumps({
            "rule": "new", "grader_type": "run", "prompt_template": "p", "name_pool": ["x"],
            "value_pool": [1], "track": "t", "category": "c", "tier": "beginner",
            "complexity": None, **extra,
        }))
        return str(path)

    def add(self, atomctl, tmp_path, **extra: Any) -> int:
        return atomctl.main(["add", "--spec", self.spec(tmp_path, **extra),
                             "--correct", "ok", "--wrong", "bad"])

    def it_adds_an_atom_on_a_rung(self, atomctl, tmp_path):
        assert self.add(atomctl, tmp_path, difficulty=5) == 0
        saved = json.loads(atomctl.ATOMS_JSON.read_text())
        assert saved[-1]["rule"] == "new" and saved[-1]["difficulty"] == 5

    def it_refuses_an_atom_off_the_rungs(self, atomctl, tmp_path, capsys):
        before = atomctl.ATOMS_JSON.read_text()
        assert self.add(atomctl, tmp_path, difficulty=4) == 2
        assert "difficulty 4 is not a rung" in capsys.readouterr().out
        assert atomctl.ATOMS_JSON.read_text() == before

    def it_refuses_an_atom_that_names_no_rung(self, atomctl, tmp_path, capsys):
        assert self.add(atomctl, tmp_path) == 2
        assert "difficulty None is not a rung" in capsys.readouterr().out

    def it_moves_an_atom_to_another_rung_with_replace(self, atomctl, tmp_path):
        batch = tmp_path / "batch.json"
        batch.write_text(json.dumps([{"id": 1, "difficulty": 3}]))
        assert atomctl.main(["replace", "--batch", str(batch)]) == 0
        assert json.loads(atomctl.ATOMS_JSON.read_text())[0]["difficulty"] == 3

    def it_refuses_to_replace_onto_a_non_rung(self, atomctl, tmp_path, capsys):
        batch = tmp_path / "batch.json"
        batch.write_text(json.dumps([{"id": 1, "difficulty": 2}]))
        before = atomctl.ATOMS_JSON.read_text()
        assert atomctl.main(["replace", "--batch", str(batch)]) == 1
        assert "difficulty 2 is not a rung" in capsys.readouterr().out
        assert atomctl.ATOMS_JSON.read_text() == before

    def it_leaves_python_difficulties_alone(self):
        python = load_tool("atomctl")
        assert python.RUNGS is False
        assert python.rung_refusal({"difficulty": 9}) is None

    def it_keeps_python_difficulty_out_of_replace(self, tmp_path, monkeypatch, capsys):
        python = load_tool("atomctl")
        atoms_json = tmp_path / "atoms.json"
        atoms_json.write_text(json.dumps([{"id": 1, "rule": "r1", "difficulty": 4,
                                           "example": {"correct": "ok", "wrong": "bad"}}]))
        monkeypatch.setattr(python, "ATOMS_JSON", atoms_json)
        monkeypatch.setattr(python, "gate", lambda atom, c, w: (True, []))
        monkeypatch.setattr(python, "promise_gap", lambda atom: (True, []))
        batch = tmp_path / "batch.json"
        batch.write_text(json.dumps([{"id": 1, "difficulty": 7}]))
        assert python.main(["replace", "--batch", str(batch)]) == 1
        assert "not replaceable: difficulty" in capsys.readouterr().out


LADDER = Concept(key="gen", title="Generators", atoms=[1, 2, 3, 4])
LADDER_ATOMS = {1: atom(1, 1), 2: atom(2, 3), 3: atom(3, 5), 4: atom(4, 7)}


class DescribeTheRungGate:

    def holds(self, memory: dict[int, MemoryState | None], atom_id: int = 3) -> bool:
        gate = RungGate([LADDER])
        return gate.holds_back(LADDER_ATOMS[atom_id], LADDER_ATOMS, memory)

    def it_holds_a_new_r5_while_its_r3_is_unseen(self):
        assert self.holds({}) is True

    def it_holds_it_while_the_r3_is_below_three_days(self):
        assert self.holds({2: reviewed(2, 2.99)}) is True

    def it_serves_it_once_the_r3_reaches_three_days(self):
        assert self.holds({2: reviewed(2, 3.0)}) is False

    def it_never_holds_a_review_of_an_r5_already_met(self):
        assert self.holds({3: reviewed(3, 0.5)}) is False

    def it_holds_no_other_rung(self):
        assert [i for i in (1, 2, 4) if self.holds({}, i)] == []

    def it_waits_for_every_r3_of_the_concept(self):
        concept = Concept(key="gen", title="Generators", atoms=[2, 3, 5])
        atoms = {2: atom(2, 3), 3: atom(3, 5), 5: atom(5, 3)}
        gate = RungGate([concept])
        assert gate.holds_back(atoms[3], atoms, {2: reviewed(2, 9.0)}) is True
        assert gate.holds_back(atoms[3], atoms, {2: reviewed(2, 9.0), 5: reviewed(5, 3.0)}) is False

    def it_serves_an_r5_in_a_concept_with_no_r3(self):
        concept = Concept(key="types", title="Types", atoms=[3])
        assert RungGate([concept]).holds_back(atom(3, 5), {3: atom(3, 5)}, {}) is False

    def it_serves_an_r5_that_belongs_to_no_concept(self):
        assert RungGate([]).holds_back(atom(3, 5), {3: atom(3, 5)}, {}) is False


def rung_curriculum(root: Path) -> CurriculumRoot:
    atoms = [
        {"id": i, "rule": f"r{i}", "grader_type": "run", "name_pool": ["x"], "value_pool": [1],
         "difficulty": rung, "ladder_order": i * 100, "prerequisites": [], "ast_matcher_spec": {},
         "prompt_template": "p", "run_spec": {"checks": []}, "track": "t", "category": "c",
         "tier": "beginner"}
        for i, rung in ((1, 3), (2, 5))
    ]
    (root / "atoms-live.json").write_text(json.dumps(atoms))
    return CurriculumRoot(root=root, subjects=frozenset({"code"}), rungs=True)


class DescribeTheCatalog:
    @pytest.fixture
    def database(self, tmp_path):
        db = ExerciseDB(tmp_path / "rungs.sqlite3", curriculum=rung_curriculum(tmp_path),
                        expected_language="php")
        db.migrate()
        yield db
        db.close()

    def due(self, database: ExerciseDB, gate: RungGate | None) -> list[int]:
        catalog = Catalog(database, Scheduler(), rung_gate=gate)
        return [entry.atom.id for entry in catalog.due_atoms(NOW)]

    def it_withholds_the_r5_until_the_r3_is_stable(self, database):
        gate = RungGate([Concept(key="gen", title="Generators", atoms=[1, 2])])
        assert self.due(database, gate) == [1]
        database.save_memory_state(MemoryState(1, 3.5, 5.0, NOW.isoformat(), NOW.isoformat()))
        assert self.due(database, gate) == [1, 2]

    def it_withholds_nothing_without_a_gate(self, database):
        assert sorted(self.due(database, None)) == [1, 2]


class DescribeTheServer:
    def it_gates_rungs_only_in_a_rungs_language(self, tmp_path):
        python = ExerciseDB(tmp_path / "python.sqlite3")
        python.migrate()
        try:
            assert Server(python, question_judge=KeywordQuestionJudge()).catalog.rung_gate is None
        finally:
            python.close()
        root = rung_curriculum(tmp_path)
        (root.root / "concepts.json").write_text(json.dumps({"concepts": [
            {"key": "gen", "title": "Generators", "atoms": [1, 2]}]}))
        (root.root / "decks").mkdir()
        (root.root / "psl-symbols.json").write_text(
            resolve("php").curriculum.psl_symbols_path().read_text())
        php = ExerciseDB(tmp_path / "php.sqlite3", curriculum=root, expected_language="php")
        php.migrate()
        try:
            server = Server(php, question_judge=KeywordQuestionJudge())
            assert server.catalog.rung_gate is not None
            php.save_memory_state(MemoryState(1, 1.0, 5.0, NOW.isoformat(),
                                              (NOW + timedelta(days=1)).isoformat()))
            reply = server.handle({"id": 1, "method": "next_atom",
                                   "params": {"now": NOW.isoformat(), "seed": 1}})
            assert reply["ok"] is False and "no atom is unlocked and due" in reply["error"]["message"]
        finally:
            php.close()


# ------------------------------------------------------------------ pre-read

PRE_READ = Card(id="gen-predict", deck="php-b15", shape="distinction", front="What prints?",
                back="1", options=("1", "2", "3"), answer=0, why=("a", "b", "c"),
                blank=None, tags=(), note=None, concept="gen")
GENERATORS = Concept(key="gen", title="Generators", atoms=[1, 2], transfer_class="N",
                     pre_read="gen-predict", entry={"headline": "yield"})
LOOPS = Concept(key="loops", title="Loops", atoms=[3], transfer_class="T",
                entry={"headline": "for"})


@pytest.fixture
def database(tmp_path: Path):
    db = ExerciseDB(tmp_path / "pre-read.sqlite3")
    db.migrate()
    yield db
    db.close()


@pytest.fixture
def server(database: ExerciseDB) -> Server:
    instance = Server(database, question_judge=KeywordQuestionJudge(), clock=lambda: NOW)
    instance.concepts = ConceptTracker(database, instance.concept_store, [GENERATORS, LOOPS])
    instance._recall_cards[PRE_READ.card_key] = PRE_READ
    return instance


def state(server: Server, **params: Any) -> dict[str, Any]:
    response = server.handle({"id": 1, "method": "concept_state",
                              "params": {"now": NOW.isoformat(), **params}})
    assert response["ok"], response.get("error")
    return response["result"]


class DescribeThePreRead:
    def it_serves_the_predict_card_with_the_first_atom(self, server):
        reply = state(server, atom_id=1)
        assert reply["entry"]["key"] == "gen"
        assert reply["pre_read"] == {
            "card_key": "php-b15/gen-predict", "deck": "php-b15", "shape": "distinction",
            "front": "What prints?", "options": ["1", "2", "3"], "blank": None, "tags": [],
            "runs": [],
        }

    def it_never_sends_the_answer(self, server):
        card = state(server, atom_id=1)["pre_read"]
        assert not {"answer", "back", "why"} & set(card)

    def it_serves_it_again_until_it_is_reviewed(self, server, database):
        assert state(server, atom_id=2)["pre_read"] is not None
        database.record_card_review({"review_id": "r1", "card_key": "php-b15/gen-predict",
                                     "ts": NOW.isoformat(), "grade": 3})
        assert state(server, atom_id=2)["pre_read"] is None

    def it_stops_once_an_atom_of_the_concept_was_reviewed(self, server, database):
        database.save_memory_state(MemoryState(2, 1.0, 5.0, NOW.isoformat(), NOW.isoformat()))
        assert state(server, atom_id=1)["pre_read"] is None

    def it_serves_nothing_for_a_concept_without_one(self, server):
        assert state(server, atom_id=3)["pre_read"] is None
        assert state(server, atom_id=999)["pre_read"] is None

    def it_serves_nothing_on_a_read(self, server):
        assert state(server)["pre_read"] is None

    def it_loads_the_fields_from_the_curriculum(self, tmp_path):
        path = tmp_path / "concepts.json"
        path.write_text(json.dumps({"concepts": [
            {"key": "gen", "title": "G", "atoms": [1], "transfer_class": "F", "pre_read": "c"},
            {"key": "old", "title": "O", "atoms": [2]},
        ]}))
        loaded = {c.key: c for c in load_concepts(path)}
        assert (loaded["gen"].transfer_class, loaded["gen"].pre_read) == ("F", "c")
        assert (loaded["old"].transfer_class, loaded["old"].pre_read) == (None, None)


def concept(key: str, atoms: list[int], **extra: Any) -> dict[str, Any]:
    return {"key": key, "atoms": atoms, "prerequisite_concepts": [], **extra}


def card(card_id: str, **extra: Any) -> tuple[str, dict[str, Any]]:
    return ("php-b15.json", {"id": card_id, "shape": "distinction", "front": "What prints?",
                             "back": "1", "options": ["1", "2", "3"], "answer": 0,
                             "why": ["a", "b", "c"], **extra})


GRAPH_ATOMS = [{"id": 1, "rule": "one", "difficulty": 1}, {"id": 2, "rule": "two", "difficulty": 5}]


class DescribeTheConceptGraph:
    @pytest.fixture
    def check(self):
        return load_tool("concept_graph").check

    def it_accepts_a_sound_pre_read(self, check):
        concepts = [concept("gen", [1, 2], transfer_class="N", pre_read="p")]
        assert check(GRAPH_ATOMS, concepts, [card("p", concept="gen")]) == []

    def it_accepts_a_t_concept_with_no_pre_read(self, check):
        assert check(GRAPH_ATOMS, [concept("gen", [1, 2], transfer_class="T")], []) == []

    def it_refuses_an_unknown_class(self, check):
        assert check(GRAPH_ATOMS, [concept("gen", [1, 2], transfer_class="Q")], []) == [
            "gen: transfer_class 'Q' is not one of T, F, N, X"]

    def it_refuses_an_f_n_or_x_concept_without_a_pre_read(self, check):
        assert check(GRAPH_ATOMS, [concept("gen", [1, 2], transfer_class="X")], []) == [
            "gen: an X concept names a pre_read predict card"]

    def it_refuses_a_pre_read_on_a_t_concept_or_one_with_no_class(self, check):
        cards = [card("p", concept="gen")]
        assert check(GRAPH_ATOMS, [concept("gen", [1, 2], transfer_class="T", pre_read="p")],
                     cards) == ["gen: pre_read is only for an F, N or X concept"]
        assert check(GRAPH_ATOMS, [concept("gen", [1, 2], pre_read="p")], cards) == [
            "gen: pre_read is only for an F, N or X concept"]

    def it_refuses_a_pre_read_naming_no_card_of_the_concept(self, check):
        concepts = [concept("gen", [1, 2], transfer_class="N", pre_read="p")]
        assert check(GRAPH_ATOMS, concepts, []) == [
            "gen: pre_read 'p' names no card whose concept is gen"]

    def it_refuses_a_pre_read_that_is_not_a_predict_card(self, check):
        concepts = [concept("gen", [1, 2], transfer_class="N", pre_read="p")]
        cloze = ("php-b15.json", {"id": "p", "shape": "cloze", "front": "f ____", "back": "b",
                                  "blank": "x", "concept": "gen"})
        assert check(GRAPH_ATOMS, concepts, [cloze]) == [
            "gen: pre_read 'p' is a cloze card; a pre-read is a distinction card with options"]

    def it_refuses_a_pre_read_that_is_a_reading_twin(self, check):
        concepts = [concept("gen", [1, 2], transfer_class="N", pre_read="p")]
        twin = card("p", concept="gen", twin_of="one")
        assert check(GRAPH_ATOMS, concepts, [twin]) == [(
            "gen: pre_read 'p' is the reading twin of 'one', held back until that atom passes; "
            "a pre-read comes before the first atom")]

    def it_refuses_an_off_rung_atom_in_a_classed_concept(self, check):
        atoms = [{"id": 1, "rule": "one", "difficulty": 4}]
        assert check(atoms, [concept("gen", [1], transfer_class="T")], []) == [
            "atom 1 one (gen): difficulty 4 is not a rung; use 1, 3, 5 or 7 (r1, r3, r5, r7)"]


class DescribeValidateConcepts:
    @pytest.fixture
    def problems(self):
        return load_tool("validate_concepts")._rung_problems

    def it_accepts_no_class_and_a_sound_class(self, problems):
        assert problems({}, "c") == []
        assert problems({"transfer_class": "T"}, "c") == []
        assert problems({"transfer_class": "F", "pre_read": "card"}, "c") == []

    def it_refuses_what_concept_graph_refuses_without_the_decks(self, problems):
        assert problems({"transfer_class": "t"}, "c") == [
            "c: transfer_class 't' is not one of T, F, N, X"]
        assert problems({"transfer_class": "N"}, "c") == [
            "c: an N concept names a pre_read predict card"]
        assert problems({"transfer_class": "T", "pre_read": "card"}, "c") == [
            "c: pre_read is only for an F, N or X concept"]
        assert problems({"transfer_class": "N", "pre_read": ""}, "c") == [
            "c: an N concept names a pre_read predict card"]

    def it_runs_inside_check(self):
        validate = load_tool("validate_concepts")
        candidate = {
            "key": "c", "title": "c", "atoms": [1], "transfer_class": "N",
            "entry": {"headline": "h", "why": "w", "source": {"url": "https://docs.python.org/3/"},
                      "sections": [{"heading": "s", "body": "b"}],
                      "questions": [{"q": "q?", "options": ["aa", "bb"], "why": ["x", "y"],
                                     "answer": 0}]},
            "mastery": {"headline": "m", "earned": "e"},
        }
        assert validate.check([candidate], {1: {}}, {}) == [
            "c: an N concept names a pre_read predict card"]
