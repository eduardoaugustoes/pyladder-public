"""PHP is registered, boots on its own curriculum, and never touches Python's DB (C16).

The real registry (``curriculum/languages.json``) is read as it ships. Only the
DB paths move: every test writes a copy of the registry whose ``database``
entries point into ``tmp_path`` (curriculum roots stay the real folders), so no
test opens ``sidecar/languages/php.sqlite3`` or the live Python DB.
"""

from __future__ import annotations

import importlib.util
import json
import sqlite3
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

from pyladder_sidecar import plugins
from pyladder_sidecar.apply_question_judge import KeywordQuestionJudge
from pyladder_sidecar.exercise_db import ExerciseDB, WrongLanguageDatabase
from pyladder_sidecar.languages import (
    Language,
    default_registry_path,
    load_registry,
    marked_language,
)
from pyladder_sidecar.psl.symbols import load_config
from pyladder_sidecar.server import EXIT_WRONG_LANGUAGE, Server

SIDECAR = Path(__file__).resolve().parents[1]


def load_tool(name: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(f"php_boot_{name}", SIDECAR / "tools" / f"{name}.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def registry_copy(folder: Path, databases: dict[str, Path]) -> Path:
    """The real registry, with each language's DB at ``databases[id]``."""
    real = default_registry_path()
    raw = json.loads(real.read_text(encoding="utf-8"))
    for entry in raw["languages"]:
        entry["curriculum_root"] = str((real.parent / entry["curriculum_root"]).resolve())
        entry["database"] = str(databases[entry["id"]])
    path = folder / "languages.json"
    path.write_text(json.dumps(raw), encoding="utf-8")
    return path


@pytest.fixture
def databases(tmp_path: Path) -> dict[str, Path]:
    return {"python": tmp_path / "python.sqlite3", "php": tmp_path / "languages" / "php.sqlite3"}


@pytest.fixture
def registry(tmp_path: Path, databases: dict[str, Path]) -> Path:
    return registry_copy(tmp_path, databases)


def boot(language: Language) -> Server:
    language.database.parent.mkdir(parents=True, exist_ok=True)
    database = ExerciseDB(language.database, curriculum=language.curriculum, expected_language=language.id)
    database.migrate()
    return Server(database, question_judge=KeywordQuestionJudge(), plugin=plugins.get(language.plugin))


def call(server: Server, method: str, **params: Any) -> dict[str, Any]:
    return server.handle({"id": method, "method": method, "params": params})


def count(database: Path, table: str) -> int:
    connection = sqlite3.connect(f"file:{database}?mode=ro", uri=True)
    try:
        return int(connection.execute(f'SELECT COUNT(*) FROM "{table}"').fetchone()[0])
    finally:
        connection.close()


def rules(database: Path) -> set[str]:
    connection = sqlite3.connect(f"file:{database}?mode=ro", uri=True)
    try:
        return {row[0] for row in connection.execute("SELECT rule FROM atoms")}
    finally:
        connection.close()


def php_atoms() -> list[dict[str, Any]]:
    return json.loads(load_registry()["php"].curriculum.atoms_path().read_text(encoding="utf-8"))


@pytest.fixture
def php(registry: Path) -> Any:
    server = boot(load_registry(registry)["php"])
    yield server
    server.exercise_db.close()


class DescribeTheRealRegistry:
    def it_registers_php_beside_python(self):
        languages = load_registry()
        assert list(languages) == ["python", "php"]
        php = languages["php"]
        assert php.plugin == "php"
        assert php.curriculum.subjects == frozenset({"code", "typing"})
        assert php.curriculum.root == SIDECAR.parent / "curriculum" / "languages" / "php"
        assert php.database == SIDECAR / "languages" / "php.sqlite3"
        assert php.database != languages["python"].database

    def it_keeps_deck_names_unique_across_both_languages(self, capsys):
        assert load_tool("validate_deck_names").main([]) == 0
        assert "all unique" in capsys.readouterr().out


class DescribeThePhpSidecar:
    def it_serves_the_first_php_atom(self, php):
        first = min(php_atoms(), key=lambda atom: atom["ladder_order"])
        reply = call(php, "next_atom", now=datetime.now(UTC).isoformat(), seed=1)
        assert reply["ok"], reply
        assert reply["result"]["atom_id"] == first["id"]
        assert first["prerequisites"] == []

    def it_lists_only_its_own_recall_decks(self, php):
        reply = call(php, "recall_decks")
        assert reply["ok"], reply
        own = sorted(path.stem for path in php.exercise_db.curriculum.decks_dir().glob("*.json"))
        assert own
        assert sorted(deck["deck"] for deck in reply["result"]["decks"]) == own

    def it_drills_php_symbols(self, php):
        php_config = load_config(php.exercise_db.curriculum.psl_symbols_path())
        reply = call(php, "psl_next_target")
        assert reply["ok"], reply
        target = reply["result"]
        assert target["symbol"] == php_config.stages[0].symbols[0] == ";"
        assert target["stage_name"] == php_config.stages[0].name
        assert {"$", ";", ">", "?"} <= {symbol.glyph for symbol in php.psl_config.symbols}
        assert set(php.psl_config.bigrams) >= {"$this->", "=>", "->", "::", "function "}

    def it_offers_no_apply_problems_or_exercises(self, php):
        assert php.apply_problems == []
        assert php.exercises == []

    def it_answers_the_header_reads_on_a_fresh_ladder(self, php):
        for method in ("stats", "lifetime", "stability", "concept_state", "ladder", "psl_progress"):
            reply = call(php, method, now=datetime.now(UTC).isoformat())
            assert reply["ok"], (method, reply)


class DescribeThePhpDb:
    def it_is_marked_php_and_holds_nothing_from_python(self, php, databases):
        php_db = databases["php"]
        assert marked_language(php_db) == "php"
        assert rules(php_db) == {atom["rule"] for atom in php_atoms()}
        for table in ("attempts", "card_memory_state", "card_reviews", "typing_drills"):
            assert count(php_db, table) == 0, table

    def it_is_created_and_marked_by_pyladderd_on_first_boot(self, registry, databases):
        assert not databases["php"].parent.exists()
        process = subprocess.run(
            [sys.executable, "-m", "pyladder_sidecar.server", "--registry", str(registry), "--language", "php"],
            input="", capture_output=True, text=True, timeout=60, check=False,
        )
        assert process.returncode == 0, process.stderr
        assert '"ready"' in process.stdout
        assert marked_language(databases["php"]) == "php"
        assert not databases["python"].exists()

    def it_is_created_and_marked_by_atomctl_sync_without_a_sidecar_boot(self, registry, databases, capsys):
        assert not databases["php"].parent.exists()
        assert load_tool("atomctl").main(["--registry", str(registry), "--language", "php", "sync"]) == 0
        assert "created:" in capsys.readouterr().out
        assert marked_language(databases["php"]) == "php"
        assert rules(databases["php"]) == {atom["rule"] for atom in php_atoms()}
        assert count(databases["php"], "memory_state") == len(php_atoms())
        assert not databases["python"].exists()


@pytest.fixture
def python_db(registry: Path, databases: dict[str, Path]) -> Path:
    """A Python DB seeded from the real Python curriculum, in tmp_path."""
    boot(load_registry(registry)["python"]).exercise_db.close()
    assert count(databases["python"], "atoms") > 0
    return databases["python"]


class DescribeTheMarkKeepsTheLanguagesApart:
    def it_refuses_to_serve_php_from_the_python_db(self, tmp_path, python_db):
        (tmp_path / "crossed").mkdir()
        crossed = registry_copy(tmp_path / "crossed", {"python": python_db, "php": python_db})
        php = load_registry(crossed)["php"]
        database = ExerciseDB(php.database, curriculum=php.curriculum, expected_language="php")
        try:
            with pytest.raises(WrongLanguageDatabase, match="belongs to language 'python', not 'php'"):
                database.migrate()
        finally:
            database.close()
        process = subprocess.run(
            [sys.executable, "-m", "pyladder_sidecar.server", "--registry", str(crossed), "--language", "php"],
            input="", capture_output=True, text=True, timeout=60, check=False,
        )
        assert process.returncode == EXIT_WRONG_LANGUAGE
        assert process.stdout == ""

    def it_makes_atomctl_language_php_refuse_the_python_db(self, tmp_path, python_db, capsys):
        (tmp_path / "crossed").mkdir()
        crossed = registry_copy(tmp_path / "crossed", {"python": python_db, "php": python_db})
        before = count(python_db, "atoms")
        assert load_tool("atomctl").main(["--registry", str(crossed), "--language", "php", "sync"]) == 1
        assert "belongs to language 'python', not 'php'" in capsys.readouterr().out
        assert count(python_db, "atoms") == before
        assert marked_language(python_db) == "python"

    def it_makes_atomctl_language_python_refuse_the_php_db(self, tmp_path, php, databases, capsys):
        (tmp_path / "crossed").mkdir()
        crossed = registry_copy(tmp_path / "crossed", {"python": databases["php"], "php": databases["php"]})
        assert load_tool("atomctl").main(["--registry", str(crossed), "--language", "python", "sync"]) == 1
        assert "belongs to language 'php', not 'python'" in capsys.readouterr().out
        assert rules(databases["php"]) == {atom["rule"] for atom in php_atoms()}
        assert marked_language(databases["php"]) == "php"


class DescribeTheSnapshot:
    def it_captures_the_php_db_beside_the_python_one(self, registry, python_db, php, databases,
                                                      tmp_path, monkeypatch, capsys):
        atomctl = load_tool("atomctl")
        monkeypatch.setattr(atomctl, "SNAP_ROOT", tmp_path / "snapshots")

        assert atomctl.main(["--registry", str(registry), "--language", "python", "snapshot"]) == 0

        (snapshot,) = (tmp_path / "snapshots").iterdir()
        copy = snapshot / "languages" / "php" / "php.sqlite3"
        assert marked_language(copy) == "php"
        assert "also captured: php" in capsys.readouterr().out
