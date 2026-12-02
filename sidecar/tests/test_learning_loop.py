"""The learning loop a Python programmer meets in another language (spec §6, plan S4.1).

Three pieces, each optional, so Python is untouched:

* a concept's ``python_contrast`` rides on its entry briefing, taught once;
* a failed CODE grade names the first matching ``habit`` as ``false_friend``,
  never on a pass and never on the APPLY path;
* a RECALL card with ``twin_of`` waits until its atom has passed once and was
  last attempted before today (local date).

The server runs on a temp DB with the real Python curriculum; the concepts and
decks under test are swapped in, so no curriculum file is touched.
"""

from __future__ import annotations

import dataclasses
import importlib.util
import json
from datetime import datetime, timedelta
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

from pyladder_sidecar.apply_question_judge import KeywordQuestionJudge
from pyladder_sidecar.concepts import Concept, ConceptTracker, habits_for, load_concepts
from pyladder_sidecar.curriculum_root import default_root
from pyladder_sidecar.exercise_db import ExerciseDB
from pyladder_sidecar.recall.deck import Card, Deck
from pyladder_sidecar.server import Server

TOOLS = Path(__file__).resolve().parents[1] / "tools"

# Local noon, so "yesterday" and "an hour ago" cannot straddle midnight.
NOW = datetime(2026, 11, 30, 12, 0).astimezone()

ANY_ASSIGNMENT = {
    "id": "any-assignment",
    "matcher": {"kind": "node", "node": "Assign", "constraints": []},
    "note": "Any assignment: matches a passing answer too.",
}
ANY_FUNCTION = {
    "id": "any-function",
    "matcher": {"kind": "node", "node": "FunctionDef", "constraints": []},
    "note": "Any function definition.",
}
CONTRAST = {"python": "x = 1", "false_friend": "a Python name has no sigil"}

# Real atoms: 1 assign-int-literal (parse), 68 sliding-window-longest-unique
# (run; the atom behind APPLY's longest-unique-substring), 24 indexing.
HABIT_CONCEPT = Concept(
    key="loop-habits", title="Habits", atoms=[1, 68],
    entry={"headline": "h", "why": "w"}, python_contrast=CONTRAST,
    habits=[ANY_ASSIGNMENT, ANY_FUNCTION],
)
PLAIN_CONCEPT = Concept(
    key="loop-plain", title="Plain", atoms=[24], entry={"headline": "h", "why": "w"},
)


def load_tool(name: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(f"loop_{name}", TOOLS / f"{name}.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def server(tmp_path: Path):
    database = ExerciseDB(tmp_path / "loop.sqlite3")
    database.migrate()
    instance = Server(database, question_judge=KeywordQuestionJudge(), clock=lambda: NOW)
    instance.concepts = ConceptTracker(
        database, instance.concept_store, [HABIT_CONCEPT, PLAIN_CONCEPT]
    )
    yield instance
    database.close()


def call(server: Server, method: str, **params: Any) -> dict[str, Any]:
    response = server.handle({"id": method, "method": method, "params": params})
    assert response["ok"], response.get("error")
    return response["result"]


def grade(server: Server, atom_id: int, source: str, **bindings: str) -> dict[str, Any]:
    return call(server, "grade", atom_id=atom_id, source=source, bindings=bindings)


class DescribeThePythonContrast:
    def it_rides_on_the_entry_of_a_concept_that_has_one(self, server):
        entry = call(server, "concept_state", now=NOW.isoformat(), atom_id=1)["entry"]
        assert entry["key"] == "loop-habits"
        assert entry["python_contrast"] == CONTRAST

    def it_is_absent_from_a_concept_without_one(self, server):
        entry = call(server, "concept_state", now=NOW.isoformat(), atom_id=24)["entry"]
        assert entry["key"] == "loop-plain"
        assert "python_contrast" not in entry

    def it_is_read_from_the_concepts_file(self, tmp_path):
        path = tmp_path / "concepts.json"
        path.write_text(json.dumps({"concepts": [
            {"key": "k", "title": "t", "atoms": [1], "python_contrast": CONTRAST,
             "habits": [ANY_ASSIGNMENT]},
            {"key": "p", "title": "t", "atoms": [2]},
        ]}))
        with_loop, plain = load_concepts(path)
        assert (with_loop.python_contrast, with_loop.habits) == (CONTRAST, [ANY_ASSIGNMENT])
        assert (plain.python_contrast, plain.habits) == (None, [])

    def it_is_carried_by_no_python_concept(self):
        concepts = load_concepts(default_root().concepts_path())
        assert concepts
        assert all(c.python_contrast is None and not c.habits for c in concepts)


class DescribeTheFalseFriend:
    def it_names_the_habit_a_failed_attempt_shows(self, server):
        reply = grade(server, 1, 'age = "42"\n', name="age", value="42")
        assert reply["passed"] is False
        assert reply["false_friend"] == {"id": "any-assignment", "note": ANY_ASSIGNMENT["note"]}

    def it_is_never_shown_on_a_pass(self, server):
        """The habit matches this passing answer too; only the pass keeps it out."""
        reply = grade(server, 1, "age = 42\n", name="age", value="42")
        assert reply["passed"] is True
        assert "false_friend" not in reply

    def it_is_absent_when_no_habit_matches(self, server):
        reply = grade(server, 1, "print(42)\n", name="age", value="42")
        assert reply["passed"] is False
        assert "false_friend" not in reply

    def it_is_absent_for_an_atom_whose_concept_has_no_habits(self, server):
        reply = grade(server, 24, "x = 1\n", name="items", value="0")
        assert reply["passed"] is False
        assert "false_friend" not in reply

    def it_never_reaches_the_apply_path(self, server):
        """The same failing source names the habit in CODE and nothing in APPLY."""
        source = "def longest_unique(s):\n    return 0\n"
        code = grade(server, 68, source, name="longest_unique")
        assert code["passed"] is False
        assert code["false_friend"]["id"] == "any-function"
        run = call(server, "apply_run", session_id="s1",
                   problem_id="longest-unique-substring", source=source)
        assert "false_friend" not in json.dumps(run)


class DescribeAHabitScopedToSomeAtoms:
    """A habit with ``atoms`` is named only on those atoms' failed answers."""

    @pytest.fixture
    def scoped(self, tmp_path: Path):
        database = ExerciseDB(tmp_path / "scoped.sqlite3")
        database.migrate()
        instance = Server(database, question_judge=KeywordQuestionJudge(), clock=lambda: NOW)
        concept = dataclasses.replace(HABIT_CONCEPT, habits=[{**ANY_ASSIGNMENT, "atoms": [68]}, ANY_FUNCTION])
        instance.concepts = ConceptTracker(database, instance.concept_store, [concept, PLAIN_CONCEPT])
        yield instance
        database.close()

    def it_keeps_the_habit_off_another_atom_of_the_concept(self, scoped):
        reply = grade(scoped, 1, 'age = "42"\n', name="age", value="42")
        assert reply["passed"] is False
        assert "false_friend" not in reply

    def it_picks_the_scoped_habits_by_atom(self):
        habits = [{**ANY_ASSIGNMENT, "atoms": [68]}, ANY_FUNCTION]
        assert habits_for(habits, 1) == [ANY_FUNCTION]
        assert habits_for(habits, 68) == habits


class DescribeTheConceptValidator:
    @pytest.fixture
    def check(self):
        return load_tool("validate_concepts")._learning_loop_problems

    def it_accepts_a_contrast_and_habits(self, check):
        assert check({"python_contrast": CONTRAST, "habits": [ANY_ASSIGNMENT]}, "k") == []

    def it_accepts_a_concept_with_neither(self, check):
        assert check({}, "k") == []

    def it_names_each_defect(self, check):
        problems = check({
            "python_contrast": {"python": "x"},
            "habits": [ANY_ASSIGNMENT, ANY_ASSIGNMENT, {"id": "b", "matcher": "==", "note": ""}],
        }, "k")
        assert problems == [
            "k: python_contrast.false_friend missing or empty",
            "k: habit 1 repeats id 'any-assignment'",
            "k: habit 2 matcher must be a parse spec object",
            "k: habit 2 note missing or empty",
        ]

    def it_holds_a_habit_scope_to_the_concepts_own_atoms(self, check):
        concept = {"atoms": [1, 2], "habits": [{**ANY_ASSIGNMENT, "atoms": [2, 9]},
                                               {**ANY_FUNCTION, "atoms": []}]}
        assert check(concept, "k") == [
            "k: habit 0 atoms [9] are not atoms of this concept",
            "k: habit 1 atoms must be a non-empty list of atom ids",
        ]
        assert check({"atoms": [1, 2], "habits": [{**ANY_ASSIGNMENT, "atoms": [2]}]}, "k") == []


def twin(card_id: str, twin_of: str | None) -> Card:
    return Card(
        id=card_id, deck="loop", shape="term", front=f"front {card_id}", back="back",
        options=(), answer=None, why=(), blank=None, tags=("loop",), note=None,
        twin_of=twin_of,
    )


def attempt(server: Server, atom_id: int, when: datetime, *, passed: bool) -> None:
    server.exercise_db.record_attempt({
        "attempt_id": f"{atom_id}-{when.isoformat()}", "atom_id": atom_id,
        "ts": when.astimezone().isoformat(), "final_source": "", "passed": passed,
    })


def served(server: Server, card: Card) -> bool:
    server.recall_decks = [Deck(deck="loop", title="Loop", sources=(), cards=(card,))]
    return call(server, "recall_next", deck="loop")["card"] is not None


class DescribeTheReadingTwinGate:
    def it_hides_a_twin_whose_atom_never_passed(self, server):
        attempt(server, 1, NOW - timedelta(days=3), passed=False)
        assert not served(server, twin("t", "assign-int-literal"))

    def it_hides_a_twin_whose_atom_was_passed_today(self, server):
        attempt(server, 1, NOW - timedelta(hours=1), passed=True)
        assert not served(server, twin("t", "assign-int-literal"))

    def it_hides_a_twin_whose_atom_was_last_tried_today_after_an_earlier_pass(self, server):
        attempt(server, 1, NOW - timedelta(days=2), passed=True)
        attempt(server, 1, NOW - timedelta(hours=1), passed=False)
        assert not served(server, twin("t", "assign-int-literal"))

    def it_serves_a_twin_whose_atom_was_passed_yesterday(self, server):
        attempt(server, 1, NOW - timedelta(days=1), passed=True)
        assert served(server, twin("t", "assign-int-literal"))

    def it_hides_a_twin_of_a_rule_with_no_atom(self, server):
        assert not served(server, twin("t", "no-such-rule"))

    def it_always_serves_a_card_without_twin_of(self, server):
        assert served(server, twin("t", None))

    def it_counts_a_held_back_twin_in_no_deck_due_count(self, server):
        # Open from S4.1: the picker read "2 due" while recall_next served one.
        server.recall_decks = [Deck(deck="loop", title="Loop", sources=(), cards=(
            twin("t", "assign-int-literal"), twin("plain", None),
        ))]
        row = call(server, "recall_decks")["decks"][0]
        assert (row["cards"], row["due"], row["tag_due"]) == (2, 1, {"loop": 1})
        assert call(server, "recall_next", deck="loop")["remaining"] == row["due"]

    def it_counts_a_twin_once_its_atom_passed_yesterday(self, server):
        attempt(server, 1, NOW - timedelta(days=1), passed=True)
        server.recall_decks = [Deck(deck="loop", title="Loop", sources=(), cards=(
            twin("t", "assign-int-literal"), twin("plain", None),
        ))]
        assert call(server, "recall_decks")["decks"][0]["due"] == 2
        assert call(server, "recall_next", deck="loop")["remaining"] == 2

    def it_reads_twin_of_from_a_deck_and_the_validator_accepts_it(self):
        check = load_tool("validate_decks").check_card
        raw = {"id": "t", "shape": "term", "front": "f", "back": "b",
               "twin_of": "assign-int-literal"}
        assert check(raw, "t") == []
        assert Card.from_dict(raw, "loop").twin_of == "assign-int-literal"
        assert check({**raw, "twin_of": ""}, "t") == ["t: twin_of must be a non-empty atom rule"]


# Engine item E16, second half: a Hack concept is taught to someone who knows
# PHP too, so it may carry a `php_contrast` beside the Python one, and a habit
# may come `from` PHP; the reply then says so, and the app labels it PHP.
PHP_CONTRAST = {"php": "$xs = [1, 2];", "false_friend": "a Hack vec is not a PHP array"}
PHP_HABIT = {**ANY_ASSIGNMENT, "id": "php-assignment", "from": "php"}
HACK_CONCEPT = Concept(
    key="hack-loop", title="Hack", atoms=[1], entry={"headline": "h", "why": "w"},
    python_contrast=CONTRAST, php_contrast=PHP_CONTRAST, habits=[PHP_HABIT],
)


@pytest.fixture
def hack_server(tmp_path: Path):
    database = ExerciseDB(tmp_path / "hack.sqlite3")
    database.migrate()
    instance = Server(database, question_judge=KeywordQuestionJudge(), clock=lambda: NOW)
    instance.concepts = ConceptTracker(
        database, instance.concept_store, [HACK_CONCEPT, PLAIN_CONCEPT]
    )
    yield instance
    database.close()


class DescribeThePhpContrast:
    def it_rides_on_the_entry_beside_the_python_one(self, hack_server):
        entry = call(hack_server, "concept_state", now=NOW.isoformat(), atom_id=1)["entry"]
        assert entry["php_contrast"] == PHP_CONTRAST
        assert entry["python_contrast"] == CONTRAST

    def it_is_absent_from_a_concept_without_one(self, server):
        entry = call(server, "concept_state", now=NOW.isoformat(), atom_id=1)["entry"]
        assert "php_contrast" not in entry

    def it_is_read_from_the_concepts_file(self, tmp_path):
        path = tmp_path / "concepts.json"
        path.write_text(json.dumps({"concepts": [
            {"key": "k", "title": "t", "atoms": [1], "php_contrast": PHP_CONTRAST},
            {"key": "p", "title": "t", "atoms": [2]},
        ]}))
        hack, plain = load_concepts(path)
        assert (hack.php_contrast, plain.php_contrast) == (PHP_CONTRAST, None)

    def it_names_a_php_habit_as_from_php(self, hack_server):
        reply = grade(hack_server, 1, 'age = "42"\n', name="age", value="42")
        assert reply["false_friend"] == {
            "id": "php-assignment", "note": ANY_ASSIGNMENT["note"], "from": "php",
        }

    def it_leaves_a_python_habit_unlabelled(self, server):
        reply = grade(server, 1, 'age = "42"\n', name="age", value="42")
        assert "from" not in reply["false_friend"]


class DescribeThePhpContrastValidator:
    @pytest.fixture
    def check(self):
        return load_tool("validate_concepts")._learning_loop_problems

    def it_accepts_a_php_contrast_and_a_php_habit(self, check):
        assert check({"php_contrast": PHP_CONTRAST, "habits": [PHP_HABIT]}, "k") == []

    def it_names_each_defect(self, check):
        problems = check({
            "php_contrast": {"php": "$x"},
            "habits": [{**ANY_ASSIGNMENT, "from": "ruby"}],
        }, "k")
        assert problems == [
            "k: php_contrast.false_friend missing or empty",
            "k: habit 0 from must be 'python' or 'php', not 'ruby'",
        ]
