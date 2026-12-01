"""Two languages never share a DB, a deck or a symbol (spec §5.1-5.2, C3, C8).

The fixtures under ``tests/fixtures/languages/`` hold two small languages:
``alpha`` offers every subject, ``beta`` offers CODE and TYPING with no APPLY or
exercise files. Every test copies that folder to ``tmp_path`` and runs from a
*different* working directory, so a path resolved against the cwd instead of
the registry's folder lands somewhere else and fails.
"""

from __future__ import annotations

import importlib.util
import shutil
import sqlite3
import subprocess
import sys
from pathlib import Path
from types import ModuleType

import pytest

from pyladder_sidecar import plugins
from pyladder_sidecar.apply_question_judge import KeywordQuestionJudge
from pyladder_sidecar.exercise_db import ExerciseDB, WrongLanguageDatabase
from pyladder_sidecar.languages import Language, load_registry, marked_language
from pyladder_sidecar.server import Server

SIDECAR = Path(__file__).resolve().parents[1]
FIXTURES = SIDECAR / "tests" / "fixtures" / "languages"


def load_tool(name: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(f"isolation_{name}", SIDECAR / "tools" / f"{name}.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def registry(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A copy of the fixture registry, with the cwd somewhere else entirely."""
    shutil.copytree(FIXTURES, tmp_path / "registry")
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    monkeypatch.chdir(elsewhere)
    return tmp_path / "registry" / "languages.json"


def boot(language: Language) -> Server:
    database = ExerciseDB(
        language.database, curriculum=language.curriculum, expected_language=language.id
    )
    database.migrate()
    return Server(database, question_judge=KeywordQuestionJudge(), plugin=plugins.get(language.plugin))


def rules(database: Path) -> list[str]:
    connection = sqlite3.connect(database)
    try:
        return [row[0] for row in connection.execute("SELECT rule FROM atoms ORDER BY id")]
    finally:
        connection.close()


def deck_names(server: Server) -> set[str]:
    reply = server.handle({"id": "d", "method": "recall_decks", "params": {}})
    assert reply["ok"], reply
    return {deck["deck"] for deck in reply["result"]["decks"]}


class DescribeTheRegistryPaths:
    def it_resolves_paths_against_the_registry_folder_not_the_cwd(self, registry):
        languages = load_registry(registry)
        folder = registry.parent
        assert languages["alpha"].curriculum.root == folder / "alpha"
        assert languages["alpha"].database == folder / "alpha.sqlite3"
        assert languages["beta"].database == folder / "beta.sqlite3"
        assert languages["beta"].curriculum.subjects == frozenset({"code", "typing"})


class DescribeTwoLanguagesSideBySide:
    def it_gives_each_language_its_own_db_with_its_own_mark(self, registry):
        languages = load_registry(registry)
        alpha, beta = boot(languages["alpha"]), boot(languages["beta"])
        try:
            assert alpha.exercise_db.path != beta.exercise_db.path
            assert alpha.exercise_db.language() == "alpha"
            assert beta.exercise_db.language() == "beta"
            assert not list(Path.cwd().iterdir()), "a DB was created in the working directory"
        finally:
            alpha.exercise_db.close()
            beta.exercise_db.close()

    def it_keeps_alpha_atoms_decks_and_symbols_out_of_beta(self, registry):
        languages = load_registry(registry)
        alpha, beta = boot(languages["alpha"]), boot(languages["beta"])
        try:
            beta_rules = rules(languages["beta"].database)
            assert beta_rules and all(rule.startswith("beta-") for rule in beta_rules)
            assert all(rule.startswith("alpha-") for rule in rules(languages["alpha"].database))
            assert deck_names(beta) == {"beta-deck"}
            assert deck_names(alpha) == {"alpha-deck"}
            alpha_glyphs = {symbol.glyph for symbol in alpha.psl_config.symbols}
            beta_glyphs = {symbol.glyph for symbol in beta.psl_config.symbols}
            assert beta_glyphs == {"[", "]"}
            assert not alpha_glyphs & beta_glyphs
        finally:
            alpha.exercise_db.close()
            beta.exercise_db.close()

    def it_refuses_to_open_one_language_db_as_the_other(self, registry):
        languages = load_registry(registry)
        boot(languages["alpha"]).exercise_db.close()
        database = ExerciseDB(languages["alpha"].database, expected_language="beta")
        try:
            with pytest.raises(WrongLanguageDatabase):
                database.migrate()
        finally:
            database.close()


class DescribeBeta:
    def it_boots_with_no_apply_or_exercise_files(self, registry):
        server = boot(load_registry(registry)["beta"])
        try:
            assert server.apply_problems == []
            assert server.exercises == []
        finally:
            server.exercise_db.close()

    def it_is_served_by_pyladderd_language_beta_from_any_cwd(self, registry):
        process = subprocess.run(
            [sys.executable, "-m", "pyladder_sidecar.server",
             "--registry", str(registry), "--language", "beta"],
            cwd=Path.cwd(), input="", capture_output=True, text=True, timeout=60, check=False,
        )
        assert process.returncode == 0, process.stderr
        assert '"ready"' in process.stdout
        assert marked_language(registry.parent / "beta.sqlite3") == "beta"
        assert not list(Path.cwd().iterdir())


@pytest.fixture
def wrongly_marked_beta(registry: Path) -> Language:
    """beta's DB path holds a DB that belongs to alpha (say, a bad copy)."""
    languages = load_registry(registry)
    beta = languages["beta"]
    database = ExerciseDB(beta.database, curriculum=languages["alpha"].curriculum,
                          expected_language="alpha")
    database.migrate()
    database.close()
    return beta


def as_beta(registry: Path) -> list[str]:
    return ["--registry", str(registry), "--language", "beta"]


class DescribeTheToolsRefuseAnotherLanguagesDb:
    """Tools never call ``migrate()``, so the resolver is the only mark check they get."""

    def it_refuses_in_the_shared_resolver(self, registry, wrongly_marked_beta):
        load_tool("atomctl")
        import _language

        with pytest.raises(SystemExit, match="belongs to language 'alpha', not 'beta'"):
            _language.checked(wrongly_marked_beta.database, wrongly_marked_beta)

    def it_refuses_atomctl_sync_before_any_backup(self, registry, wrongly_marked_beta, monkeypatch):
        atomctl = load_tool("atomctl")
        before = rules(wrongly_marked_beta.database)

        assert atomctl.main([*as_beta(registry), "sync"]) == 1

        assert rules(wrongly_marked_beta.database) == before
        assert not wrongly_marked_beta.database.with_name("beta.sqlite3.atomctl-bak").exists()

    def it_refuses_atomctl_undo(self, registry, wrongly_marked_beta):
        assert load_tool("atomctl").main([*as_beta(registry), "undo", "--id", "1"]) == 1

    def it_refuses_import_atoms(self, registry, wrongly_marked_beta):
        before = rules(wrongly_marked_beta.database)
        with pytest.raises(SystemExit, match="refusing"):
            load_tool("import_atoms").main(as_beta(registry))
        assert rules(wrongly_marked_beta.database) == before

    def it_refuses_export_atoms(self, registry, wrongly_marked_beta, tmp_path):
        out = tmp_path / "out.json"
        with pytest.raises(SystemExit, match="refusing"):
            load_tool("export_atoms").main([*as_beta(registry), str(wrongly_marked_beta.database),
                                            str(out)])
        assert not out.exists()

    def it_refuses_reset_stuck(self, registry, wrongly_marked_beta):
        with pytest.raises(SystemExit, match="refusing"):
            load_tool("reset_stuck").main([*as_beta(registry), "--apply"])

    def it_refuses_cardctl_sync(self, registry, wrongly_marked_beta):
        code = load_tool("cardctl").main(
            ["cardctl", "sync", "--db", str(wrongly_marked_beta.database), *as_beta(registry)])
        assert code == 1


class DescribeTheSnapshot:
    def it_covers_every_registered_db(self, registry, tmp_path, monkeypatch, capsys):
        languages = load_registry(registry)
        for language in languages.values():
            boot(language).exercise_db.close()
        atomctl = load_tool("atomctl")
        monkeypatch.setattr(atomctl, "SNAP_ROOT", tmp_path / "snapshots")

        assert atomctl.main(["--registry", str(registry), "--language", "alpha", "snapshot"]) == 0

        (snapshot,) = (tmp_path / "snapshots").iterdir()
        assert rules(snapshot / "pyladder-exercises.sqlite3") == rules(languages["alpha"].database)
        assert rules(snapshot / "languages" / "beta" / "beta.sqlite3") == rules(
            languages["beta"].database)
        assert "also captured: beta" in capsys.readouterr().out
