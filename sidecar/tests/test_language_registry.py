"""The registry names Python exactly where Python already lives (spec §5.1, C3).

Python's entry must change nothing: its root is ``curriculum/``, its DB is the
file the app has always opened, and every tool's built-in default agrees with
it. The paths golden pins the no-argument launch; these tests pin that the
registry and that launch name the same file.
"""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path
from types import ModuleType

import pytest

from pyladder_sidecar.curriculum_root import PYTHON_SUBJECTS, default_root
from pyladder_sidecar.languages import RegistryError, load_registry, resolve
from pyladder_sidecar.server import EXIT_UNKNOWN_LANGUAGE, _parse_db_path, main

REPO = Path(__file__).resolve().parents[2]
TOOLS = REPO / "sidecar" / "tools"


def load_tool(name: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(f"registry_{name}", TOOLS / f"{name}.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def write_registry(folder: Path, *entries: dict) -> Path:
    path = folder / "languages.json"
    path.write_text(json.dumps({"languages": list(entries)}))
    return path


def entry(language_id: str, **overrides: object) -> dict:
    return {
        "id": language_id, "title": language_id.title(), "curriculum_root": language_id,
        "database": f"{language_id}.sqlite3", "plugin": "python", "subjects": ["code"],
        **overrides,
    }


class DescribeThePythonEntry:
    def it_comes_first_in_the_registry(self):
        assert next(iter(load_registry())) == "python"

    def it_keeps_python_where_it_already_lives(self):
        python = resolve("python")
        assert python.curriculum.root == default_root().root == REPO / "curriculum"
        assert python.curriculum.subjects == PYTHON_SUBJECTS
        assert python.database == REPO / "sidecar" / "pyladder-exercises.sqlite3"
        assert python.plugin == "python"

    def it_names_the_same_db_file_as_the_no_argument_app_launch(self):
        launched = REPO / "sidecar" / _parse_db_path([])
        assert launched.resolve() == resolve("python").database

    def it_agrees_with_every_tool_default(self):
        python = resolve("python")
        atomctl = load_tool("atomctl")
        assert atomctl.DB == load_tool("import_atoms").DEFAULT_DB == python.database
        assert load_tool("export_atoms").DEFAULT_DB == python.database
        assert atomctl.ATOMS_JSON == python.curriculum.atoms_path()
        assert set(atomctl.SUBJECTS) == python.curriculum.subjects
        assert load_tool("validate_concepts").TRUSTED_HOSTS == python.trusted_hosts


class DescribeTheDbFlags:
    def it_takes_the_registry_db_once_a_language_is_named(self):
        python = resolve("python")
        assert _parse_db_path(["--language", "python"], python) == python.database

    def it_lets_db_override_the_registry(self, tmp_path):
        python = resolve("python")
        chosen = tmp_path / "chosen.sqlite3"
        assert _parse_db_path(["--language", "python", "--db", str(chosen)], python) == chosen


class DescribeABadRegistry:
    def it_refuses_an_unknown_language(self):
        with pytest.raises(RegistryError, match="unknown language 'klingon'"):
            resolve("klingon")

    def it_refuses_an_unknown_plugin(self, tmp_path):
        registry = write_registry(tmp_path, entry("alpha", plugin="cobol"))
        with pytest.raises(RegistryError, match="unknown plug-in 'cobol'"):
            load_registry(registry)

    def it_refuses_a_language_listed_twice(self, tmp_path):
        registry = write_registry(tmp_path, entry("alpha"), entry("alpha"))
        with pytest.raises(RegistryError, match="listed twice"):
            load_registry(registry)

    def it_makes_the_sidecar_exit_before_opening_any_db(self, tmp_path, capsys):
        registry = write_registry(tmp_path, entry("alpha"))
        code = main(["--registry", str(registry), "--language", "klingon"])
        assert code == EXIT_UNKNOWN_LANGUAGE
        assert "unknown language 'klingon'" in capsys.readouterr().err
        assert list(tmp_path.iterdir()) == [registry]
