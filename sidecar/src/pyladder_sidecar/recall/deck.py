"""Load authored RECALL decks, validating through the shipped gate set.

Two decisions are load-bearing here.

**Validation delegates; it is never re-implemented.** ``sidecar/tools/validate_decks.py``
is the gate set CI runs against the deck, and it holds rules no per-card check
can express — chiefly the corpus-wide answer-position gate, which fired three
times while the backup deck was authored. A second copy of those rules in this
module would drift from the tool silently, and the learner would meet the
difference mid-review. So this module locates that file and calls it.

**Validation happens on load, not on use.** Same reason as
``apply_problems.load_problems`` (:302-306): a malformed card is not a crash,
it is a review that teaches the wrong thing, and it would otherwise be
discovered by a learner mid-session.

The validator lives in ``sidecar/tools/`` rather than in this package, which is
not packaged into the wheel. That is safe because it is reached by the same
upward walk that finds ``curriculum/`` — both hang off the repo root, the
sidecar is launched with its working directory inside the checkout
(``SidecarProcess.swift:36-52``), and a tree missing ``tools/`` is missing the
decks too. If the sidecar ever ships without the repo beside it, the decks and
the validator have to move together.
"""

from __future__ import annotations

import importlib.util
import json
from dataclasses import dataclass
from pathlib import Path
from types import ModuleType
from typing import Any

from pyladder_sidecar.curriculum_root import CurriculumRoot, default_root
from pyladder_sidecar.recall.snapshots import (
    excerpt,
    load_snapshots,
    reference_range,
    snapshots_dir,
)

VALIDATOR_RELATIVE = Path("sidecar") / "tools" / "validate_decks.py"


class DeckValidationError(Exception):
    """A deck that would train the wrong thing. Names the deck and the rule."""


@dataclass(frozen=True)
class Card:
    """One reviewable card.

    Frozen for the same reason ``ApplyProblem`` is (``apply_problems.py:73``):
    a card handed to the wire must not be mutable by whatever holds it.
    """

    id: str
    deck: str
    shape: str
    front: str
    back: str
    options: tuple[str, ...]
    answer: int | None
    why: tuple[str, ...]
    blank: str | None
    tags: tuple[str, ...]
    note: str | None
    # The rule of the write atom this card is the reading twin of (spec §6
    # step 4). ``recall_next`` holds a twin back until that atom has passed.
    twin_of: str | None = None
    # The concept the card belongs to. A briefing-only concept (E21) completes
    # once each card that names it has been reviewed.
    concept: str | None = None
    # A three-way card's programs (E11), as (field, code) pairs in field order.
    runs: tuple[tuple[str, str], ...] = ()

    @property
    def card_key(self) -> str:
        """``<deck>/<card id>`` — the storage key.

        Minted here rather than by callers so two callers cannot disagree about
        it. It is a TEXT key by design: RECALL cards are not atoms, and keying
        them by ``atom_id`` would put them behind
        ``memory_state``'s ``ON DELETE CASCADE`` (``exercise_db.py:556``).
        """
        return f"{self.deck}/{self.id}"

    @classmethod
    def from_dict(cls, raw: dict[str, Any], deck: str) -> Card:
        return cls(
            id=raw["id"],
            deck=deck,
            shape=raw["shape"],
            front=raw["front"],
            back=raw["back"],
            options=tuple(raw.get("options", ())),
            answer=raw.get("answer"),
            why=tuple(raw.get("why", ())),
            blank=raw.get("blank"),
            tags=tuple(raw.get("tags", ())),
            note=raw.get("note"),
            twin_of=raw.get("twin_of"),
            concept=raw.get("concept"),
            runs=tuple((field, code) for field, code in (raw.get("runs") or {}).items()),
        )


@dataclass(frozen=True)
class Deck:
    deck: str
    title: str
    sources: tuple[str, ...]
    cards: tuple[Card, ...]


def _repo_root() -> Path:
    """The repository, found by walking up from here, to reach the validator.

    Not the curriculum root: the validator is code in ``sidecar/tools/`` and
    stays in one place whichever language's decks it checks.
    """
    for directory in Path(__file__).resolve().parents:
        if (directory / "curriculum").is_dir():
            return directory
    raise FileNotFoundError(f"could not locate curriculum/ above {__file__}")


def find_decks_dir(curriculum: CurriculumRoot | None = None) -> Path:
    """The decks folder of ``curriculum`` (default: the Python one). Required."""
    candidate = (curriculum or default_root()).decks_dir()
    if not candidate.is_dir():
        raise FileNotFoundError(f"no decks folder at {candidate}")
    return candidate


def _load_validator() -> ModuleType:
    """Import the shipped validator by path.

    By path rather than by name because ``sidecar/tools/`` is not a package and
    is not in the wheel — see this module's docstring for why that is safe, and
    what would have to change if it stops being.
    """
    path = _repo_root() / VALIDATOR_RELATIVE
    spec = importlib.util.spec_from_file_location("validate_decks", path)
    if spec is None or spec.loader is None:
        raise DeckValidationError(f"could not load the deck validator at {path}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def load_deck(path: Path) -> Deck:
    """Read and validate one deck. Raises on the first defect.

    Every structural rule comes from the validator; nothing is re-checked here.
    The only checks this function makes are the ones the validator cannot: that
    the file parses, and that the deck header names a deck.
    """
    try:
        raw = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise DeckValidationError(f"{path}: unreadable — {exc}") from exc

    if not isinstance(raw, dict):
        raise DeckValidationError(f"{path}: not a deck object")

    problems = _load_validator().check_deck(Path(path), show_answers=False)
    if problems:
        raise DeckValidationError(f"{path}: " + "; ".join(problems))

    name = raw.get("deck")
    if not isinstance(name, str) or not name:
        raise DeckValidationError(f"{path}: missing the 'deck' name")

    cards = tuple(Card.from_dict(_with_excerpt(card, Path(path)), name) for card in raw["cards"])
    return Deck(
        deck=name,
        title=raw.get("title", name),
        sources=tuple(raw.get("sources", ())),
        cards=cards,
    )


def _with_excerpt(card: dict[str, Any], path: Path) -> dict[str, Any]:
    """The card with its snapshot excerpt (E18) under the authored front.

    The validator has already resolved the reference, so this only renders it.
    The excerpt travels inside ``front`` because that is the text every view
    already shows; it carries its own licence header.
    """
    reference = reference_range(card.get("snapshot"))
    if reference is None:
        return card
    snapshot_id, first, last = reference
    quoted = excerpt(load_snapshots(snapshots_dir(path))[snapshot_id], first, last)
    return {**card, "front": f"{card['front']}\n\n{quoted}"}


def load_all_decks(directory: Path | None = None) -> list[Deck]:
    """Every deck in ``curriculum/decks/``, in sorted order for determinism."""
    decks_dir = directory or find_decks_dir()
    return [load_deck(path) for path in sorted(decks_dir.glob("*.json"))]
