"""Rungs and the pre-read (engine item E13).

The course design gives every atom of a concept-ordered language a rung: ``r1``
completion, ``r3`` write from a short spec, ``r5`` trap or combination, ``r7``
capstone fragment. A rung IS the atom's ``difficulty``, so no column is added:
a language opts in with ``"rungs": true`` in ``languages.json``
(``CurriculumRoot.rungs``), and atomctl then refuses any other difficulty.
Python does not opt in; its 1-10 difficulties keep their old meaning.

Two serving rules follow from the design (draft §6 E13, final §4.1, §4.5):

* **r5 waits for r3.** A trap is only a trap once the plain form is held, so a
  never-reviewed r5 atom is held back until every r3 atom of its concept has a
  stability of at least :data:`R5_AFTER_R3_STABILITY_DAYS`. Stability, not
  "learned": an atom passed today is learned for a day and stable for none.
  An r5 atom already met is never held back, or its reviews would stop.
* **Predict before writing.** A concept whose Python habit misleads (transfer
  class ``F`` false friend, ``N`` new, ``X`` exotic) names one predict card,
  ``pre_read``, served before its first atom (``ConceptTracker.pre_read_due``).
  A ``T`` concept, where the habit transfers, has none.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping

from pyladder_sidecar.concepts import Concept
from pyladder_sidecar.exercise_db import Atom, MemoryState

#: r1, r3, r5, r7, stored as ``difficulty``.
RUNGS = (1, 3, 5, 7)
R3, R5 = 3, 5
R5_AFTER_R3_STABILITY_DAYS = 3.0

#: Transfer classes: the Python habit Transfers, is a False friend, meets a
#: New idea, or meets something eXotic.
TRANSFER_CLASSES = ("T", "F", "N", "X")
PRE_READ_CLASSES = ("F", "N", "X")
#: The card shape a pre-read must have: a question with options to predict.
PRE_READ_SHAPE = "distinction"


def rung_problem(difficulty: object) -> str | None:
    """Why ``difficulty`` is not a rung, or ``None`` when it is one.

    Exactly an ``int``: ``True`` and ``5.0`` compare equal to rungs in Python
    but are not what the curriculum stores.
    """
    if type(difficulty) is int and difficulty in RUNGS:
        return None
    return f"difficulty {difficulty!r} is not a rung; use 1, 3, 5 or 7 (r1, r3, r5, r7)"


def transfer_class_problems(concept: Mapping[str, object], where: str) -> list[str]:
    """Shape defects in a concept's ``transfer_class`` and ``pre_read``.

    Read from the curriculum JSON, so the decks are not needed: whether the
    card exists and fits is ``concept_graph``'s rule, which reads them.
    """
    has_class = "transfer_class" in concept
    transfer_class = concept.get("transfer_class")
    pre_read = concept.get("pre_read")
    if has_class and transfer_class not in TRANSFER_CLASSES:
        return [f"{where}: transfer_class {transfer_class!r} is not one of T, F, N, X"]
    if transfer_class in PRE_READ_CLASSES:
        if not isinstance(pre_read, str) or not pre_read:
            return [f"{where}: an {transfer_class} concept names a pre_read predict card"]
        return []
    if "pre_read" in concept:
        return [f"{where}: pre_read is only for an F, N or X concept"]
    return []


def _is_stable(state: MemoryState | None) -> bool:
    return (
        state is not None
        and state.stability is not None
        and state.stability >= R5_AFTER_R3_STABILITY_DAYS
    )


class RungGate:
    """Holds a new r5 atom back until its concept's r3 atoms are stable."""

    def __init__(self, concepts: Iterable[Concept]) -> None:
        self._siblings: dict[int, tuple[int, ...]] = {
            atom_id: tuple(concept.atoms) for concept in concepts for atom_id in concept.atoms
        }

    def holds_back(
        self,
        atom: Atom,
        atoms_by_id: Mapping[int, Atom],
        memory_by_id: Mapping[int, MemoryState | None],
    ) -> bool:
        if atom.difficulty != R5:
            return False
        own = memory_by_id.get(atom.id)
        if own is not None and own.last_review is not None:
            return False
        r3 = [
            sibling
            for sibling in self._siblings.get(atom.id, ())
            if sibling in atoms_by_id and atoms_by_id[sibling].difficulty == R3
        ]
        return not all(_is_stable(memory_by_id.get(sibling)) for sibling in r3)
