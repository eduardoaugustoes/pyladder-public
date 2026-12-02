#!/usr/bin/env python3
"""atomctl — AXI-compliant CLI to author, score, link, and persist PyLadder atoms.

Design (from the scored design workflow): the DB is a CACHE for atoms, never a write
target. Every atom mutation lands in curriculum/atoms-live.json (the git-durable source
of truth); the SQLite DB is reached ONLY through the audited UPSERT importer (which also
backfills memory_state). No code path here issues INSERT OR REPLACE / DELETE / DROP
against atoms, and `sync` refuses to run if the schema version would trigger a
destructive reseed.

The one exception is `undo`, which writes learner HISTORY, not atoms: it deletes one
attempt and rebuilds that atom's memory_state by replay. It goes through the same
function the app's Ladder menu calls (`pyladder_sidecar.undo`), copies the deleted
row to `undone_attempts` first, and never touches the atoms table.

Verbs:
  (no args)  live dashboard — counts by track/tier, atoms lacking a recall sibling, top leaks
  add        author one atom from a JSON spec; gated on adversarial gradeability; appends to JSON · requires complexity
  leak       score 0-100% how much of the answer the prompt reveals (one atom or ranked)
  replace    re-grade existing atoms under new checks/prompt; each gated like `add`; all or nothing
  recall     derive a harder recall-tier sibling from an intro atom; routes through `add`
  backfill   record reference_structures from solutions the grader EXECUTES and accepts
  respace    re-space ladder_order to multiples of ORDER_GAP so atoms can be inserted between
  sync       reconcile DB<->JSON via the UPSERT importer, version-guarded
  undo       remove an atom's last attempt AND the review it caused (a slip, not a lesson)
  complexity set|missing — write (all or nothing) or audit the mandatory complexity field
  snapshot   dated, WAL-safe, verified backup of content + progress + code to ~/pyladder-snapshots/

Output is TOON at the boundary (AXI). Errors go to stdout, structured, with exit codes:
  0 success / no-op · 1 error · 2 usage error.
"""
from __future__ import annotations

import argparse
import json
import sqlite3
import subprocess
import sys
from pathlib import Path
from urllib.parse import quote

REPO = Path(__file__).resolve().parents[2]
ATOMS_JSON = REPO / "curriculum" / "atoms-live.json"
DB = REPO / "sidecar" / "pyladder-exercises.sqlite3"
VENV_PY = REPO / ".venv" / "bin" / "python3"             # fsrs lives here, not system python
IMPORT_TOOL = REPO / "sidecar" / "tools" / "import_atoms.py"
EXPORT_TOOL = REPO / "sidecar" / "tools" / "export_atoms.py"
SIDECAR_SRC = REPO / "sidecar" / "src"
#: The language the paths above belong to; `--language` rebinds all three.
LANGUAGE = "python"
PLUGIN = "python"
CURRICULUM_ROOT = REPO / "curriculum"
SUBJECTS: tuple[str, ...] = ("code", "typing", "apply", "exercises")
REGISTRY: Path | None = None
#: Whether the language grades atoms on rungs (E13): difficulty is 1, 3, 5 or 7.
RUNGS = False

# The checks and the harvester live in the runtime package, behind each
# language's plug-in, so the tool and the sidecar can never disagree about what
# the vocabulary is, and a PHP atom is never read with Python's regexes.
sys.path.insert(0, str(SIDECAR_SRC))
from pyladder_sidecar import (
    answer_gate,
    diagnostics,
    hack,
    hh_query,
    plugins,
    predict,
    suites,
    timing,
)
from pyladder_sidecar.plugins.base import AuthoringHooks
from pyladder_sidecar.rungs import rung_problem

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _language

BIN = "~/pyladder/sidecar/tools/atomctl.py"
DESC = "Author, score, link, and persist PyLadder atoms (JSON-source, DB-safe)"

REQUIRED_FIELDS = ["rule", "grader_type", "prompt_template", "name_pool", "value_pool",
                   "track", "category", "tier", "complexity"]

#: Spec fields `add` copies through when present. Everything the curriculum
#: stores must be listed here or in REQUIRED_FIELDS: an earlier version built
#: the atom from a hardcoded literal, so `patterns` and `technique` were dropped
#: in silence and 22 atoms shipped without the tags the APPLY wire test needs.
#: Unknown keys are now an error rather than a shrug -- a typo (`pattern`)
#: should fail the add, not evaporate.
OPTIONAL_FIELDS = ["difficulty", "prerequisites", "ast_matcher_spec", "run_spec",
                   "patterns", "technique", "variant", "scenario_id", "scenario_level"]

#: Written by `add` itself from the verified reference solution, never taken
#: from the spec: accepting them would let an author assert metadata about code
#: the gate has not executed.
DERIVED_FIELDS = ["id", "ladder_order", "example", "reference_structures"]

#: Fields whose VALUE must already appear in the ladder, not merely be a string.
#:
#: The gate proves an atom is gradeable and says nothing about how it is filed,
#: so `category: "algorithms"` sailed through beside the existing
#: `"Algorithms & DSA"` and split 145 atoms from 3. A duplicate differing only in
#: case and punctuation is worse than a plainly wrong one: both look right in
#: isolation, and only a grouped count reveals the fork.
#:
#: Same argument as the unknown-key check above -- a typo should fail the add
#: rather than evaporate -- applied to values instead of names.
CLOSED_VOCABULARY_FIELDS = ["category", "track", "tier"]


# ------------------------------------------------------------------ TOON output

def toon(rows: list[dict], fields: list[str], name: str) -> str:
    """Encode a list of dicts as TOON: field names once, then one line per row."""
    if not rows:
        return f"{name}: 0 rows"
    head = f"{name}[{len(rows)}]{{{','.join(fields)}}}:"
    lines = [head]
    for r in rows:
        cells = []
        for f in fields:
            v = r.get(f, "")
            s = str(v).replace("\n", " ")
            if len(s) > 60:
                s = s[:57] + "..."
            cells.append(s)
        lines.append("  " + ",".join(cells))
    return "\n".join(lines)


def emit(msg: str) -> None:
    print(msg)


def err(message: str, fix: str = "", code: int = 1) -> int:
    print(f"error: {message}")
    if fix:
        print(f"help: {fix}")
    return code


# ------------------------------------------------------------------ data access

def load_atoms() -> list[dict]:
    if not ATOMS_JSON.is_file():
        return []
    return json.loads(ATOMS_JSON.read_text())


def save_atoms(atoms: list[dict]) -> None:
    atoms.sort(key=lambda a: (a["ladder_order"], a["id"]))
    ATOMS_JSON.write_text(json.dumps(atoms, indent=2, ensure_ascii=False) + "\n")


# Ladder rungs are spaced so an atom can be inserted BETWEEN two others with a
# single edit. The old dense sequence forced renumbering every row above the
# insertion point, which the row-by-row importer could not apply (see
# `ExerciseDB.ensure_ladder_order_unindexed`). With this gap, `place_between`
# has ~99 free slots between any two neighbours and never has to renumber.
ORDER_GAP = 100


def next_id_order(atoms: list[dict]) -> tuple[int, int]:
    """The id and ladder_order for a new atom appended at the END of the ladder."""
    mx_id = max((a["id"] for a in atoms), default=0)
    mx_order = max((a["ladder_order"] for a in atoms), default=0)
    return mx_id + 1, mx_order + ORDER_GAP


def place_between(atoms: list[dict], after: int, before: int) -> int | None:
    """A free ladder_order strictly between two atoms, by id. None if no room.

    This is the operation the old UNIQUE-and-dense column made impossible: a new
    atom that belongs mid-ladder (a prerequisite of something that already
    exists) can take the midpoint instead of forcing 200+ rows to shift.
    """
    by_id = {a["id"]: a for a in atoms}
    if after not in by_id or before not in by_id:
        return None
    lo, hi = by_id[after]["ladder_order"], by_id[before]["ladder_order"]
    if lo > hi:
        lo, hi = hi, lo
    if hi - lo < 2:
        return None            # no integer strictly between them
    return (lo + hi) // 2


def duplicate_orders(atoms: list[dict]) -> list[int]:
    """ladder_order values used by more than one atom.

    The database no longer enforces uniqueness — the constraint blocked valid
    mid-import renumbering. Uniqueness is still *desirable* (two atoms on one
    rung sort arbitrarily), so the check moves here, where it can report the
    clash by name instead of aborting an import halfway through.
    """
    seen: dict[int, int] = {}
    for atom in atoms:
        order = atom["ladder_order"]
        seen[order] = seen.get(order, 0) + 1
    return sorted(order for order, count in seen.items() if count > 1)


# ------------------------------------------------------------------ authoring checks

def _authoring() -> AuthoringHooks:
    """The current language's authoring checks (C9): Python's are today's regexes."""
    return plugins.authoring(PLUGIN)


def leak_score(atom: dict) -> tuple[int, list[str]]:
    """0 (pure goal/recall) .. 100 (answer dictated). Deterministic heuristic."""
    return _authoring().leak_score(atom)


def promise_gap(atom: dict) -> tuple[bool, list[str]]:
    """Does the prompt promise a global the grader never supplies? ``(clean, reasons)``.

    A prompt that merely mentions a name is fine; only calling it GIVEN while
    nothing defines it is the lie. The language's hook says what "defines" means.
    """
    return _authoring().promise_gap(atom)


def complexity_problems(complexity: object) -> list[str]:
    """Every problem with an atom's complexity field; empty means valid."""
    return _authoring().complexity_problems(complexity)


def harvest_structures(source: str) -> list[str]:
    """The structures a verified solution uses, in the language's own vocabulary."""
    return plugins.get(PLUGIN).structures(source)


# ------------------------------------------------------------------ gradeability gate

def _run_grader(atom: dict, source: str) -> tuple[bool, str]:
    """Grade `source` against `atom` via the real Grader under the venv. Returns (passed, reason)."""
    payload = json.dumps({"atom": atom, "source": source})
    code = r'''
import sys, json
from pathlib import Path
sys.path.insert(0, r"%s")
from pyladder_sidecar import plugins
from pyladder_sidecar.exercise_db import Atom
from pyladder_sidecar.grader import GradeRequest, Grader
from pyladder_sidecar.prompt_assembler import PromptAssembler
data = json.loads(sys.stdin.read())
d = data["atom"]
atom = Atom(id=d.get("id", 9999), rule=d["rule"], grader_type=d["grader_type"],
            name_pool=d["name_pool"], value_pool=d["value_pool"],
            difficulty=d.get("difficulty", 5), ladder_order=d.get("ladder_order", 9999),
            prerequisites=d.get("prerequisites", []), ast_matcher_spec=d.get("ast_matcher_spec", {}),
            prompt_template=d["prompt_template"], run_spec=d.get("run_spec"),
            track=d.get("track", "general-purpose"), category=d.get("category", "Other"),
            tier=d.get("tier", "medium"))
pa = PromptAssembler(); grader = Grader(plugins.get(%r))
a = pa.assemble(atom, seed=12345)
# Answers are authored with {name}/{value} placeholders so they don't hardcode
# the drawn identifier (which varies by atom seed). Substitute before grading.
src = data["source"].replace("{name}", str(a.name)).replace("{value}", str(a.value))
res = grader.grade(GradeRequest(atom=atom, source=src, bindings={"name": a.name, "value": a.value}))
print(json.dumps({"passed": res.passed, "reason": getattr(res, "reason", ""), "name": a.name, "prompt": a.prompt}))
''' % (SIDECAR_SRC, PLUGIN)
    proc = subprocess.run([str(VENV_PY), "-c", code], input=payload,
                          capture_output=True, text=True)
    if proc.returncode != 0:
        return False, f"grader error: {(proc.stderr or '').strip().splitlines()[-1] if proc.stderr else 'unknown'}"
    try:
        out = json.loads(proc.stdout)
    except json.JSONDecodeError:
        return False, "grader produced no verdict"
    return bool(out["passed"]), out.get("reason", "")


def _resolve_placeholders(source: str, atom: dict) -> str:
    """Fill {name}/{value} so the answer parses.

    Any draw from the pool yields the same STRUCTURES, so the first entry is as
    good as the seeded one and needs no assembler round trip.
    """
    name = (atom.get("name_pool") or ["f"])[0]
    values = atom.get("value_pool") or [""]
    value = values[0] if values[0] not in ("", None) else "0"
    return source.replace("{name}", str(name)).replace("{value}", str(value))


def gate(atom: dict, correct: str, wrong: str) -> tuple[bool, list[str]]:
    """Adversarial gradeability gate: correct MUST pass, wrong MUST fail.

    A predict atom's spec is checked first: grading cannot see a prompt that
    hides the snippet it asks about, since the snippet still runs and passes.
    So are a run atom's E2 keys (expect_diagnostics, expect_stdout) and a
    phpunit or mutants atom's spec (E4, E5), and an hhvm-run, hh-typecheck
    or hh-query atom's spec (E7, E8), and a timed atom's ``timing`` (E17). The pair and its two grades follow
    the wrong-answer gate (E24, ``pyladder_sidecar.answer_gate``): a wrong
    answer that fails only because the engine could not grade it does not count.
    """
    if atom.get("grader_type") == predict.GRADER_TYPE:
        problems = predict.spec_problems(atom)
        if problems:
            return False, problems
    # Python's gate is the one it always was; E24's stricter pair rules belong
    # to the languages the course design covers.
    strict = PLUGIN != "python"
    # hack.spec_problems already holds an hhvm-run atom's timing problems.
    problems = list(dict.fromkeys(diagnostics.spec_problems(atom) + suites.spec_problems(atom)
                                  + hack.spec_problems(atom) + hh_query.spec_problems(atom)
                                  + timing.spec_problems(atom)))
    if strict:
        problems += answer_gate.pair_problems(correct, wrong)
    if problems:
        return False, problems
    ok_correct, r1 = _run_grader(atom, correct)
    ok_wrong, r2 = _run_grader(atom, wrong)
    notes = answer_gate.verdict_problems(ok_correct, r1, ok_wrong, r2 if strict else "")
    return not notes, notes


def alternatives_gate(atom: dict, correct: str, wrong: str, alternatives: list | None) -> list[str]:
    """Each other correct answer (``example.alternatives``) must pass too.

    Run on the authoring draw, like the pair; the full sweep
    (``answer_gate.replay``) and ``quality_audit`` judge every draw.
    """
    problems = answer_gate.alternative_problems(correct, wrong, alternatives)
    if problems:
        return problems
    rejected = []
    for index, alternative in enumerate(alternatives or [], start=1):
        passed, reason = _run_grader(atom, alternative)
        if not passed:
            rejected.append(f"alternative {index} was REJECTED ({reason}) — a correct answer the checks refuse")
    return rejected


def stored_example(correct: str, wrong: str, alternatives: list | None) -> dict:
    example = {"correct": correct, "wrong": wrong}
    if alternatives:
        example["alternatives"] = list(alternatives)
    return example


def rung_refusal(atom: dict) -> str | None:
    """Why ``atom``'s difficulty is not a rung, in a language on rungs (E13).

    Checked on the spec, not defaulted: ``add`` would otherwise store its
    Python default of 5, an r5 the author never chose.
    """
    return rung_problem(atom.get("difficulty")) if RUNGS else None


# ------------------------------------------------------------------ verbs

def cmd_home(_args) -> int:
    atoms = load_atoms()
    if not atoms:
        emit("atomctl: 0 atoms in curriculum/atoms-live.json (run `atomctl sync` to seed from the DB)")
        return 0
    by_track = {}
    by_tier = {}
    have_sibling = set()
    for a in atoms:
        by_track[a.get("track", "?")] = by_track.get(a.get("track", "?"), 0) + 1
        by_tier[a.get("tier", "?")] = by_tier.get(a.get("tier", "?"), 0) + 1
        for p in a.get("prerequisites", []):
            have_sibling.add(p)
    scored = sorted(({"id": a["id"], "rule": a["rule"], "track": a.get("track", "?"),
                      "leak": leak_score(a)[0]} for a in atoms),
                    key=lambda x: -x["leak"])
    emit(f"bin: {BIN}")
    emit(f"description: {DESC}")
    emit(f"atoms: {len(atoms)} total")
    emit(f"complexity: {sum('complexity' in a for a in atoms)}/{len(atoms)} atoms carry it")
    emit(toon([{"track": k, "count": v} for k, v in sorted(by_track.items())], ["track", "count"], "by_track"))
    emit(toon([{"tier": k, "count": v} for k, v in sorted(by_tier.items())], ["tier", "count"], "by_tier"))
    emit(toon(scored[:8], ["id", "rule", "track", "leak"], "top_leaks"))
    emit("help[2]:")
    emit("  Run `atomctl leak --top 20` to rank atoms by how much the prompt reveals")
    emit("  Run `atomctl recall --from <id> --correct ok.py --wrong bad.py` to author a recall sibling")
    return 0


def cmd_leak(args) -> int:
    atoms = load_atoms()
    if args.id is not None:
        atom = next((a for a in atoms if a["id"] == args.id), None)
        if atom is None:
            return err(f"no atom with id {args.id}", "Run `atomctl leak --top 20` to list scored atoms")
        score, reasons = leak_score(atom)
        emit(f"atom: {{id: {atom['id']}, rule: {atom['rule']}, leak: {score}}}")
        emit(toon([{"reason": r} for r in reasons] or [{"reason": "no answer-revealing signals — good recall test"}],
                  ["reason"], "signals"))
        if args.full:
            emit(f"prompt: {atom['prompt_template']}")
        return 0
    scored = sorted(({"id": a["id"], "rule": a["rule"], "track": a.get("track", "?"),
                      "leak": leak_score(a)[0]} for a in atoms
                     if args.track is None or a.get("track") == args.track),
                    key=lambda x: -x["leak"])
    top = scored[: args.top]
    emit(f"count: {len(top)} of {len(scored)} scored" + (f" in track {args.track}" if args.track else ""))
    emit(toon(top, ["id", "rule", "track", "leak"], "leaks"))
    if scored:
        emit("help[1]: Run `atomctl leak --id <id> --full` for the signals behind one score")
    return 0


def cmd_promises(args) -> int:
    atoms = load_atoms()
    if args.id is not None:
        atom = next((a for a in atoms if a["id"] == args.id), None)
        if atom is None:
            return err(f"no atom with id {args.id}", "Run `atomctl promises` to sweep the curriculum")
        clean, reasons = promise_gap(atom)
        emit(f"atom: {{id: {atom['id']}, rule: {atom['rule']}, clean: {str(clean).lower()}}}")
        emit(toon([{"gap": r} for r in reasons] or [{"gap": "no unsupplied name — prompt keeps its promises"}],
                  ["gap"], "promises"))
        if args.full:
            emit(f"prompt: {atom['prompt_template']}")
        return 0 if clean else 1
    broken = []
    for a in atoms:
        clean, reasons = promise_gap(a)
        if not clean:
            broken.append({"id": a["id"], "rule": a["rule"], "track": a.get("track", "?"),
                           "gap": reasons[0]})
    emit(f"checked: {len(atoms)} atoms · broken: {len(broken)}")
    if not broken:
        emit("promises: every prompt's named globals are defined by the learner or the preamble")
        return 0
    emit(toon(broken, ["id", "rule", "track", "gap"], "broken"))
    emit("help[1]: Either tell the learner to DEFINE the name, or supply it as a "
         "run_spec preamble line (an `asserts` entry not starting with `assert`)")
    return 1


def known_values(atoms: list[dict], field: str) -> set:
    """Every value of `field` already in the ladder."""
    return {a[field] for a in atoms if field in a}


def check_vocabulary(spec: dict, atoms: list[dict], *, allow_new: bool = False):
    """Refuse a category/track/tier the ladder has never used.

    Returns ``(message, help)`` on rejection, or ``None`` when the spec is
    clean. Reports EVERY offending field at once: an author who invented three
    values should see three, not discover them one failed run at a time -- which
    is exactly how atoms 497-499 shipped with all of `algorithms`, `code` and a
    numeric tier.

    ``allow_new`` is the deliberate escape for genuinely introducing a value.
    An empty ladder also passes, so bootstrapping is never blocked.
    """
    if allow_new or not atoms:
        return None
    problems = []
    for field in CLOSED_VOCABULARY_FIELDS:
        if field not in spec:
            continue
        seen = known_values(atoms, field)
        if not seen or spec[field] in seen:
            continue
        # Surface near-misses first: a case or punctuation variant is the
        # failure this check exists for, and seeing it beside the real value is
        # what makes the mistake obvious.
        text = str(spec[field]).lower().replace(" ", "").replace("&", "").replace("-", "")
        close = [v for v in seen
                 if str(v).lower().replace(" ", "").replace("&", "").replace("-", "") == text]
        detail = f"{field}={spec[field]!r} is not used by any atom"
        if close:
            detail += f" -- did you mean {close[0]!r}?"
        problems.append((detail, f"{field} in use: {', '.join(sorted(map(repr, seen)))}"))
    if not problems:
        return None
    return ("; ".join(p[0] for p in problems),
            " | ".join(p[1] for p in problems) + " | --allow-new to introduce one")


def cmd_add(args) -> int:
    spec_path = Path(args.spec)
    if not spec_path.is_file():
        return err(f"spec file not found: {args.spec}", "atomctl add --spec atom.json --correct ok.py --wrong bad.py", 2)
    spec = json.loads(spec_path.read_text())
    missing = [f for f in REQUIRED_FIELDS if f not in spec]
    if missing:
        return err(f"spec missing required fields: {', '.join(missing)}",
                   f"required: {', '.join(REQUIRED_FIELDS)}", 2)
    known = set(REQUIRED_FIELDS) | set(OPTIONAL_FIELDS)
    derived = [f for f in spec if f in DERIVED_FIELDS]
    if derived:
        return err(f"spec sets fields `add` derives itself: {', '.join(sorted(derived))}",
                   "id and ladder_order are assigned; example and reference_structures "
                   "are harvested from the verified solution", 2)
    unknown = [f for f in spec if f not in known]
    if unknown:
        return err(f"spec has unknown fields: {', '.join(sorted(unknown))}",
                   f"allowed: {', '.join(sorted(known))}", 2)
    vocabulary_error = check_vocabulary(spec, load_atoms(), allow_new=args.allow_new)
    if vocabulary_error:
        return err(*vocabulary_error, 2)
    refusal = rung_refusal(spec)
    if refusal:
        return err(refusal, "the course design names each atom's rung (atom r1/r3/r5/r7)", 2)
    # Before the gate, like the vocabulary check: a bound that names a size it
    # never defines is a filing error the grader cannot see.
    problems = complexity_problems(spec["complexity"])
    if problems:
        return err("spec has an invalid complexity: " + "; ".join(problems),
                   "shape: sizes, time/space with best/average/worst {bound, when}, why; "
                   "see pyladder_sidecar/complexity.py", 2)
    correct = Path(args.correct).read_text() if Path(args.correct).is_file() else args.correct
    wrong = Path(args.wrong).read_text() if Path(args.wrong).is_file() else args.wrong

    atoms = load_atoms()
    if any(a["rule"] == spec["rule"] for a in atoms):
        return err(f"an atom with rule '{spec['rule']}' already exists (rules are unique)",
                   "pick a distinct rule, or edit the existing atom")
    new_id, new_order = next_id_order(atoms)
    atom = {
        "id": new_id, "rule": spec["rule"], "grader_type": spec["grader_type"],
        "name_pool": spec["name_pool"], "value_pool": spec["value_pool"],
        "difficulty": spec.get("difficulty", 5), "ladder_order": new_order,
        "prerequisites": spec.get("prerequisites", []),
        "ast_matcher_spec": spec.get("ast_matcher_spec", {}),
        "prompt_template": spec["prompt_template"], "run_spec": spec.get("run_spec"),
        "track": spec["track"], "category": spec["category"], "tier": spec["tier"],
        "complexity": spec["complexity"],
    }
    # Carry through the rest of the spec. Listed explicitly rather than merged
    # wholesale so a new curriculum field has to be declared in OPTIONAL_FIELDS
    # before `add` will write it -- the allowlist is the point, the silence was
    # the bug.
    for field in OPTIONAL_FIELDS:
        if field in spec and field not in atom:
            atom[field] = spec[field]
    # BEFORE the gradeability gate, because the gate cannot see this. The gate
    # grades the reference answer, which defines the name itself and so passes --
    # exactly how A451 shipped a prompt promising a UNITS nobody supplied.
    keeps_promises, gaps = promise_gap({**atom, "example": {"correct": correct}})
    if not keeps_promises:
        print("error: prompt promises a name nothing defines — atom NOT written")
        emit(toon([{"gap": g} for g in gaps], ["gap"], "broken_promises"))
        emit("help[1]: Either tell the learner to DEFINE the name, or supply it as a "
             "run_spec preamble line (an `asserts` entry not starting with `assert`)")
        return 1
    alternatives = [Path(a).read_text() if Path(a).is_file() else a for a in args.alternative or []]
    passed, notes = gate(atom, correct, wrong)
    notes = notes + alternatives_gate(atom, correct, wrong, alternatives)
    passed = passed and not notes
    if not passed:
        print("error: gradeability gate FAILED — atom NOT written")
        emit(toon([{"issue": n} for n in notes], ["issue"], "gate_failures"))
        return 1
    # Harvest AFTER the gate: the structures are read from a solution that has
    # been EXECUTED and proven to pass, so the metadata can never describe code
    # that does not work. This is the whole reason the harvest lives here rather
    # than in a separate pass over the curriculum — nowhere else has a verified
    # solution in hand.
    # Substitute the placeholders before parsing. Answers are authored with
    # {name}/{value} so they do not hardcode the drawn identifier (the gate does
    # the same before grading) — left in place they are a syntax error, and the
    # harvest would silently return nothing.
    # Named for what it IS: a fact about the reference solution, not about the
    # atom. Measured on two legitimate top-k solutions, the harvested sets share
    # ZERO terms (Counter+comprehension vs heap+defaultdict+for-loop) — so a
    # briefing must say "the reference solution uses...", and a query for "atoms
    # that use a heap" must not be read as "atoms that REQUIRE a heap".
    reference_structures = harvest_structures(_resolve_placeholders(correct, atom))
    if reference_structures:
        atom["reference_structures"] = reference_structures
    # Keep the pair that just passed the gate. Storing only the harvested terms
    # threw away the evidence: a later question ("what does this atom actually
    # require?", "is this still gradeable?") had nothing to re-run, and the
    # vocabulary is too coarse to reconstruct it -- `decorator` cannot tell
    # @property from @runtime_checkable. The pair makes every atom replayable.
    atom["example"] = stored_example(correct, wrong, alternatives)
    atoms.append(atom)
    save_atoms(atoms)
    emit(f"added: {{id: {new_id}, rule: {atom['rule']}, track: {atom['track']}, ladder_order: {new_order}}}")
    emit("gate: correct PASSED, wrong FAILED")
    emit(f"reference_structures: {', '.join(reference_structures) or '(none in vocabulary)'}")
    emit("example: stored (correct+wrong), replayable by test_all_atoms_gradeable")
    emit("help[1]: Run `atomctl sync` to import into the live DB (safe UPSERT + memory_state)")
    return 0


def cmd_recall(args) -> int:
    atoms = load_atoms()
    intro = next((a for a in atoms if a["id"] == args.from_id), None)
    if intro is None:
        return err(f"no intro atom with id {args.from_id}", "Run `atomctl leak --top 20` to find high-leak intros")
    if intro.get("grader_type") != "run" or not isinstance(intro.get("run_spec"), dict):
        return err("recall siblings currently supported only for run atoms with a run_spec",
                   "pick a run-grader intro atom")
    if not args.prompt:
        return err("a goal-first --prompt is required (state the GOAL, not the mechanism)",
                   'atomctl recall --from 123 --prompt "make it sort like its numbers…" --correct ok.py --wrong bad.py', 2)
    # A recall sibling solves the same problem as its intro, so it inherits the
    # cost -- unless the author passes one (the sibling may teach another way).
    if args.complexity:
        complexity = json.loads(Path(args.complexity).read_text())
    elif "complexity" in intro:
        complexity = intro["complexity"]
    else:
        return err(f"intro atom {intro['id']} has no complexity to inherit",
                   "pass --complexity c.json, or run `atomctl complexity set` on the intro first", 2)
    problems = complexity_problems(complexity)
    if problems:
        return err("invalid complexity: " + "; ".join(problems), "", 2)
    # derive: reuse asserts, strip mechanism from signature, prereq+track inherited
    run_spec = dict(intro["run_spec"])
    run_spec["signature"] = args.signature or f"# author {{name}} (recall of {intro['rule']})"
    new_id, new_order = next_id_order(atoms)
    sibling = {
        "id": new_id, "rule": f"{intro['rule']}-recall", "grader_type": "run",
        "name_pool": intro["name_pool"], "value_pool": intro["value_pool"],
        "difficulty": min(10, intro.get("difficulty", 5) + 1), "ladder_order": new_order,
        "prerequisites": [intro["id"]], "ast_matcher_spec": {}, "run_spec": run_spec,
        "prompt_template": args.prompt, "track": intro.get("track", "general-purpose"),
        "category": intro.get("category", "Other"), "tier": "medium",
        "complexity": complexity,
    }
    correct = Path(args.correct).read_text() if Path(args.correct).is_file() else args.correct
    wrong = Path(args.wrong).read_text() if Path(args.wrong).is_file() else args.wrong
    passed, notes = gate(sibling, correct, wrong)
    if not passed:
        print("error: recall sibling FAILED the gradeability gate — NOT written")
        emit(toon([{"issue": n} for n in notes], ["issue"], "gate_failures"))
        return 1
    # Keep the pair that just passed the gate, exactly as `add` does — a recall
    # sibling is a real atom and examples are mandatory for every one of them.
    sibling["example"] = {"correct": correct, "wrong": wrong}
    structures = harvest_structures(_resolve_placeholders(correct, sibling))
    if structures:
        sibling["reference_structures"] = structures
    atoms.append(sibling)
    save_atoms(atoms)
    emit(f"added: {{id: {new_id}, rule: {sibling['rule']}, prereq: [{intro['id']}], track: {sibling['track']}}}")
    emit("gate: correct PASSED, wrong FAILED")
    emit("example: stored (correct+wrong), replayable by test_all_atoms_gradeable")
    emit("help[1]: Run `atomctl sync` to import into the live DB")
    return 0


def cmd_backfill(args) -> int:
    """Record reference_structures for atoms, from EXECUTED solutions.

    Solutions were never stored, so the structures an existing atom uses are
    unknown. This reads a batch of `{id, solution}` pairs, runs each one through
    the same gradeability grader `add` uses, and records structures ONLY for the
    ones that actually pass. An unverified solution contributes nothing — that
    is what makes agent-written backfill defensible rather than a guess.

    Idempotent: an atom that already carries reference_structures is skipped
    unless --force, so a re-run costs nothing and cannot churn the curriculum.
    """
    batch_path = Path(args.batch)
    if not batch_path.is_file():
        return err(f"batch file not found: {args.batch}",
                   'expected JSON: [{"id": 266, "solution": "def {name}(...): ..."}]', 2)
    try:
        batch = json.loads(batch_path.read_text())
    except json.JSONDecodeError as exc:
        return err(f"batch is not valid JSON: {exc}")

    atoms = load_atoms()
    by_id = {a["id"]: a for a in atoms}
    recorded = skipped = rejected = missing = 0
    failures: list[dict] = []

    for entry in batch:
        atom_id = entry.get("id")
        atom = by_id.get(atom_id)
        if atom is None:
            missing += 1
            continue
        # Keyed on the example, not the harvested terms: an atom can carry
        # structures from before examples were stored, and skipping it then
        # would leave the very gap this backfill exists to close.
        if atom.get("example") and not args.force:
            skipped += 1
            continue
        solution = entry.get("solution", "")
        # The gate, not a promise: the solution must PASS the atom's own grader
        # before anything it contains is believed.
        #
        # Older atoms (64-100) hardcode a real function name in their signature
        # and asserts instead of {name}, so a {name}-defined solution never
        # matches what they call. Retry once with the placeholder replaced by the
        # first pool name — the same substitution the assembler makes.
        passed, reason = _run_grader(atom, solution)
        if not passed and "{name}" in solution:
            passed, reason = _run_grader(atom, _resolve_placeholders(solution, atom))
        if not passed:
            rejected += 1
            failures.append({"id": atom_id, "rule": atom["rule"], "why": reason[:60]})
            continue
        found = harvest_structures(_resolve_placeholders(solution, atom))
        if found:
            atom["reference_structures"] = found
        # Store the verified pair, not just what was harvested from it. A wrong
        # answer is optional here (older batches carry solutions only), but when
        # one is supplied it has already been gated, so it is worth keeping.
        example = {"correct": solution}
        if entry.get("wrong"):
            example["wrong"] = entry["wrong"]
        atom["example"] = example
        recorded += 1

    if recorded:
        save_atoms(atoms)

    emit(f"backfill: {recorded} recorded, {skipped} already had an example, "
         f"{rejected} rejected by the grader, {missing} unknown ids")
    if failures:
        emit(toon(failures[:10], ["id", "rule", "why"], "rejected"))
        emit("note: a rejected solution records NOTHING — no example, no structures")
    return 0


def cmd_complexity_set(args) -> int:
    """Write the complexity field for existing atoms, all or nothing.

    The backfill path for the 510 atoms that predate the field. Every entry is
    validated before any is written: a half-applied batch would leave the file
    in a state no single command produced, and the next run could not tell
    which entries landed.
    """
    batch = json.loads(Path(args.batch).read_text())
    atoms = load_atoms()
    by_id = {a["id"]: a for a in atoms}
    failures = []
    for entry in batch:
        atom_id = entry.get("id")
        if atom_id not in by_id:
            failures.append({"id": atom_id, "problem": "unknown id"})
            continue
        for problem in complexity_problems(entry.get("complexity")):
            failures.append({"id": atom_id, "problem": problem})
    if failures:
        print(f"error: {len(failures)} problem(s) — nothing written")
        emit(toon(failures, ["id", "problem"], "invalid"))
        return 1
    for entry in batch:
        by_id[entry["id"]]["complexity"] = entry["complexity"]
    save_atoms(atoms)
    emit(f"complexity: {len(batch)} atom(s) written")
    emit("help[1]: Run `atomctl complexity missing` to see what is left")
    return 0


#: What `replace` may change on an existing atom: how it is graded and asked,
#: and, in a language on rungs (E13), its rung. Identity (id, rule), placement
#: (ladder_order, prerequisites) and filing (track, category, tier) stay with
#: the atom, so progress keyed on it stays true.
REPLACEABLE_FIELDS = ("grader_type", "run_spec", "ast_matcher_spec", "prompt_template",
                      "difficulty")


def cmd_replace(args) -> int:
    """Re-grade existing atoms under new checks, all or nothing.

    Each batch entry is ``{"id": N, <replaceable fields>..., "example"?:
    {"correct"?, "wrong"?, "alternatives"?}}``; the example keys given replace
    the stored ones, the others (alternatives included) are kept. The patched
    atom must keep its promises and pass the same gradeability gate as ``add``,
    against the stored example pair unless the entry brings a new one, and
    every alternative must pass too. Nothing is written unless every entry
    passes: a half-applied batch is a state no single command produced.
    """
    batch = json.loads(Path(args.batch).read_text())
    atoms = load_atoms()
    by_id = {a["id"]: a for a in atoms}
    failures = []
    patched = {}
    for entry in batch:
        atom_id = entry.get("id")
        if atom_id not in by_id:
            failures.append({"id": atom_id, "problem": "unknown id"})
            continue
        replaceable = {"id", "example", *REPLACEABLE_FIELDS} - (set() if RUNGS else {"difficulty"})
        unknown = sorted(set(entry) - replaceable)
        if unknown:
            failures.append({"id": atom_id, "problem": f"not replaceable: {', '.join(unknown)}"})
            continue
        atom = {**by_id[atom_id], **{f: entry[f] for f in REPLACEABLE_FIELDS if f in entry}}
        refusal = rung_refusal(atom)
        if refusal:
            failures.append({"id": atom_id, "problem": refusal})
            continue
        stored = atom.get("example") or {}
        example = {**stored, **(entry.get("example") or {})}
        correct, wrong = example.get("correct"), example.get("wrong")
        alternatives = example.get("alternatives")
        if not correct or not wrong:
            failures.append({"id": atom_id, "problem": "no example pair to gate against"})
            continue
        keeps_promises, gaps = promise_gap({**atom, "example": {"correct": correct}})
        failures.extend({"id": atom_id, "problem": gap} for gap in gaps)
        passed, notes = gate(atom, correct, wrong)
        failures.extend({"id": atom_id, "problem": note} for note in notes)
        others = alternatives_gate(atom, correct, wrong, alternatives) if passed else []
        failures.extend({"id": atom_id, "problem": note} for note in others)
        if keeps_promises and passed and not others:
            atom["example"] = stored_example(correct, wrong, alternatives)
            patched[atom_id] = atom
    if failures:
        print(f"error: {len(failures)} problem(s) — nothing written")
        emit(toon(failures, ["id", "problem"], "replace_failures"))
        return 1
    for atom_id, atom in patched.items():
        by_id[atom_id].clear()
        by_id[atom_id].update(atom)
    save_atoms(atoms)
    emit(f"replaced: {len(patched)} atom(s) ({', '.join(map(str, patched))})")
    emit("gate: every correct PASSED, every wrong FAILED")
    emit("help[1]: Run `atomctl sync` to import into the live DB (safe UPSERT + memory_state)")
    return 0


def cmd_complexity_missing(args) -> int:
    atoms = load_atoms()
    scope = [a for a in atoms if not args.category or a.get("category") == args.category]
    missing = [a for a in scope if "complexity" not in a]
    emit(f"complexity missing: {len(missing)} of {len(scope)}")
    if missing:
        emit(toon(missing[:20], ["id", "rule", "category"], "missing"))
        return 1
    return 0


def cmd_respace(args) -> int:
    """Re-space ladder_order to multiples of ORDER_GAP, preserving the order.

    A one-time migration off the old dense sequence. Rewrites only the JSON (the
    source of truth); `sync` carries it to the DB, which no longer rejects the
    transient duplicates a renumber passes through.
    """
    atoms = load_atoms()
    if not atoms:
        return err("no atoms found", f"expected {ATOMS_JSON}")
    ordered = sorted(atoms, key=lambda a: (a["ladder_order"], a["id"]))
    already = all(
        a["ladder_order"] == (i + 1) * ORDER_GAP for i, a in enumerate(ordered)
    )
    if already:
        emit(f"respace: already spaced by {ORDER_GAP} — nothing to do")
        return 0
    if args.dry_run:
        head = [
            {"id": a["id"], "rule": a["rule"], "from": a["ladder_order"],
             "to": (i + 1) * ORDER_GAP}
            for i, a in enumerate(ordered[:5])
        ]
        emit(toon(head, ["id", "rule", "from", "to"], "respace_preview"))
        emit(f"would respace {len(ordered)} atoms to {ORDER_GAP}..{len(ordered) * ORDER_GAP}")
        return 0
    for index, atom in enumerate(ordered):
        atom["ladder_order"] = (index + 1) * ORDER_GAP
    save_atoms(ordered)
    emit(f"respaced: {len(ordered)} atoms -> {ORDER_GAP}..{len(ordered) * ORDER_GAP} (gap {ORDER_GAP})")
    emit("help[1]: run `atomctl sync` to carry the new spacing into the DB")
    return 0


def create_database() -> str:
    """Create, mark and seed a missing DB the way a first sidecar boot does.

    A new language's DB folder is not kept by git, so on a fresh clone `sync`
    met no file and failed with "unable to open database file" until the app
    had launched that language's sidecar once. The same `ExerciseDB.migrate()`
    the sidecar runs is the only creator, so the two cannot disagree about the
    schema or the mark. Returns the failure's last stderr line, or "".
    """
    DB.parent.mkdir(parents=True, exist_ok=True)
    script = (
        f"import sys; sys.path.insert(0, {str(SIDECAR_SRC)!r});"
        "from pathlib import Path;"
        "from pyladder_sidecar.curriculum_root import CurriculumRoot;"
        "from pyladder_sidecar.exercise_db import ExerciseDB;"
        f"db = ExerciseDB(Path({str(DB)!r}), curriculum=CurriculumRoot(Path({str(CURRICULUM_ROOT)!r}), "
        f"frozenset({list(SUBJECTS)!r})), expected_language={LANGUAGE!r});"
        "db.migrate(); db.close()"
    )
    proc = subprocess.run([str(VENV_PY), "-c", script], capture_output=True, text=True, check=False)
    if proc.returncode != 0:
        lines = (proc.stderr or "unknown").strip().splitlines()
        return lines[-1] if lines else "unknown"
    return ""


def cmd_sync(_args) -> int:
    # Uniqueness is no longer a DB constraint (it blocked valid mid-import
    # renumbering), so it is asserted HERE — where a clash names the atoms
    # instead of aborting the import part-way through.
    duplicates = duplicate_orders(load_atoms())
    if duplicates:
        return err(f"duplicate ladder_order values: {duplicates}",
                   "two atoms share a rung and would sort arbitrarily — "
                   "run `atomctl respace` or fix the JSON; NOT importing")

    if not DB.is_file():
        failure = create_database()
        if failure:
            return err(f"could not create {DB}: {failure}", "is the venv intact?")
        emit(f"created: {DB} (marked {LANGUAGE}, seeded from {ATOMS_JSON.name})")

    # Version guard: refuse if the DB schema would trigger a destructive reseed.
    guard = subprocess.run(
        [str(VENV_PY), "-c",
         f"import sys; sys.path.insert(0, r'{SIDECAR_SRC}');"
         "import sqlite3; from pyladder_sidecar.exercise_db import SCHEMA_VERSION;"
         f"c=sqlite3.connect(r'{DB}'); uv=c.execute('PRAGMA user_version').fetchone()[0];"
         "print(uv, SCHEMA_VERSION)"],
        capture_output=True, text=True)
    if guard.returncode != 0:
        return err(f"could not read schema version: {(guard.stderr or '').strip().splitlines()[-1:]}",
                   "is the DB present and the venv intact?")
    uv, sv = map(int, guard.stdout.split())
    if uv != sv:
        return err(f"schema version mismatch (db user_version={uv}, code SCHEMA_VERSION={sv})",
                   "syncing now would risk a reseed — resolve the version skew first; NOT importing")

    # Timestamped backup before any DB write (best-effort, no Date in-tool -> use import tool side).
    backup = DB.with_name(DB.name + ".atomctl-bak")
    backup.write_bytes(DB.read_bytes())

    proc = subprocess.run([str(VENV_PY), str(IMPORT_TOOL), str(ATOMS_JSON), str(DB),
                           *_forwarded()], capture_output=True, text=True)
    if proc.returncode != 0:
        return err(f"import failed: {(proc.stderr or proc.stdout).strip()}",
                   f"DB backup preserved at {backup.name}")
    emit(f"synced: {proc.stdout.strip()}")
    emit(f"backup: {backup.name}")
    emit("guard: schema version unchanged; UPSERT preserved memory_state (progress)")
    return 0


# ------------------------------------------------------------------ undo

def cmd_undo(args) -> int:
    """Remove the atom's newest attempt and the review it caused."""
    script = (
        f"import sys, json; sys.path.insert(0, r'{SIDECAR_SRC}')\n"
        "from datetime import UTC, datetime\n"
        "from pathlib import Path\n"
        "from pyladder_sidecar.curriculum_root import CurriculumRoot\n"
        "from pyladder_sidecar.exercise_db import ExerciseDB\n"
        "from pyladder_sidecar.scheduler import Scheduler\n"
        "from pyladder_sidecar.undo import NothingToUndo, undo_last_attempt\n"
        f"root = CurriculumRoot(Path(r'{CURRICULUM_ROOT}'), frozenset({list(SUBJECTS)!r}))\n"
        f"db = ExerciseDB(Path(r'{DB}'), curriculum=root, expected_language={LANGUAGE!r})\n"
        "db.migrate()\n"
        "try:\n"
        f"    r = undo_last_attempt(db, Scheduler(), {int(args.id)}, now=datetime.now(UTC),"
        f" apply={not args.dry_run})\n"
        "except NothingToUndo as e:\n"
        "    print(json.dumps({'refused': str(e)})); sys.exit(0)\n"
        "print(json.dumps(r))\n"
    )
    proc = subprocess.run([str(VENV_PY), "-c", script], capture_output=True, text=True, check=False)
    if proc.returncode != 0:
        return err(f"undo failed: {(proc.stderr or proc.stdout).strip().splitlines()[-1:]}",
                   "is the DB present and the venv intact?")
    result = json.loads(proc.stdout)
    if "refused" in result:
        return err(result["refused"], "nothing was changed")
    verb = "would undo" if args.dry_run else "undone"
    emit(f"{verb}: A{result['atom_id']} attempt at {result['undone_ts']} "
         f"({'pass' if result['passed'] else 'fail'})")
    if result["stability"] is None:
        emit("schedule: new (no attempts left)")
    else:
        emit(f"schedule: stability {result['stability']:.2f}d, "
             f"difficulty {result['difficulty']:.2f}, due {result['due']}")
    emit(f"attempts left: {result['attempts_left']}")
    if args.dry_run:
        emit("dry run: nothing written — run without --dry-run to apply")
    else:
        emit("log: the removed attempt is kept in undone_attempts")
    return 0


# ------------------------------------------------------------------ snapshot

SNAP_ROOT = Path.home() / "pyladder-snapshots"


class SnapshotMismatch(Exception):
    """The backup copy does not hold the same rows as its source."""


def _table_counts(connection: sqlite3.Connection) -> dict[str, int]:
    tables = [row[0] for row in connection.execute(
        "SELECT name FROM sqlite_master WHERE type = 'table' ORDER BY name")]
    return {t: int(connection.execute(f'SELECT COUNT(*) FROM "{t}"').fetchone()[0]) for t in tables}


def backup_database(source: Path, target: Path) -> dict[str, int]:
    """Copy ``source`` into ``target`` with the SQLite backup API; return verified row counts.

    The source is opened read-only, so the snapshot can never write to the live DB.
    The backup API reads through the WAL, which a file copy does not: rows that are
    not checkpointed yet live only in ``-wal``. Every table's row count in the copy
    must match the source, or this raises ``SnapshotMismatch``.
    """
    reader = sqlite3.connect(f"file:{quote(str(source))}?mode=ro", uri=True)
    writer = sqlite3.connect(target)
    try:
        reader.backup(writer)
        expected = _table_counts(reader)
        copied = _table_counts(writer)
    finally:
        writer.close()
        reader.close()
    if copied != expected:
        diff = {t: (expected.get(t), copied.get(t))
                for t in expected.keys() | copied.keys() if expected.get(t) != copied.get(t)}
        raise SnapshotMismatch(f"source vs copy row counts differ: {diff}")
    return copied


def cmd_snapshot(_args) -> int:
    """Dated, WAL-safe, verified backup of content + progress + code. One call."""
    from datetime import datetime  # local import: only this verb needs wall-clock time

    if not DB.is_file():
        return err(f"DB not found at {DB}", "nothing to snapshot")

    stamp = datetime.now().strftime("%Y-%m-%d_%H%M")
    snap = SNAP_ROOT / stamp
    snap.mkdir(parents=True, exist_ok=True)

    # 1. Backup-API copy from a read-only source, verified table by table. Every
    #    later read uses this copy, so the live DB is opened once, read-only.
    copy = snap / "pyladder-exercises.sqlite3"
    try:
        table_counts = backup_database(DB, copy)
    except SnapshotMismatch as mismatch:
        return err(str(mismatch), "do not trust this snapshot; inspect the live DB")

    # 1b. Every other registered language's DB, the same way (C8). Each one is
    #     a learner's progress too, and a snapshot that skips it is a false alarm
    #     of safety.
    languages_captured: list[str] = []
    for other in _language.load_registry(REGISTRY).values():
        if other.id == LANGUAGE or not other.database.is_file():
            continue
        try:
            _language.checked(other.database, other)
            target = snap / "languages" / other.id / other.database.name
            target.parent.mkdir(parents=True, exist_ok=True)
            counts = backup_database(other.database, target)
        except (SystemExit, SnapshotMismatch) as failure:
            return err(f"{other.id}: {failure}", "do not trust this snapshot; inspect that DB")
        languages_captured.append(f"{other.id} ({len(counts)} tables)")

    def _sql(query: str) -> str:
        proc = subprocess.run(["sqlite3", str(copy), query], capture_output=True, text=True)
        return proc.stdout.strip()

    # 2. Content + progress captures (two independent, restorable forms).
    dump = subprocess.run(["sqlite3", str(copy), ".dump"], capture_output=True, text=True)
    (snap / "pyladder-db.sql").write_text(dump.stdout)
    if ATOMS_JSON.is_file():
        (snap / "atoms-live.json").write_text(ATOMS_JSON.read_text())

    # 3. Greppable/diffable exports — the key artifacts for detecting future loss.
    def dump_csv(name: str, query: str) -> int:
        proc = subprocess.run(["sqlite3", "-header", "-csv", str(copy), query],
                              capture_output=True, text=True)
        (snap / name).write_text(proc.stdout)
        return max(0, proc.stdout.count("\n") - 1)

    reviewed = dump_csv("progress-reviewed.csv",
        "SELECT m.atom_id, a.rule, a.track, a.tier, m.stability, m.last_review, m.due "
        "FROM memory_state m JOIN atoms a ON a.id=m.atom_id "
        "WHERE m.last_review IS NOT NULL ORDER BY m.atom_id")
    attempts = dump_csv("attempts.csv",
        "SELECT attempt_id, atom_id, ts, passed, wpm, corrections, pauses, seconds "
        "FROM attempts ORDER BY ts")
    dump_csv("daily-activity.csv",
        "SELECT substr(ts,1,10) day, COUNT(*) attempts, SUM(passed) passed "
        "FROM attempts GROUP BY day ORDER BY day")

    # 4. Git state (what code was live).
    def git(args_: list[str]) -> str:
        return subprocess.run(["git", "-C", str(REPO)] + args_,
                              capture_output=True, text=True).stdout.strip()
    (snap / "git-HEAD.txt").write_text(git(["rev-parse", "HEAD"]) + "\n" + git(["branch", "--show-current"]))
    (snap / "git-log.txt").write_text(git(["log", "--oneline", "-15"]))

    # 5. Facts for STATUS.md.
    atoms_n = _sql("SELECT COUNT(*) FROM atoms")
    total_attempts = _sql("SELECT COUNT(*) FROM attempts")
    total_passes = _sql("SELECT COALESCE(SUM(passed),0) FROM attempts")
    schema_v = _sql("PRAGMA user_version")
    today = datetime.now().strftime("%Y-%m-%d")
    today_row = _sql(f"SELECT COUNT(*)||','||COALESCE(SUM(passed),0) FROM attempts WHERE substr(ts,1,10)='{today}'")
    t_att, t_pass = (today_row.split(",") + ["0", "0"])[:2]

    (snap / "STATUS.md").write_text(
        f"# PyLadder Snapshot — {stamp}\n\n"
        f"Backup-API copy (row counts verified) of content + progress + code.\n\n"
        f"## Today ({today})\n- Attempts: {t_att} ({t_pass} passed)\n\n"
        f"## Overall\n"
        f"| Atoms | Reviewed | Attempts | Passes | Schema |\n|---|---|---|---|---|\n"
        f"| {atoms_n} | {reviewed} | {total_attempts} | {total_passes} | {schema_v} |\n\n"
        f"## Files\n"
        f"- `pyladder-exercises.sqlite3` — DB copy (backup API, WAL included, counts verified)\n"
        f"- `pyladder-db.sql` — restorable SQL dump\n"
        f"- `atoms-live.json` — curriculum source of truth\n"
        f"- `progress-reviewed.csv` ({reviewed} rows) — diff across snapshots to detect loss\n"
        f"- `attempts.csv` ({attempts} rows), `daily-activity.csv`\n"
        f"- `git-HEAD.txt`, `git-log.txt`\n\n"
        f"## Restore\n```\npkill -f pyladderd\n"
        f"cp {snap}/pyladder-exercises.sqlite3 {DB}\n```\n\n"
        f"## Detect loss later\n```\n"
        f"diff <(cut -d, -f1 OLD/progress-reviewed.csv) <(cut -d, -f1 NEW/progress-reviewed.csv)\n```\n"
    )

    # 6. Verify the two DB captures agree (catch the WAL-timing trap).
    file_rev = _sql("SELECT COUNT(*) FROM memory_state WHERE last_review IS NOT NULL")
    dump_ok = subprocess.run(
        ["sqlite3", ":memory:"], input=dump.stdout + "\nSELECT COUNT(*) FROM memory_state WHERE last_review IS NOT NULL;",
        capture_output=True, text=True)
    dump_rev = (dump_ok.stdout.strip().splitlines() or ["?"])[-1]

    emit(f"snapshot: {snap}")
    emit(f"captured: {{atoms: {atoms_n}, reviewed: {reviewed}, attempts: {total_attempts}}}")
    emit(f"verified: {len(table_counts)} tables, row counts match the source")
    if languages_captured:
        emit(f"also captured: {', '.join(languages_captured)} under languages/")
    if str(file_rev) == str(dump_rev):
        emit(f"verified: file-copy and SQL-dump agree ({file_rev} reviewed)")
    else:
        emit(f"WARNING: file-copy ({file_rev}) != SQL-dump ({dump_rev}) reviewed — inspect before trusting")
        return 1
    emit(f"help[1]: `diff` progress-reviewed.csv against an older snapshot to detect lost progress")
    return 0


# ------------------------------------------------------------------ argparse

def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="atomctl", description=DESC, add_help=True)
    _language.add_arguments(p)
    sub = p.add_subparsers(dest="cmd")

    pl = sub.add_parser("leak", help="score how much of the answer the prompt reveals (0-100)")
    pl.add_argument("--id", type=int, help="score one atom by id")
    pl.add_argument("--track", help="restrict the ranked view to a track")
    pl.add_argument("--top", type=int, default=20, help="how many to rank (default 20)")
    pl.add_argument("--full", action="store_true", help="with --id, also print the full prompt")
    pl.set_defaults(func=cmd_leak)

    pm = sub.add_parser("promises", help="find prompts that name a global nothing defines")
    pm.add_argument("--id", type=int, help="check one atom by id")
    pm.add_argument("--full", action="store_true", help="with --id, also print the full prompt")
    pm.set_defaults(func=cmd_promises)

    pa = sub.add_parser("add", help="author one atom from a JSON spec (gated on gradeability)")
    pa.add_argument("--spec", required=True, help="path to the atom JSON spec")
    pa.add_argument("--correct", required=True, help="path/inline: a KNOWN-CORRECT answer (must pass)")
    pa.add_argument("--wrong", required=True, help="path/inline: a KNOWN-WRONG answer (must fail)")
    pa.add_argument("--alternative", action="append",
                    help="path/inline: another correct answer (must pass); repeatable")
    pa.add_argument("--allow-new", action="store_true",
                    help="permit a category/track/tier no atom uses yet (deliberate, not a typo)")
    pa.set_defaults(func=cmd_add)

    pr = sub.add_parser("recall", help="derive a recall-tier sibling from an intro atom")
    pr.add_argument("--from", dest="from_id", type=int, required=True, help="intro atom id")
    pr.add_argument("--prompt", required=True, help="goal-first prompt (state the GOAL, not the mechanism)")
    pr.add_argument("--signature", help="bare run_spec signature (mechanism stripped)")
    pr.add_argument("--correct", required=True, help="a KNOWN-CORRECT answer (must pass)")
    pr.add_argument("--wrong", required=True, help="a KNOWN-WRONG answer (must fail)")
    pr.add_argument("--complexity", help="JSON file with the sibling's complexity (default: inherit the intro's)")
    pr.set_defaults(func=cmd_recall)

    pb = sub.add_parser("backfill", help="record reference_structures from executed solutions")
    pb.add_argument("--batch", required=True, help="JSON [{id, solution}] — solutions are GRADED first")
    pb.add_argument("--force", action="store_true", help="re-harvest atoms that already have structures")
    pb.set_defaults(func=cmd_backfill)

    pe = sub.add_parser("replace", help="re-grade existing atoms under new checks (gated, all or nothing)")
    pe.add_argument("--batch", required=True,
                    help='JSON list of {"id", grader_type/run_spec/ast_matcher_spec/prompt_template, "example"?: {correct?, wrong?, alternatives?}}')
    pe.set_defaults(func=cmd_replace)

    pp = sub.add_parser("respace", help=f"re-space ladder_order to multiples of {ORDER_GAP}")
    pp.add_argument("--dry-run", action="store_true", help="preview without writing")
    pp.set_defaults(func=cmd_respace)

    ps = sub.add_parser("sync", help="reconcile JSON<->DB via safe UPSERT (version-guarded)")
    ps.set_defaults(func=cmd_sync)

    pu = sub.add_parser("undo", help="remove an atom's last attempt and the review it caused")
    pu.add_argument("--id", type=int, required=True, help="atom id, e.g. 249")
    pu.add_argument("--dry-run", action="store_true", help="show what would change, write nothing")
    pu.set_defaults(func=cmd_undo)

    pc = sub.add_parser("complexity", help="write or audit the mandatory complexity field")
    csub = pc.add_subparsers(dest="complexity_verb", required=True)
    pcs = csub.add_parser("set", help="write complexity for existing atoms from a batch (all or nothing)")
    pcs.add_argument("--batch", required=True, help='JSON: [{"id": 7, "complexity": {...}}]')
    pcs.set_defaults(func=cmd_complexity_set)
    pcm = csub.add_parser("missing", help="list atoms without complexity; exit 1 while any remain")
    pcm.add_argument("--category", help="limit to one category")
    pcm.set_defaults(func=cmd_complexity_missing)

    pn = sub.add_parser("snapshot", help="dated, WAL-safe, verified backup of content+progress+code")
    pn.set_defaults(func=cmd_snapshot)
    return p


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    parser = build_parser()
    if not argv:
        return cmd_home(None)
    args = parser.parse_args(argv)
    if _language.explicit(args):
        _use(_language.from_args(args), args.registry)
    if not hasattr(args, "func"):
        return cmd_home(None)
    if args.func in (cmd_sync, cmd_undo, cmd_snapshot):
        try:
            _language.checked(DB, LANGUAGE)
        except SystemExit as refusal:
            return err(str(refusal.code), f"run with the --language that owns {DB.name}; "
                       "nothing was written")
    return args.func(args)


def _use(language: _language.Language, registry: Path | None) -> None:
    """Point every module path at ``language`` (tests patch the same names)."""
    global LANGUAGE, PLUGIN, CURRICULUM_ROOT, SUBJECTS, REGISTRY, ATOMS_JSON, DB, RUNGS
    LANGUAGE, PLUGIN, REGISTRY = language.id, language.plugin, registry
    RUNGS = language.curriculum.rungs
    CURRICULUM_ROOT = language.curriculum.root
    SUBJECTS = tuple(sorted(language.curriculum.subjects))
    ATOMS_JSON = language.curriculum.atoms_path()
    DB = language.database


def _forwarded() -> list[str]:
    flags = ["--language", LANGUAGE]
    return flags + (["--registry", str(REGISTRY)] if REGISTRY is not None else [])


if __name__ == "__main__":
    raise SystemExit(main())
