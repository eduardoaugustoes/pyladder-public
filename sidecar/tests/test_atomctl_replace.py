"""atomctl replace re-grades existing atoms, gated like add, all or nothing."""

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

EXAMPLE = {"correct": "ok", "wrong": "bad"}


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setattr(atomctl, "DB", tmp_path / "exercises.sqlite3")
    monkeypatch.setattr(atomctl, "promise_gap", lambda atom: (True, []))


def seed(tmp_path, monkeypatch, *atoms):
    atoms_json = tmp_path / "atoms.json"
    atoms_json.write_text(json.dumps(list(atoms)))
    monkeypatch.setattr(atomctl, "ATOMS_JSON", atoms_json)
    return atoms_json


def an_atom(atom_id, **extra):
    return {"id": atom_id, "rule": f"r{atom_id}", "ladder_order": atom_id * 100,
            "grader_type": "run", "run_spec": {"setup": [], "checks": ["old"]},
            "example": EXAMPLE, **extra}


def batch(tmp_path, entries) -> str:
    path = tmp_path / "batch.json"
    path.write_text(json.dumps(entries))
    return str(path)


class DescribeReplace:
    def it_writes_the_new_checks_once_the_stored_pair_passes_the_gate(self, tmp_path, monkeypatch):
        atoms_json = seed(tmp_path, monkeypatch, an_atom(1), an_atom(2))
        gated = []
        monkeypatch.setattr(atomctl, "gate", lambda atom, c, w: (gated.append((atom, c, w)), (True, []))[1])
        new_spec = {"setup": [], "checks": ["new"]}
        assert atomctl.main(["replace", "--batch", batch(tmp_path, [{"id": 2, "run_spec": new_spec}])]) == 0
        saved = {a["id"]: a for a in json.loads(atoms_json.read_text())}
        assert saved[2]["run_spec"] == new_spec
        assert saved[2]["rule"] == "r2" and saved[2]["example"] == EXAMPLE
        assert saved[1]["run_spec"]["checks"] == ["old"]
        assert gated[0][0]["run_spec"] == new_spec and gated[0][1:] == ("ok", "bad")

    def it_writes_nothing_when_any_entry_fails_the_gate(self, tmp_path, monkeypatch, capsys):
        atoms_json = seed(tmp_path, monkeypatch, an_atom(1), an_atom(2))
        before = atoms_json.read_text()
        monkeypatch.setattr(atomctl, "gate", lambda atom, c, w: (
            (False, ["known-wrong answer PASSED"]) if atom["id"] == 2 else (True, [])))
        entries = [{"id": 1, "run_spec": {"checks": ["a"]}}, {"id": 2, "run_spec": {"checks": ["b"]}}]
        assert atomctl.main(["replace", "--batch", batch(tmp_path, entries)]) == 1
        assert atoms_json.read_text() == before
        assert "known-wrong answer PASSED" in capsys.readouterr().out

    def it_refuses_identity_fields_and_unknown_ids(self, tmp_path, monkeypatch, capsys):
        atoms_json = seed(tmp_path, monkeypatch, an_atom(1))
        before = atoms_json.read_text()
        monkeypatch.setattr(atomctl, "gate", lambda *a: (True, []))
        entries = [{"id": 1, "rule": "renamed"}, {"id": 9, "run_spec": {}}]
        assert atomctl.main(["replace", "--batch", batch(tmp_path, entries)]) == 1
        out = capsys.readouterr().out
        assert "not replaceable: rule" in out and "unknown id" in out
        assert atoms_json.read_text() == before


class DescribeAlternatives:
    def it_keeps_the_stored_alternatives_when_only_checks_change(self, tmp_path, monkeypatch):
        atoms_json = seed(tmp_path, monkeypatch, an_atom(1, example={**EXAMPLE, "alternatives": ["alt"]}))
        monkeypatch.setattr(atomctl, "gate", lambda *a: (True, []))
        graded = []
        monkeypatch.setattr(atomctl, "_run_grader", lambda atom, source: (graded.append(source), (True, ""))[1])
        assert atomctl.main(["replace", "--batch", batch(tmp_path, [{"id": 1, "run_spec": {"checks": ["new"]}}])]) == 0
        saved = json.loads(atoms_json.read_text())[0]
        assert saved["example"] == {**EXAMPLE, "alternatives": ["alt"]}
        assert graded == ["alt"]

    def it_adds_alternatives_once_each_passes(self, tmp_path, monkeypatch):
        atoms_json = seed(tmp_path, monkeypatch, an_atom(1))
        monkeypatch.setattr(atomctl, "gate", lambda *a: (True, []))
        monkeypatch.setattr(atomctl, "_run_grader", lambda atom, source: (True, ""))
        entry = {"id": 1, "example": {"alternatives": ["alt 1", "alt 2"]}}
        assert atomctl.main(["replace", "--batch", batch(tmp_path, [entry])]) == 0
        assert json.loads(atoms_json.read_text())[0]["example"] == {**EXAMPLE, "alternatives": ["alt 1", "alt 2"]}

    def it_writes_nothing_when_an_alternative_is_rejected(self, tmp_path, monkeypatch, capsys):
        atoms_json = seed(tmp_path, monkeypatch, an_atom(1))
        before = atoms_json.read_text()
        monkeypatch.setattr(atomctl, "gate", lambda *a: (True, []))
        monkeypatch.setattr(atomctl, "_run_grader", lambda atom, source: (source != "tight", "no"))
        entry = {"id": 1, "example": {"alternatives": ["fine", "tight"]}}
        assert atomctl.main(["replace", "--batch", batch(tmp_path, [entry])]) == 1
        assert atoms_json.read_text() == before
        assert "alternative 2 was REJECTED (no)" in capsys.readouterr().out
