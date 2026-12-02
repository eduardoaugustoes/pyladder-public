"""Where a language's curriculum lives, as one value every loader is handed.

Each loader used to find its own file by walking up from its own module, so
there was no way to point the sidecar at a second curriculum (spec §5.4). The
walk now happens once, in :func:`default_root`, and the result is injected.

Atoms, concepts, decks and PSL symbols are required: a language without them
cannot boot. APPLY problems and exercises belong to subjects a language may not
offer (C1), so :meth:`CurriculumRoot.expects` says whether a missing file is an
error or an empty unit.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from functools import cache
from pathlib import Path

CURRICULUM_DIRNAME = "curriculum"
PYTHON_SUBJECTS = frozenset({"code", "typing", "apply", "exercises"})


@dataclass(frozen=True)
class CurriculumRoot:
    root: Path
    subjects: frozenset[str] = field(default=PYTHON_SUBJECTS)
    #: Atoms carry a rung (r1/r3/r5/r7) as their difficulty (E13, ``rungs.py``).
    rungs: bool = False

    def atoms_path(self) -> Path:
        return self.root / "atoms-live.json"

    def concepts_path(self) -> Path:
        return self.root / "concepts.json"

    def apply_problems_path(self) -> Path:
        return self.root / "apply-problems.json"

    def exercises_dir(self) -> Path:
        return self.root / "exercises"

    def decks_dir(self) -> Path:
        return self.root / "decks"

    def psl_symbols_path(self) -> Path:
        return self.root / "psl-symbols.json"

    def expects(self, subject: str, path: Path) -> bool:
        """Whether a loader must read ``path``.

        True when the language offers ``subject`` (so a missing file still fails
        loudly), or when the file is there anyway.
        """
        return subject in self.subjects or path.exists()


@cache
def default_root() -> CurriculumRoot:
    """The Python curriculum: the first ``curriculum/`` above this module."""
    for directory in Path(__file__).resolve().parents:
        candidate = directory / CURRICULUM_DIRNAME
        if candidate.is_dir():
            return CurriculumRoot(root=candidate)
    raise FileNotFoundError(f"could not locate {CURRICULUM_DIRNAME}/ above {__file__}")
