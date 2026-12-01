"""Authored multi-file exercises: a seeded project the learner edits in place.

An exercise is a **folder**, not a schema. `curriculum/exercises/<id>/` holds an
`exercise.json` manifest and then ordinary files — `src/`, `data/`, `test_*.py`,
a README. Nothing here describes those files, because the filesystem already
does, and a second description of a directory tree would drift from the tree
silently.

**The manifest names only what a tree cannot say**: which file holds the
instructions, which one the Run button starts with, and how long the session is
meant to take. Everything else is discovered by walking.

**The curriculum copy is never edited.** ``prepare`` copies the tree into a
workspace directory and hands back that path, so the authored exercise stays
pristine and "reset" is a re-copy rather than a git checkout. This is the same
reason the grader runs user code in a subprocess: the learner's edits must not
be able to damage the thing that produced them.

**Validation happens on load, not on use** — the rule
``recall/deck.py:14-18`` states for decks and ``apply_problems.load_problems``
for problems. A manifest pointing at a missing entry file is not a crash, it is
a learner opening an exercise that cannot be started, and it should be caught
when the sidecar boots rather than mid-session.
"""

from __future__ import annotations

import json
import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from pyladder_sidecar.curriculum_root import default_root

MANIFEST_FILENAME = "exercise.json"

#: Copied into the workspace; everything else in the folder is the learner's.
#: The manifest is curriculum metadata, not part of the project the learner sees.
EXCLUDED_FROM_WORKSPACE = {MANIFEST_FILENAME}

#: Never copied out of an authored tree. ``__pycache__`` in particular would
#: carry a stale compile of the *seeded* module into the workspace, so the
#: learner's first edit would appear to have no effect.
IGNORED_NAMES = shutil.ignore_patterns(
    "__pycache__", "*.pyc", ".DS_Store", ".pytest_cache"
)


class ExerciseError(Exception):
    """An exercise that could not be started. Names the exercise and the reason."""


@dataclass(frozen=True)
class Exercise:
    """One authored exercise, validated.

    ``root`` is the authored directory. It is deliberately kept rather than
    discarded after loading: ``prepare`` needs it, and a caller that wants to
    show where an exercise came from should not have to re-derive the path.
    """

    id: str
    title: str
    summary: str
    instructions: str
    entry: str
    time_limit_seconds: int
    root: Path

    def as_dict(self) -> dict[str, Any]:
        """The wire shape. ``root`` is withheld: an absolute path on the
        author's machine is of no use to the app and tells it nothing it can
        act on — it opens the *workspace* ``prepare`` returns, never this."""
        return {
            "id": self.id,
            "title": self.title,
            "summary": self.summary,
            "instructions": self.instructions,
            "entry": self.entry,
            "time_limit_seconds": self.time_limit_seconds,
        }


def _find_exercises_root() -> Path:
    """The default curriculum's exercises folder, for callers with no root to hand."""
    return default_root().exercises_dir()


def load_exercise(directory: Path) -> Exercise:
    """Read and validate one exercise folder.

    Both referenced files are checked for existence here rather than at open
    time. A manifest naming an entry file that was renamed is an authoring
    mistake, and the learner should never be the one to find it.
    """
    manifest_path = directory / MANIFEST_FILENAME
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except FileNotFoundError as error:
        raise ExerciseError(f"{directory.name}: no {MANIFEST_FILENAME}") from error
    except json.JSONDecodeError as error:
        raise ExerciseError(f"{directory.name}: malformed {MANIFEST_FILENAME}: {error}") from error

    missing = [
        field
        for field in ("id", "title", "instructions", "entry")
        if not manifest.get(field)
    ]
    if missing:
        raise ExerciseError(f"{directory.name}: manifest missing {', '.join(missing)}")

    for field in ("instructions", "entry"):
        referenced = directory / manifest[field]
        if not referenced.is_file():
            raise ExerciseError(
                f"{manifest['id']}: {field} names {manifest[field]}, which does not exist"
            )

    return Exercise(
        id=manifest["id"],
        title=manifest["title"],
        summary=manifest.get("summary", ""),
        instructions=manifest["instructions"],
        entry=manifest["entry"],
        time_limit_seconds=int(manifest.get("time_limit_seconds", 0)),
        root=directory,
    )


def load_all_exercises(root: Path | None = None) -> list[Exercise]:
    """Every authored exercise, id-ordered so the list is stable between runs."""
    base = root if root is not None else _find_exercises_root()
    found = [
        load_exercise(child)
        for child in sorted(base.iterdir())
        if child.is_dir() and (child / MANIFEST_FILENAME).is_file()
    ]
    return sorted(found, key=lambda exercise: exercise.id)


def default_workspaces_root() -> Path:
    """Where prepared workspaces live: ``~/Library/Application Support/PyLadder``.

    **Not beside the exercise database.** The database path defaults to the
    *relative* ``pyladder-exercises.sqlite3`` (``server.py``), so deriving this
    from its parent produced a relative path — which the sidecar then returned
    to an app whose working directory is the ``.app`` bundle, giving
    "no such file or directory" for a file that existed. It also dropped a
    ``workspaces/`` directory into whatever checkout the sidecar was launched
    from.

    A workspace holds the learner's own work, so it belongs in the same place
    every other macOS application keeps user data, and it must not live inside
    the repository.
    """
    return (
        Path.home() / "Library" / "Application Support" / "PyLadder" / "workspaces"
    )


def prepare(exercise: Exercise, workspaces: Path, *, reset: bool = False) -> Path:
    """Copy the seeded tree to a workspace and return its path.

    An existing workspace is returned untouched, because the learner's edits
    live there and reopening an exercise must not discard them. ``reset=True``
    is the deliberate opposite, and it deletes before copying rather than
    merging — a merge would leave a file the learner renamed sitting beside the
    seeded one, which is neither their work nor a clean start.
    """
    # Resolved, so the path handed back can be opened by a process with a
    # different working directory than this one -- which the app always is.
    destination = (workspaces / exercise.id).expanduser().resolve()
    if destination.exists():
        if not reset:
            return destination
        shutil.rmtree(destination)

    destination.mkdir(parents=True, exist_ok=True)
    for child in sorted(exercise.root.iterdir()):
        if child.name in EXCLUDED_FROM_WORKSPACE:
            continue
        target = destination / child.name
        if child.is_dir():
            shutil.copytree(child, target, ignore=IGNORED_NAMES)
        else:
            shutil.copy2(child, target)
    return destination
