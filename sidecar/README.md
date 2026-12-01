# pyladder-sidecar

The Python sidecar for PyLadder. Owns Python-specific work the SwiftUI app cannot
do itself: the exercise database, grading, and FSRS scheduling.

Run tests:

```sh
uv run pytest
```

## ExerciseDB

`pyladder_sidecar.exercise_db.ExerciseDB` owns a SQLite database (WAL journalling +
a 5s busy-timeout for the app-reads / MCP-writes case) and an idempotent, versioned
migration (`migrate()`) that seeds the initial atom ladder. Running the migration
repeatedly is a no-op after the first run — the `PRAGMA user_version` gate
short-circuits and the seeded state is identical.

Tables:

- `atoms(id, rule, grader_type, name_pool, value_pool, difficulty, ladder_order, prerequisites, ast_matcher_spec)`
  — JSON columns hold the pools, the prerequisite atom-id list, and the matcher spec.
- `memory_state(atom_id, stability, difficulty, last_review, due)` — one row per atom,
  starting unreviewed (all FSRS fields `NULL`).

## ast_matcher_spec format

Each atom carries a declarative, JSON-serializable `ast_matcher_spec` that the Grader
interprets against `ast.parse(source)`. Shape:

- `{"kind": "node", "node": "<ast class name>", "constraints": [...]}` — the module
  must contain (anywhere, via `ast.walk`) at least one node of that AST type that
  satisfies every constraint. Constraints seen so far:
  - `{"check": "value_is_constant"}` — node's `.value` is an `ast.Constant`.
  - `{"check": "target_count", "count": N}` — an `Assign` has N targets.
  - `{"check": "min_args", "count": N}` — a def has >= N positional args.
  - `{"check": "has_body"}` — node has a non-empty `.body`.
- `{"kind": "comment"}` — source-level check (comments are stripped from the AST):
  the typed source contains a `#` comment.
- `{"kind": "all" | "any", "children": [spec, ...]}` — boolean combinators.

The format is extensible: new `node` types and new `check` tags are added without
changing the storage schema. The Grader task implements the interpreter; the seed
atoms already exercise every branch above.
