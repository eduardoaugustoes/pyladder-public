"""The atom_complexity RPC serves the JSON field, or null when an atom has none."""

from __future__ import annotations

import pytest

from pyladder_sidecar.apply_question_judge import KeywordQuestionJudge
from pyladder_sidecar.exercise_db import ExerciseDB
from pyladder_sidecar.server import Server

ANY = "any input"
COMPLEXITY = {
    "sizes": {"n": "len(s)"},
    "time": {c: {"bound": "Θ(n)", "when": ANY} for c in ("best", "average", "worst")},
    "space": {c: {"bound": "Θ(1)", "when": ANY} for c in ("best", "average", "worst")},
    "why": "One pass over s.",
}


@pytest.fixture
def server(tmp_path):
    database = ExerciseDB(tmp_path / "complexity.sqlite3")
    database.migrate()
    instance = Server(exercise_db=database, question_judge=KeywordQuestionJudge())
    yield instance
    database.close()


def call(server, atom_id):
    return Server._METHODS["atom_complexity"](server, {"atom_id": atom_id})


def test_serves_the_field(server):
    server.atom_metadata[7] = {"patterns": [], "reference_structures": [], "complexity": COMPLEXITY}
    assert call(server, 7) == {"complexity": COMPLEXITY}


def test_null_when_the_atom_has_none(server):
    server.atom_metadata[8] = {"patterns": [], "reference_structures": [], "complexity": None}
    assert call(server, 8) == {"complexity": None}


def test_null_for_an_unknown_atom(server):
    assert call(server, 999_999) == {"complexity": None}


def test_metadata_loader_reads_the_field():
    from pyladder_sidecar.synthesis import load_atom_metadata
    assert all("complexity" in meta for meta in load_atom_metadata().values())
