"""Loading and preparing authored exercises.

Two properties carry the weight. **A broken manifest is caught at load**, not
when a learner opens it — the rule `recall/deck.py:14-18` states for decks, and
the reason is the same: a missing entry file is not a crash, it is a session
that cannot start. And **the authored copy is never written to**, because it is
the thing a reset restores from; if the learner's edits could reach it, there
would be nothing to restore.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from pyladder_sidecar.exercises import (
    ExerciseError,
    default_workspaces_root,
    load_all_exercises,
    load_exercise,
    prepare,
)


def write_exercise(
    root: Path,
    exercise_id: str = "demo",
    *,
    manifest: dict | None = None,
    files: dict[str, str] | None = None,
) -> Path:
    """An exercise on disk. Defaults are the minimum that validates."""
    directory = root / exercise_id
    (directory / "src").mkdir(parents=True)
    (directory / "README.md").write_text("# Demo", encoding="utf-8")
    (directory / "src" / "main.py").write_text("print('hi')\n", encoding="utf-8")
    for relative, contents in (files or {}).items():
        path = directory / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(contents, encoding="utf-8")
    body = {
        "id": exercise_id,
        "title": "Demo",
        "instructions": "README.md",
        "entry": "src/main.py",
    }
    body.update(manifest or {})
    (directory / "exercise.json").write_text(json.dumps(body), encoding="utf-8")
    return directory


class DescribeLoadingAnExercise:
    def it_reads_the_manifest(self, tmp_path):
        exercise = load_exercise(write_exercise(tmp_path))

        assert exercise.id == "demo"
        assert exercise.title == "Demo"
        assert exercise.entry == "src/main.py"

    def it_defaults_the_optional_fields(self, tmp_path):
        exercise = load_exercise(write_exercise(tmp_path))

        assert exercise.summary == ""
        assert exercise.time_limit_seconds == 0

    def it_rejects_a_manifest_missing_a_required_field(self, tmp_path):
        directory = write_exercise(tmp_path, manifest={"title": ""})

        with pytest.raises(ExerciseError, match="missing title"):
            load_exercise(directory)

    def it_rejects_a_malformed_manifest(self, tmp_path):
        directory = write_exercise(tmp_path)
        (directory / "exercise.json").write_text("{not json", encoding="utf-8")

        with pytest.raises(ExerciseError, match="malformed"):
            load_exercise(directory)

    def it_rejects_an_entry_that_does_not_exist(self, tmp_path):
        """The authoring mistake this catches is a renamed file. Without the
        check the exercise lists fine and fails when a learner opens it."""
        directory = write_exercise(tmp_path, manifest={"entry": "src/gone.py"})

        with pytest.raises(ExerciseError, match="entry names src/gone.py"):
            load_exercise(directory)

    def it_rejects_instructions_that_do_not_exist(self, tmp_path):
        directory = write_exercise(tmp_path, manifest={"instructions": "MISSING.md"})

        with pytest.raises(ExerciseError, match="instructions names MISSING.md"):
            load_exercise(directory)


class DescribeListingExercises:
    def it_returns_them_id_ordered(self, tmp_path):
        """Stable between runs: a set or a directory order would reshuffle the
        picker on every launch for no reason the learner can see."""
        write_exercise(tmp_path, "zeta")
        write_exercise(tmp_path, "alpha")

        assert [e.id for e in load_all_exercises(tmp_path)] == ["alpha", "zeta"]

    def it_ignores_a_directory_with_no_manifest(self, tmp_path):
        write_exercise(tmp_path, "real")
        (tmp_path / "notes").mkdir()

        assert [e.id for e in load_all_exercises(tmp_path)] == ["real"]

    def it_loads_the_live_exercises(self):
        """The exercises that actually ship, through the real path walk."""
        exercises = load_all_exercises()

        assert exercises, "no authored exercises found"
        for exercise in exercises:
            assert (exercise.root / exercise.entry).is_file()


class DescribePreparingAWorkspace:
    def it_copies_the_tree(self, tmp_path):
        exercise = load_exercise(write_exercise(tmp_path / "src_"))

        workspace = prepare(exercise, tmp_path / "ws")

        assert (workspace / "src" / "main.py").read_text(encoding="utf-8") == "print('hi')\n"
        assert (workspace / "README.md").is_file()

    def it_leaves_the_manifest_behind(self, tmp_path):
        """The manifest is curriculum metadata. Copying it would put a file in
        the learner's tree that is not part of the project they were handed."""
        exercise = load_exercise(write_exercise(tmp_path / "src_"))

        workspace = prepare(exercise, tmp_path / "ws")

        assert not (workspace / "exercise.json").exists()

    def it_keeps_edits_when_reopened(self, tmp_path):
        """Reopening is not restarting. This is the property that makes the
        workspace worth having at all."""
        exercise = load_exercise(write_exercise(tmp_path / "src_"))
        workspace = prepare(exercise, tmp_path / "ws")
        (workspace / "src" / "main.py").write_text("my work\n", encoding="utf-8")

        again = prepare(exercise, tmp_path / "ws")

        assert (again / "src" / "main.py").read_text(encoding="utf-8") == "my work\n"

    def it_restores_the_seed_on_reset(self, tmp_path):
        exercise = load_exercise(write_exercise(tmp_path / "src_"))
        workspace = prepare(exercise, tmp_path / "ws")
        (workspace / "src" / "main.py").write_text("my work\n", encoding="utf-8")

        again = prepare(exercise, tmp_path / "ws", reset=True)

        assert (again / "src" / "main.py").read_text(encoding="utf-8") == "print('hi')\n"

    def it_removes_files_the_learner_added_on_reset(self, tmp_path):
        """Reset deletes rather than merges. A merge would leave a renamed file
        beside the seeded one -- neither the learner's work nor a clean start."""
        exercise = load_exercise(write_exercise(tmp_path / "src_"))
        workspace = prepare(exercise, tmp_path / "ws")
        (workspace / "scratch.py").write_text("mine\n", encoding="utf-8")

        again = prepare(exercise, tmp_path / "ws", reset=True)

        assert not (again / "scratch.py").exists()

    def it_never_writes_to_the_authored_copy(self, tmp_path):
        """The seeded tree is what a reset restores FROM."""
        directory = write_exercise(tmp_path / "src_")
        exercise = load_exercise(directory)
        workspace = prepare(exercise, tmp_path / "ws")

        (workspace / "src" / "main.py").write_text("edited\n", encoding="utf-8")

        assert (directory / "src" / "main.py").read_text(encoding="utf-8") == "print('hi')\n"

    def it_returns_an_absolute_path_even_from_a_relative_root(self, tmp_path, monkeypatch):
        """The bug this exists for, seen in the app as "no such file or
        directory" for a file that was on disk.

        The workspaces root was derived from the exercise DB path, which
        defaults to the *relative* ``pyladder-exercises.sqlite3``. ``prepare``
        handed back ``workspaces/<id>/...``, and the app -- whose working
        directory is the ``.app`` bundle, not the sidecar's -- resolved it
        against the wrong place. Every returned path must therefore be absolute,
        whatever the caller passes in.
        """
        exercise = load_exercise(write_exercise(tmp_path / "src_"))
        monkeypatch.chdir(tmp_path)

        workspace = prepare(exercise, Path("relative-workspaces"))

        assert workspace.is_absolute()
        assert (workspace / "src" / "main.py").is_file()

    def it_leaves_stale_bytecode_behind(self, tmp_path):
        """__pycache__ copied into a workspace holds a compile of the SEEDED
        module, so the learner's first edit can appear to do nothing."""
        directory = write_exercise(tmp_path / "src_")
        (directory / "src" / "__pycache__").mkdir()
        (directory / "src" / "__pycache__" / "main.cpython-99.pyc").write_bytes(b"stale")
        exercise = load_exercise(directory)

        workspace = prepare(exercise, tmp_path / "ws")

        assert not (workspace / "src" / "__pycache__").exists()


class DescribeWhereWorkspacesLive:
    """Not in the repository, and not relative.

    A workspace holds the learner's own work, so it belongs where every other
    macOS application keeps user data. Deriving it from the database path put a
    ``workspaces/`` directory inside whatever checkout the sidecar was launched
    from, and made the returned paths unopenable by the app.
    """

    def it_is_an_absolute_path_under_application_support(self):
        root = default_workspaces_root()

        assert root.is_absolute()
        assert root.parts[-3:] == ("Application Support", "PyLadder", "workspaces")

    def it_is_not_inside_the_repository(self):
        repository = Path(__file__).resolve().parents[2]

        assert repository not in default_workspaces_root().parents
