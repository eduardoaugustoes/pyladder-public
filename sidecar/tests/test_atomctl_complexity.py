"""atomctl makes complexity mandatory for every atom it writes."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
_spec = importlib.util.spec_from_file_location("atomctl", REPO / "sidecar" / "tools" / "atomctl.py")
assert _spec is not None and _spec.loader is not None
atomctl = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(atomctl)


@pytest.fixture(autouse=True)
def temp_database(tmp_path, monkeypatch):
    """atomctl.DB names the live DB, and its subprocesses are beyond the conftest guard."""
    monkeypatch.setattr(atomctl, "DB", tmp_path / "exercises.sqlite3")


ANY = "any input"
COMPLEXITY = {
    "sizes": {"n": "len(s)"},
    "time": {c: {"bound": "Θ(n)", "when": ANY} for c in ("best", "average", "worst")},
    "space": {c: {"bound": "Θ(1)", "when": ANY} for c in ("best", "average", "worst")},
    "why": "One pass over s.",
}

SPEC = {
    "rule": "demo-rule", "grader_type": "run", "prompt_template": "Write {name}.",
    "name_pool": ["f"], "value_pool": [1], "track": "general-purpose",
    "category": "Strings", "tier": "beginner",
}


def write(tmp_path: Path, name: str, data: object) -> str:
    path = tmp_path / name
    path.write_text(json.dumps(data))
    return str(path)


class DescribeAddRequiresComplexity:
    def test_rejects_a_spec_without_complexity(self, tmp_path, capsys):
        code = atomctl.main(["add", "--spec", write(tmp_path, "s.json", SPEC),
                             "--correct", "x", "--wrong", "y"])
        assert code == 2
        assert "complexity" in capsys.readouterr().out

    def test_rejects_an_invalid_complexity_before_the_gate(self, tmp_path, capsys, monkeypatch):
        monkeypatch.setattr(atomctl, "gate", lambda *a: (_ for _ in ()).throw(AssertionError("gate ran")))
        bad = {**SPEC, "complexity": {**COMPLEXITY, "sizes": {}}}
        code = atomctl.main(["add", "--spec", write(tmp_path, "s.json", bad),
                             "--correct", "x", "--wrong", "y"])
        assert code == 2
        assert "uses n, which sizes does not define" in capsys.readouterr().out


class DescribeRecallComplexity:
    def test_recall_requires_complexity_source(self, tmp_path, capsys, monkeypatch):
        intro = {**SPEC, "id": 1, "ladder_order": 100, "difficulty": 5, "prerequisites": [],
                 "ast_matcher_spec": {}, "run_spec": {"asserts": []}}
        atoms_json = tmp_path / "atoms.json"
        atoms_json.write_text(json.dumps([intro]))
        monkeypatch.setattr(atomctl, "ATOMS_JSON", atoms_json)
        code = atomctl.main(["recall", "--from", "1", "--prompt", "goal",
                             "--correct", "x", "--wrong", "y"])
        assert code == 2
        assert "complexity" in capsys.readouterr().out
        assert json.loads(atoms_json.read_text()) == [intro]


def seed(tmp_path, monkeypatch, atoms):
    atoms_json = tmp_path / "atoms.json"
    atoms_json.write_text(json.dumps(atoms))
    monkeypatch.setattr(atomctl, "ATOMS_JSON", atoms_json)
    return atoms_json


def an_atom(atom_id, category="Strings", **extra):
    return {"id": atom_id, "rule": f"r{atom_id}", "ladder_order": atom_id * 100,
            "category": category, **extra}


class DescribeComplexitySet:
    def test_writes_valid_entries(self, tmp_path, monkeypatch):
        atoms_json = seed(tmp_path, monkeypatch, [an_atom(1), an_atom(2)])
        batch = write(tmp_path, "b.json", [{"id": 2, "complexity": COMPLEXITY}])
        assert atomctl.main(["complexity", "set", "--batch", batch]) == 0
        saved = {a["id"]: a for a in json.loads(atoms_json.read_text())}
        assert saved[2]["complexity"] == COMPLEXITY
        assert "complexity" not in saved[1]

    def test_writes_nothing_when_any_entry_is_invalid(self, tmp_path, monkeypatch, capsys):
        atoms_json = seed(tmp_path, monkeypatch, [an_atom(1), an_atom(2)])
        before = atoms_json.read_text()
        batch = write(tmp_path, "b.json", [
            {"id": 1, "complexity": COMPLEXITY},
            {"id": 2, "complexity": {**COMPLEXITY, "why": ""}},
        ])
        assert atomctl.main(["complexity", "set", "--batch", batch]) == 1
        assert atoms_json.read_text() == before
        assert "why must not be empty" in capsys.readouterr().out

    def test_rejects_unknown_ids(self, tmp_path, monkeypatch):
        seed(tmp_path, monkeypatch, [an_atom(1)])
        batch = write(tmp_path, "b.json", [{"id": 99, "complexity": COMPLEXITY}])
        assert atomctl.main(["complexity", "set", "--batch", batch]) == 1


class DescribeComplexityMissing:
    def test_fails_while_any_atom_lacks_it(self, tmp_path, monkeypatch, capsys):
        seed(tmp_path, monkeypatch, [an_atom(1, complexity=COMPLEXITY), an_atom(2)])
        assert atomctl.main(["complexity", "missing"]) == 1
        assert "1 of 2" in capsys.readouterr().out

    def test_filters_by_category(self, tmp_path, monkeypatch):
        seed(tmp_path, monkeypatch, [an_atom(1, complexity=COMPLEXITY),
                                     an_atom(2, category="Typing")])
        assert atomctl.main(["complexity", "missing", "--category", "Strings"]) == 0

    def test_passes_when_none_lack_it(self, tmp_path, monkeypatch):
        seed(tmp_path, monkeypatch, [an_atom(1, complexity=COMPLEXITY)])
        assert atomctl.main(["complexity", "missing"]) == 0


class DescribeSyncIgnoresComplexity:
    def test_upsert_ignores_complexity(self, tmp_path):
        from pyladder_sidecar.exercise_db import ATOM_COLUMNS
        assert "complexity" not in ATOM_COLUMNS
