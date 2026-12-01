import json
import sqlite3

import pytest

from pyladder_sidecar.exercise_db import (
    SCHEMA_VERSION,
    Atom,
    ExerciseDB,
    MemoryState,
    _find_curriculum_path,
)
from pyladder_sidecar.prompt_assembler import PromptAssembler


def _curriculum_atom_count() -> int:
    """The number of atoms in the single source of truth (``atoms-live.json``).
    Derived, not hardcoded, so the ladder can grow without editing this test."""
    return len(json.loads(_find_curriculum_path().read_text()))


@pytest.fixture
def database_path(tmp_path):
    return tmp_path / "exercises.sqlite3"


@pytest.fixture
def exercise_db(database_path):
    database = ExerciseDB(database_path)
    database.migrate()
    yield database
    database.close()


class DescribePragmas:
    def it_enables_wal_journal_mode(self, exercise_db):
        journal_mode = exercise_db.connection.execute(
            "PRAGMA journal_mode"
        ).fetchone()[0]
        assert journal_mode.lower() == "wal"

    def it_sets_a_nonzero_busy_timeout(self, exercise_db):
        busy_timeout = exercise_db.connection.execute(
            "PRAGMA busy_timeout"
        ).fetchone()[0]
        assert busy_timeout > 0


class DescribeSchema:
    def it_creates_the_atoms_table(self, exercise_db):
        tables = {
            row[0]
            for row in exercise_db.connection.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            )
        }
        assert "atoms" in tables

    def it_creates_the_memory_state_table(self, exercise_db):
        tables = {
            row[0]
            for row in exercise_db.connection.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            )
        }
        assert "memory_state" in tables

    def it_records_the_applied_schema_version(self, exercise_db):
        assert exercise_db.schema_version() == SCHEMA_VERSION


class DescribeSeeding:
    def it_seeds_the_full_ladder_from_the_single_source(self, exercise_db):
        atoms = exercise_db.list_atoms()
        assert len(atoms) == _curriculum_atom_count()

    def it_seeds_ids_and_prerequisites_verbatim_from_the_source(self, exercise_db):
        # id != ladder_order for most atoms, and prerequisites are explicit int
        # ids (some forward-referencing). Both must be copied verbatim, never
        # re-derived from ladder order — this is the drift the single-source fix
        # closes. id 11 = import-module with prereq [29] is a forward edge.
        by_id = {atom.id: atom for atom in exercise_db.list_atoms()}
        assert by_id[11].rule == "import-module"
        assert by_id[11].prerequisites == [29]

    def it_preserves_the_data_analyst_track_on_a_fresh_seed(self, exercise_db):
        tracks = {atom.track for atom in exercise_db.list_atoms()}
        assert "data-analyst" in tracks

    def it_seeds_the_first_rung_from_the_curriculum(self, exercise_db):
        first = exercise_db.list_atoms()[0]
        assert first.rule == "assign-int-literal"

    def it_orders_atoms_by_strictly_increasing_ladder_order(self, exercise_db):
        # ladder_order is unique and ascending, but not necessarily gap-free
        # (atoms retired over time leave gaps); list_atoms orders by it.
        atoms = exercise_db.list_atoms()
        ladder_orders = [atom.ladder_order for atom in atoms]
        assert ladder_orders == sorted(ladder_orders)
        assert len(ladder_orders) == len(set(ladder_orders))
        assert len(ladder_orders) == _curriculum_atom_count()

    def it_orders_atoms_by_ladder_order(self, exercise_db):
        atoms = exercise_db.list_atoms()
        ladder_orders = [atom.ladder_order for atom in atoms]
        assert ladder_orders == sorted(ladder_orders)
        assert len(set(ladder_orders)) == len(ladder_orders)

    def it_carries_run_spec_for_run_atoms(self, exercise_db):
        run_atoms = [
            atom for atom in exercise_db.list_atoms() if atom.grader_type == "run"
        ]
        assert run_atoms
        for atom in run_atoms:
            assert isinstance(atom.run_spec, dict)
            assert "asserts" in atom.run_spec

    def it_leaves_run_spec_none_for_parse_atoms(self, exercise_db):
        parse_atoms = [
            atom for atom in exercise_db.list_atoms() if atom.grader_type == "parse"
        ]
        assert parse_atoms
        for atom in parse_atoms:
            assert atom.run_spec is None

    def it_gives_every_atom_a_grader_type(self, exercise_db):
        for atom in exercise_db.list_atoms():
            assert atom.grader_type in {"parse", "run"}

    def it_populates_name_and_value_pools(self, exercise_db):
        first = exercise_db.list_atoms()[0]
        assert isinstance(first.name_pool, list)
        assert isinstance(first.value_pool, list)
        assert first.name_pool
        assert first.value_pool

    def it_carries_a_declarative_ast_matcher_spec_for_parse_atoms(
        self, exercise_db
    ):
        parse_atoms = [
            atom for atom in exercise_db.list_atoms() if atom.grader_type == "parse"
        ]
        assert parse_atoms
        for atom in parse_atoms:
            assert isinstance(atom.ast_matcher_spec, dict)
            assert atom.ast_matcher_spec

    def it_reads_a_single_atom_by_id(self, exercise_db):
        seeded = exercise_db.list_atoms()[0]
        fetched = exercise_db.get_atom(seeded.id)
        assert fetched == seeded

    def it_returns_none_for_unknown_atom_id(self, exercise_db):
        assert exercise_db.get_atom(9999) is None


class DescribePrerequisites:
    def it_leaves_the_first_rung_without_prerequisites(self, exercise_db):
        first = exercise_db.list_atoms()[0]
        assert first.prerequisites == []

    def it_points_every_prerequisite_at_an_existing_atom(self, exercise_db):
        atoms = exercise_db.list_atoms()
        ids = {atom.id for atom in atoms}
        for atom in atoms:
            for prerequisite in atom.prerequisites:
                assert prerequisite in ids

    def it_keeps_the_prerequisite_graph_acyclic(self, exercise_db):
        # Prerequisites are explicit atom ids and gate learning transitively; they
        # need not point at an earlier *ladder rung* (some legitimately reference a
        # later-displayed atom). The invariant that actually matters — so unlocking
        # terminates — is that the id graph has no cycle.
        graph = {atom.id: list(atom.prerequisites) for atom in exercise_db.list_atoms()}
        WHITE, GRAY, BLACK = 0, 1, 2
        color = {node: WHITE for node in graph}

        def has_cycle_from(node):
            color[node] = GRAY
            for neighbor in graph.get(node, []):
                if neighbor not in color:
                    continue
                if color[neighbor] == GRAY:
                    return True
                if color[neighbor] == WHITE and has_cycle_from(neighbor):
                    return True
            color[node] = BLACK
            return False

        assert not any(
            has_cycle_from(node) for node in graph if color[node] == WHITE
        )

    def it_gives_at_least_one_atom_a_prerequisite(self, exercise_db):
        assert any(atom.prerequisites for atom in exercise_db.list_atoms())


class DescribeMemoryState:
    def it_initializes_one_memory_row_per_atom(self, exercise_db):
        atom_count = len(exercise_db.list_atoms())
        memory_count = exercise_db.connection.execute(
            "SELECT COUNT(*) FROM memory_state"
        ).fetchone()[0]
        assert memory_count == atom_count

    def it_starts_memory_state_unreviewed(self, exercise_db):
        for atom in exercise_db.list_atoms():
            state = exercise_db.get_memory_state(atom.id)
            assert isinstance(state, MemoryState)
            assert state.stability is None
            assert state.difficulty is None
            assert state.last_review is None
            assert state.due is None


class DescribeIdempotentMigration:
    def _snapshot(self, database_path):
        connection = sqlite3.connect(database_path)
        try:
            atoms = connection.execute(
                "SELECT id, rule, grader_type, name_pool, value_pool, "
                "difficulty, ladder_order, prerequisites, ast_matcher_spec, "
                "run_spec "
                "FROM atoms ORDER BY ladder_order"
            ).fetchall()
            memory = connection.execute(
                "SELECT atom_id, stability, difficulty, last_review, due "
                "FROM memory_state ORDER BY atom_id"
            ).fetchall()
            return atoms, memory
        finally:
            connection.close()

    def it_yields_identical_state_when_run_twice(self, database_path):
        first = ExerciseDB(database_path)
        first.migrate()
        first.close()
        before = self._snapshot(database_path)

        second = ExerciseDB(database_path)
        second.migrate()
        second.close()
        after = self._snapshot(database_path)

        assert before == after

    def it_does_not_duplicate_atoms_on_repeated_migration(self, database_path):
        for _ in range(3):
            database = ExerciseDB(database_path)
            database.migrate()
            atom_count = len(database.list_atoms())
            database.close()
        assert atom_count == _curriculum_atom_count()

    def it_is_a_noop_after_the_version_is_current(self, database_path):
        database = ExerciseDB(database_path)
        assert database.migrate() is True
        assert database.migrate() is False
        database.close()

    def it_reseeds_from_an_older_schema_version(self, database_path):
        legacy = sqlite3.connect(database_path)
        legacy.execute(
            "CREATE TABLE atoms (id INTEGER PRIMARY KEY, rule TEXT NOT NULL "
            "UNIQUE, grader_type TEXT NOT NULL, name_pool TEXT NOT NULL, "
            "value_pool TEXT NOT NULL, difficulty INTEGER NOT NULL, ladder_order "
            "INTEGER NOT NULL UNIQUE, prerequisites TEXT NOT NULL, "
            "ast_matcher_spec TEXT NOT NULL)"
        )
        legacy.execute(
            "CREATE TABLE memory_state (atom_id INTEGER PRIMARY KEY, stability "
            "REAL, difficulty REAL, last_review TEXT, due TEXT)"
        )
        legacy.execute(
            "INSERT INTO atoms VALUES "
            "(1, 'legacy-rule', 'parse', '[]', '[]', 1, 1, '[]', '{}')"
        )
        legacy.execute("INSERT INTO memory_state (atom_id) VALUES (1)")
        legacy.execute("PRAGMA user_version = 1")
        legacy.commit()
        legacy.close()

        database = ExerciseDB(database_path)
        assert database.migrate() is True
        atoms = database.list_atoms()
        rules = {atom.rule for atom in atoms}
        assert len(atoms) == _curriculum_atom_count()
        assert "legacy-rule" not in rules
        assert database.schema_version() == SCHEMA_VERSION
        database.close()


class DescribeAtomRoundTrip:
    def it_preserves_json_columns_through_storage(self, exercise_db):
        for atom in exercise_db.list_atoms():
            raw = exercise_db.connection.execute(
                "SELECT name_pool, value_pool, prerequisites, ast_matcher_spec "
                "FROM atoms WHERE id = ?",
                (atom.id,),
            ).fetchone()
            assert json.loads(raw[0]) == atom.name_pool
            assert json.loads(raw[1]) == atom.value_pool
            assert json.loads(raw[2]) == atom.prerequisites
            assert json.loads(raw[3]) == atom.ast_matcher_spec


class DescribePromptTemplate:
    def it_carries_a_prompt_template_for_every_atom(self, exercise_db):
        for atom in exercise_db.list_atoms():
            assert isinstance(atom.prompt_template, str)
            assert atom.prompt_template.strip()

    def it_reads_the_template_from_the_curriculum(self, exercise_db):
        first = exercise_db.list_atoms()[0]
        assert first.rule == "assign-int-literal"
        assert first.prompt_template == (
            "Assign the integer {value} to a variable named {name}."
        )

    def it_persists_the_prompt_template_column(self, exercise_db):
        for atom in exercise_db.list_atoms():
            raw = exercise_db.connection.execute(
                "SELECT prompt_template FROM atoms WHERE id = ?",
                (atom.id,),
            ).fetchone()
            assert raw[0] == atom.prompt_template


class DescribeAssembledPromptsReadWell:
    def it_never_renders_the_generic_fallback_for_any_seeded_atom(
        self, exercise_db
    ):
        assembler = PromptAssembler()
        for atom in exercise_db.list_atoms():
            for seed in range(5):
                prompt = assembler.assemble(atom, seed=seed).prompt
                assert "for:" not in prompt, (atom.rule, prompt)
                assert atom.rule not in prompt, (atom.rule, prompt)

    def it_fills_the_template_with_the_drawn_name_and_value(self, exercise_db):
        assembler = PromptAssembler()
        for atom in exercise_db.list_atoms():
            selection = assembler.assemble(atom, seed=3)
            expected = atom.prompt_template.replace(
                "{name}", str(selection.name)
            ).replace("{value}", str(selection.value))
            assert selection.prompt == expected

    def it_renders_assign_float_literal_as_a_human_instruction(
        self, exercise_db
    ):
        assembler = PromptAssembler()
        atom = next(
            atom
            for atom in exercise_db.list_atoms()
            if atom.rule == "assign-float-literal"
        )

        selection = assembler.assemble(atom, seed=4)

        assert selection.prompt == (
            f"Assign the floating-point number {selection.value} "
            f"to a variable named {selection.name}."
        )
        assert selection.name in atom.name_pool
        assert selection.value in atom.value_pool
