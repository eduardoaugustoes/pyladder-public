"""``pyladderd``: the line-JSON stdio protocol server.

The server is the SwiftUI app's single door into the Python side. It owns the
reliability contract the ``SidecarClient`` depends on, and nothing else — all the
domain work lives in the units it composes (:class:`Catalog`,
:class:`PromptAssembler`, :class:`Grader`, :class:`Scheduler`).

Protocol (deliberately asymmetric-free — every message is one JSON object on its
own line, both directions, because no response body is binary):

* **stdout** carries protocol messages *only*, one JSON object per line. Nothing
  else is ever written there, so the parent's line reader never desyncs.
* **stderr** carries human diagnostics *only* and is never parsed by the parent.
  Routing all logging here is what keeps stdout framing clean under errors.
* On launch, before reading any request, the server emits one unsolicited
  **readiness handshake** — ``{"id": null, "type": "ready", "protocol_version":
  N, "methods": [...]}`` — so the parent spawns the process warm and gates on a
  version match rather than discovering a mismatch mid-grade.
* Each request is ``{"id": <str|null>, "method": <str>, "params": {...}}``; each
  response echoes the ``id`` and is either ``{"id", "ok": true, "result": {...}}``
  or ``{"id", "ok": false, "error": {"type": <slug>, "message": <str>}}``. The id
  is the parent's request/response correlation key.

Every failure — unparseable line, non-object request, missing/unknown method,
bad params, an unknown atom, or any exception escaping a unit — becomes a *typed*
error response instead of a crash. A line that cannot even be parsed as JSON has
no id to echo, so its error carries ``id: null``. The read loop treats stdin
close (or EOF) as the shutdown sentinel and exits zero, which also makes parent
death auto-reaping: when the parent dies its pipe closes, the loop reads empty,
and the child exits on its own.
"""

from __future__ import annotations

import dataclasses
import fcntl
import hashlib
import json
import os
import re
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Callable, TextIO

from pyladder_sidecar.apply_ledger import (
    ApplyLedger,
    Exchange,
    Question,
    Reveal,
    Run,
    Withheld,
    ledger_from_dict,
)
from pyladder_sidecar.apply_problems import (
    ApplyProblem,
    apply_problem_blurb,
    apply_problem_title,
    WINDOW_LIKE,
    difficulty_band,
    load_problems,
    problem_technique,
    problem_variant,
    prompt_with_symbol,
    red_herrings_for_attempt,
    symbol_name_for,
)
from pyladder_sidecar.apply_llm_judge import ClaudeCliQuestionJudge, JudgeUnavailable
from pyladder_sidecar.apply_question_judge import (
    JudgeContext,
    KeywordQuestionJudge,
    QuestionJudge,
)
from pyladder_sidecar.apply_verdict import (
    axis_notes,
    build_verdict,
    disclosure,
    timeline,
    trend_points,
)
from pyladder_sidecar import hack, plugins
from pyladder_sidecar.catalog import Catalog
from pyladder_sidecar.concepts import ENTRY, ConceptStore, ConceptTracker, habits_for, load_concepts
from pyladder_sidecar.constellation import ConstellationBuilder
from pyladder_sidecar.exercise_db import Atom, ExerciseDB, WrongLanguageDatabase
from pyladder_sidecar.exercises import (
    default_workspaces_root,
    load_all_exercises,
    prepare,
)
from pyladder_sidecar.grader import Grader, GradeRequest, evaluate_scratch
from pyladder_sidecar.ladder import LadderBuilder
from pyladder_sidecar.languages import Language, RegistryError, resolve
from pyladder_sidecar.lifetime import LifetimeStatsBuilder
from pyladder_sidecar.plugins.base import LanguagePlugin, RuntimeUnavailable
from pyladder_sidecar.prompt_assembler import PromptAssembler
from pyladder_sidecar.psl import metrics as psl_metrics
from pyladder_sidecar.psl.hints import detect_layout as psl_detect_layout
from pyladder_sidecar.psl.hints import glyph_name as psl_glyph_name
from pyladder_sidecar.psl.hints import motor_cue as psl_motor_cue
from pyladder_sidecar.psl.scheduler import PslScheduler
from pyladder_sidecar.psl.store import PslStore
from pyladder_sidecar.psl.symbols import load_config as load_psl_config
from pyladder_sidecar.recall import three_way
from pyladder_sidecar.recall.deck import Card as RecallCard
from pyladder_sidecar.recall.deck import find_decks_dir, load_all_decks
from pyladder_sidecar.undo import undo_last_attempt
from pyladder_sidecar.recall.reveal import card_question, card_reveal
from pyladder_sidecar.recall.schedule import memory_state_for, state_row_for
from pyladder_sidecar.recall.selection import due_cards, ranked_due, twin_is_ready
from pyladder_sidecar.rungs import RungGate
from pyladder_sidecar.scheduler import Grade, Scheduler
from pyladder_sidecar.stability import StabilityBuilder
from pyladder_sidecar.stats import StatsBuilder
from pyladder_sidecar.plugins.python.structures import characteristic
from pyladder_sidecar.synthesis import SynthesisBuilder, load_atom_metadata
from pyladder_sidecar.timeutil import to_aware_utc

PROTOCOL_VERSION = 1

# Above this, a reported typing rate is an artifact rather than a measurement:
# the sustained human record is ~220 WPM. See :func:`_plausible_wpm`.
MAX_PLAUSIBLE_WPM = 300.0


class ProtocolError(Exception):
    """A request-scoped failure the server reports as a typed error response.

    ``error_type`` is a stable machine-readable slug the parent branches on;
    the message is the human-readable diagnosis.
    """

    error_type = "internal_error"

    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


class InvalidRequestError(ProtocolError):
    error_type = "invalid_request"


class UnknownMethodError(ProtocolError):
    error_type = "unknown_method"


class InvalidParamsError(ProtocolError):
    error_type = "invalid_params"


class UnknownAtomError(ProtocolError):
    error_type = "unknown_atom"


def ready_message() -> dict[str, Any]:
    """The unsolicited startup handshake announcing version and method surface."""
    return {
        "id": None,
        "type": "ready",
        "protocol_version": PROTOCOL_VERSION,
        "methods": [
            "next_atom", "grade", "review", "record_attempt",
            "constellation", "stats", "lifetime", "atom_stats", "ladder",
        ],
    }


class Server:
    """Dispatches one protocol request dict to one response dict.

    The server composes the domain units and holds no protocol state between
    requests, so :meth:`handle` is a total function of its argument plus the
    exercise DB — trivially testable in-process and identical to what the stdio
    loop drives over pipes.
    """

    def __init__(
        self,
        exercise_db: ExerciseDB,
        question_judge: QuestionJudge | None = None,
        plugin: LanguagePlugin | None = None,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        """`question_judge` is injectable so tests need no subprocess.

        `plugin` judges this language's answers; ``None`` is Python's.

        `clock` is the wall clock RECALL reads (aware); tests pin it so the
        reading-twin gate's "not on the same local day" is deterministic.

        The default is the model judge, because that is what a learner should
        get. Tests that are not *about* judging pass the keyword one: spawning a
        `claude` process per question made the suite 2.5x slower and cost real
        money per run, for verdicts those tests never assert on.
        """
        self.exercise_db = exercise_db
        self.clock: Callable[[], datetime] = clock or (lambda: datetime.now(UTC))
        self.scheduler = Scheduler()
        curriculum = exercise_db.curriculum
        concepts = load_concepts(curriculum.concepts_path())
        # A language on rungs holds a new r5 atom back until its r3 is stable (E13).
        self.catalog = Catalog(
            exercise_db, self.scheduler, RungGate(concepts) if curriculum.rungs else None
        )
        self.prompt_assembler = PromptAssembler()
        self.grader = Grader(plugin)
        # APPLY. Problems are authored curriculum read once at construction, like
        # patterns above; the judge is the deterministic offline conformer, and
        # swapping it for an LLM one is a constructor change and nothing else.
        problems_path = curriculum.apply_problems_path()
        self.apply_problems = (
            load_problems(problems_path) if curriculum.expects("apply", problems_path) else []
        )
        # APPLY trains two things at once: writing the algorithm, and
        # disambiguating a spec that deliberately underspecifies. The keyword
        # matcher could grade the first but worked against the second -- it
        # scored word overlap, so a question could match a red herring NAMED
        # after the learner's words while missing the constraint they meant.
        # Measured on sw-02: "what should the function return when no window
        # qualifies?" scored 4.0 for the herring must_return_the_window_itself
        # and 1.5 for the real none_found_sentinel. The trap beat the truth.
        self.question_judge: QuestionJudge = question_judge or ClaudeCliQuestionJudge()
        # What each live APPLY session has been judged to have asked, keyed by
        # session_id. The app cannot author this: `matched` IS a withheld key,
        # and the withheld set never crosses the wire (§4, four boundaries). So
        # the judge's verdict is recorded here at ask time and joined in at
        # submit — otherwise it is computed, used for one reply, and lost.
        #
        # In-process and deliberately not durable: a ledger becomes durable when
        # it is submitted. A crash mid-session loses the questions, which is the
        # behaviour today and is a separate leaf (A4) to fix.
        self._apply_questions: dict[str, list[Question]] = {}
        # And what each ask actually surfaced. Same argument as the questions
        # above: the server decides which constraint a question landed on and
        # hands back its reveal text, so it is the only party that can say which
        # keys the learner has been shown — and A3's coverage term and A5's
        # qualifying rule both read exactly that.
        self._apply_reveals: dict[str, list[Reveal]] = {}
        self._apply_exchanges: dict[str, list[Exchange]] = {}
        # And every run the session took. The sha is computed here rather than
        # accepted from the app because §4's escalation defence ("the ladder
        # escalates only when source_sha changes") cannot be computed by the
        # party it defends against.
        self._apply_runs: dict[str, list[Run]] = {}
        self.constellation = ConstellationBuilder(exercise_db, self.scheduler)
        self.stats = StatsBuilder(exercise_db, self.scheduler)
        self.lifetime = LifetimeStatsBuilder(exercise_db, self.scheduler)
        self.ladder = LadderBuilder(exercise_db, self.scheduler)
        self.stability = StabilityBuilder(exercise_db, self.scheduler)
        self.concept_store = ConceptStore(exercise_db.connection)
        self.concepts = ConceptTracker(exercise_db, self.concept_store, concepts)
        self.synthesis = SynthesisBuilder(exercise_db, self.concepts)
        # patterns/reference_structures are authored metadata living in the
        # curriculum file, not the DB — adding columns for them would need a
        # SCHEMA_VERSION bump, and that drops memory_state (the learner's
        # progress). Read once at construction; the file does not change at
        # runtime.
        self.atom_metadata = load_atom_metadata(curriculum.atoms_path())
        self.psl_config = load_psl_config(curriculum.psl_symbols_path())
        self.psl_store = PslStore(exercise_db.connection)
        self.psl_scheduler = PslScheduler(self.psl_config)
        # RECALL decks, like apply_problems above: authored curriculum read once
        # at construction. Loading validates them, so a deck that would teach the
        # wrong thing fails the sidecar at startup rather than mid-review.
        self.recall_decks = load_all_decks(find_decks_dir(curriculum))
        self._recall_cards = {
            card.card_key: card for deck in self.recall_decks for card in deck.cards
        }
        # What each three-way card's programs print (E11), found on first reveal:
        # the programs are fixed, and Hack runs in docker, so once is enough.
        self._three_way_results: dict[str, dict[str, str]] = {}
        # A briefing-only concept (E21) completes when its cards are seen.
        for card in self._recall_cards.values():
            if card.concept is not None:
                self.concepts.cards_by_concept.setdefault(card.concept, []).append(card.card_key)

        # Authored exercises, validated here for the same reason the decks are:
        # a manifest naming a file that was renamed is a session that cannot
        # start, and the learner must not be the one to find it.
        exercises_dir = curriculum.exercises_dir()
        self.exercises = (
            load_all_exercises(exercises_dir)
            if curriculum.expects("exercises", exercises_dir)
            else []
        )
        # Application Support, NOT beside the exercise DB: that path defaults to
        # a *relative* filename, so its parent was a relative directory -- which
        # the app, whose working directory is the .app bundle, could not open.
        self.workspaces_root = default_workspaces_root()

    def handle(self, request: Any) -> dict[str, Any]:
        """Route ``request`` to its method, returning a response dict.

        Any :class:`ProtocolError` — or any other exception a unit raises — is
        caught and rendered as a typed error response, so a single malformed or
        unlucky request can never take the server down.
        """
        request_id = request.get("id") if isinstance(request, dict) else None
        try:
            method, params = self._destructure(request)
            handler = self._METHODS.get(method)
            if handler is None:
                raise UnknownMethodError(f"unknown method {method!r}")
            return self._ok(request_id, handler(self, params))
        except ProtocolError as error:
            return self._error(request_id, error.error_type, error.message)
        except Exception as error:  # noqa: BLE001 — a unit fault is a typed error, not a crash.
            return self._error(request_id, "internal_error", str(error))

    @staticmethod
    def _destructure(request: Any) -> tuple[str, dict[str, Any]]:
        if not isinstance(request, dict):
            raise InvalidRequestError("request must be a JSON object")
        method = request.get("method")
        if not isinstance(method, str):
            raise InvalidRequestError("request is missing a string 'method'")
        params = request.get("params", {})
        if not isinstance(params, dict):
            raise InvalidRequestError("'params' must be a JSON object")
        return method, params

    def _next_atom(self, params: dict[str, Any]) -> dict[str, Any]:
        now = _require_datetime(params, "now")
        seed = _require_int(params, "seed")
        due = self.catalog.due_atoms(now)
        if not due:
            raise UnknownAtomError("no atom is unlocked and due at the given time")
        atom = due[0].atom
        prompt = self.prompt_assembler.assemble(atom, seed)
        # "New" (never reviewed) and retrievability are orthogonal facts: a
        # just-reviewed atom also sits at retrievability 1.0, so the client can't
        # infer newness from the number. Send newness explicitly from the source
        # of truth — a memory_state with no last_review.
        state = self.exercise_db.get_memory_state(atom.id)
        is_new = state is None or state.last_review is None
        return {
            "atom_id": atom.id,
            "prompt": prompt.prompt,
            "name": prompt.name,
            "value": prompt.value,
            "grader_type": atom.grader_type,
            "category": atom.category,
            "seed": seed,
            "retrievability": due[0].retrievability,
            "is_new": is_new,
        }

    def _grade(self, params: dict[str, Any]) -> dict[str, Any]:
        atom = self._require_atom(_require_int(params, "atom_id"))
        source = params.get("source")
        bindings = params.get("bindings", {})
        if not isinstance(bindings, dict):
            raise InvalidParamsError("'bindings' must be a JSON object")
        result = self.grader.grade(
            GradeRequest(atom=atom, source=source, bindings=bindings)
        )
        payload = _grade_result_dict(result)
        if not result.passed:
            false_friend = self._false_friend(atom, source)
            if false_friend is not None:
                payload["false_friend"] = false_friend
        return payload

    def _false_friend(self, atom: Atom, source: Any) -> dict[str, Any] | None:
        """The Python habit a failed ``source`` shows, as ``{id, note}`` (spec §6 step 3).

        Called on a failed CODE grade only: a pass never names a habit, and the
        APPLY verbs never call this, because their replies withhold everything
        but positions and verdicts. Additive, so ``PROTOCOL_VERSION`` stays 1.
        A concept with no habits (every Python concept) never reaches the plug-in.
        """
        concept = self.concepts.concept_of(atom.id)
        if concept is None or not concept.habits or not isinstance(source, str):
            return None
        habits = habits_for(concept.habits, atom.id)
        if not habits:
            return None
        # A Hack answer is read by its PHP habits' parser node by node (E16):
        # its own syntax is an error there, so the whole-tree rule never fires.
        match_hack_habit = getattr(self.grader.plugin, "match_hack_habit", None)
        if atom.grader_type in hack.GRADER_TYPES and match_hack_habit is not None:
            habit = match_hack_habit(source, habits)
        else:
            habit = self.grader.plugin.match_habit(source, habits)
        if habit is None:
            return None
        named = {"id": habit["id"], "note": habit["note"]}
        # A PHP habit (a Hack concept's, E16) says so; a Python one stays as it was.
        if habit.get("from") == "php":
            named["from"] = "php"
        return named

    def _constellation(self, params: dict[str, Any]) -> dict[str, Any]:
        now = _require_datetime(params, "now")
        result = self.constellation.build(now)
        return {
            "nodes": [
                {
                    "atom_id": n.atom_id,
                    "rule": n.rule,
                    "category": n.category,
                    "difficulty": n.difficulty,
                    "depth": n.depth,
                    "state": n.state,
                    "stability": n.stability,
                    "prerequisites": n.prerequisites,
                }
                for n in result.nodes
            ],
            "categories": result.categories,
        }

    def _stats(self, params: dict[str, Any]) -> dict[str, Any]:
        now = _require_datetime(params, "now")
        s = self.stats.build(now)
        return {
            "total_atoms": s.total_atoms,
            "reviewed": s.reviewed,
            "due_now": s.due_now,
            "new": s.new,
            "learning": s.learning,
            "young": s.young,
            "mature": s.mature,
            "average_retention": s.average_retention,
            "target_retention": s.target_retention,
            "activity": [
                {"date": d.date, "attempts": d.attempts, "passed": d.passed}
                for d in s.activity
            ],
        }

    def _lifetime(self, params: dict[str, Any]) -> dict[str, Any]:
        now = _require_datetime(params, "now")
        s = self.lifetime.lifetime(now)
        return {
            "streak_days": s.streak_days,
            "longest_streak_days": s.longest_streak_days,
            "freeze_budget": s.freeze_budget,
            "freezes_left": s.freezes_left,
            "frozen_days": list(s.frozen_days),
            "active_today": s.active_today,
            "mastered": s.mastered,
            "total_atoms": s.total_atoms,
            "best_wpm": s.best_wpm,
            "total_attempts": s.total_attempts,
        }

    def _stability(self, params: dict[str, Any]) -> dict[str, Any]:
        """The Progress screen's charts. Read-only over the memory states; the
        builder is the authority on bucketing and the mastery threshold, so the
        charts can never disagree with the header's mastered count."""
        now = _require_datetime(params, "now")
        v = self.stability.build(now)
        return {
            "total_atoms": v.total_atoms,
            "reviewed": v.reviewed,
            "cohorts": {
                "mastered": v.cohorts.mastered,
                "almost": v.cohorts.almost,
                "building": v.cohorts.building,
                "fresh": v.cohorts.fresh,
            },
            "histogram": [
                {
                    "start_day": b.start_day,
                    "end_day": b.end_day,
                    "count": b.count,
                    "mastered": b.mastered,
                }
                for b in v.histogram
            ],
            "history": [
                {"day_offset": p.day_offset, "mastered": p.mastered}
                for p in v.history
            ],
            "projection": [
                {"day_offset": p.day_offset, "mastered": p.mastered}
                for p in v.projection
            ],
            "atoms": [
                {
                    "atom_id": a.atom_id,
                    "rule": a.rule,
                    "category": a.category,
                    "stability": a.stability,
                    "progress": a.progress,
                    "mastered": a.mastered,
                    "days_until_due": a.days_until_due,
                    "reviewed": a.reviewed,
                }
                for a in v.atoms
            ],
            "categories": [
                {
                    "category": c.category,
                    "reviewed": c.reviewed,
                    "mastered": c.mastered,
                    "total": c.total,
                }
                for c in v.categories
            ],
        }

    def _concept_state(self, params: dict[str, Any]) -> dict[str, Any]:
        """Everything the milestone UI needs in one call.

        Deliberately one round trip: the drill screen must know *before it
        renders* whether this atom opens new territory, and a second call would
        let the atom paint first and the briefing arrive over the top of it.

        Firing is a side effect of asking. ``atom_id`` means "I am about to serve
        this" — the entry event is recorded then, so the same atom served twice
        briefs once. Omit ``atom_id`` to read state without firing anything.

        ``briefings`` are the briefing-only concepts (E21) this atom's concept
        leans on that were never shown: they fire with it, and the app shows
        them before ``entry``.

        ``pre_read`` is the predict card an F, N or X concept serves before its
        first atom (E13), asked like ``recall_next``'s card and answered through
        ``recall_reveal``/``recall_review``; the app shows it after ``entry``.
        """
        now = _require_datetime(params, "now")
        entry = None
        briefings: list[dict[str, Any] | None] = []
        pre_read = None
        raw_atom = params.get("atom_id")
        if isinstance(raw_atom, int):
            pre_read = self._pre_read(raw_atom)
            # Briefing-only concepts this atom leans on come first (E21).
            briefings = [
                self._concept_payload(event.concept_key, "entry")
                for event in self.concepts.briefings_due(raw_atom, now=now)
            ]
            fired = self.concepts.on_atom_served(raw_atom, now=now)
            if fired is not None:
                entry = self._concept_payload(fired.concept_key, "entry")
        awards = [
            self._concept_payload(event.concept_key, "mastery")
            for event in self.concepts.check_mastery(
                now=now, triggered_by=raw_atom if isinstance(raw_atom, int) else None
            )
        ]
        progress = self.concepts.progress(now=now)
        return {
            "entry": entry,
            "briefings": briefings,
            "pre_read": pre_read,
            "synthesis": self._synthesis_payload(raw_atom, now),
            "awards": awards,
            "concepts": [
                {
                    "key": concept.key,
                    "title": concept.title,
                    "mastered": progress[concept.key].mastered,
                    "started": progress[concept.key].started,
                    "total": progress[concept.key].total,
                    "entry_seen": self.concept_store.has_fired(concept.key, "entry"),
                    "awarded": self.concept_store.has_fired(concept.key, "mastery"),
                    "briefing_only": concept.briefing_only,
                    # The atom list travels too: the verdict needs to know which
                    # concept the atom just passed belongs to, and only the
                    # sidecar knows the membership.
                    "atoms": concept.atoms,
                }
                for concept in self.concepts.concepts
            ],
            "history": [
                {"concept_key": e.concept_key, "kind": e.kind, "ts": e.ts}
                for e in self.concept_store.history()
            ],
        }

    def _synthesis_payload(self, atom_id: Any, now: datetime) -> dict[str, Any] | None:
        """What this atom composes, and how much of it the learner already owns.

        None unless there is something GENUINELY earned to name — a synthesis
        claiming credit the learner has not earned teaches them that the app's
        praise is noise, which discounts every later award too.
        """
        if not isinstance(atom_id, int):
            return None
        meta = self.atom_metadata.get(atom_id)
        if meta is None:
            return None
        structures = meta["reference_structures"]
        patterns = meta["patterns"]
        if not structures and not patterns:
            return None
        # Drop the terms two atoms in three share: "you already own indexing" is
        # true of most of the ladder and therefore says nothing.
        corpus = [
            m["reference_structures"]
            for m in self.atom_metadata.values()
            if m["reference_structures"]
        ]
        distinct = characteristic(structures, corpus) if corpus else structures
        result = self.synthesis.build(structures=distinct, patterns=patterns, now=now)
        if not result.has_synthesis:
            return None
        return {
            "pattern": result.pattern,
            "owned": result.owned,
            "building": result.building,
            "sentence": result.sentence,
            "structures": distinct,
        }

    def _pre_read(self, atom_id: int) -> dict[str, Any] | None:
        """The pre-read card owed before ``atom_id`` (E13), withholding its answer.

        Found by id among the cards that declare the concept, the pairing
        ``concept_graph`` checks; dropped once the card has a review.
        """
        concept = self.concepts.pre_read_due(atom_id)
        if concept is None:
            return None
        for card in self._recall_cards.values():
            if card.concept == concept.key and card.id == concept.pre_read:
                if self.exercise_db.list_card_reviews(card.card_key):
                    return None
                return card_question(card)
        return None

    def _concept_payload(self, key: str, kind: str) -> dict[str, Any] | None:
        """The authored content for one fired milestone, verbatim from the
        curriculum file. The server never composes copy — the JSON is the single
        editable source, so a wording change is a content edit, not a deploy."""
        concept = next((c for c in self.concepts.concepts if c.key == key), None)
        if concept is None:
            return None
        body = concept.entry if kind == "entry" else concept.mastery
        payload = {"key": concept.key, "title": concept.title, "kind": kind, **body}
        # The Python contrast is taught once, in the briefing (spec §6 step 1).
        # Absent, not null, for a concept without one, so Python is unchanged.
        if kind == "entry" and concept.python_contrast is not None:
            payload["python_contrast"] = concept.python_contrast
        if kind == "entry" and concept.php_contrast is not None:
            payload["php_contrast"] = concept.php_contrast
        return payload

    def _atom_stats(self, params: dict[str, Any]) -> dict[str, Any]:
        atom = self._require_atom(_require_int(params, "atom_id"))
        now = _require_datetime(params, "now")
        s = self.lifetime.atom(atom.id, now)
        return {
            "atom_id": s.atom_id,
            "reps": s.reps,
            "passes": s.passes,
            "lapses": s.lapses,
            "best_wpm": s.best_wpm,
            "reviewed": s.reviewed,
            "days_until_due": s.days_until_due,
        }

    def _atom_complexity(self, params: dict[str, Any]) -> dict[str, Any]:
        """The atom's complexity, read from the curriculum file, or null.

        Not part of ``atom_stats`` or ``next_atom`` on purpose: the app asks for
        it only on the verdict card, AFTER the attempt, because ``why`` often
        names the technique and would hand over the answer before it.
        """
        meta = self.atom_metadata.get(_require_int(params, "atom_id")) or {}
        return {"complexity": meta.get("complexity")}

    def _psl_next_target(self, params: dict[str, Any]) -> dict[str, Any]:
        history = self.psl_store.history()
        now = params.get("now") if isinstance(params.get("now"), str) else None
        layout = self._psl_layout(params)
        # The scheduler is the single authority on WHAT to drill next (see
        # `next_focus` for the priority ladder); this method only renders that
        # decision into a drill target. `_psl_progress` calls the same authority,
        # so the two surfaces can never disagree about "your next challenge."
        focus = self.psl_scheduler.next_focus(history, now=now)
        if focus is None:
            # Everything exhausted: fall back to the weakest single, isolated.
            return self._psl_single_target(
                self.psl_scheduler.next_target(history, now=now), history, layout
            )
        symbol, kind = focus
        if kind == "single":
            return self._psl_single_target(symbol, history, layout)
        if kind == "mix":
            return self._psl_mix_target(symbol, history, layout)
        # bigram
        reps = self.psl_scheduler.recommended_reps(
            symbol, [d for d in history if d["symbol"] == symbol]
        )
        return {
            "symbol": symbol, "target": symbol * reps, "reps": reps,
            "kind": "bigram", "level": 0, "active": [symbol],
            "stage_name": "Stage 5 - bigram transitions",
            "finger": "", "needs_shift": False,
            "motor_cue": f"Roll \"{symbol}\" as one motion — not two keys",
            "layout": layout,
        }

    def _psl_single_target(self, symbol: str, history: list, layout: str) -> dict:
        meta = next((s for s in self.psl_config.symbols if s.glyph == symbol), None)
        stage = next(
            (s for s in self.psl_config.stages if symbol in s.symbols),
            self.psl_config.stages[0],
        )
        reps = self.psl_scheduler.recommended_reps(
            symbol, [d for d in history if d["symbol"] == symbol]
        )
        return {
            "symbol": symbol, "target": symbol * reps, "reps": reps,
            "kind": "symbol", "level": 1, "active": [symbol],
            "stage_name": stage.name,
            "finger": meta.finger if meta else "",
            "needs_shift": bool(meta.needs_shift) if meta else False,
            "motor_cue": psl_motor_cue(meta, layout) if meta else "",
            "symbol_name": psl_glyph_name(symbol),
            "layout": layout,
        }

    def _psl_mix_target(self, focus: str, history: list, layout: str) -> dict:
        """Build a mixed-row target centered on ``focus``: the active set is the
        focus key plus level-appropriate peers; the row is interleaved, weighted
        to weak keys, and transition-biased by level."""
        level = self.psl_scheduler.key_level(focus, history) + 1
        # peers ROTATE across drills (least-covered first) so the focus gathers
        # the distinct partners its level-up gate needs — the fix for the softlock
        # where the same first peer was reused forever.
        peers = self.psl_scheduler.mix_partners(
            focus, history, level, count=max(1, level - 1)
        )
        active = [focus] + peers
        strength = {
            k: self.psl_scheduler.recent_accuracy([d for d in history if d["symbol"] == k])
            for k in active
        }
        reps = self.psl_scheduler.recommended_reps(
            focus, [d for d in history if d["symbol"] == focus]
        )
        seed = len([d for d in history if d.get("symbol") == focus])
        row = self.psl_scheduler.mix_row(active, level, seed=seed, reps=reps, strength=strength)
        return {
            "symbol": focus,
            "target": "".join(row),
            "reps": len(row),
            "kind": "mix",
            "level": level,
            "active": active,
            "stage_name": f"Level {level} — mixing {' '.join(active)}",
            "finger": "",
            "needs_shift": False,
            "motor_cue": f"Mix of {' '.join(active)} — no autopilot, watch each transition",
            "layout": layout,
        }

    @staticmethod
    def _psl_layout(params: dict[str, Any]) -> str:
        """Resolve the physical keyboard layout for hint generation: an explicit
        override wins; else derive from the OS/hardware keyboard language; else
        default ANSI."""
        override = params.get("layout")
        if isinstance(override, str) and override in ("ansi", "iso"):
            return override
        return psl_detect_layout(
            params.get("keyboard_language")
            if isinstance(params.get("keyboard_language"), str)
            else None
        )

    def _psl_record_drill(self, params: dict[str, Any]) -> dict[str, Any]:
        raw = params.get("keystrokes")
        if not isinstance(raw, list):
            raise InvalidParamsError("'keystrokes' is required and must be a list")
        try:
            keystrokes = [(float(pair[0]), str(pair[1])) for pair in raw]
        except (TypeError, ValueError, IndexError):
            raise InvalidParamsError(
                "each keystroke must be a [offset_seconds, token] pair"
            )
        target = str(params.get("target", ""))
        symbol = str(params.get("symbol", ""))
        level = int(params.get("level", 1)) if isinstance(params.get("level"), int) else 1
        active = [str(a) for a in params.get("active", [])] if isinstance(params.get("active"), list) else []
        partners = [a for a in active if a != symbol]
        adjusted = psl_metrics.adjusted_wpm(keystrokes, target)
        accuracy = psl_metrics.net_accuracy(keystrokes, target)
        passed = self.psl_scheduler.drill_passes(symbol, adjusted, accuracy)
        # Reaction time onto the focus key (mean inbound inter-key interval) — the
        # automaticity signal the mix-level gate reads.
        rt_by_key = psl_metrics.reaction_times_ms(keystrokes, target)
        focus_rt = rt_by_key.get(symbol, [])
        reaction_ms = sum(focus_rt) / len(focus_rt) if focus_rt else None
        self.psl_store.record_drill(
            {
                "drill_id": params.get("drill_id"),
                "ts": params.get("ts"),
                "symbol": symbol,
                "target": target,
                "adjusted_wpm": adjusted,
                "net_accuracy": accuracy,
                "consistency_cov": psl_metrics.consistency_cov(keystrokes),
                "post_error_slowing_ms": psl_metrics.post_error_slowing_ms(keystrokes, target),
                "passed_gate": int(passed),
                "level": level,
                "partners": partners,
                "reaction_ms": reaction_ms,
                # The raw stream behind every metric above. Kept so a verdict can
                # be explained (which keys slipped, where the backspaces went) and
                # so a changed formula can be recomputed over real history.
                "keystrokes": [[offset, token] for offset, token in keystrokes],
            }
        )
        return {
            "passed_gate": passed,
            "adjusted_wpm": adjusted,
            "net_accuracy": accuracy,
            "reaction_ms": reaction_ms,
            "level": level,
        }

    def _psl_symbol_stats(self, params: dict[str, Any]) -> dict[str, Any]:
        symbol = str(params.get("symbol", ""))
        rows = self.psl_store.history(symbol=symbol)
        best = max((r["adjusted_wpm"] or 0.0 for r in rows), default=0.0)
        mastered = self.psl_scheduler.evaluate_gate(symbol, rows)
        return {
            "symbol": symbol,
            "drills": len(rows),
            "best_adjusted_wpm": best,
            "mastered": mastered,
        }

    def _psl_progress(self, params: dict[str, Any]) -> dict[str, Any]:
        """The where-am-I snapshot for Typing → Progress. The scheduler is the
        authority on levels/coverage/what's-next; this only reads it and shapes
        the payload. Read-only over ``typing_drills`` — no schema touch."""
        history = self.psl_store.history()
        now = params.get("now") if isinstance(params.get("now"), str) else None
        scheduler = self.psl_scheduler

        drilled = [s.glyph for s in self.psl_config.symbols
                   if any(d.get("symbol") == s.glyph for d in history)]
        keys: list[dict[str, Any]] = []
        for glyph in drilled:  # already in ladder order (config order)
            mine = [d for d in history if d.get("symbol") == glyph]
            level = scheduler.key_level(glyph, history)
            if level < 1:
                continue  # not unlocked yet — nothing to show on the ladder
            covered = sorted(scheduler.covered_partners(glyph, history))
            need = scheduler.required_coverage(glyph, history)
            target_level = level + 1
            eligible = [p for p in scheduler.mix_partners(
                glyph, history, target_level, count=len(self.psl_config.symbols))
                if p not in covered]
            transitions = self._psl_transitions(glyph, target_level, history)
            # A key fresh at level N (>1) has NOT drilled its next level yet, so
            # coverage toward N+1 is 0/need with no partners to name — which would
            # render as meaningless "?" segments. Instead show what it just
            # CLEARED to get here (its level-N partners) as a completed
            # achievement, and mark it not-yet-climbing so the view renders that
            # as done rather than as unknown targets.
            climbing = bool(transitions)
            if level >= 2 and not transitions:
                achieved = sorted(scheduler.covered_partners_at(glyph, history, level))
                covered, eligible = achieved, []
                transitions = self._psl_transitions(glyph, level, history)
            keys.append({
                "glyph": glyph,
                "level": level,
                "unlocked": True,
                "climbing": climbing,
                "drills": len(mine),
                "best_wpm": max((d.get("adjusted_wpm") or 0.0 for d in mine), default=0.0),
                "recent_accuracy": scheduler.recent_accuracy(mine),
                "covered_partners": covered,
                "needed_partners": eligible,
                "coverage": [len(covered), need],
                "transitions": transitions,
            })

        # Same authority as the drill loop — `next_focus` — so the "next
        # challenge" the screen names is EXACTLY the next drill the trainer will
        # serve. (kind ∈ single|mix|bigram; None when everything is exhausted.)
        decision = scheduler.next_focus(history, now=now)
        focus = decision[0] if decision else None
        focus_kind = decision[1] if decision else None
        # required_coverage is global (independent of the symbol arg), so "" is fine.
        return {
            "total_drills": len(history),
            "keys_unlocked": len(keys),
            "keys_at_l2": sum(1 for k in keys if k["level"] >= 2),
            "required_coverage": scheduler.required_coverage("", history),
            "focus": focus,
            "next_up": self._psl_next_up_sentence(focus, focus_kind, keys, history),
            "keys": keys,
        }

    def _psl_transitions(
        self, glyph: str, level: int, history: list[dict]
    ) -> list[dict[str, Any]]:
        """Per-partner diagnostic at the level the key is climbing toward: best
        wpm, fastest reaction, accuracy, and whether that pairing is clean — so
        the learner sees exactly which reach is the wall."""
        rows = [d for d in history
                if d.get("symbol") == glyph and d.get("level") == level
                and d.get("partners")]
        by_partner: dict[str, list[dict]] = {}
        for d in rows:
            for p in d.get("partners", []):
                by_partner.setdefault(p, []).append(d)
        out: list[dict[str, Any]] = []
        for partner in sorted(by_partner):
            drills = by_partner[partner]
            reactions = [d["reaction_ms"] for d in drills if d.get("reaction_ms") is not None]
            fastest = min(reactions) if reactions else None
            clean = any(self.psl_scheduler._drill_is_clean(d) for d in drills)
            out.append({
                "partner": partner,
                "clean": clean,
                # `slow` is the scheduler's OWN reaction-gate verdict — computed
                # here so the view never hardcodes the (retunable) threshold.
                "slow": (not clean) and fastest is not None
                        and fastest > self.psl_scheduler._MIX_MAX_REACTION_MS,
                "best_wpm": max((d.get("adjusted_wpm") or 0.0 for d in drills), default=0.0),
                "reaction_ms": fastest,
                "accuracy": max((d.get("net_accuracy") or 0.0 for d in drills), default=0.0),
                "attempts": len(drills),
            })
        return out

    def _psl_next_up_sentence(
        self, focus: str | None, kind: str | None, keys: list[dict],
        history: list[dict]
    ) -> str:
        """A plain-language 'what do I need next' line, server-authored so the
        view stays dumb. Phrased to match the `kind` of the next drill the
        scheduler will actually serve (single = unlock a new key; mix = climb;
        bigram = roll a transition), so it never contradicts the drill loop."""
        if not history:
            return "Do a drill in Practice to start your ladder."
        if focus is None:
            return "All current keys are proven — bigrams and new keys are next."
        if kind == "single":
            return f"Drill {focus} on its own to unlock it."
        if kind == "bigram":
            return f"Roll the {focus} transition as one motion."
        # a mix: name the partners still needed to climb this key.
        entry = next((k for k in keys if k["glyph"] == focus), None)
        if entry is None:  # a due/lapsed key being re-proven, not mid-ladder
            return f"Re-prove {focus} in a clean mix to keep it."
        needed = entry["needed_partners"][: max(0, entry["coverage"][1] - entry["coverage"][0])]
        if not needed:
            return f"Prove {focus} in a clean mix to climb to Level {entry['level'] + 1}."
        partners = " and ".join(needed)
        return f"Clear {focus} mixed with {partners} to reach Level {entry['level'] + 1}."

    # ------------------------------------------------------------------ APPLY

    def _apply_problems(self, params: dict[str, Any]) -> dict[str, Any]:
        """Every problem the learner may pick, as id + title + one-line blurb.

        Carries the SAME asymmetry as ``_apply_problem``: withheld constraints,
        assert ordinals and red herrings never cross. A picker only needs enough
        to choose, and a value the app never receives cannot leak into a view.

        This exists because the app used to hardcode its own catalogue, so
        problems added to curriculum/apply-problems.json could never appear.
        """
        # One query, not one per problem: 26 problems x a DB round trip each is
        # a needless N+1 on a screen that opens constantly.
        attempted: dict[str, dict[str, Any]] = {}
        for ledger in self.exercise_db.list_apply_sessions():
            row = attempted.setdefault(
                ledger.problem_id, {"attempts": 0, "solved": False}
            )
            row["attempts"] += 1
            if ledger.submits:
                row["solved"] = True

        rows = []
        for problem in self.apply_problems:
            atom = self._require_atom(problem.atom_id)
            # patterns live in self.atom_metadata, NOT on the Atom object --
            # they are authored curriculum metadata that deliberately has no DB
            # column (see __init__). getattr(atom, "patterns", []) silently
            # returns the default for every atom, which put all 26 problems in
            # "Other problems" while looking like working code.
            meta = self.atom_metadata.get(problem.atom_id) or {}
            patterns = list(meta.get("patterns") or [])
            group_key, group_label = problem_technique(patterns)
            history = attempted.get(problem.id, {"attempts": 0, "solved": False})
            rows.append(
                {
                    "id": problem.id,
                    "title": apply_problem_title(problem),
                    "blurb": apply_problem_blurb(problem),
                    "group_key": group_key,
                    "group": group_label,
                    "variant": problem_variant(patterns),
                    "window_like": WINDOW_LIKE in patterns,
                    "difficulty": difficulty_band(getattr(atom, "difficulty", 5)),
                    # The raw 1-10 score travels too, purely so the picker can
                    # sort easiest-first. Sorting on the band name puts
                    # "advanced" before "easy", which is alphabetical order
                    # masquerading as difficulty order.
                    "difficulty_rank": int(getattr(atom, "difficulty", 5)),
                    "attempts": history["attempts"],
                    "solved": history["solved"],
                }
            )
        return {"problems": rows}

    def _apply_problem(self, params: dict[str, Any]) -> dict[str, Any]:
        """The problem, minus everything the learner is meant to discover.

        Deliberately asymmetric: the prompt and this attempt's red herrings
        cross, the withheld constraints and their assert ordinals do not. A
        value the app never receives cannot be rendered by any view — present or
        future — which is stronger than any view-level discipline.
        """
        problem = self._require_apply_problem(params.get("id"))
        attempt = int(params.get("attempt", 0))
        symbol = self._apply_symbol(problem)
        return {
            "id": problem.id,
            "prompt": prompt_with_symbol(problem, symbol),
            "symbol_name": symbol,
            "red_herrings": list(red_herrings_for_attempt(problem, attempt)),
            "duration_seconds": problem.duration_seconds,
        }

    def _apply_ask(self, params: dict[str, Any]) -> dict[str, Any]:
        """Answer a question, in a uniform shape whatever it landed on.

        Every answer carries the same keys, so a learner cannot read the reply's
        *form* to infer whether they hit a real constraint — which would let
        them mine the matcher instead of thinking about the problem.
        """
        problem = self._require_apply_problem(params.get("problem_id"))
        question = params.get("question", "")
        try:
            verdict = self.question_judge.classify(
                question, problem, self._judge_context(params, problem)
            )
        except JudgeUnavailable as exc:
            # Said out loud, never silently downgraded. Falling back to the
            # keyword matcher here would reintroduce exactly the failure this
            # judge replaced, while being indistinguishable from a real answer
            # -- and the question would be scored against a verdict the learner
            # had no way to know was second-rate. Nothing is recorded: an
            # unjudged question is not a question the learner asked badly.
            # Same shape as every other reply (§4) plus one flag, so the UI can
            # say "unavailable" rather than showing it as a judged answer.
            return {
                "text": f"The judge is unavailable, so this question was not "
                        f"recorded: {exc}",
                "revealed_keys": [],
                "judge_unavailable": True,
            }
        self._record_question(params, verdict)

        # Answered from what the learner can already see -- the statement they
        # are looking at, a hint that names nothing, or the calling convention.
        # None spends a withheld constraint, so `revealed_keys` stays empty and
        # the reveal ledger is untouched.
        if verdict.kind in ("prompt", "stuck", "input") and verdict.answer:
            return self._answer(params, verdict.answer, [])

        if verdict.matched and not verdict.is_red_herring:
            entry = next(w for w in problem.withheld if w.key == verdict.matched)
            self._record_reveal(params, entry)
            return self._answer(params, entry.reveal, [entry.key])

        if verdict.is_red_herring:
            # A trap gets a real answer, not a deflection. The interviewer knows
            # the problem, so they know whether the array is sorted -- "that is
            # not something this problem constrains" is a non-answer to a fair
            # question about the shape of the input.
            #
            # It also leaked. One canned sentence for all six herrings meant the
            # reply's *form* announced "you hit a planted trap", which §4 exists
            # to prevent: a learner who can read the form stops thinking about
            # the problem and starts mining the matcher. A sentence that varies
            # with the question tells them nothing about which bucket they hit.
            return self._answer(
                params,
                verdict.answer or "You can assume that is not a concern here.",
                [],
            )

        return self._answer(params, "That is not something I can tell you.", [])

    def _answer(
        self, params: dict[str, Any], text: str, revealed_keys: list[str]
    ) -> dict[str, Any]:
        """Record the turn, then return it — one exit for all three branches.

        Routed through a single helper because the reply shape is uniform by
        design (§4): a learner who could read the *form* of an answer to tell
        whether they hit a real constraint would mine the matcher instead of
        thinking about the problem. Three separate returns are three chances for
        that to drift, and one of them to forget the transcript.
        """
        self._record_exchange(params, text)
        return {"text": text, "revealed_keys": revealed_keys}

    def _apply_run(self, params: dict[str, Any]) -> dict[str, Any]:
        """Run the checks, reporting positions and verdicts only.

        The fourth boundary that withholds the assert source. The sandbox, the
        grader and ``_grade_result_dict`` already do; this is the one a client
        actually reads.
        """
        problem = self._require_apply_problem(params.get("problem_id"))
        atom = self._require_atom(problem.atom_id)
        result = self.grader.grade(
            GradeRequest(
                atom=atom,
                source=params.get("source", ""),
                # The same symbol `apply_problem` told the learner to write.
                # Both sides read `_apply_symbol` for exactly this reason:
                # stating one name and grading another is the original bug
                # wearing a disguise, and each half passes its own test alone.
                bindings={"name": self._apply_symbol(problem)},
                collect_all=True,
            )
        )
        results = result.assert_results or ()
        entries = tuple(
            {"ordinal": e.ordinal, "passed": e.passed} for e in results
        )
        self._record_run(params, entries)
        # Code that never ran is not code that passed. When the source does not
        # parse, the grader produces NO assert results -- and an empty list of
        # failures is indistinguishable from a clean sweep to any caller that
        # counts failures, which is exactly what the app did: it showed "every
        # check passed" for a SyntaxError.
        #
        # The line number and message cross, because a syntax error is not a
        # withheld constraint -- nothing about the hidden tests leaks by saying
        # the code did not compile. Everything the asserts checked still stays
        # behind the boundary.
        blocked = None
        if result.parse_error is not None:
            blocked = {
                "kind": result.parse_error.kind,
                "message": result.parse_error.msg,
                "line": result.parse_error.lineno,
            }
        elif not entries and not result.passed:
            # Ran, produced no assert results, and still failed: the shape or
            # type gate rejected it. Say so rather than reporting silence.
            blocked = {"kind": "DidNotRun", "message": result.reason or
                       "the code did not run", "line": None}
        return {
            "results": [dict(entry) for entry in entries],
            "blocked": blocked,
            # The learner's own printed text, echoed back. Crosses the boundary
            # freely: it is what THEY wrote, and a real interview lets you run
            # your code and read its output. Capped so a runaway loop printing
            # in a tight cycle cannot flood the wire or the view.
            "output": _clip_output(result.output),
        }

    def _apply_scratch(self, params: dict[str, Any]) -> dict[str, Any]:
        """Try one expression against the learner's own code. No check runs.

        The fifth thing a real interview gives you and APPLY did not: a way to
        call your own function on an input you chose and see what comes back.
        Without it the only feedback available is a failure count, which teaches
        guessing at the checks rather than reasoning about the code.

        Nothing is recorded. A scratch call is not a run: counting it would make
        A5's recovery window and the `thrash` measure read exploration as
        churn, and would put a number on the very behaviour worth encouraging.
        """
        problem = self._require_apply_problem(params.get("problem_id"))
        atom = self._require_atom(problem.atom_id)
        expression = params.get("expression", "")
        if not isinstance(expression, str) or not expression.strip():
            raise InvalidParamsError("'expression' is required and must be non-empty")

        run_spec = atom.run_spec
        if not run_spec:
            return {"value": "", "error": "",
                    "unavailable": "this problem cannot be run", "output": ""}

        result = evaluate_scratch(
            run_spec,
            str(params.get("source", "")),
            {"name": self._apply_symbol(problem)},
            expression,
        )
        return {
            "value": result.value,
            "error": result.error,
            "unavailable": result.unavailable,
            "output": _clip_output(result.output),
        }

    def _apply_submit(self, params: dict[str, Any]) -> dict[str, Any]:
        """Store the ledger, then score it.

        Stored before scored, and stored whatever the score: the ledger is the
        durable artifact and the score is derived from it, so a rubric revision
        rescores history rather than losing it.
        """
        raw = params.get("ledger")
        if not isinstance(raw, dict):
            raise InvalidParamsError("'ledger' must be a JSON object")
        ledger = self._authoritative(ledger_from_dict(raw))
        # Reaching this handler IS the submit, and `submits` is what separates a
        # finished session from a partial one written mid-flight. It is stamped
        # here rather than in `_authoritative` precisely because that helper is
        # shared with the partial writer — stamping there would mark every
        # abandoned session complete, which is the hole this gate exists to
        # close.
        ledger = dataclasses.replace(ledger, submits=ledger.submits or (0.0,))
        self.exercise_db.record_apply_session(ledger)
        return self._verdict_payload(ledger)

    def _apply_sessions(self, params: dict[str, Any]) -> dict[str, Any]:
        """Every stored session, newest first, as a list you can pick from.

        The app kept the verdict in view state and nothing else, so Results
        showed the session just finished and no other -- a receipt, not a
        record. Twelve sessions were written correctly and none had ever been
        readable, because nothing asked for them.

        Deliberately thin. This feeds a picker, so it carries what you choose
        by: which problem, when, how long, how it scored. The transcript, the
        disclosure and the timeline arrive from ``apply_session`` once a row is
        chosen -- sending all of it here would put every session's full history
        on a screen that shows one line each.
        """
        rows = []
        for ledger in self.exercise_db.list_apply_sessions():
            # Unfinished sessions are listed, not hidden. A session abandoned
            # halfway is a real thing that happened, and one that vanished from
            # its own history would read as data loss -- the bug this verb
            # exists to end.
            finished = bool(ledger.submits)
            verdict = build_verdict(ledger) if finished else None
            rows.append({
                "session_id": ledger.session_id,
                "problem_id": ledger.problem_id,
                "title": apply_problem_title(problem)
                         if (problem := self._apply_problem_or_none(ledger.problem_id))
                         else ledger.problem_id,
                "started_at": ledger.started_at,
                "finished": finished,
                "composite": verdict.composite if verdict else 0.0,
                "band": verdict.band if verdict else "",
                "provisional": verdict.provisional if verdict else False,
                "asked": len(ledger.questions),
                "runs": len(ledger.runs),
                # Wall-clock, from the last thing that happened. `submits` is
                # the honest end for a finished session; for an abandoned one
                # the last event is all there is.
                "duration": self._session_duration(ledger),
            })
        rows.sort(key=lambda row: row["started_at"], reverse=True)
        return {"sessions": rows}

    def _apply_session(self, params: dict[str, Any]) -> dict[str, Any]:
        """One stored session, scored exactly as it was when submitted.

        Rescored from the ledger rather than read from a stored verdict, which
        is the point of storing ledgers at all (§3.6): the bands and weights are
        acknowledged placeholders, and a revised rubric should re-read history
        rather than leave old sessions frozen under rules nobody uses any more.
        """
        session_id = params.get("session_id")
        if not isinstance(session_id, str) or not session_id:
            raise InvalidParamsError("'session_id' must be a non-empty string")
        ledger = next(
            (entry for entry in self.exercise_db.list_apply_sessions()
             if entry.session_id == session_id),
            None,
        )
        if ledger is None:
            raise InvalidParamsError(f"no stored session with id {session_id!r}")
        return self._verdict_payload(ledger)

    def _session_duration(self, ledger: ApplyLedger) -> float:
        """How long the session ran, in seconds.

        Taken from the largest timestamp on the ledger rather than from
        ``submits`` alone, so an abandoned session still reports the time it
        actually took instead of zero.
        """
        stamps = [
            *(q.t for q in ledger.questions),
            *(r.t for r in ledger.runs),
            *ledger.submits,
        ]
        return max(stamps) if stamps else 0.0

    def _apply_problem_or_none(self, problem_id: str) -> ApplyProblem | None:
        """The authored problem, or nothing.

        A stored session may name a problem that has since been renamed or
        removed. History must still list it -- degrading to the raw id is a
        readable row; raising is a Results page that cannot open.
        """
        return next((p for p in self.apply_problems if p.id == problem_id), None)

    def _verdict_payload(self, ledger: ApplyLedger) -> dict[str, Any]:
        """The scored session, in the one shape the Results page reads.

        Shared by ``apply_submit`` and ``apply_session`` on purpose. Built
        inline in submit, it was unreachable for stored history without being
        copied -- and two copies of a payload this wide drift silently, with the
        older screen quietly missing whatever the newer one gained.
        """
        verdict = build_verdict(ledger)
        return {
            "session_id": ledger.session_id,
            "composite": verdict.composite,
            "band": verdict.band,
            "provisional": verdict.provisional,
            "undefined_axes": list(verdict.undefined_axes),
            # The reasons behind the band. Every one of these was computed and
            # discarded, so a learner saw "Below bar" with no way to tell which
            # axis produced it.
            "axes": dict(verdict.axes),
            # Why each axis scored what it did. A bare 0.00 is indistinguishable
            # from a bug, and "not scored" reads as something broken rather than
            # as an axis the session gave nothing to measure.
            "axis_notes": axis_notes(ledger, verdict),
            # Which problem this was. The page named a band and never the thing
            # it was a band for.
            "problem_id": ledger.problem_id,
            # C19's full disclosure. What was hidden, what was found, and what
            # was missed -- the part that makes a finished session teach
            # anything. Assembled here because the ledger stores which
            # constraints existed and the authored problem stores what they say.
            "disclosure": [
                {
                    "key": entry.key,
                    "reveal": entry.reveal,
                    "critical": entry.critical,
                    "found": entry.found,
                }
                for entry in disclosure(ledger, self._reveal_text(ledger.problem_id))
            ],
            # What actually happened, in order. Ordering is the readable part:
            # asking before writing code and asking after four failed runs are
            # opposite conduct with identical totals.
            "timeline": [
                {
                    "t": event.t,
                    "kind": event.kind,
                    "text": event.text,
                    "matched": event.matched,
                    "detail": event.detail,
                    "passed": event.passed,
                    "total": event.total,
                    "blocked": event.blocked,
                }
                for event in timeline(ledger)
            ],
        }

    def _apply_trend(self, params: dict[str, Any]) -> dict[str, Any]:
        points = trend_points(self.exercise_db.list_apply_sessions())
        return {
            "points": [
                {
                    "session_id": p.session_id,
                    "problem_id": p.problem_id,
                    "started_at": p.started_at,
                    "composite": p.composite,
                    "band": p.band,
                    "is_repeat": p.is_repeat,
                }
                for p in points
            ]
        }

    def _record_question(self, params: dict[str, Any], verdict: Any) -> None:
        """Keep what the judge decided, against the session that asked.

        ``matched`` is normalised to the literal ``red_herring`` rather than the
        herring's own name. That token is what ``_decisiveness`` excludes when
        counting landed questions (§4 G6) — and ``Question`` has no
        ``is_red_herring`` field, so a herring stored under its own name is
        indistinguishable from a real hit forever after. Normalising here or not
        at all.
        """
        session_id = params.get("session_id")
        if not isinstance(session_id, str) or not session_id:
            return

        matched = "red_herring" if verdict.is_red_herring else verdict.matched
        self._apply_questions.setdefault(session_id, []).append(
            Question(
                t=float(params.get("t", 0.0)),
                matched=matched,
                specificity=verdict.specificity,
                text=str(params.get("question", "")),
                # Which judge, and what it was shown. Without these a stored
                # session cannot be re-judged or audited: the keyword and model
                # judges reach opposite verdicts on the same question.
                judge=getattr(verdict, "judge", ""),
                judge_prompt=getattr(verdict, "prompt", ""),
                # Free or spent. Both store matched=None when nothing landed,
                # so without this a question the interviewer ANSWERED is
                # indistinguishable from one that missed.
                kind=getattr(verdict, "kind", ""),
            )
        )
        self._persist_partial(session_id, params.get("problem_id"))

    def _record_run(
        self, params: dict[str, Any], results: tuple[dict[str, Any], ...]
    ) -> None:
        """Keep what a run did, against the session that ran it.

        The sha is over the submitted source and is computed here. A client that
        supplies its own can hold it steady while editing (never escalating) or
        churn it while idle (escalating for free), which empties the rule §4
        relies on.

        The source itself is kept too, and for a different reason: a sha proves
        two runs were identical and answers nothing about *what* changed
        between them, which is the only question A5's ``cause_addressed``
        classifier asks. Recorded ahead of that classifier because a session
        stored without its sources can never be rescored on that axis — a rubric
        can be revised against stored history, an uncaptured field cannot.
        """
        session_id = params.get("session_id")
        if not isinstance(session_id, str) or not session_id:
            return

        source = str(params.get("source", ""))
        digest = hashlib.sha256(source.encode("utf-8")).hexdigest()
        self._apply_runs.setdefault(session_id, []).append(
            Run(
                t=float(params.get("t", 0.0)),
                source_sha=digest,
                results=results,
                source=source,
            )
        )
        self._persist_partial(session_id, params.get("problem_id"))

    def _record_exchange(self, params: dict[str, Any], answer: str) -> None:
        """Keep one turn of the conversation, whatever the judge decided.

        Recorded for every ask, including the two branches that reveal nothing.
        ``Reveal`` exists only when a constraint was surfaced, so without this a
        deflected question has its answer stored nowhere — and a session full of
        deflections is the one a reviewer most needs to read.

        The answer is the text this server just produced, not a value the client
        supplied: a transcript a client can rewrite is not evidence.
        """
        session_id = params.get("session_id")
        if not isinstance(session_id, str) or not session_id:
            return

        self._apply_exchanges.setdefault(session_id, []).append(
            Exchange(
                t=float(params.get("t", 0.0)),
                question=str(params.get("question", "")),
                answer=answer,
            )
        )
        self._persist_partial(session_id, params.get("problem_id"))

    def _record_reveal(self, params: dict[str, Any], entry: Any) -> None:
        """Keep what an ask surfaced, against the session it was surfaced to.

        The reveal text is stored, reversing an earlier decision that left it
        empty on the grounds that nothing scored it. Nothing does — and a
        reviewer reading the session afterwards needs to see what the learner
        was actually told before it can say they failed to act on it.

        This does not weaken the withholding. What is withheld is what crosses
        to the *app mid-session*; the ledger is server-side and is never sent
        back. The constraint was already disclosed to this learner at the moment
        this record is written — that is what a reveal is.
        """
        session_id = params.get("session_id")
        if not isinstance(session_id, str) or not session_id:
            return

        self._apply_reveals.setdefault(session_id, []).append(
            Reveal(
                t=float(params.get("t", 0.0)),
                text=entry.reveal,
                keys=(entry.key,),
            )
        )
        self._persist_partial(session_id, params.get("problem_id"))

    def _persist_partial(self, session_id: str, problem_id: Any) -> None:
        """Write the session as it stands, so an interruption does not erase it.

        `record_apply_session` is INSERT OR REPLACE keyed on session_id and was
        designed for exactly this — its docstring says a ledger "grows through
        the session as the learner asks, edits and runs". Writing only at submit
        is why a session interrupted before its first successful run left no
        trace at all.

        What is written is **not scorable**: `submits` stays empty until the
        submit handler stamps it, and `trend_points` skips a ledger with no
        submit. A partial is a record of what happened, not a result.
        """
        if not isinstance(problem_id, str):
            return
        problem = next(
            (p for p in self.apply_problems if p.id == problem_id), None
        )
        if problem is None:
            return

        self.exercise_db.record_apply_session(
            self._authoritative(
                ApplyLedger(
                    problem_id=problem_id,
                    session_id=session_id,
                    started_at=datetime.now(UTC).isoformat(),
                )
            )
        )

    def _authoritative(self, ledger: Any) -> Any:
        """Replace the client-authored parts of a ledger with the server's own.

        Two streams the app is structurally unable to author. ``withheld`` never
        crosses the wire, and ``question.matched`` *is* a withheld key — so
        whatever the client sent for either is redundant at best and forged at
        worst. The server owns both, and overwriting unconditionally is what
        makes that true; filling only when the client sent nothing would leave a
        forged set fully effective.

        The problem must resolve. A ledger stored against a problem that cannot
        be looked up can never be rescored, which is the silent-loss failure
        this whole area exists to stop.
        """
        problem = self._require_apply_problem(ledger.problem_id)
        return dataclasses.replace(
            ledger,
            withheld=tuple(
                Withheld(key=w.key, critical=w.critical, asserts=tuple(w.asserts))
                for w in problem.withheld
            ),
            questions=tuple(self._apply_questions.get(ledger.session_id, ())),
            reveals=tuple(self._apply_reveals.get(ledger.session_id, ())),
            exchanges=tuple(self._apply_exchanges.get(ledger.session_id, ())),
            runs=tuple(self._apply_runs.get(ledger.session_id, ())),
        )

    def _apply_symbol(self, problem: Any) -> str:
        """The symbol this problem is written and graded against.

        One method, read by both the verb that states the name and the verb
        that binds it. The name lives in the atom's ``name_pool``, not in the
        problem file, so the problem cannot derive it alone.
        """
        atom = self._require_atom(problem.atom_id)
        return symbol_name_for(problem, list(atom.name_pool))

    def _reveal_text(self, problem_id: str) -> dict[str, str]:
        """key -> the sentence that constraint would have revealed.

        Read from the authored problem rather than the ledger: the ledger stores
        which constraints a session had and never what they say, so that the two
        cannot drift apart. Returns empty for a problem that no longer exists,
        which keeps a stored session readable after its problem is retired.
        """
        for problem in self.apply_problems:
            if problem.id == problem_id:
                return {item.key: item.reveal for item in problem.withheld}
        return {}

    def _judge_context(self, params: dict[str, Any], problem: Any) -> JudgeContext:
        """Everything about this session the judge may see.

        All of it is already on the learner's screen. The judge was blind to it
        purely because ``classify`` took only a question and a constraint list,
        and that blindness is what made it match a prompt-answerable question to
        the nearest hidden key.

        The asserts are pointedly NOT here. The signature is public -- it is the
        first line of the prompt -- but an assert IS the constraint the learner
        is meant to discover, so the fourth boundary holds.
        """
        symbol = self._apply_symbol(problem)
        signature = ""
        atom = self._require_atom(problem.atom_id)
        template = (getattr(atom, "run_spec", None) or {}).get("signature", "")
        if template:
            signature = template.replace("{name}", symbol)

        session_id = params.get("session_id")
        history: tuple[tuple[str, str], ...] = ()
        if isinstance(session_id, str) and session_id:
            history = tuple(
                (exchange.question, exchange.answer)
                for exchange in self._apply_exchanges.get(session_id, ())
            )

        return JudgeContext(
            prompt=prompt_with_symbol(problem, symbol),
            signature=signature,
            history=history,
            # Sent by the app on every ask so a vague question can be read
            # against what is actually on the editor. Absent for a client that
            # does not send it, which degrades to the old blindness rather than
            # failing.
            source=str(params.get("source", "")),
            # Derived from the checks, never quoting them. See `_input_domain`.
            input_domain=self._input_domain(atom, signature, problem),
        )

    @staticmethod
    def _input_domain(atom: Any, signature: str, problem: Any = None) -> str:
        """What the checks actually pass, described — never quoted.

        The fourth boundary says asserts never cross, and it holds: an assert is
        the withheld constraint itself. But "can t be zero?" is not a question
        about a constraint, it is a question about the calling convention, and a
        real interviewer answers it without hesitation because they wrote the
        checks. The judge held that answer and was told only that asserts are
        secret, so it said "That is not something I can tell you" to a fair
        question whose answer it demonstrably had.

        So this summarises the ARGUMENT DOMAIN and nothing else. Ranges and
        types of what goes in; never a literal call, never an expected result,
        never how many checks exist. A learner who read every word of this
        still cannot name a single constraint -- ``shrink_until_valid`` and
        ``count_every_subarray`` are facts about the ALGORITHM, and no
        description of the inputs implies either.
        """
        asserts = (getattr(atom, "run_spec", None) or {}).get("asserts", [])
        if not asserts:
            return ""

        names = re.findall(r"\(([^)]*)\)", signature)
        # `"".split(",")` is `[""]`, not `[]`, so a zero-argument signature
        # produced one nameless parameter and described it using another
        # call's data. Empty names are dropped before the emptiness check.
        parameters = [
            n.strip() for n in (names[0].split(",") if names else []) if n.strip()
        ]
        if not parameters:
            return ""

        # Only the argument tuple of each call, discarding everything at or
        # after the comparison -- the expected value is a result, not an input.
        calls: list[str] = []
        for line in asserts:
            head = line.split("==")[0]
            inner = re.search(r"\((.*)\)\s*$", head.strip())
            if inner:
                calls.append(inner.group(1))
        if not calls:
            return ""

        # A fact that is somebody's withheld constraint is not a calling
        # convention, and must not be described here whatever it is.
        withheld = frozenset(
            entry.key for entry in (getattr(problem, "withheld", ()) or ())
        )

        described: list[str] = []
        for index, parameter in enumerate(parameters):
            values = [v for call in calls if (v := _nth_argument(call, index))]
            summary = _describe_domain(values, withheld)
            if summary:
                described.append(f"{parameter}: {summary}")
        return "\n".join(described)

    def _require_apply_problem(self, problem_id: Any) -> Any:
        for problem in self.apply_problems:
            if problem.id == problem_id:
                return problem
        raise InvalidParamsError(f"unknown APPLY problem: {problem_id!r}")

    def _ladder(self, params: dict[str, Any]) -> dict[str, Any]:
        now = _require_datetime(params, "now")
        rows = self.ladder.build(now)
        return {
            "rows": [
                {
                    "atom_id": r.atom_id,
                    "ladder_order": r.ladder_order,
                    "rule": r.rule,
                    "concept": r.concept,
                    "tier": r.tier,
                    "difficulty": r.difficulty,
                    "state": r.state,
                    "days_until_due": r.days_until_due,
                    "concept_key": r.concept_key,
                    "concept_title": r.concept_title,
                    "briefing_seen": r.briefing_seen,
                }
                for r in rows
            ]
        }

    def _review(self, params: dict[str, Any]) -> dict[str, Any]:
        atom = self._require_atom(_require_int(params, "atom_id"))
        grade = Grade(_require_int(params, "grade"))
        review_datetime = _require_datetime(params, "review_datetime")

        state = self.exercise_db.get_memory_state(atom.id)
        result = self.scheduler.review(state, grade, review_datetime=review_datetime)
        self.exercise_db.save_memory_state(result.memory_state)
        return {
            "next_interval_days": result.next_interval_days,
            "is_lapse": result.is_lapse,
            "stability": result.memory_state.stability,
            "difficulty": result.memory_state.difficulty,
            "last_review": result.memory_state.last_review,
            "due": result.memory_state.due,
        }

    def _reset_atom(self, params: dict[str, Any]) -> dict[str, Any]:
        """Clear an atom's FSRS state back to never-reviewed, logging the reset.
        Lets the learner undo a penalty accrued from a since-fixed grader bug so
        the atom climbs cleanly again. Attempts are kept; the reset is recorded
        in ``reset_events`` so history stays honest."""
        atom = self._require_atom(_require_int(params, "atom_id"))
        now = _require_datetime(params, "now")
        self.exercise_db.reset_memory_state(atom.id, ts=now.isoformat())
        return {"atom_id": atom.id, "reset": True}

    def _undo_last_attempt(self, params: dict[str, Any]) -> dict[str, Any]:
        """Remove an atom's newest attempt and the review it caused.

        For a slip (a misspelt name, a missing colon) that would otherwise lapse
        an atom the learner knows. See ``undo.py`` for why the schedule is
        rebuilt by replay rather than by deleting the attempt alone.
        """
        atom = self._require_atom(_require_int(params, "atom_id"))
        now = _require_datetime(params, "now")
        # Default True so a bare call does what its name says; the app sends
        # False first to show the learner what would change.
        apply = params.get("apply", True)
        if not isinstance(apply, bool):
            raise InvalidParamsError("'apply' must be true or false")
        return undo_last_attempt(self.exercise_db, self.scheduler, atom.id, now=now, apply=apply)

    def _reset_briefing(self, params: dict[str, Any]) -> dict[str, Any]:
        """Re-arm a concept's entry briefing so it is shown again.

        The briefing fires once ever, which is right while its content is
        fixed and wrong the moment the content is rewritten: the learner who
        already burnt the trigger can never see the better version. Deleting
        the event is the whole mechanism — the next time the scheduler serves
        any atom of this concept, the screen fires as if for the first time.

        Unlike ``reset_atom`` this touches no FSRS state, so it costs the
        learner no progress.
        """
        concept_key = _require_concept_key(params)
        known = {
            concept.key
            for concept in load_concepts(self.exercise_db.curriculum.concepts_path())
        }
        if concept_key not in known:
            raise ValueError(f"no such concept: {concept_key}")
        cleared = self.concept_store.forget(concept_key, ENTRY)
        return {"concept_key": concept_key, "rearmed": cleared}

    def _record_attempt(self, params: dict[str, Any]) -> dict[str, Any]:
        """Grade the typed source and persist the full attempt (source, bindings,
        structured verdict, timing) to the durable attempts table. This is the
        visibility foundation: after this, every attempt is inspectable —
        including exactly which bad character failed it."""
        atom = self._require_atom(_require_int(params, "atom_id"))
        source = params.get("source", "")
        bindings = params.get("bindings", {})
        if not isinstance(bindings, dict):
            raise InvalidParamsError("'bindings' must be a JSON object")
        result = self.grader.grade(
            GradeRequest(atom=atom, source=source, bindings=bindings)
        )
        verdict = _grade_result_dict(result)
        timing = params.get("timing", {})
        self.exercise_db.record_attempt({
            "attempt_id": params.get("attempt_id") or f"{atom.id}-{params.get('ts','')}",
            "atom_id": atom.id,
            "ts": params.get("ts", ""),
            "final_source": source,
            "bindings": bindings,
            "grade_verdict": verdict,
            "passed": result.passed,
            "wpm": _plausible_wpm(timing.get("wpm")),
            "corrections": timing.get("corrections"),
            "pauses": timing.get("pauses"),
            "seconds": timing.get("seconds"),
        })
        return verdict

    def _require_atom(self, atom_id: int):
        atom = self.exercise_db.get_atom(atom_id)
        if atom is None:
            raise UnknownAtomError(f"no atom with id {atom_id}")
        return atom

    # ----------------------------------------------------------------- RECALL

    def _require_card(self, card_key: Any) -> RecallCard:
        """The authored card behind a ``card_key``, or a typed error.

        One lookup for three handlers: a card resolved differently by each is a
        card that can be revealed under one method and missing under another.
        """
        if not isinstance(card_key, str) or not card_key:
            raise InvalidParamsError("'card_key' is required and must be a non-empty string")
        card = self._recall_cards.get(card_key)
        if card is None:
            raise InvalidParamsError(f"no card with key {card_key!r}")
        return card

    def _recall_states(self) -> dict[str, dict[str, Any]]:
        """Every stored card state in one read, keyed for selection.

        One query rather than one per card: the decks hold 133 cards today and
        a per-card round trip on the screen that opens every session is the
        same N+1 ``_apply_problems`` already had to undo.
        """
        return {state["card_key"]: state for state in self.exercise_db.list_card_memory_states()}

    def _recall_decks_method(self, params: dict[str, Any]) -> dict[str, Any]:
        """Each deck with its card count, due count, and coverage by tag.

        Tag counts are what show a subject studied unevenly — the reason the
        picker exists at all rather than a single "start reviewing" button. They
        sum to more than the card count, because a card may carry several tags.
        """
        states = self._recall_states()
        now = self.clock()
        rows = []
        for deck in self.recall_decks:
            # The same twin gate `recall_next` applies, so "N due" never
            # promises a reading twin the queue would hold back. `cards` stays
            # the whole deck: it counts material, not work.
            servable = [card for card in deck.cards if self._twin_ready(card, now)]
            due = due_cards(servable, states, now=now)
            tags: dict[str, int] = {}
            for card in deck.cards:
                for tag in card.tags:
                    tags[tag] = tags.get(tag, 0) + 1
            # How much of each tag is OWED, which is the actionable half. The
            # card count says how much material exists; a tag with twenty cards
            # and nothing due needs no attention today, while one with five all
            # due is where the next ten minutes should go. Seeded from `tags` so
            # a tag with nothing outstanding reports 0 rather than going missing
            # — an absent key and a zero would render identically as "no work"
            # while meaning different things to anything that iterates.
            tag_due = dict.fromkeys(tags, 0)
            for card in due:
                for tag in card.tags:
                    tag_due[tag] = tag_due.get(tag, 0) + 1
            rows.append(
                {
                    "deck": deck.deck,
                    "title": deck.title,
                    "cards": len(deck.cards),
                    "due": len(due),
                    "tags": tags,
                    "tag_due": tag_due,
                    "sources": list(deck.sources),
                }
            )
        return {"decks": rows}

    def _recall_next(self, params: dict[str, Any]) -> dict[str, Any]:
        """The next card to review, withholding everything that answers it.

        An empty queue returns ``card: None`` rather than raising. "You are
        caught up" and "the deck is broken" are different facts, and an error
        would render them identically on the app side.
        """
        deck_name = params.get("deck")
        tag = params.get("tag")
        cards = [
            card
            for deck in self.recall_decks
            if deck_name in (None, deck.deck)
            for card in deck.cards
        ]
        if tag is not None:
            if not isinstance(tag, str) or not tag:
                raise InvalidParamsError("'tag' must be a non-empty string")
            # A tag none of THIS sidecar's cards carries is an empty queue, not
            # an error: RECALL is shared (spec §5.1, C2), so the app asks every
            # language for a tag that usually lives in only one of them.
            cards = [card for card in cards if tag in card.tags]
        now = self.clock()
        cards = [card for card in cards if self._twin_ready(card, now)]
        states = self._recall_states()
        queue = ranked_due(cards, states, now=now)
        if not queue:
            return {"card": None, "remaining": 0, "due": None, "retrievability": None}
        retrievability, head = queue[0]
        # Additive (PROTOCOL_VERSION stays 1). `retrievability` is the first key
        # of `ranked_due`'s order, so the app can merge several sidecars' heads
        # in exactly this order; `due` is null for a card never scheduled.
        return {
            "card": card_question(head),
            "remaining": len(queue),
            "due": (states.get(head.card_key) or {}).get("due"),
            "retrievability": retrievability,
        }

    def _twin_ready(self, card: RecallCard, now: datetime) -> bool:
        """Whether a card may be served: always, unless it is a reading twin.

        A twin (``twin_of: <atom rule>``) waits until its atom in this
        language's DB has passed once and was last attempted before today
        (spec §6 step 4). A rule naming no atom has never passed.
        """
        if card.twin_of is None:
            return True
        atom_id = self._atom_ids_by_rule().get(card.twin_of)
        if atom_id is None:
            return False
        attempts = [
            (row["ts"], row["passed"]) for row in self.exercise_db.list_attempts(atom_id)
        ]
        return twin_is_ready(attempts, now)

    def _atom_ids_by_rule(self) -> dict[str, int]:
        return {atom.rule: atom.id for atom in self.exercise_db.list_atoms()}

    def _recall_reveal(self, params: dict[str, Any]) -> dict[str, Any]:
        """The half ``recall_next`` withheld, once the learner has committed.

        A three-way card (E11) adds ``results``, what each program printed,
        and, given the learner's ``typed`` answers, ``field_correct``: the
        verdicts are the sidecar's, so the app never compares text itself.
        """
        card = self._require_card(params.get("card_key"))
        reveal = card_reveal(card)
        if card.shape != three_way.SHAPE:
            _refuse_typed(params, card)
            return reveal
        printed = self._three_way_printed(card)
        reveal["results"] = printed
        if params.get("typed") is not None:
            reveal["field_correct"] = _graded_fields(params["typed"], printed)
        return reveal

    def _three_way_printed(self, card: RecallCard) -> dict[str, str]:
        """What the card's programs print, run once per card (E11)."""
        printed = self._three_way_results.get(card.card_key)
        if printed is None:
            try:
                printed = three_way.results(dict(card.runs))
            except three_way.BrokenCard as error:
                raise InvalidParamsError(f"{card.card_key} is broken: {error}") from None
            except RuntimeUnavailable as error:
                raise InvalidParamsError(
                    f"{card.card_key} cannot be checked: the Hack runtime is unavailable: {error}"
                ) from None
            self._three_way_results[card.card_key] = printed
        return printed

    def _recall_review(self, params: dict[str, Any]) -> dict[str, Any]:
        """Grade a card, schedule it, and log that the review happened.

        Both tables are written because they answer different questions. The
        state row is the scheduler's working set, overwritten each time; the
        review is an append-only event, and the interval between two of them is
        the only thing FSRS learns from (``exercise_db.py:537-560``).
        """
        card = self._require_card(params.get("card_key"))
        grade_value = _require_int(params, "grade")
        try:
            grade = Grade(grade_value)
        except ValueError:
            raise InvalidParamsError(f"'grade' must be 1-4, got {grade_value}") from None
        reviewed_at = (
            _require_datetime(params, "review_datetime")
            if "review_datetime" in params
            else datetime.now(UTC)
        )
        # Validated BEFORE anything is written. This is a client-supplied number
        # landing in a REAL column, and the sibling boundary learned the same
        # lesson the hard way — `_plausible_wpm` (:1834) exists because an
        # unchecked client value poisoned a durable stat. Rejecting here also
        # keeps the two writes below from splitting: a value that fails at the
        # second one would leave the schedule advanced with no review logged.
        seconds = _optional_seconds(params)
        chosen = _optional_chosen(params, card)
        # Decided here, never by the client: the app shows the options shuffled
        # and is never sent the correct index, so it could not know.
        correct = None if chosen is None else chosen == card.answer
        chosen_text = None if chosen is None else card.options[chosen]
        # A three-way card (E11) is right only when all three typed results are.
        field_correct = None
        if card.shape == three_way.SHAPE and params.get("typed") is not None:
            field_correct = _graded_fields(params["typed"], self._three_way_printed(card))
            correct = all(field_correct.values())
            chosen_text = three_way.as_text(params["typed"])
        else:
            _refuse_typed(params, card)

        review_id = f"{card.card_key}@{reviewed_at.isoformat()}"
        # A retry of the same review is not a second review. The log's key
        # already collapses them, but FSRS is not idempotent — replaying a grade
        # advances `due` again (measured: +10min then +2 days) and the two
        # tables then disagree about how many times the learner answered. So the
        # log decides, and a replay returns the schedule already stored.
        logged = self.exercise_db.list_card_reviews(card.card_key)
        if any(row["review_id"] == review_id for row in logged):
            stored = self.exercise_db.card_memory_state(card.card_key) or {}
            return {
                "card_key": card.card_key,
                "next_interval_days": 0,
                "is_lapse": False,
                "stability": stored.get("stability"),
                "difficulty": stored.get("difficulty"),
                "due": stored.get("due"),
                "replayed": True,
            }

        stored = self.exercise_db.card_memory_state(card.card_key) or {}
        result = self.scheduler.review(
            memory_state_for(stored), grade, review_datetime=reviewed_at
        )
        # The log is written FIRST, and it is what the replay guard above reads.
        # Writing the schedule first left a window where a failure here
        # committed the advanced `due` with no review recorded — the client then
        # retried and advanced it again. The log is the durable history; the
        # state is derived from it, so the derived value is the one that may lag.
        self.exercise_db.record_card_review(
            {
                # Derived from the card and the instant, like ``attempt_id``
                # (:1628), rather than random — so a retried request resolves to
                # the same row instead of a second one.
                "review_id": review_id,
                "card_key": card.card_key,
                "ts": reviewed_at.isoformat(),
                "grade": int(grade),
                "seconds": seconds,
                "chosen_option": chosen_text,
                "correct": correct,
            }
        )
        self.exercise_db.upsert_card_memory_state(
            state_row_for(card.card_key, result.memory_state)
        )
        return {
            "card_key": card.card_key,
            "next_interval_days": result.next_interval_days,
            "is_lapse": result.is_lapse,
            "stability": result.memory_state.stability,
            "difficulty": result.memory_state.difficulty,
            "due": result.memory_state.due,
            "correct": correct,
            **({} if field_correct is None else {"field_correct": field_correct}),
        }

    def _recall_history(self, params: dict[str, Any]) -> dict[str, Any]:
        """Every option the learner clicked, newest first, and accuracy per deck.

        Only reviews with a choice count. A card answered by self-rating alone
        was never right or wrong, and counting it either way would make the
        accuracy mean something it does not.
        """
        answers = []
        answered: dict[str, int] = {deck.deck: 0 for deck in self.recall_decks}
        correct: dict[str, int] = dict.fromkeys(answered, 0)
        for row in self.exercise_db.list_card_reviews():
            if row["correct"] is None:
                continue
            card = self._recall_cards.get(row["card_key"])
            deck = card.deck if card else row["card_key"].split("/", 1)[0]
            answered[deck] = answered.get(deck, 0) + 1
            correct[deck] = correct.get(deck, 0) + int(row["correct"])
            answers.append(
                {
                    "card_key": row["card_key"],
                    "deck": deck,
                    # A card removed from its deck still has history; it is
                    # shown by key rather than dropped.
                    "front": card.front if card else row["card_key"],
                    "chosen": row["chosen_option"],
                    "right": (
                        card.options[card.answer]
                        if card and card.answer is not None
                        else None
                    ),
                    "correct": bool(row["correct"]),
                    "ts": row["ts"],
                }
            )
        return {
            "answers": answers,
            "decks": [
                {"deck": deck, "answered": answered[deck], "correct": correct[deck]}
                for deck in answered
            ],
        }

    # ------------------------------------------------------------- exercises

    def _exercises(self, params: dict[str, Any]) -> dict[str, Any]:
        """Every authored exercise, for the picker."""
        return {"exercises": [exercise.as_dict() for exercise in self.exercises]}

    def _exercise_open(self, params: dict[str, Any]) -> dict[str, Any]:
        """Prepare an exercise's workspace and return where it landed.

        The app opens the returned ``workspace`` as an ordinary project folder,
        so everything the Projects workspace already does -- tree, editor, run,
        pytest -- works without knowing an exercise exists.
        """
        exercise_id = params.get("exercise_id")
        if not isinstance(exercise_id, str) or not exercise_id:
            raise InvalidParamsError("exercise_id is required")
        found = next((e for e in self.exercises if e.id == exercise_id), None)
        if found is None:
            raise InvalidParamsError(f"no exercise with id {exercise_id!r}")

        workspace = prepare(found, self.workspaces_root, reset=bool(params.get("reset")))
        return {
            "exercise": found.as_dict(),
            "workspace": str(workspace),
            "instructions": str(workspace / found.instructions),
            "entry": str(workspace / found.entry),
        }

    @staticmethod
    def _ok(request_id: Any, result: dict[str, Any]) -> dict[str, Any]:
        return {"id": request_id, "ok": True, "result": result}

    @staticmethod
    def _error(request_id: Any, error_type: str, message: str) -> dict[str, Any]:
        return {
            "id": request_id,
            "ok": False,
            "error": {"type": error_type, "message": message},
        }

    _METHODS: dict[str, Callable[[Server, dict[str, Any]], dict[str, Any]]] = {
        "next_atom": _next_atom,
        "grade": _grade,
        "review": _review,
        "reset_atom": _reset_atom,
        "undo_last_attempt": _undo_last_attempt,
        "reset_briefing": _reset_briefing,
        "record_attempt": _record_attempt,
        "constellation": _constellation,
        "stats": _stats,
        "lifetime": _lifetime,
        "stability": _stability,
        "concept_state": _concept_state,
        "atom_stats": _atom_stats,
        "atom_complexity": _atom_complexity,
        "ladder": _ladder,
        "psl_next_target": _psl_next_target,
        "psl_record_drill": _psl_record_drill,
        "psl_symbol_stats": _psl_symbol_stats,
        "psl_progress": _psl_progress,
        "apply_problems": _apply_problems,
        "apply_problem": _apply_problem,
        "apply_ask": _apply_ask,
        "apply_run": _apply_run,
        "apply_scratch": _apply_scratch,
        "apply_submit": _apply_submit,
        "apply_sessions": _apply_sessions,
        "apply_session": _apply_session,
        "apply_trend": _apply_trend,
        "recall_decks": _recall_decks_method,
        "recall_next": _recall_next,
        "recall_reveal": _recall_reveal,
        "recall_review": _recall_review,
        "recall_history": _recall_history,
        "exercises": _exercises,
        "exercise_open": _exercise_open,
    }


def _require_concept_key(params: dict[str, Any]) -> str:
    value = params.get("concept_key")
    if not isinstance(value, str) or not value:
        raise ValueError("concept_key must be a non-empty string")
    return value


def _require_int(params: dict[str, Any], key: str) -> int:
    value = params.get(key)
    if not isinstance(value, int) or isinstance(value, bool):
        raise InvalidParamsError(f"'{key}' is required and must be an integer")
    return value


def _plausible_wpm(value: Any) -> float | None:
    """Drop a client-reported WPM that no hand could produce.

    ``wpm`` is computed in the app and trusted here, so a divide-by-near-zero on
    a pasted attempt used to land in ``attempts`` and win MAX(wpm) forever — the
    all-time header read 6363772. The sustained world record is ~220 WPM; beyond
    MAX_PLAUSIBLE_WPM the number is an artifact, and an unrated attempt (None) is
    the honest record. The app-side guard is the real fix; this is the backstop
    that keeps one bad client from poisoning a durable stat again.
    """
    if not isinstance(value, (int, float)) or isinstance(value, bool):
        return None
    return float(value) if 0 <= value <= MAX_PLAUSIBLE_WPM else None


def _grade_result_dict(result: Any) -> dict[str, Any]:
    """Serialize a GradeResult (with its structured verdict) for the wire.

    Back-compat: ``passed``/``reason`` stay; ``parse_error`` and ``shape_matched``
    are added so a failure is fully inspectable (which character, which line,
    whether the shape matched) instead of a flat string.
    """
    payload: dict[str, Any] = {"passed": result.passed, "reason": result.reason}
    if result.shape_matched is not None:
        payload["shape_matched"] = result.shape_matched
    if result.assert_results is not None:
        # APPLY's per-assert results: a position and a verdict, never a reason.
        # The assert source IS the constraint the learner is meant to discover
        # by asking, so this boundary withholds it exactly as the sandbox and
        # the grader already do.
        payload["results"] = [
            {"ordinal": entry.ordinal, "passed": entry.passed}
            for entry in result.assert_results
        ]
    if result.parse_error is not None:
        e = result.parse_error
        payload["parse_error"] = {
            "kind": e.kind, "msg": e.msg,
            "lineno": e.lineno, "offset": e.offset, "text": e.text,
            # Precomputed so every client renders the same caret instead of
            # re-deriving the indent-vs-offset arithmetic and disagreeing.
            "caret_view": e.caret_view(),
        }
    return payload


def _graded_fields(typed: Any, printed: dict[str, str]) -> dict[str, bool]:
    """Each typed three-way field's verdict (E11), or a typed error."""
    try:
        return three_way.grade(typed, printed)
    except ValueError as error:
        raise InvalidParamsError(f"'typed': {error}") from None


def _refuse_typed(params: dict[str, Any], card: RecallCard) -> None:
    """Typed answers belong to a three-way card only."""
    if params.get("typed") is not None:
        raise InvalidParamsError(f"'typed' is for three-way cards; {card.card_key} is a {card.shape} card")


def _optional_chosen(params: dict[str, Any], card: RecallCard) -> int | None:
    """The option the learner clicked, as an index into the AUTHORED order.

    Absent is legitimate: a card with no options, or "show answer" without a
    guess. A value that names no option is rejected before anything is written,
    for the same reason ``_optional_seconds`` rejects a bad duration.
    """
    value = params.get("chosen")
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int):
        raise InvalidParamsError("'chosen' must be an integer")
    if not 0 <= value < len(card.options):
        raise InvalidParamsError(
            f"'chosen' is {value}, but {card.card_key} has {len(card.options)} options"
        )
    return value


def _optional_seconds(params: dict[str, Any]) -> float | None:
    """How long the learner spent, if the client said — validated, not trusted.

    Absent is legitimate: a review is still a review when nothing timed it, and
    the column is nullable. What is not legitimate is passing the value through
    unchecked, because SQLite will happily store ``'abc'`` in a REAL column and
    a dict raises only once it reaches the driver, mid-write. ``_plausible_wpm``
    (:1834) guards the sibling boundary for the same reason after a client
    number poisoned a durable stat.

    Bools are rejected explicitly: ``isinstance(True, int)`` is true in Python,
    so ``True`` would otherwise be stored as one second.
    """
    value = params.get("seconds")
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise InvalidParamsError("'seconds' must be a number")
    if value < 0:
        raise InvalidParamsError("'seconds' must not be negative")
    return float(value)


def _require_datetime(params: dict[str, Any], key: str) -> datetime:
    value = params.get(key)
    if not isinstance(value, str):
        raise InvalidParamsError(f"'{key}' is required and must be an ISO-8601 string")
    # Normalize to timezone-AWARE UTC via the shared parser, so this boundary and
    # the builders (constellation, lifetime) agree on how a stored timestamp
    # becomes a datetime. py-fsrs and every due-comparison downstream need aware
    # UTC; a naive value is assumed UTC, an aware one converted.
    try:
        return to_aware_utc(value)
    except ValueError as error:
        raise InvalidParamsError(f"'{key}' is not a valid ISO-8601 datetime: {error}")


def serve(
    exercise_db: ExerciseDB,
    stdin: TextIO | None = None,
    stdout: TextIO | None = None,
    stderr: TextIO | None = None,
    plugin: LanguagePlugin | None = None,
) -> int:
    """Run the read/dispatch/write loop until stdin closes; return an exit code.

    Emits the readiness handshake first, then processes one request per line.
    A line that is not valid JSON is answered with a ``parse_error`` (id null)
    rather than aborting the loop. stdin EOF — including the parent dying and
    closing the pipe — ends the loop with exit code 0.
    """
    stdin = stdin or sys.stdin
    stdout = stdout or sys.stdout
    stderr = stderr or sys.stderr

    server = Server(exercise_db, plugin=plugin)
    _emit(stdout, ready_message())

    for line in stdin:
        line = line.strip()
        if not line:
            continue
        try:
            request = json.loads(line)
        except json.JSONDecodeError as error:
            _log(stderr, f"parse error: {error}")
            _emit(stdout, {
                "id": None,
                "ok": False,
                "error": {"type": "parse_error", "message": str(error)},
            })
            continue
        response = server.handle(request)
        if response.get("ok") is False:
            _log(stderr, f"request failed: {response['error']}")
        _emit(stdout, response)
    return 0


def _emit(stdout: TextIO, message: dict[str, Any]) -> None:
    stdout.write(json.dumps(message) + "\n")
    stdout.flush()


#: How much printed output crosses back. A loop printing every iteration on a
#: large input produces megabytes; the learner needs the shape of the trace, not
#: all of it, and the app has to render whatever arrives.
MAX_OUTPUT_CHARS = 20_000


def _clip_output(text: str) -> str:
    """Return the output, keeping the END when it is too long.

    The tail rather than the head: a trace that ran away is diagnosed by where
    it got to and what it was doing when it stopped, and the last lines carry
    that. A head-clip would show the same first hundred iterations every time.
    """
    if len(text) <= MAX_OUTPUT_CHARS:
        return text
    kept = text[-MAX_OUTPUT_CHARS:]
    dropped = len(text) - MAX_OUTPUT_CHARS
    return f"... {dropped} earlier characters not shown ...\n{kept}"


def _nth_argument(call: str, index: int) -> str:
    """The nth top-level argument of a call's argument text.

    Split at depth zero so a list argument stays one argument: naive
    ``split(",")`` turns ``[1, 2, 3], 5`` into four values and would describe
    the first parameter using the second's data.
    """
    parts: list[str] = []
    depth = 0
    current = ""
    for character in call:
        if character in "([{":
            depth += 1
        elif character in ")]}":
            depth -= 1
        if character == "," and depth == 0:
            parts.append(current.strip())
            current = ""
            continue
        current += character
    if current.strip():
        parts.append(current.strip())
    return parts[index] if index < len(parts) else ""


def _describe_domain(values: list[str], withheld: frozenset[str] = frozenset()) -> str:
    """One plain sentence about what a parameter actually receives.

    Describes the values, never lists them. "always >= 1" is the calling
    convention; "1, 5, 5, 100" is a transcript of the checks, and a learner
    given the literal inputs could infer how many there are and work backwards.
    """
    if not values:
        return ""

    if all(value.startswith("[") for value in values):
        empties = [value for value in values if value.strip() == "[]"]
        numbers: list[float] = []
        for value in values:
            numbers += [float(n) for n in re.findall(r"-?\d+(?:\.\d+)?", value)]
        if not numbers and not empties:
            return "a list"
        # Sign is described only when it is not itself withheld. On
        # `sw-01-fixed-window-sum` the critical constraint IS
        # `values_may_be_negative`, so "may include negatives" would hand over
        # the whole session. Silence there is not evasion: the learner is meant
        # to ask, and asking is what the constraint rewards.
        parts = ["a list of integers" if all(n == int(n) for n in numbers)
                 else "a list of numbers"]
        if "values_may_be_negative" not in withheld and numbers:
            if min(numbers) > 0:
                parts.append("all positive")
            elif min(numbers) < 0:
                parts.append("may include negatives")
        # Whether the empty list is possible is a REAL withheld constraint on
        # several problems (`empty_input`), so it is never mentioned here --
        # in either direction. Saying "never empty" would rule it out just as
        # surely as saying "may be empty" would give it away.
        return ", ".join(parts)

    numbers = []
    for value in values:
        try:
            numbers.append(float(value))
        except ValueError:
            return ""
    # Same gate on the scalar path: a problem withholding "values may be
    # floats" must not have its type stated here.
    if "values_may_be_floats" in withheld:
        return ""
    if all(n == int(n) for n in numbers):
        kind = "int"
        low = int(min(numbers))
    else:
        kind = "float"
        low = min(numbers)
    if low > 0:
        return f"{kind}, always >= {low} (never zero or negative)"
    return f"{kind}, may be as low as {low}"


def _log(stderr: TextIO, message: str) -> None:
    stderr.write(f"[pyladderd] {message}\n")
    stderr.flush()


def main(argv: list[str] | None = None) -> int:
    """CLI entry point for ``uv run pyladderd``.

    ``--language ID`` picks the language from the registry
    (``curriculum/languages.json``; ``--registry PATH`` names another one), which
    gives the curriculum root, the DB and the plug-in. ``--db PATH`` overrides
    the registry's DB; that is how tests point at a temp DB. With neither flag
    the DB is ``pyladder-exercises.sqlite3`` beside the working directory, as it
    always was: the app launches from ``sidecar/``, which makes it the same file
    as the Python entry's. The DB is migrated (idempotently) before serving so a
    clone runs with zero setup.
    """
    argv = sys.argv[1:] if argv is None else argv
    try:
        language = resolve(_flag(argv, "--language") or "python", _registry_path(argv))
    except RegistryError as error:
        _log(sys.stderr, f"refusing to serve: {error}")
        return EXIT_UNKNOWN_LANGUAGE
    db_path = _parse_db_path(argv, language)
    # A new language's DB lives in a folder git does not keep (only the DB
    # files would be in it, and they are ignored), so a fresh clone lacks it.
    db_path.parent.mkdir(parents=True, exist_ok=True)
    lock = _acquire_db_lock(db_path)
    if lock is None:
        _log(sys.stderr, f"another pyladderd already serves {db_path}; exiting")
        return EXIT_DB_LOCKED
    try:
        exercise_db = ExerciseDB(
            db_path, curriculum=language.curriculum, expected_language=language.id
        )
        try:
            exercise_db.migrate()
        except WrongLanguageDatabase as error:
            exercise_db.close()
            _log(sys.stderr, f"refusing to serve: {error}")
            return EXIT_WRONG_LANGUAGE
        try:
            return serve(exercise_db, plugin=plugins.get(language.plugin))
        finally:
            exercise_db.close()
    finally:
        os.close(lock)


#: Exit codes the parent can tell apart from a crash (1) or a clean EOF (0).
EXIT_DB_LOCKED = 3
EXIT_WRONG_LANGUAGE = 4
EXIT_UNKNOWN_LANGUAGE = 5


def _acquire_db_lock(db_path: Path) -> int | None:
    """Take an exclusive lock on ``<db>.lock`` for the life of the process.

    ``flock`` belongs to the open file, so the kernel drops it when the process
    dies by any means, SIGKILL included: the app's relaunch of a dead child
    finds it free. Returns the descriptor to keep open, or ``None`` when another
    process holds the lock. The lock file is never deleted; unlinking it would
    let two processes lock two different inodes.
    """
    descriptor = os.open(f"{db_path}.lock", os.O_RDWR | os.O_CREAT, 0o644)
    try:
        fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        os.close(descriptor)
        return None
    return descriptor


def _flag(argv: list[str], name: str) -> str | None:
    if name not in argv:
        return None
    index = argv.index(name)
    if index + 1 < len(argv):
        return argv[index + 1]
    raise SystemExit(f"{name} requires an argument")


def _registry_path(argv: list[str]) -> Path | None:
    value = _flag(argv, "--registry")
    return None if value is None else Path(value)


def _parse_db_path(argv: list[str], language: Language | None = None) -> Path:
    """``--db`` wins; then the registry's DB once a language or registry is named.

    With no flag at all the answer stays the cwd-relative name the app has
    always launched with (the paths golden pins it).
    """
    database = _flag(argv, "--db")
    if database is not None:
        return Path(database)
    if language is not None and ("--language" in argv or "--registry" in argv):
        return language.database
    return Path("pyladder-exercises.sqlite3")


if __name__ == "__main__":
    raise SystemExit(main())
