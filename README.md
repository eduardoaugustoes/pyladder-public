> **About this repository.** This is the public copy of PyLadder, a macOS
> trainer for programming fluency: short graded reps, spaced with FSRS, a
> grader that parses your answer with the language's own grammar, and a small
> project workspace. It is exported from a private working repository, so the
> commit history starts here, and the development journal (`docs/`), the
> personal learning notes and the learner's own progress data are not
> included. Paths such as `/Users/example/...` are placeholders. Licensed
> under MIT (see `LICENSE`); third-party code keeps its own license.

# PyLadder

A personal Python-fluency trainer that grew into a small Python workspace. It
started as a typing trainer — you type Python that satisfies a stated rule, and
the trainer grades what you wrote against the language's real grammar (not a
string match), spaces the atoms you struggle with using FSRS, and captures your
live-typing telemetry. It still does all of that. It now also opens a project,
edits and runs the files in it, and can hand those live buffers to a coding
agent.

The through-line is unchanged: build Python muscle memory — syntax, idioms, and
speed — through short, graded, spaced-repetition reps, in a place where you can
also do the real work.

## Build status

Both suites run from a clean checkout with the commands under
[Tests](#tests). A few tests skip on purpose when what they need is not
there, and they say why:

- tests that read the author's own progress database
  (`sidecar/pyladder-exercises.sqlite3`, never published) skip with
  "no live DB on this machine";
- the PHP tests skip when `php` is not on `PATH`;
- two Swift tests skip without `~/llm-lab`, a project on the author's machine.

One sidecar test (`test_atom_examples.py`) runs a pandas answer under the
sandbox time limit. On a busy machine it can time out during the full run;
it passes when run alone.

Not done yet: no signed or notarized bundle. `app/install.sh` builds a
`PyLadder.app` and installs it to `/Applications`, but it ad-hoc re-signs,
which is enough for your own Mac and not for distribution. The sidecar is a
sibling directory the app shells into, not a payload inside the bundle.

## Architecture: sidecar

PyLadder is split into two processes joined by a thin, typed contract:

- **`app/` — the Swift/SwiftUI client.** Owns the window, live keystroke
  capture, deterministic typing stats (WPM, corrections, hesitations), and
  everything about editing files on disk. No business logic lives in any view.
- **`sidecar/` — the Python sidecar (`pyladderd`).** Owns everything
  Python-specific the SwiftUI app cannot do itself: the SQLite exercise
  database, AST-based grading (`ast.parse` + a declarative matcher spec), FSRS
  scheduling, and the read-models the progress screens render. The app launches
  it warm at startup and talks to it over a small JSON-RPC-style protocol
  (`next_atom` → `grade` → `review`).

The seam is deliberate: Python judges Python. Grading a Python answer means
parsing it with Python's own `ast`, and spacing reviews means the mature `fsrs`
library — both native to the Python side, injected into the Swift app through
the `Sidecar` seam so the app stays a thin, testable observer.

### The Swift modules

Each is a separate library target with its own test suite, so the brain stays
runnable without a window:

| Module | Owns |
| --- | --- |
| `PyLadderKit` | The headless brain: `TypingSession`, `CaptureEngine`, `AttemptRecord`, `PslSession`, and the `Sidecar` / `DataSink` seams. |
| `PyLadderDocument` | A file as an editable thing: `TextDocument`, disk identity, external-change watching. Saves stay whole under concurrent writes; a dirty buffer is never silently replaced. |
| `PyLadderEditor` | The text surface: Python lexer, highlighter, foldable regions, caret preservation across edits. |
| `PyLadderProject` | A folder as a workspace: file tree, fuzzy file finder, interpreter discovery, test/markdown pairing, run sessions, and the session state restored on reopen. |
| `PyLadderAgent` | An MCP server exposing the *open buffers* to a coding agent — `list_open_files`, `read_file`, `edit_file`, `save_file`. |
| `PyLadderApp` | Thin composition shell. Wires the concrete `SidecarClient` + `FileSink` into the session. |

### The agent seam is security-first

`PyLadderAgent` hands an agent read and write access to your source, so the
threat model came before the feature. It is **off by default**, and when on:
binds loopback only, requires a bearer token generated per launch and never
persisted, and rejects any request carrying an `Origin` header. That last rule
is what blocks the DNS-rebinding path behind CVE-2025-49596 (unauthenticated
localhost MCP endpoint, CVSS 9.4) — measured against the real client, which
sends no `Origin`, while every browser request carries one.

Note that the port is chosen per launch. Use the app's **Copy connect command**
button rather than pinning a URL in an MCP config.

## Running it

Prerequisites: `uv` (Python 3.14+) and a Swift 6 toolchain / Xcode on macOS 14+.

The quickest path — build, install to `/Applications`, and relaunch in one step:

```sh
cd app && ./install.sh
```

To ship your own changes in one command (branch, commit, push, PR, merge, pull `main`,
install, then confirm your Python progress is intact):

```sh
scripts/ship.sh "feat(scope): what changed"      # --no-merge stops at the PR; --dry-run changes nothing
```

It has no approve step: GitHub does not let a PR's author approve it, and `main` has no
protection that requires one. Installing stays separate on purpose, so `install.sh` never
publishes anything.

Or run from source:

```sh
cd app && swift run PyLadderApp
```

The app launches its own sidecar automatically — `SidecarClient` shells out to
`uv run pyladderd` in the sibling `sidecar/` directory at startup. Run the
sidecar by hand only when you want to inspect it on its own:

```sh
cd sidecar && uv run pyladderd
```

`pyladderd` is the console script declared in `sidecar/pyproject.toml`
(`pyladder_sidecar.server:main`).

### Tests

```sh
# Python sidecar
cd sidecar && uv run pytest

# Swift app + libraries
cd app && swift build && swift test
```

## Multiple languages

PyLadder teaches more than one language. Python is the first; PHP is the
second, with stages P0–P2 authored so far. Each language owns its curriculum,
its database and a plug-in that grades it. Nothing is shared between languages
except RECALL, which shows every language's decks at once.

### The switcher

When more than one language is usable, a switcher sits under the logo at the
top of the sidebar. With one language it is absent, and the app looks as it
did before. Each language gets its own `pyladderd` process, launched lazily as
`pyladderd --language <id>` the first time the app needs it (on a switch, or
when RECALL opens). The sidebar shows only the sections the language offers;
RECALL, Projects and Settings always show. The last language used is
remembered.

### The registry: `curriculum/languages.json`

One entry per language:

| Field | Meaning |
| --- | --- |
| `id` | The language id: `--language <id>` for the sidecar and every tool. |
| `title`, `icon` | What the switcher shows (`icon` is an SF Symbol name). |
| `curriculum_root` | The language's curriculum folder. |
| `database` | The language's SQLite DB. |
| `plugin` | An id in `pyladder_sidecar.plugins.REGISTRY`. |
| `subjects` | The sidebar sections it offers (`code`, `typing`, `apply`, `exercises`). RECALL is shared and not listed. |
| `trusted_hosts` | Documentation hosts a concept briefing may cite. `host/path` trusts only that path. |

`curriculum_root` and `database` resolve against the registry file's own
folder, never the working directory. So Python's root is `.`
(`curriculum/`) and its DB is `../sidecar/pyladder-exercises.sqlite3`; PHP's
root is `languages/php` and its DB is `../sidecar/languages/php.sqlite3`.

### Per-language curriculum and DB

A non-Python curriculum lives in `curriculum/languages/<id>/`:
`atoms-live.json`, `concepts.json`, `decks/` (the folder must exist, even
empty) and `psl-symbols.json`. As for Python, the JSON is the source of truth
and the DB is a cache plus your history.

Each DB records the language it belongs to (a `pyladder_meta` row). The
sidecar and the tools refuse a DB marked for another language, and only one
`pyladderd` may hold a DB at a time. Non-Python DBs live in
`sidecar/languages/` and are gitignored.

### The plug-in contract

The engine never parses or runs code itself. It asks the language's plug-in,
which implements `LanguagePlugin` in
`sidecar/src/pyladder_sidecar/plugins/base.py`:

| Method | Does |
| --- | --- |
| `parse_check(source, spec, bindings)` | Syntax check plus the atom's matcher spec. |
| `run_checks(payload)` | Runs setup, the answer and the checks under the sandbox limits. |
| `typecheck(payload)` | An advisory type check, or `None`. |
| `line_patterns(source)` | Normalised line patterns, for the coverage ratchet. |
| `structures(source)` | The structures the source uses. |
| `match_habit(source, habits)` | The first Python habit (`{id, matcher, note}`) a failed answer shows, or `None`. |

Plug-ins live in `sidecar/src/pyladder_sidecar/plugins/<id>/`. `atomctl`'s
authoring checks (`leak_score`, `promise_gap`, `complexity_problems`) are a
separate `AuthoringHooks` class in the same folder, because the engine never
calls them. Both are registered by id in `plugins/__init__.py` (`REGISTRY` and
`AUTHORING`).

### Adding a language

1. Write the plug-in: `plugins/<id>/plugin.py` (`LanguagePlugin`) and
   `plugins/<id>/authoring.py` (`AuthoringHooks`). Register both in
   `plugins/__init__.py`.
2. Add the id to `LANGUAGES` in `sidecar/tests/test_plugin_contract.py`, so
   the contract tests run against it.
3. Create `curriculum/languages/<id>/` with an empty `atoms-live.json`
   (`[]`), a `concepts.json` with `concepts: []`, an empty `decks/` and a
   `psl-symbols.json`.
4. Add the entry to `curriculum/languages.json`.
5. Give each per-language ratchet map in the tests its value for the new id
   (`test_audit_patterns.py`, `test_briefing_code.py`, `test_briefing_size.py`,
   `test_atom_vocabulary.py`).
6. Swift: write a lexer (see `PyLadderEditor/PhpLexer.swift`), add a
   `LanguageProfile` and put it in `LanguageProfiles.compiled`
   (`app/Sources/PyLadderLanguages/LanguageProfile.swift`). An id without a
   compiled profile is skipped with a log line. Run `app/install.sh`.
7. Author content (below). `atomctl --language <id> sync` creates and marks
   the DB if it does not exist yet.

### Authoring PHP

Use the repo's venv Python: the tools need `tree-sitter-php`, which the
system `python3` does not have.

```sh
.venv/bin/python3 sidecar/tools/atomctl.py --language php add \
    --spec atom.json --correct '<answer that must pass>' --wrong '<answer that must fail>'
```

The other tools take the same `--language php`:

```sh
.venv/bin/python3 sidecar/tools/verify_briefings.py --language php --strict  # every briefing block runs and asserts
.venv/bin/python3 sidecar/tools/audit_patterns.py --language php             # no line used before it is taught
.venv/bin/python3 sidecar/tools/concept_graph.py --language php              # concepts lean only on earlier concepts
.venv/bin/python3 sidecar/tools/validate_deck_names.py                       # deck names unique across all languages
```

The PHP runner needs `php` on `PATH`. Install it with Homebrew
(`brew install php`); set `PYLADDER_PHP` to use another binary. Without it,
the PHP contract tests skip.

Hack (Meta's PHP dialect, on HHVM) is deferred to its own spec. The registry
title says "PHP / Hack", but no Hack content or grading exists yet.

## Repository layout

```
pyladder/
├── sidecar/                       # Python sidecar (pyladderd)
│   ├── src/pyladder_sidecar/      # exercise_db, grader, scheduler, server,
│   │   │                          # prompt_assembler, catalog, sandbox_runner
│   │   └── psl/                   # per-symbol ladder: symbols, hints, metrics, scheduler
│   └── tests/                     # pytest suite
├── app/                           # Swift package
│   ├── Sources/PyLadderKit/       # headless brain + sidecar seam
│   ├── Sources/PyLadderDocument/  # files, saves, external-change watching
│   ├── Sources/PyLadderEditor/    # lexer, highlighting, folding, caret
│   ├── Sources/PyLadderProject/   # workspace, file tree, finder, run sessions
│   ├── Sources/PyLadderAgent/     # MCP server over the open buffers
│   ├── Sources/PyLadderApp/       # SwiftUI composition shell
│   └── Tests/                     # one swift-testing suite per module
├── curriculum/                    # atoms-live.json, concepts.json, psl-symbols.json
├── lessons/                       # the written lessons and their checks
└── reference/                     # cheat sheets
```

The sidecar's read-models each answer one question about your progress:
`ladder` (the curriculum as a linear checklist), `constellation` (the atom graph
as a navigable star-map), `mastery` (the single definition of when an atom is
mastered), `stability` (what the Progress charts render), and `synthesis` (*"you
already own X; here is how it composes"*).
