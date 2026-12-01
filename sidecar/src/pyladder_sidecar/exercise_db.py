"""Exercise database: the single source of atoms for the PyLadder ladder.

The :class:`ExerciseDB` owns a SQLite database (WAL journalling + a busy-timeout
so the app-reads / MCP-writes case never trips over each other) and an
idempotent, versioned migration that seeds the initial atom ladder.

An *atom* is a templated exercise: a rule, a grader strategy, pools of candidate
names and values the PromptAssembler draws from, a difficulty, a ladder position,
its prerequisite atoms, and an ``ast_matcher_spec`` — a declarative, serializable
description the Grader interprets against ``ast.parse`` to judge a typed answer.

Each atom also owns one row of FSRS memory state (stability, difficulty,
last-review, due) which starts unreviewed and is advanced by the Scheduler.
"""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass
from pathlib import Path
from typing import Any

# One-way: apply_ledger imports nothing from this package, so the ledger owns
# its own serialisation and this module stays ignorant of its field list.
from pyladder_sidecar.apply_ledger import ApplyLedger, ledger_from_dict, ledger_to_dict
from pyladder_sidecar.curriculum_root import CurriculumRoot, default_root

SCHEMA_VERSION = 3

BUSY_TIMEOUT_MILLISECONDS = 5000

#: The language a DB belongs to when nothing says otherwise: every DB that
#: existed before the mark did is a Python DB.
DEFAULT_LANGUAGE = "python"


class WrongLanguageDatabase(Exception):
    """The DB is marked for one language and was opened to serve another."""

    def __init__(self, path: Path, marked: str, expected: str) -> None:
        super().__init__(f"{path} belongs to language {marked!r}, not {expected!r}")
        self.path = path
        self.marked = marked
        self.expected = expected



@dataclass(frozen=True)
class Atom:
    """A templated exercise rung.

    A *parse* atom carries an ``ast_matcher_spec`` (and no ``run_spec``); a *run*
    atom carries a ``run_spec`` (and an empty ``ast_matcher_spec``). The grader
    dispatches on ``grader_type`` and reads whichever spec belongs to it.
    """

    id: int
    rule: str
    grader_type: str
    name_pool: list[str]
    value_pool: list[Any]
    difficulty: int
    ladder_order: int
    prerequisites: list[int]
    ast_matcher_spec: dict[str, Any]
    prompt_template: str
    run_spec: dict[str, Any] | None = None
    # Skill-map dimensions (added after the base schema; default so any caller that
    # constructs an Atom without them — tests, fixtures — keeps working).
    category: str = "Other"
    track: str = "general-purpose"
    tier: str = "beginner"  # curriculum difficulty band (beginner…advanced)


@dataclass(frozen=True)
class MemoryState:
    """Per-atom FSRS memory state; every field is ``None`` until first review."""

    atom_id: int
    stability: float | None
    difficulty: float | None
    last_review: str | None
    due: str | None


@dataclass(frozen=True)
class AtomAttemptRollup:
    """One atom's durable attempt history folded to Anki-style card counters.

    ``lapses`` counts fails that came *after* the atom had first been passed —
    a graduated memory that later slipped. ``best_wpm`` is ``None`` until the
    atom is first attempted with a timed run.
    """

    atom_id: int
    reps: int
    passes: int
    lapses: int
    best_wpm: float | None


def _find_curriculum_path() -> Path:
    """The default curriculum's atoms file, for callers with no root to hand."""
    return default_root().atoms_path()


def _ladder_tier_bands(path: Path) -> list[tuple[int, str]]:
    """Read ``(ladder_order, tier)`` pairs from the curriculum for the tier backfill.

    Loaded lazily by the one caller that needs it (:meth:`_ensure_tier_column`)
    rather than at import — a malformed curriculum file then fails at seed time
    with a clear error instead of taking down the whole sidecar at import.
    """
    curriculum = json.loads(path.read_text())
    return [
        (atom["ladder_order"], atom.get("tier", "beginner")) for atom in curriculum
    ]


# The atoms-row shape lives HERE, in the runtime package — the single authority for
# how a curriculum atom becomes a database row. Both the fresh-DB seed
# (:meth:`ExerciseDB._seed_ladder`) and the ``import_atoms`` author tool import these,
# so the two paths cannot drift (they were two hand-synced copies before).
ATOM_COLUMNS = [
    "id", "rule", "grader_type", "name_pool", "value_pool", "difficulty",
    "ladder_order", "prerequisites", "ast_matcher_spec", "prompt_template",
    "run_spec", "track", "category", "tier",
]
_JSON_ATOM_COLUMNS = {"name_pool", "value_pool", "prerequisites", "ast_matcher_spec", "run_spec"}


def _atom_db_value(column: str, value: Any) -> Any:
    """Encode one curriculum-atom field for its ``atoms`` column (JSON columns
    are ``json.dumps``-ed; ``None`` stays SQL NULL)."""
    if column in _JSON_ATOM_COLUMNS:
        return None if value is None else json.dumps(value)
    return value


def upsert_atoms(connection: sqlite3.Connection, atoms: list[dict[str, Any]]) -> tuple[int, int]:
    """UPSERT curriculum atoms into ``atoms`` and ensure each has a ``memory_state``
    companion row. Returns ``(upserted, memory_rows_added)``.

    A real ``ON CONFLICT(id) DO UPDATE`` — never ``INSERT OR REPLACE``, which SQLite
    runs as DELETE+INSERT and would cascade-delete the atom's FSRS progress via
    ``memory_state.atom_id ON DELETE CASCADE``. Ids and prerequisites (explicit int
    ids) are copied verbatim from ``atoms``. Operates on the CALLER's connection and
    does not commit — the caller owns the transaction.
    """
    placeholders = ", ".join("?" for _ in ATOM_COLUMNS)
    update_clause = ", ".join(
        f"{c}=excluded.{c}" for c in ATOM_COLUMNS if c != "id"
    )
    upserted = 0
    memory_added = 0
    for atom in atoms:
        # Fail before writing anything if the row lacks an id: ``id`` is the
        # PRIMARY KEY the UPSERT conflicts on, and an id-less INSERT would
        # silently take an auto-assigned rowid. Validate up front so a malformed
        # atom raises cleanly rather than depending on transaction rollback.
        atom_id = atom["id"]
        values = [_atom_db_value(c, atom.get(c)) for c in ATOM_COLUMNS]
        connection.execute(
            f"INSERT INTO atoms ({', '.join(ATOM_COLUMNS)}) VALUES ({placeholders}) "
            f"ON CONFLICT(id) DO UPDATE SET {update_clause}",
            values,
        )
        upserted += 1
        exists = connection.execute(
            "SELECT 1 FROM memory_state WHERE atom_id = ?", (atom_id,)
        ).fetchone()
        if exists is None:
            connection.execute(
                "INSERT INTO memory_state (atom_id) VALUES (?)", (atom_id,)
            )
            memory_added += 1
    return upserted, memory_added


class ExerciseDB:
    """Owns the exercise SQLite database and its idempotent seeding migration."""

    def __init__(
        self,
        path: Path | str,
        curriculum: CurriculumRoot | None = None,
        expected_language: str = DEFAULT_LANGUAGE,
    ) -> None:
        self.path = Path(path)
        self.curriculum = curriculum or default_root()
        self.expected_language = expected_language
        self.connection = sqlite3.connect(self.path)
        self.connection.execute("PRAGMA journal_mode = WAL")
        self.connection.execute(f"PRAGMA busy_timeout = {BUSY_TIMEOUT_MILLISECONDS}")
        self.connection.execute("PRAGMA foreign_keys = ON")

    def close(self) -> None:
        self.connection.close()

    def schema_version(self) -> int:
        return int(self.connection.execute("PRAGMA user_version").fetchone()[0])

    def migrate(self) -> bool:
        """Bring the database up to :data:`SCHEMA_VERSION`, seeding the ladder.

        Returns ``True`` when the migration ran, ``False`` when the database was
        already current. Running it repeatedly leaves identical state — the
        version gate short-circuits every run after the first.

        The ``attempts`` table is created UNCONDITIONALLY (outside the version
        gate and never dropped), because it holds user history that must survive
        a ladder reseed — unlike the fully-derived atoms/memory_state tables.

        The language mark is settled first, so a DB that belongs to another
        language raises :class:`WrongLanguageDatabase` before anything else is
        written to it.
        """
        with self.connection:
            self._ensure_language_mark()
        with self.connection:
            self._ensure_attempts_table()
            self._ensure_reset_events_table()
            self._ensure_undone_attempts_table()
            self._ensure_typing_drills_table()
            self._ensure_apply_sessions_table()
            self._ensure_exercise_runs_table()
            self._ensure_recall_tables()
            self._ensure_tier_column()
        # Outside the `with` above: this one rebuilds a table, so it must own its
        # transaction and set PRAGMA foreign_keys OUTSIDE it (SQLite ignores that
        # pragma inside a transaction — and it is the only thing standing between
        # the rebuild and a cascade-delete of the learner's FSRS progress).
        self.ensure_ladder_order_unindexed()

        if self.schema_version() >= SCHEMA_VERSION:
            return False

        with self.connection:
            self._create_schema()
            self._seed_ladder()
            self.connection.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
        return True

    def language(self) -> str | None:
        """The language this DB is marked for, or ``None`` before the mark."""
        try:
            row = self.connection.execute(
                "SELECT value FROM pyladder_meta WHERE key = 'language'"
            ).fetchone()
        except sqlite3.OperationalError:
            return None
        return None if row is None else str(row[0])

    def _ensure_language_mark(self) -> None:
        """Mark the DB with its language on first open; refuse a mismatch.

        Outside the SCHEMA_VERSION gate, like every ``_ensure_*``: a version
        bump would drop memory_state. A DB that already holds atoms but no mark
        predates the mark, so it is a Python DB whatever is being served. A DB
        without atoms is new, and takes the language being served.
        """
        self.connection.execute(
            "CREATE TABLE IF NOT EXISTS pyladder_meta (key TEXT PRIMARY KEY, value TEXT)"
        )
        marked = self.language()
        if marked is None:
            marked = DEFAULT_LANGUAGE if self._has_atoms() else self.expected_language
            self.connection.execute(
                "INSERT INTO pyladder_meta (key, value) VALUES ('language', ?)", (marked,)
            )
        if marked != self.expected_language:
            raise WrongLanguageDatabase(self.path, marked, self.expected_language)

    def _has_atoms(self) -> bool:
        table = self.connection.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'atoms'"
        ).fetchone()
        if table is None:
            return False
        return self.connection.execute("SELECT 1 FROM atoms LIMIT 1").fetchone() is not None

    def _ensure_attempts_table(self) -> None:
        """Create the attempts history table if absent. Never dropped — this is
        the durable record of what the user typed and how it graded, the
        foundation of full attempt visibility (and the future Coach)."""
        self.connection.execute(
            """
            CREATE TABLE IF NOT EXISTS attempts (
                attempt_id    TEXT PRIMARY KEY,
                atom_id       INTEGER NOT NULL,
                ts            TEXT NOT NULL,
                final_source  TEXT NOT NULL,
                bindings      TEXT NOT NULL,
                grade_verdict TEXT NOT NULL,
                passed        INTEGER NOT NULL,
                wpm           REAL,
                corrections   INTEGER,
                pauses        INTEGER,
                seconds       REAL
            )
            """
        )

    def _ensure_reset_events_table(self) -> None:
        """Create the FSRS-reset audit log if absent. Never dropped — an honest,
        durable record that an atom's scheduling state was cleared (and what it
        was before), so a reset is auditable rather than a silent history change."""
        self.connection.execute(
            """
            CREATE TABLE IF NOT EXISTS reset_events (
                atom_id          INTEGER NOT NULL,
                ts               TEXT NOT NULL,
                prior_stability  REAL,
                prior_difficulty REAL
            )
            """
        )

    def _ensure_undone_attempts_table(self) -> None:
        """Create the undo log if absent. Never dropped, for the reason
        ``reset_events`` is not: an undo deletes an attempt, and the copy here
        is what keeps that deletion auditable (``undo.undo_last_attempt``)."""
        self.connection.execute(
            """
            CREATE TABLE IF NOT EXISTS undone_attempts (
                atom_id      INTEGER NOT NULL,
                attempt_ts   TEXT NOT NULL,
                undone_at    TEXT NOT NULL,
                attempt_json TEXT NOT NULL
            )
            """
        )

    def _ensure_recall_tables(self) -> None:
        """Create the RECALL card tables if absent. Never dropped — like
        ``attempts`` and ``apply_sessions`` this is durable user history and
        must survive a curriculum reseed, so it lives OUTSIDE the
        SCHEMA_VERSION gate. No version bump: bumping would drop memory_state
        and atoms.

        Keyed by ``card_key`` (``"<deck>/<card id>"``) and NOT by ``atom_id``.
        RECALL cards are authored JSON, not ladder atoms, and a card that
        borrowed an atom's id would inherit ``memory_state``'s
        ``REFERENCES atoms(id) ON DELETE CASCADE`` — putting a learner's review
        history behind the same cascade that a reseed already fires.

        Two tables rather than one because they have different lifetimes.
        ``card_reviews`` is an append-only log: every grade ever given, which is
        what a retention curve is computed from and what must outlive the
        curriculum. ``card_memory_state`` is current-value, one row per card,
        overwritten on each review — the scheduler's working set. Folding the
        log into the state would lose history on the first upsert.
        """
        self.connection.execute(
            """
            CREATE TABLE IF NOT EXISTS card_memory_state (
                card_key    TEXT PRIMARY KEY,
                stability   REAL,
                difficulty  REAL,
                last_review TEXT,
                due         TEXT
            )
            """
        )
        self.connection.execute(
            """
            CREATE TABLE IF NOT EXISTS card_reviews (
                review_id TEXT PRIMARY KEY,
                card_key  TEXT NOT NULL,
                ts        TEXT NOT NULL,
                grade     INTEGER NOT NULL,
                seconds   REAL,
                chosen_option TEXT,
                correct   INTEGER
            )
            """
        )
        # Added after the table first shipped, so an install that predates them
        # has the table without the columns. `CREATE TABLE IF NOT EXISTS` leaves
        # that table alone; only this adds them. The option is stored as text,
        # not as an index: an edited card can reorder its options, and an index
        # would then point at a different answer than the one clicked.
        existing = {row[1] for row in self.connection.execute("PRAGMA table_info(card_reviews)")}
        for column, kind in (("chosen_option", "TEXT"), ("correct", "INTEGER")):
            if column not in existing:
                self.connection.execute(f"ALTER TABLE card_reviews ADD COLUMN {column} {kind}")
        # Reviews are read per card to rebuild a card's history; without this
        # the read is a full scan of every review ever recorded.
        self.connection.execute(
            "CREATE INDEX IF NOT EXISTS card_reviews_by_card ON card_reviews(card_key, ts)"
        )

    def _ensure_apply_sessions_table(self) -> None:
        """Create the APPLY session ledgers if absent. Never dropped — like
        ``attempts`` and ``typing_drills`` this is durable user history and must
        survive a curriculum reseed, so it lives OUTSIDE the SCHEMA_VERSION
        gate. No version bump: bumping would drop memory_state and atoms.

        The ledger is one JSON document rather than a column per field. Its
        field list exists because a named scoring formula consumes each entry,
        so the list moves whenever the rubric does — and rescoring past sessions
        under a revised rubric is the point of storing them. A document absorbs
        a new field silently; columns would make every rubric revision a
        migration against live FSRS data. Identity and time stay columns because
        they are what a listing filters on."""
        self.connection.execute(
            """
            CREATE TABLE IF NOT EXISTS apply_sessions (
                session_id TEXT PRIMARY KEY,
                problem_id TEXT NOT NULL,
                started_at TEXT NOT NULL,
                ledger     TEXT NOT NULL
            )
            """
        )

    def _ensure_exercise_runs_table(self) -> None:
        """Create the multi-file exercise history if absent. Never dropped, for
        the reason ``apply_sessions`` is not: this is durable user history and
        must survive a curriculum reseed, so it lives OUTSIDE the SCHEMA_VERSION
        gate. No version bump -- bumping would drop memory_state and atoms.

        One row per *run*, not per exercise. An exercise is meant to be sat more
        than once, and a table keyed on the exercise alone would overwrite the
        first attempt with the second, which is exactly the improvement the
        learner wants to see.

        ``report`` is a JSON document for the reason the APPLY ledger is one:
        what a run records moves whenever the rubric does, and a document
        absorbs a new field where columns would make every revision a migration
        against live FSRS data. Identity, outcome and time stay columns because
        they are what a listing filters and sorts on.
        """
        self.connection.execute(
            """
            CREATE TABLE IF NOT EXISTS exercise_runs (
                run_id      TEXT PRIMARY KEY,
                exercise_id TEXT NOT NULL,
                started_at  TEXT NOT NULL,
                finished_at TEXT NOT NULL,
                seconds     REAL NOT NULL,
                passed      INTEGER NOT NULL,
                total       INTEGER NOT NULL,
                report      TEXT NOT NULL
            )
            """
        )
        # A listing is always "this exercise, newest first"; without the index
        # that is a full scan of every run ever recorded.
        self.connection.execute(
            "CREATE INDEX IF NOT EXISTS exercise_runs_by_exercise "
            "ON exercise_runs(exercise_id, started_at)"
        )

    def _ensure_typing_drills_table(self) -> None:
        """Create the PSL typing-drill history if absent. Never dropped — like
        ``attempts``, this is durable user history from the Proprioceptive Symbol
        Ladder and must survive a curriculum reseed, so it lives OUTSIDE the
        SCHEMA_VERSION gate. No version bump: bumping would drop/reseed atoms."""
        self.connection.execute(
            """
            CREATE TABLE IF NOT EXISTS typing_drills (
                drill_id              TEXT PRIMARY KEY,
                ts                    TEXT NOT NULL,
                symbol                TEXT NOT NULL,
                target                TEXT NOT NULL,
                adjusted_wpm          REAL,
                net_accuracy          REAL,
                consistency_cov       REAL,
                post_error_slowing_ms REAL,
                passed_gate           INTEGER NOT NULL,
                level                 INTEGER NOT NULL DEFAULT 1,
                partners              TEXT NOT NULL DEFAULT '[]',
                reaction_ms           REAL,
                keystrokes            TEXT
            )
            """
        )
        # Mix-level ladder columns are additive on a DB that predates them —
        # ALTER-add (never a version bump, which would reseed atoms). Idempotent:
        # the presence check skips a column that already exists.
        existing = {row[1] for row in self.connection.execute("PRAGMA table_info(typing_drills)")}
        for name, ddl in (
            ("level", "level INTEGER NOT NULL DEFAULT 1"),
            ("partners", "partners TEXT NOT NULL DEFAULT '[]'"),
            ("reaction_ms", "reaction_ms REAL"),
            ("keystrokes", "keystrokes TEXT"),
        ):
            if name not in existing:
                self.connection.execute(f"ALTER TABLE typing_drills ADD COLUMN {ddl}")

    def ensure_ladder_order_unindexed(self) -> bool:
        """Drop the UNIQUE constraint on ``atoms.ladder_order``, keeping an index.

        ``ladder_order`` is presentation only: it sets the order atoms are listed
        in and breaks ties among already-unlocked atoms. Gating is the
        ``prerequisites`` graph. But it was ``NOT NULL UNIQUE`` over a near-dense
        1..361 sequence, so inserting an atom mid-ladder meant renumbering every
        row above it — and the importer upserts row by row, passing through a
        state where two rows briefly share a value. That state is valid once the
        loop ends; UNIQUE rejected it mid-flight and aborted the import. The
        constraint bought nothing on reads (a plain index gives the identical
        covering scan) and cost a failed import, so it goes.

        Runs OUTSIDE the ``SCHEMA_VERSION`` gate deliberately, like
        :meth:`_ensure_tier_column`: a version bump routes through
        :meth:`_create_schema`, which drops ``memory_state`` — the learner's FSRS
        progress, which is *not* derivable from the curriculum.

        SQLite cannot ALTER a constraint away, so this is the documented
        create-copy-drop-rename rebuild. ``PRAGMA foreign_keys=OFF`` is mandatory,
        not defensive: ``memory_state.atom_id`` is ``ON DELETE CASCADE``, so
        dropping ``atoms`` with foreign keys on deletes every progress row.

        Returns True when it migrated, False when already migrated (idempotent).
        """
        # A database behind the current SCHEMA_VERSION is about to be reseeded
        # from scratch anyway, and its `atoms` may predate columns this rebuild
        # copies. Leave it alone — the reseed builds the fixed shape directly.
        if self.schema_version() < SCHEMA_VERSION:
            return False
        row = self.connection.execute(
            "SELECT sql FROM sqlite_master WHERE type='table' AND name='atoms'"
        ).fetchone()
        if row is None or "UNIQUE" not in (row[0] or "").split("ladder_order")[-1][:40]:
            return False

        columns = ", ".join(ATOM_COLUMNS)
        # Pragmas must be set outside a transaction to take effect.
        foreign_keys_were_on = bool(
            self.connection.execute("PRAGMA foreign_keys").fetchone()[0]
        )
        self.connection.execute("PRAGMA foreign_keys=OFF")
        try:
            with self.connection:
                self.connection.execute("DROP TABLE IF EXISTS atoms_migrating")
                self._create_atoms_table("atoms_migrating", unique_ladder_order=False)
                # Explicit column list, never SELECT * — column order must not be
                # inherited from whatever the old table happened to have.
                self.connection.execute(
                    f"INSERT INTO atoms_migrating ({columns}) SELECT {columns} FROM atoms"
                )
                self.connection.execute("DROP TABLE atoms")
                self.connection.execute("ALTER TABLE atoms_migrating RENAME TO atoms")
                self.connection.execute(
                    "CREATE INDEX IF NOT EXISTS idx_atoms_ladder_order "
                    "ON atoms(ladder_order)"
                )
                orphans = self.connection.execute(
                    "SELECT COUNT(*) FROM memory_state m "
                    "LEFT JOIN atoms a ON a.id = m.atom_id WHERE a.id IS NULL"
                ).fetchone()[0]
                if orphans:
                    # Rolls back the whole rebuild — better no migration than a
                    # migration that stranded the learner's progress.
                    raise sqlite3.IntegrityError(
                        f"ladder_order migration orphaned {orphans} memory_state rows"
                    )
        finally:
            if foreign_keys_were_on:
                self.connection.execute("PRAGMA foreign_keys=ON")
        return True

    def _ensure_tier_column(self) -> None:
        """Backfill the ``tier`` column on an already-seeded DB, non-destructively.

        ``tier`` (the curriculum difficulty band) is in the base schema for fresh
        rebuilds, but a DB seeded before it existed lacks the column. Adding it via
        ALTER + a per-rung UPDATE — rather than a version bump that would drop and
        reseed ``atoms``/``memory_state`` — keeps the learner's FSRS progress. Runs
        once (the presence check makes it a no-op thereafter), and only when the
        ``atoms`` table already exists (a truly fresh DB gets ``tier`` from the
        seed, so there is nothing to backfill)."""
        tables = {
            row[0]
            for row in self.connection.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            )
        }
        if "atoms" not in tables:
            return
        columns = {
            row[1] for row in self.connection.execute("PRAGMA table_info(atoms)")
        }
        if "tier" in columns:
            return
        self.connection.execute(
            "ALTER TABLE atoms ADD COLUMN tier TEXT NOT NULL DEFAULT 'beginner'"
        )
        for ladder_order, tier in _ladder_tier_bands(self.curriculum.atoms_path()):
            self.connection.execute(
                "UPDATE atoms SET tier = ? WHERE ladder_order = ?",
                (tier, ladder_order),
            )

    def record_attempt(self, attempt: dict[str, Any]) -> None:
        """Persist one graded attempt. ``attempt`` carries attempt_id, atom_id,
        ts, final_source, bindings, grade_verdict, passed, and timing facets."""
        with self.connection:
            self.connection.execute(
                """
                INSERT OR REPLACE INTO attempts
                    (attempt_id, atom_id, ts, final_source, bindings,
                     grade_verdict, passed, wpm, corrections, pauses, seconds)
                VALUES (:attempt_id, :atom_id, :ts, :final_source, :bindings,
                        :grade_verdict, :passed, :wpm, :corrections, :pauses, :seconds)
                """,
                {
                    "attempt_id": attempt["attempt_id"],
                    "atom_id": attempt["atom_id"],
                    "ts": attempt["ts"],
                    "final_source": attempt["final_source"],
                    "bindings": json.dumps(attempt.get("bindings", {})),
                    "grade_verdict": json.dumps(attempt.get("grade_verdict", {})),
                    "passed": 1 if attempt.get("passed") else 0,
                    "wpm": attempt.get("wpm"),
                    "corrections": attempt.get("corrections"),
                    "pauses": attempt.get("pauses"),
                    "seconds": attempt.get("seconds"),
                },
            )

    def record_apply_session(self, ledger: ApplyLedger) -> None:
        """Persist one APPLY session ledger, replacing any earlier write of it.

        Replace, not append: a ledger grows through the session as the learner
        asks, edits and runs, so the same ``session_id`` is written many times.
        Appending would leave the trend chart counting one session repeatedly.
        """
        with self.connection:
            self.connection.execute(
                """
                INSERT OR REPLACE INTO apply_sessions
                    (session_id, problem_id, started_at, ledger)
                VALUES (:session_id, :problem_id, :started_at, :ledger)
                """,
                {
                    "session_id": ledger.session_id,
                    "problem_id": ledger.problem_id,
                    "started_at": ledger.started_at,
                    "ledger": json.dumps(ledger_to_dict(ledger)),
                },
            )

    def list_apply_sessions(self, problem_id: str | None = None) -> list[ApplyLedger]:
        """Stored ledgers (or those for one problem), newest first.

        Returns rehydrated ``ApplyLedger`` objects rather than rows: the only
        consumer is the rescorer, and handing it dicts would push the same
        parsing into every caller.
        """
        query = "SELECT ledger FROM apply_sessions"
        params: tuple = ()
        if problem_id is not None:
            query += " WHERE problem_id = ?"
            params = (problem_id,)
        query += " ORDER BY started_at DESC"
        rows = self.connection.execute(query, params).fetchall()
        return [ledger_from_dict(json.loads(row[0])) for row in rows]

    def record_exercise_run(self, run: dict[str, Any]) -> None:
        """Append one finished exercise run.

        Append, not replace -- unlike ``record_apply_session``, which overwrites
        a growing ledger under one id. A run is a completed sitting at a fixed
        instant, and the sequence is the point: the second attempt at an
        exercise is meant to be faster than the first, and collapsing them would
        erase the only evidence of that.

        Takes a plain dict rather than a typed run, keeping the one-way rule the
        APPLY ledger note at the top of this module states: this module stays
        ignorant of a field list that moves whenever the rubric does.
        """
        with self.connection:
            self.connection.execute(
                """
                INSERT OR REPLACE INTO exercise_runs
                    (run_id, exercise_id, started_at, finished_at,
                     seconds, passed, total, report)
                VALUES (:run_id, :exercise_id, :started_at, :finished_at,
                        :seconds, :passed, :total, :report)
                """,
                {
                    "run_id": run["run_id"],
                    "exercise_id": run["exercise_id"],
                    "started_at": run["started_at"],
                    "finished_at": run["finished_at"],
                    "seconds": float(run["seconds"]),
                    "passed": int(run["passed"]),
                    "total": int(run["total"]),
                    "report": json.dumps(run.get("report", {})),
                },
            )

    def list_exercise_runs(self, exercise_id: str | None = None) -> list[dict[str, Any]]:
        """Finished runs (or those for one exercise), newest first."""
        query = (
            "SELECT run_id, exercise_id, started_at, finished_at, "
            "seconds, passed, total, report FROM exercise_runs"
        )
        params: tuple = ()
        if exercise_id is not None:
            query += " WHERE exercise_id = ?"
            params = (exercise_id,)
        query += " ORDER BY started_at DESC"
        rows = self.connection.execute(query, params).fetchall()
        return [
            {
                "run_id": row[0],
                "exercise_id": row[1],
                "started_at": row[2],
                "finished_at": row[3],
                "seconds": row[4],
                "passed": row[5],
                "total": row[6],
                "report": json.loads(row[7]),
            }
            for row in rows
        ]

    def record_card_review(self, review: dict[str, Any]) -> None:
        """Append one RECALL review to the log.

        Append, not replace — unlike ``record_apply_session``, which overwrites
        a growing ledger under one id. Each review is a separate event at a
        separate instant, and the sequence is the retention signal: collapsing
        two reviews of one card would erase the interval between them, which is
        the only thing FSRS learns from.
        """
        with self.connection:
            self.connection.execute(
                """
                INSERT OR REPLACE INTO card_reviews
                    (review_id, card_key, ts, grade, seconds, chosen_option, correct)
                VALUES (:review_id, :card_key, :ts, :grade, :seconds, :chosen_option, :correct)
                """,
                {
                    "review_id": review["review_id"],
                    "card_key": review["card_key"],
                    "ts": review["ts"],
                    "grade": int(review["grade"]),
                    "seconds": review.get("seconds"),
                    "chosen_option": review.get("chosen_option"),
                    "correct": None if review.get("correct") is None else int(review["correct"]),
                },
            )

    def list_card_reviews(self, card_key: str | None = None) -> list[dict[str, Any]]:
        """Recorded reviews (or those for one card), newest first."""
        query = "SELECT * FROM card_reviews"
        params: tuple = ()
        if card_key is not None:
            query += " WHERE card_key = ?"
            params = (card_key,)
        query += " ORDER BY ts DESC"
        cursor = self.connection.execute(query, params)
        cols = [c[0] for c in cursor.description]
        return [dict(zip(cols, row)) for row in cursor.fetchall()]

    def upsert_card_memory_state(self, state: dict[str, Any]) -> None:
        """Write a card's current FSRS state, replacing any earlier one.

        Replace, not append: this is the scheduler's working set, one row per
        card. The history it was derived from lives in ``card_reviews``.
        """
        with self.connection:
            self.connection.execute(
                """
                INSERT OR REPLACE INTO card_memory_state
                    (card_key, stability, difficulty, last_review, due)
                VALUES (:card_key, :stability, :difficulty, :last_review, :due)
                """,
                {
                    "card_key": state["card_key"],
                    "stability": state.get("stability"),
                    "difficulty": state.get("difficulty"),
                    "last_review": state.get("last_review"),
                    "due": state.get("due"),
                },
            )

    def card_memory_state(self, card_key: str) -> dict[str, Any] | None:
        """One card's stored FSRS state, or ``None`` if it has never been seen.

        ``None`` rather than a blank row: an unreviewed card has no state, and
        the scheduler's ``retrievability`` already returns 1.0 for that case
        (``scheduler.py:108``). Inventing a zeroed row here would make a new
        card indistinguishable from one reviewed and forgotten.
        """
        cursor = self.connection.execute(
            "SELECT * FROM card_memory_state WHERE card_key = ?", (card_key,)
        )
        cols = [c[0] for c in cursor.description]
        row = cursor.fetchone()
        return dict(zip(cols, row)) if row is not None else None

    def list_card_memory_states(self) -> list[dict[str, Any]]:
        """Every stored card state — the scheduler's working set in one read."""
        cursor = self.connection.execute("SELECT * FROM card_memory_state")
        cols = [c[0] for c in cursor.description]
        return [dict(zip(cols, row)) for row in cursor.fetchall()]

    def list_attempts(self, atom_id: int | None = None) -> list[dict[str, Any]]:
        """All recorded attempts (or those for one atom), newest first — the
        history the Coach reads and the answer to 'what did I actually type?'."""
        query = "SELECT * FROM attempts"
        params: tuple = ()
        if atom_id is not None:
            query += " WHERE atom_id = ?"
            params = (atom_id,)
        query += " ORDER BY ts DESC"
        rows = self.connection.execute(query, params).fetchall()
        cols = [c[0] for c in self.connection.execute("SELECT * FROM attempts LIMIT 0").description]
        result = []
        for row in rows:
            d = dict(zip(cols, row))
            d["bindings"] = json.loads(d["bindings"])
            d["grade_verdict"] = json.loads(d["grade_verdict"])
            d["passed"] = bool(d["passed"])
            result.append(d)
        return result

    def _create_atoms_table(self, name: str, *, unique_ladder_order: bool = False) -> None:
        """The ``atoms`` row shape, defined once.

        The migration rebuilds this table under a temporary name, so the DDL
        cannot live inline in :meth:`_create_schema` — two copies would drift and
        a rebuilt table would quietly differ from a freshly seeded one.

        ``ladder_order`` carries no UNIQUE: it is presentation order, and the
        constraint blocked legitimate mid-import renumbering (see
        :meth:`ensure_ladder_order_unindexed`). ``unique_ladder_order=True``
        exists only so a test can construct the old shape.
        """
        unique = " UNIQUE" if unique_ladder_order else ""
        self.connection.execute(
            f"""
            CREATE TABLE IF NOT EXISTS {name} (
                id               INTEGER PRIMARY KEY,
                rule             TEXT NOT NULL UNIQUE,
                grader_type      TEXT NOT NULL,
                name_pool        TEXT NOT NULL,
                value_pool       TEXT NOT NULL,
                difficulty       INTEGER NOT NULL,
                ladder_order     INTEGER NOT NULL{unique},
                prerequisites    TEXT NOT NULL,
                ast_matcher_spec TEXT NOT NULL,
                prompt_template  TEXT NOT NULL,
                run_spec         TEXT,
                tier             TEXT NOT NULL DEFAULT 'beginner',
                track            TEXT NOT NULL DEFAULT 'general-purpose',
                category         TEXT NOT NULL DEFAULT 'Other'
            )
            """
        )

    def _create_schema(self) -> None:
        # The atom ladder and its memory rows are fully derived from the seed, so
        # a version bump reseeds from scratch: drop any prior-schema tables first
        # (nothing user-authored lives here) to keep migration a clean rebuild
        # rather than an ALTER, and idempotent across repeated runs.
        self.connection.execute("DROP TABLE IF EXISTS memory_state")
        self.connection.execute("DROP TABLE IF EXISTS atoms")
        self._create_atoms_table("atoms")
        self.connection.execute(
            "CREATE INDEX IF NOT EXISTS idx_atoms_ladder_order ON atoms(ladder_order)"
        )
        self.connection.execute(
            """
            CREATE TABLE IF NOT EXISTS memory_state (
                atom_id     INTEGER PRIMARY KEY REFERENCES atoms(id) ON DELETE CASCADE,
                stability   REAL,
                difficulty  REAL,
                last_review TEXT,
                due         TEXT
            )
            """
        )

    def _seed_ladder(self) -> None:
        """Seed the freshly-created schema from the single source of truth
        (``curriculum/atoms-live.json``) through the shared :func:`upsert_atoms`
        writer — the exact path the ``atomctl sync`` importer uses — so a fresh
        rebuild is byte-identical to a synced DB (ids, prerequisites, track,
        category copied verbatim)."""
        atoms = json.loads(self.curriculum.atoms_path().read_text())
        upsert_atoms(self.connection, atoms)

    def _atom_columns(self) -> str:
        """The atom SELECT column list, appending the skill-map columns when the
        live schema carries them (they are ALTER-added, absent in a fresh rebuild).
        """
        names = {
            row[1] for row in self.connection.execute("PRAGMA table_info(atoms)")
        }
        base = (
            "id, rule, grader_type, name_pool, value_pool, difficulty, "
            "ladder_order, prerequisites, ast_matcher_spec, prompt_template, run_spec"
        )
        extra = ""
        if "category" in names:
            extra += ", category"
        if "track" in names:
            extra += ", track"
        if "tier" in names:
            extra += ", tier"
        return base + extra

    def list_atoms(self) -> list[Atom]:
        columns = self._atom_columns()
        rows = self.connection.execute(
            f"SELECT {columns} FROM atoms ORDER BY ladder_order"
        ).fetchall()
        return [self._row_to_atom(columns, row) for row in rows]

    def get_atom(self, atom_id: int) -> Atom | None:
        columns = self._atom_columns()
        row = self.connection.execute(
            f"SELECT {columns} FROM atoms WHERE id = ?",
            (atom_id,),
        ).fetchone()
        return self._row_to_atom(columns, row) if row is not None else None

    def attempt_counts(self) -> dict[int, tuple[int, int]]:
        """Per-atom ``(tries, passes)`` over the durable attempts table.

        Feeds the constellation's node states — an atom's ``never / in-progress /
        passed`` status is read straight from how it has actually been attempted.
        """
        rows = self.connection.execute(
            "SELECT atom_id, COUNT(*), SUM(passed) FROM attempts GROUP BY atom_id"
        ).fetchall()
        return {row[0]: (int(row[1]), int(row[2] or 0)) for row in rows}

    def attempts_by_day(self) -> list[tuple[str, int, int]]:
        """``(date, attempts, passed)`` per calendar day, oldest first.

        The review-activity heatmap: one row per day the learner practised,
        showing volume and how much stuck.
        """
        rows = self.connection.execute(
            "SELECT substr(ts, 1, 10) AS day, COUNT(*), SUM(passed) "
            "FROM attempts GROUP BY day ORDER BY day"
        ).fetchall()
        return [(row[0], int(row[1]), int(row[2] or 0)) for row in rows]

    def all_attempts(self) -> list[tuple[int, str, bool]]:
        """``(atom_id, ts, passed)`` for every attempt, oldest first.

        The durable record the stability history replays: FSRS is a pure function
        of ``(state, grade, when)``, so this log is enough to reconstruct any past
        memory state even though only the current one is stored.
        """
        rows = self.connection.execute(
            "SELECT atom_id, ts, passed FROM attempts ORDER BY ts"
        ).fetchall()
        return [(int(row[0]), row[1], bool(row[2])) for row in rows]

    def atom_attempt_rollup(self, atom_id: int) -> AtomAttemptRollup:
        """One atom's durable attempt history, folded into the Anki-style card:
        reps, passes, best WPM, and *lapses* (fails that came after the atom had
        first been passed — a graduated memory that later slipped, per Anki's
        definition). Ordering by ``ts`` is what lets the lapse count be exact.
        """
        rows = self.connection.execute(
            "SELECT passed, wpm FROM attempts WHERE atom_id = ? ORDER BY ts",
            (atom_id,),
        ).fetchall()
        reps = passes = lapses = 0
        best_wpm: float | None = None
        graduated = False
        for passed, wpm in rows:
            reps += 1
            if passed:
                passes += 1
                graduated = True
            elif graduated:
                lapses += 1
            if wpm is not None and (best_wpm is None or wpm > best_wpm):
                best_wpm = wpm
        return AtomAttemptRollup(
            atom_id=atom_id, reps=reps, passes=passes,
            lapses=lapses, best_wpm=best_wpm,
        )

    def best_wpm(self) -> float | None:
        """The all-time fastest recorded run, or ``None`` if nothing timed yet."""
        row = self.connection.execute(
            "SELECT MAX(wpm) FROM attempts"
        ).fetchone()
        return row[0] if row and row[0] is not None else None

    def total_attempts(self) -> int:
        """Count of every attempt ever recorded — the lifetime volume."""
        row = self.connection.execute("SELECT COUNT(*) FROM attempts").fetchone()
        return int(row[0]) if row else 0

    def get_memory_state(self, atom_id: int) -> MemoryState | None:
        row = self.connection.execute(
            "SELECT atom_id, stability, difficulty, last_review, due "
            "FROM memory_state WHERE atom_id = ?",
            (atom_id,),
        ).fetchone()
        if row is None:
            return None
        return MemoryState(
            atom_id=row[0],
            stability=row[1],
            difficulty=row[2],
            last_review=row[3],
            due=row[4],
        )

    def save_memory_state(self, memory_state: MemoryState) -> None:
        """Persist an atom's advanced FSRS memory state, overwriting its row."""
        with self.connection:
            self.connection.execute(
                "UPDATE memory_state "
                "SET stability = ?, difficulty = ?, last_review = ?, due = ? "
                "WHERE atom_id = ?",
                (
                    memory_state.stability,
                    memory_state.difficulty,
                    memory_state.last_review,
                    memory_state.due,
                    memory_state.atom_id,
                ),
            )

    def reset_memory_state(self, atom_id: int, ts: str) -> None:
        """Return an atom to never-reviewed: clear its FSRS state to NULL.

        Used to undo a penalty an atom accrued from a since-fixed grader bug —
        the atom re-enters the ladder as 'new' and climbs cleanly. Attempt
        history is left intact (it is the durable record); only the derived
        scheduling state is cleared. The reset itself is logged to
        ``reset_events`` (with the prior stability/difficulty) so the record
        stays honest — a reset is auditable, not a silent change.
        """
        with self.connection:
            prior = self.connection.execute(
                "SELECT stability, difficulty FROM memory_state WHERE atom_id = ?",
                (atom_id,),
            ).fetchone()
            prior_stability = prior[0] if prior else None
            prior_difficulty = prior[1] if prior else None
            self.connection.execute(
                "INSERT INTO reset_events (atom_id, ts, prior_stability, prior_difficulty) "
                "VALUES (?, ?, ?, ?)",
                (atom_id, ts, prior_stability, prior_difficulty),
            )
            self.connection.execute(
                "UPDATE memory_state "
                "SET stability = NULL, difficulty = NULL, last_review = NULL, due = NULL "
                "WHERE atom_id = ?",
                (atom_id,),
            )

    @staticmethod
    def _row_to_atom(columns: str, row: tuple[Any, ...]) -> Atom:
        # The optional skill-map fields (category/track/tier) appear only when the
        # live schema carries them, and in an order that differs between a fresh
        # rebuild and an ALTER-migrated DB — so read every column BY NAME rather
        # than by fixed position, and fall back to the Atom defaults when absent.
        values = dict(zip((name.strip() for name in columns.split(",")), row))
        return Atom(
            id=values["id"],
            rule=values["rule"],
            grader_type=values["grader_type"],
            name_pool=json.loads(values["name_pool"]),
            value_pool=json.loads(values["value_pool"]),
            difficulty=values["difficulty"],
            ladder_order=values["ladder_order"],
            prerequisites=json.loads(values["prerequisites"]),
            ast_matcher_spec=json.loads(values["ast_matcher_spec"]),
            prompt_template=values["prompt_template"],
            run_spec=json.loads(values["run_spec"]) if values["run_spec"] is not None else None,
            category=values.get("category") or "Other",
            track=values.get("track") or "general-purpose",
            tier=values.get("tier") or "beginner",
        )
