"""Concept milestones — the events that mark entering and finishing an idea.

The trainer serves atoms; it never says what they are *for*. Measured on the
live database, 71 atoms are unlocked and 61 of them have no lesson that so much
as names them — so a genuinely new idea arrives with no framing and leaves no
record. That is what produced *"graph adjacency? why do we have this?"*.

A **concept** is a named cluster of atoms teaching one idea (``graphs``,
``deque``, ``dataclasses``). Two events mark it:

* **entry** — fired the first time any atom of the concept is served. The
  briefing: what this is, why it exists, what it is good for.
* **mastery** — fired when every atom in the concept is past the mastery
  threshold. The durable record that the idea is owned.

A **briefing-only** concept (``"briefing_only": true``, engine item E21) has
no atoms: a "why this exists" opener such as the history that starts the Hack
track. Nothing serves it, so its entry fires with the first atom served from
any concept that lists it, directly or transitively, in
``prerequisite_concepts`` (before that concept's own entry). It completes,
recording its mastery event without announcing it, once that briefing has
been shown and each RECALL card that declares it as its ``concept`` has been
reviewed at least once.

Both are **once-ever**. A briefing shown twice is not a milestone and an award
that re-fires is not an achievement, so the store enforces it in the schema
rather than trusting callers to check first.

The award deliberately does **not** un-fire when an atom later decays: it
records something that happened, not a live status. Revoking it would rewrite
history every time a review slipped.
"""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from pyladder_sidecar.curriculum_root import default_root
from pyladder_sidecar.exercise_db import ExerciseDB
from pyladder_sidecar.mastery import is_mastered

ENTRY = "entry"
MASTERY = "mastery"




@dataclass(frozen=True)
class Concept:
    """A named cluster of atoms teaching one idea.

    ``entry`` and ``mastery`` carry the briefing and award content verbatim from
    the curriculum file — this module never authors or reshapes copy, so the
    JSON stays the single editable source.

    ``composes`` names the concepts a synthesis concept builds on, so its
    briefing can lean on what the learner already met instead of re-teaching it.
    Primitives omit the field and get an empty list.

    ``python_contrast`` (``{python, false_friend}``) and ``habits`` (each
    ``{id, matcher, note}``, the format ``LanguagePlugin.match_habit`` takes)
    belong to a language taught to a Python programmer (spec §6). The contrast
    rides on the entry briefing; a habit is named only after a failed attempt
    that shows it. Python concepts omit both.

    A habit may name ``atoms``, some of its concept's own atoms: it is then
    matched only on those atoms' answers (:func:`habits_for`). That scopes a note
    whose shape is the right answer to another atom of the concept (a by-value
    foreach that appends is correct in one atom and the Python habit in the
    next).

    ``php_contrast`` (``{php, false_friend}``) is the same for a Hack concept,
    taught to someone who knows PHP too (engine item E16); a habit with
    ``"from": "php"`` is a PHP habit, and the grade reply says so.

    ``prerequisite_concepts`` are the concepts this one leans on. Only
    briefing-only ones (``briefing_only``, E21: no atoms) change what is
    served: their briefing fires before this concept's first atom.

    ``transfer_class`` (``T``, ``F``, ``N`` or ``X``, engine item E13) says how
    far the Python habit carries; an ``F``, ``N`` or ``X`` concept names
    ``pre_read``, the id of one predict card of its own, served before its
    first atom (:meth:`ConceptTracker.pre_read_due`). Python concepts omit both.
    """

    key: str
    title: str
    atoms: list[int]
    entry: dict = field(default_factory=dict)
    mastery: dict = field(default_factory=dict)
    composes: list[str] = field(default_factory=list)
    python_contrast: dict | None = None
    php_contrast: dict | None = None
    habits: list[dict] = field(default_factory=list)
    prerequisite_concepts: list[str] = field(default_factory=list)
    briefing_only: bool = False
    transfer_class: str | None = None
    pre_read: str | None = None


def habits_for(habits: list[dict], atom_id: int) -> list[dict]:
    """The habits that may name a failed answer to ``atom_id``: every habit
    with no ``atoms`` list, and those whose list holds the atom."""
    return [habit for habit in habits
            if not isinstance(habit.get("atoms"), list) or atom_id in habit["atoms"]]


def _find_concepts_path() -> Path:
    """The default curriculum's concepts file, for callers with no root to hand."""
    return default_root().concepts_path()


def load_concepts(path: Path | None = None) -> list[Concept]:
    """Read the concept declarations. Content lives in git, not in the database —
    the DB stores only what the learner *achieved*, which is not derivable from
    the curriculum and must survive a reseed."""
    data = json.loads((path or _find_concepts_path()).read_text())
    return [
        Concept(
            key=c["key"],
            title=c["title"],
            atoms=list(c["atoms"]),
            entry=c.get("entry", {}),
            mastery=c.get("mastery", {}),
            composes=list(c.get("composes", [])),
            python_contrast=c.get("python_contrast"),
            php_contrast=c.get("php_contrast"),
            habits=list(c.get("habits", [])),
            prerequisite_concepts=list(c.get("prerequisite_concepts", [])),
            briefing_only=bool(c.get("briefing_only", False)),
            transfer_class=c.get("transfer_class"),
            pre_read=c.get("pre_read"),
        )
        for c in data["concepts"]
    ]


@dataclass(frozen=True)
class ConceptEvent:
    """A milestone that fired: which concept, which kind, and when."""

    concept_key: str
    kind: str
    ts: str


@dataclass(frozen=True)
class ConceptCounts:
    """Where a concept stands: met, matured, and how many atoms in total.

    Two numbers rather than one because they answer different questions.
    ``started`` is what the learner has worked; ``mastered`` is what has
    survived enough spaced reviews to count toward the award. Only the second
    gates the milestone, but showing only the second makes weeks of real
    progress look like none.
    """

    mastered: int
    started: int
    total: int


class ConceptStore:
    """The durable record of which milestones have fired.

    Lives beside ``attempts`` and ``reset_events`` as user history — never
    dropped by a curriculum reseed, because what the learner achieved is not
    derivable from the curriculum.
    """

    def __init__(self, connection: sqlite3.Connection) -> None:
        self.connection = connection
        self._ensure_table()

    def _ensure_table(self) -> None:
        # The composite primary key is what makes an event once-ever: a repeat
        # INSERT is rejected by the schema, so "has this fired?" cannot drift
        # from "is there a row?" no matter what a caller does.
        self.connection.execute(
            """
            CREATE TABLE IF NOT EXISTS concept_events (
                concept_key TEXT NOT NULL,
                kind        TEXT NOT NULL,
                ts          TEXT NOT NULL,
                PRIMARY KEY (concept_key, kind)
            )
            """
        )

    def has_fired(self, concept_key: str, kind: str) -> bool:
        row = self.connection.execute(
            "SELECT 1 FROM concept_events WHERE concept_key = ? AND kind = ?",
            (concept_key, kind),
        ).fetchone()
        return row is not None

    def record(self, concept_key: str, kind: str, ts: str) -> bool:
        """Fire a milestone. Returns True if it fired, False if it already had.

        ``INSERT OR IGNORE`` makes the no-op path a normal outcome rather than an
        exception — callers ask "did this fire?" and branch, instead of guarding
        every call with a lookup that could race.
        """
        with self.connection:
            cursor = self.connection.execute(
                "INSERT OR IGNORE INTO concept_events (concept_key, kind, ts) "
                "VALUES (?, ?, ?)",
                (concept_key, kind, ts),
            )
        return cursor.rowcount > 0

    def forget(self, concept_key: str, kind: str) -> bool:
        """Un-fire a milestone so it can fire again. Returns True if one was cleared.

        The once-ever guarantee is right while a briefing's content is fixed and
        wrong the moment it is rewritten: the learner who already burnt the
        trigger is the one person who can never see the improved version. This
        is the deliberate escape hatch, and it is narrow — it deletes the event
        and nothing else, so no FSRS progress is touched.
        """
        with self.connection:
            cursor = self.connection.execute(
                "DELETE FROM concept_events WHERE concept_key = ? AND kind = ?",
                (concept_key, kind),
            )
        return cursor.rowcount > 0

    def history(self) -> list[ConceptEvent]:
        """Every milestone earned, newest first — the achievement record."""
        rows = self.connection.execute(
            "SELECT concept_key, kind, ts FROM concept_events ORDER BY ts DESC"
        ).fetchall()
        return [ConceptEvent(concept_key=r[0], kind=r[1], ts=r[2]) for r in rows]


class ConceptTracker:
    """Decides when a milestone fires, and fires it exactly once."""

    def __init__(
        self,
        exercise_db: ExerciseDB,
        store: ConceptStore,
        concepts: list[Concept],
        cards_by_concept: dict[str, list[str]] | None = None,
    ) -> None:
        """``cards_by_concept`` maps a concept key to the keys of the RECALL
        cards that declare it; a briefing-only concept completes once each has
        been reviewed."""
        self.exercise_db = exercise_db
        self.store = store
        self.concepts = concepts
        self.cards_by_concept = cards_by_concept or {}
        self._by_key = {concept.key: concept for concept in concepts}
        # An atom belongs to at most one concept (see concept-network-spec), so a
        # flat index is enough and ambiguity is impossible by construction.
        self._by_atom: dict[int, Concept] = {
            atom_id: concept for concept in concepts for atom_id in concept.atoms
        }

    def concept_of(self, atom_id: int) -> Concept | None:
        """The concept ``atom_id`` belongs to, if any."""
        return self._by_atom.get(atom_id)

    def on_atom_served(self, atom_id: int, now: datetime) -> ConceptEvent | None:
        """Fire the entry briefing if this atom is first contact with its concept.

        Keyed on the CONCEPT, not the atom: meeting the second graph atom is not
        new territory, so only the first one of a cluster ever briefs.
        """
        concept = self._by_atom.get(atom_id)
        if concept is None:
            return None
        ts = now.isoformat()
        if not self.store.record(concept.key, ENTRY, ts):
            return None
        return ConceptEvent(concept_key=concept.key, kind=ENTRY, ts=ts)

    def briefings_due(self, atom_id: int, now: datetime) -> list[ConceptEvent]:
        """Fire every unread briefing-only concept ``atom_id``'s concept leans on.

        In ladder (file) order, and before the concept's own entry: a briefing
        that is a prerequisite is read before anything that depends on it.
        """
        concept = self._by_atom.get(atom_id)
        if concept is None:
            return []
        needed = self._briefing_prerequisites(concept)
        ts = now.isoformat()
        return [
            ConceptEvent(concept_key=c.key, kind=ENTRY, ts=ts)
            for c in self.concepts
            if c.key in needed and self.store.record(c.key, ENTRY, ts)
        ]

    def pre_read_due(self, atom_id: int) -> Concept | None:
        """The concept whose pre-read card is owed before ``atom_id`` (E13), if any.

        Owed while no atom of the concept has been reviewed: a predict card
        comes before writing, and once the learner has written one, predicting
        first is no longer possible. Not once-ever like a briefing, so an app
        closed before the card was answered shows it again; the caller drops it
        once the card itself has a review.
        """
        concept = self._by_atom.get(atom_id)
        if concept is None or concept.pre_read is None:
            return None
        if any(self._is_reviewed(member) for member in concept.atoms):
            return None
        return concept

    def _is_reviewed(self, atom_id: int) -> bool:
        state = self.exercise_db.get_memory_state(atom_id)
        return state is not None and state.last_review is not None

    def _briefing_prerequisites(self, concept: Concept) -> set[str]:
        found: set[str] = set()
        seen = {concept.key}
        pending = list(concept.prerequisite_concepts)
        while pending:
            key = pending.pop()
            if key in seen or key not in self._by_key:
                continue
            seen.add(key)
            prerequisite = self._by_key[key]
            if prerequisite.briefing_only:
                found.add(key)
            pending.extend(prerequisite.prerequisite_concepts)
        return found

    def briefing_complete(self, concept: Concept) -> bool:
        """A briefing-only concept is done once read and each of its cards reviewed."""
        return self.store.has_fired(concept.key, ENTRY) and all(
            self.exercise_db.list_card_reviews(card_key)
            for card_key in self.cards_by_concept.get(concept.key, [])
        )

    def check_mastery(
        self, now: datetime, triggered_by: int | None = None
    ) -> list[ConceptEvent]:
        """Record every newly-mastered concept; return only the ones to ANNOUNCE.

        Recording and announcing are different questions, and conflating them
        produced a real bug: the ``tuples`` award was earned on July 19 and
        announced nine days later, the moment an unrelated composition atom was
        passed. An award arriving with no connection to what the learner just did
        reads as random, and teaches them the app's praise is untethered from
        their work.

        So every newly-complete concept is still *recorded* — the achievement is
        real, belongs in the history, and banking it silently means it can never
        ambush them later. But it is only *announced* when ``triggered_by`` is an
        atom of that concept: the thing they just did is what finished it.

        With no ``triggered_by`` (the Progress screen reading state), nothing is
        announced at all.
        """
        fired: list[ConceptEvent] = []
        ts = now.isoformat()
        for concept in self.concepts:
            if self.store.has_fired(concept.key, MASTERY):
                continue
            if concept.briefing_only:
                # No atom finishes it, so it is recorded, never announced.
                if self.briefing_complete(concept):
                    self.store.record(concept.key, MASTERY, ts)
                continue
            if not concept.atoms:
                continue
            if not all(self._is_mastered(atom_id) for atom_id in concept.atoms):
                continue
            if not self.store.record(concept.key, MASTERY, ts):
                continue
            if triggered_by is not None and triggered_by in concept.atoms:
                fired.append(
                    ConceptEvent(concept_key=concept.key, kind=MASTERY, ts=ts)
                )
        return fired

    def progress(self, now: datetime) -> dict[str, ConceptCounts]:
        """``{concept_key: counts}`` — how close each award is.

        Mastery alone is a poor progress signal on its own. An atom passed
        today sits at roughly two days of stability and needs several spaced
        reviews to reach the 21-day line, so a learner who has met four of six
        atoms still reads ``0/6`` for weeks and then jumps. ``started`` carries
        the other half of the truth — met at least once — so a caller can show
        movement without misreporting what the award actually requires.
        """
        return {
            concept.key: ConceptCounts(
                mastered=sum(
                    1 for atom_id in concept.atoms if self._is_mastered(atom_id)
                ),
                started=sum(1 for atom_id in concept.atoms if self._is_started(atom_id)),
                total=len(concept.atoms),
            )
            for concept in self.concepts
        }

    def _is_mastered(self, atom_id: int) -> bool:
        state = self.exercise_db.get_memory_state(atom_id)
        return state is not None and is_mastered(state.stability)

    def _is_started(self, atom_id: int) -> bool:
        """Met at least once, at any stability.

        Row existence is NOT the test: every atom gets a ``memory_state`` row
        at seed time with a NULL stability, so presence would count the whole
        curriculum as started. A non-NULL stability is what marks a review
        having actually happened.
        """
        state = self.exercise_db.get_memory_state(atom_id)
        return state is not None and state.stability is not None
