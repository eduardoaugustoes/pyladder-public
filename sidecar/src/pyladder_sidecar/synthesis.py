"""The synthesis briefing — *"you already own X; here is how it composes"*.

An **introduction** says *here is a thing you have never seen*. A **synthesis**
says *you already own the while loop and indexing — binary search is those, plus
one idea*. The second is the payoff of the whole concept system, and it gets
more valuable the longer the learner has been going, because it names things
they earned rather than things they are about to meet.

It became possible only once three layers existed:

* ``patterns`` — what an algorithm IS (declared once, by a model reading the
  solution; local recognition, not corpus-wide inference)
* ``reference_structures`` — what it is BUILT FROM (harvested from a solution
  the grader executed and accepted)
* :data:`STRUCTURE_CONCEPT` — the bridge turning a structure into a concept the
  learner has a mastery record for

**The rule that shapes everything here: never claim credit that has not been
earned.** A synthesis telling a learner they "already own loops" when they have
mastered two of five loop atoms is worse than no synthesis at all — it teaches
them that the app's praise is noise, and once that is learned every later award
is discounted too. So a concept is named as *owned* only when every one of its
atoms is past the mastery threshold; anything less is reported as still
building, and a briefing with nothing genuinely owned makes no claim at all.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from pyladder_sidecar.concepts import ConceptTracker
from pyladder_sidecar.exercise_db import ExerciseDB
from pyladder_sidecar.plugins.python.structures import concepts_behind


def load_atom_metadata(path: Path | None = None) -> dict[int, dict]:
    """``{atom_id: {patterns, reference_structures, complexity}}`` from the curriculum file.

    These fields live in ``atoms-live.json`` but not in the database: they are
    authored metadata, not scheduling state, and the ``atoms`` table is reseeded
    from the curriculum anyway. Reading them here keeps the DB schema untouched
    — and a schema change would drop ``memory_state``, which is the learner's
    progress.
    """
    import json

    from pyladder_sidecar.exercise_db import _find_curriculum_path

    data = json.loads((path or _find_curriculum_path()).read_text())
    return {
        atom["id"]: {
            "patterns": atom.get("patterns", []),
            "reference_structures": atom.get("reference_structures", []),
            "complexity": atom.get("complexity"),
        }
        for atom in data
    }


@dataclass(frozen=True)
class Synthesis:
    """What an algorithm draws together, and how much of it the learner owns."""

    pattern: str = ""
    owned: list[str] = field(default_factory=list)
    building: list[str] = field(default_factory=list)
    sentence: str = ""

    @property
    def has_synthesis(self) -> bool:
        """True only when there is something genuinely earned to name."""
        return bool(self.owned)


class SynthesisBuilder:
    """Turns an atom's structures and pattern into an earned-credit sentence."""

    def __init__(self, exercise_db: ExerciseDB, tracker: ConceptTracker) -> None:
        self.exercise_db = exercise_db
        self.tracker = tracker

    def build(
        self, structures: list[str], patterns: list[str], now: datetime
    ) -> Synthesis:
        progress = self.tracker.progress(now=now)
        titles = {c.key: c.title for c in self.tracker.concepts}

        owned: list[str] = []
        building: list[str] = []
        for key in concepts_behind(structures):
            # A concept the map names but the curriculum has not declared cannot
            # be owned by anyone — skip rather than invent it.
            if key not in progress:
                continue
            counts = progress[key]
            # "Owned" stays gated on mastery: claiming ownership of something
            # still maturing is the flattery this briefing exists to avoid.
            # "Building" counts atoms MET, because having met an atom is what
            # being under construction means — waiting for the 21-day line
            # would leave weeks of real work described as nothing at all.
            if counts.total and counts.mastered == counts.total:
                owned.append(titles.get(key, key))
            elif counts.started:
                building.append(titles.get(key, key))

        pattern = patterns[0] if patterns else ""
        return Synthesis(
            pattern=pattern,
            owned=sorted(owned),
            building=sorted(building),
            sentence=self._sentence(sorted(owned), pattern),
        )

    @staticmethod
    def _sentence(owned: list[str], pattern: str) -> str:
        """The claim itself, or empty when there is nothing earned to claim.

        Returning "" rather than a hedged sentence is deliberate: the view falls
        back to an ordinary introduction, which is the honest thing to show
        someone who has not yet earned the parts.
        """
        if not owned:
            return ""
        named = _join(owned)
        if pattern:
            readable = pattern.replace("-", " ")
            return (
                f"You already own {named}. This is {readable} — "
                f"those parts, composed."
            )
        return f"You already own {named}. This composes them."


def _join(items: list[str]) -> str:
    """`a`, `a and b`, `a, b and c` — read aloud, not comma-separated."""
    if len(items) == 1:
        return items[0]
    if len(items) == 2:
        return f"{items[0]} and {items[1]}"
    return f"{', '.join(items[:-1])} and {items[-1]}"
