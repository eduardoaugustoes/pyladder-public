"""One injected ``CurriculumRoot`` replaces the six upward walks (spec §5.4, C1).

The paths golden pins what the default root resolves to. These tests pin the
rest: the zero-argument loaders agree with the default root, an injected root is
the one the DB and the server read, and a language that does not offer APPLY or
EXERCISES boots with those units empty instead of crashing.
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from pyladder_sidecar import apply_problems, concepts, exercises
from pyladder_sidecar.apply_question_judge import KeywordQuestionJudge
from pyladder_sidecar.curriculum_root import (
    PYTHON_SUBJECTS,
    CurriculumRoot,
    default_root,
)
from pyladder_sidecar.exercise_db import ExerciseDB, _find_curriculum_path
from pyladder_sidecar.recall.deck import find_decks_dir
from pyladder_sidecar.server import Server

REPO = Path(__file__).resolve().parents[2]
CURRICULUM = REPO / "curriculum"


def _code_and_typing_root(tmp_path: Path, atom_count: int | None = None) -> CurriculumRoot:
    """A curriculum with only the four required files, offering CODE and TYPING."""
    root = tmp_path / "curriculum"
    root.mkdir()
    atoms = json.loads((CURRICULUM / "atoms-live.json").read_text())
    if atom_count is not None:
        atoms = atoms[:atom_count]
    (root / "atoms-live.json").write_text(json.dumps(atoms))
    shutil.copy(CURRICULUM / "concepts.json", root / "concepts.json")
    shutil.copy(CURRICULUM / "psl-symbols.json", root / "psl-symbols.json")
    shutil.copytree(CURRICULUM / "decks", root / "decks")
    return CurriculumRoot(root=root, subjects=frozenset({"code", "typing"}))


def _boot(tmp_path: Path, curriculum: CurriculumRoot) -> Server:
    database = ExerciseDB(tmp_path / "exercises.sqlite3", curriculum=curriculum)
    database.migrate()
    return Server(database, question_judge=KeywordQuestionJudge())


class TestDefaultRoot:
    def test_is_the_repo_curriculum_offering_every_python_subject(self):
        root = default_root()
        assert root.root == CURRICULUM
        assert root.subjects == PYTHON_SUBJECTS == frozenset(
            {"code", "typing", "apply", "exercises"}
        )

    def test_zero_argument_loaders_resolve_through_it(self):
        root = default_root()
        assert _find_curriculum_path() == root.atoms_path()
        assert concepts._find_concepts_path() == root.concepts_path()
        assert apply_problems.find_problems_path() == root.apply_problems_path()
        assert exercises._find_exercises_root() == root.exercises_dir()
        assert find_decks_dir() == root.decks_dir()


class TestInjectedRoot:
    def test_the_db_seeds_from_the_injected_atoms(self, tmp_path):
        server = _boot(tmp_path, _code_and_typing_root(tmp_path, atom_count=5))
        count = server.exercise_db.connection.execute("SELECT COUNT(*) FROM atoms").fetchone()
        assert count[0] == 5

    def test_a_root_without_apply_or_exercises_boots_with_empty_units(self, tmp_path):
        server = _boot(tmp_path, _code_and_typing_root(tmp_path))

        assert server.apply_problems == []
        assert server.exercises == []
        problems = server.handle({"id": "p", "method": "apply_problems", "params": {}})
        listed = server.handle({"id": "e", "method": "exercises", "params": {}})
        assert problems["ok"] and listed["ok"], (problems, listed)
        assert listed["result"] == {"exercises": []}

    def test_an_offered_subject_with_its_file_missing_still_fails_loudly(self, tmp_path):
        bare = _code_and_typing_root(tmp_path)
        offers_apply = CurriculumRoot(root=bare.root, subjects=bare.subjects | {"apply"})
        with pytest.raises(FileNotFoundError):
            _boot(tmp_path, offers_apply)

    def test_a_missing_required_file_fails_loudly(self, tmp_path):
        bare = _code_and_typing_root(tmp_path)
        (bare.root / "psl-symbols.json").rename(tmp_path / "moved.json")
        with pytest.raises(FileNotFoundError):
            _boot(tmp_path, bare)
