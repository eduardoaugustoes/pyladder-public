#!/usr/bin/env python3
"""Quality audit: the defects hostile reviews found in every slice, found by tools.

Five checks over one language's curriculum (PHP/Hack today), each named after
the defect class the B10-B16 reviews kept finding by hand:

``ladder`` (class B, closed world)
    Every concept code block, reference answer (and alternative) and deck
    snippet is parsed: php-parser for PHP (``plugins/php/audit_ast.php``), token
    rules for Hack (``patterns.HACK_RULES``). Each construct it uses (node
    kind, internal function, class, constant, type, modifier, syntax form)
    must be taught by a concept inside the item's transitive
    ``prerequisite_concepts`` closure, by the catalog ``plugins/php/teaches.json``
    (which credits a construct to the concept whose purpose is to teach it,
    plus the ``previews`` the design prescribes). A construct the catalog does
    not list is a finding too (``uncatalogued``), so the catalog cannot miss
    things in silence. A card's code is read whole first (a class split by a
    blank line), then chunk by chunk: a numbered listing without its numbers,
    lettered options one program each, a lone method inside a class. What
    still does not parse (prose, a cloze, a snippet that shows a syntax error)
    is listed in ``stats.php_unparsed`` with php-parser's message. Findings
    named in ``plugins/php/ladder_waivers.json`` (concept + construct) are
    moved to ``stats.waived``.

``dead-construct`` (class A)
    An atom's construct checks must not be satisfied by code that never runs.
    The reference answer is wrapped in ``if (false) { ... }``; every construct
    check that requires something (it fails on an empty answer, passes on the
    reference) and still passes on the wrapped copy is reported. The same run
    with ``Pyladder::$live`` set shows whether ``live: true``
    (``plugins/php/reachability.php``) would close it, and the reference is
    re-run live, so a reference whose construct the analysis calls dead (a
    false positive of the analysis, or a real defect) is reported too.

``cheat`` (class C)
    For every ``run`` atom, generated cheats must FAIL on every draw (fixture)
    of its name/value pools: ``empty`` (no code), ``echo-constant`` (print what
    the reference printed on draw 1), ``return-constant`` (``{name}`` returns
    what the reference returned on its first call in draw 1), ``return-table``
    (``{name}`` looks up every call the checks made on draw 1; reported only
    when it passes EVERY draw, since it passes draw 1 by construction),
    ``construct-free`` (the reference rewritten without a construct the prompt
    names: match to ternaries, ``??`` to isset, ``fn`` to a closure, a required
    call dropped, ...; ``audit_ast.php`` REWRITES), and ``ban-gap`` (static: the
    checks ban some constructs of a family that stand in for each other, such
    as if/ternary/match, but leave another, such as switch, open). A cheat
    that passes is reported.

``habit`` (class D)
    Every habit matcher of every concept is run over every reference answer
    and alternative (Hack through ``match_hack_habit``). A habit that fires on a
    correct answer of its own concept (the note that learner is shown) is
    reported; fires on other concepts' answers are counted in the stats.

``over-tight`` (class E)
    Every ``example.alternatives`` answer must pass on every draw, and every
    PHP ``run`` atom must carry at least one (``no-alternative``): an atom whose
    checks were never shown a second correct answer cannot show they are not
    over-tight. Other atoms with no alternatives (Hack, test-suite routes) are
    listed in the stats (informational).

Hack atoms are graded by hhvm, which this tool does not start: ``dead-construct``
and ``cheat`` skip them (counted under ``skipped``); ``ladder`` reads Hack by token
rules and ``habit`` uses the Hack matcher, both in process.

Modes: by default REPORT ONLY (exit 0) with counts per class and the top items;
``--strict`` exits 1 on any finding of the checks run (the stats lists are
informational and never fail; waived ladder findings are not findings).
``--json`` prints the whole report. The suite runs ``--strict`` over every
class, A to E (``tests/test_quality_audit.py``), since slice Q2.

Usage:
    quality_audit.py --language php [--json] [--strict] [--checks ladder,habit]
                     [--atoms 250-271] [--jobs 4]
"""

from __future__ import annotations

import argparse
import base64
import json
import re
import sys
from collections import defaultdict
from collections.abc import Iterable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "sidecar" / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import _language
from concept_graph import closures

from pyladder_sidecar import answer_gate, hack, plugins, predict
from pyladder_sidecar.concepts import habits_for
from pyladder_sidecar.exercise_db import Atom
from pyladder_sidecar.grader import Grader, GradeRequest
from pyladder_sidecar.plugins.base import run_payload
from pyladder_sidecar.plugins.php import patterns as php_patterns
from pyladder_sidecar.prompt_assembler import PromptAssembler

ATOMS = REPO / "curriculum" / "atoms-live.json"
CONCEPTS = REPO / "curriculum" / "concepts.json"
DECKS = REPO / "curriculum" / "decks"
PLUGIN = "python"

CHECKS = ("ladder", "dead-construct", "cheat", "habit", "over-tight")
CLASS_OF = {"dead-construct": "A", "ladder": "B", "cheat": "C", "habit": "D", "over-tight": "E"}
#: Draws an atom is judged on: the authoring draw first ("fixture 1"), then
#: seeds 0-3; repeats are judged once.
SEEDS = (answer_gate.AUTHORING_SEED, 0, 1, 2, 3)
#: Setup line that makes every construct check of a run reachability-aware.
LIVE_SETUP = "\\Pyladder::$live = true;"


def _use(language: _language.Language) -> None:
    global ATOMS, CONCEPTS, DECKS, PLUGIN
    ATOMS = language.curriculum.atoms_path()
    CONCEPTS = language.curriculum.concepts_path()
    DECKS = language.curriculum.decks_dir()
    PLUGIN = language.plugin


# ------------------------------------------------------------------ curriculum


@dataclass
class Curriculum:
    atoms: list[dict]
    concepts: list[dict]
    cards: list[tuple[str, dict]]
    owner: dict[int, str] = field(default_factory=dict)

    def __post_init__(self) -> None:
        for concept in self.concepts:
            for atom_id in concept.get("atoms", []):
                self.owner.setdefault(atom_id, concept["key"])


def load(atoms: Path | None = None, concepts: Path | None = None,
         decks: Path | None = None) -> Curriculum:
    atoms_doc = json.loads((atoms or ATOMS).read_text("utf-8"))
    concepts_doc = json.loads((concepts or CONCEPTS).read_text("utf-8"))
    concept_list = concepts_doc.get("concepts", []) if isinstance(concepts_doc, dict) else concepts_doc
    cards: list[tuple[str, dict]] = []
    folder = decks or DECKS
    for path in sorted(folder.glob("*.json")) if folder.is_dir() else []:
        deck = json.loads(path.read_text("utf-8"))
        cards.extend((path.name, card) for card in deck.get("cards", []))
    return Curriculum(atoms=atoms_doc, concepts=concept_list, cards=cards)


def to_atom(record: dict) -> Atom:
    return Atom(
        id=record.get("id", 9999), rule=record["rule"], grader_type=record["grader_type"],
        name_pool=record["name_pool"], value_pool=record["value_pool"],
        difficulty=record.get("difficulty", 5), ladder_order=record.get("ladder_order", 9999),
        prerequisites=record.get("prerequisites", []),
        ast_matcher_spec=record.get("ast_matcher_spec", {}),
        prompt_template=record["prompt_template"], run_spec=record.get("run_spec"),
        track=record.get("track", "general-purpose"), category=record.get("category", "Other"),
        tier=record.get("tier", "medium"),
    )


def draws(record: dict) -> list[tuple[Any, Any]]:
    """The distinct (name, value) draws of ``record``, fixture 1 first."""
    assembler = PromptAssembler()
    atom = to_atom(record)
    seen: list[tuple[Any, Any]] = []
    for seed in SEEDS:
        prompt = assembler.assemble(atom, seed)
        if (prompt.name, prompt.value) not in seen:
            seen.append((prompt.name, prompt.value))
    return seen


def is_hack_atom(record: dict) -> bool:
    run_spec = record.get("run_spec") or {}
    return record.get("grader_type") in hack.ROUTES or run_spec.get("runtime") == predict.HHVM


def correct_answers(record: dict) -> list[tuple[str, str]]:
    """``(label, source)`` for the reference answer and each alternative."""
    example = record.get("example") or {}
    answers = [("correct", str(example.get("correct") or ""))]
    answers += [(f"alternative {i + 1}", str(alt))
                for i, alt in enumerate(example.get("alternatives") or [])]
    return [(label, source) for label, source in answers if source.strip()]


def finding(check: str, item: str, detail: str, **extra: Any) -> dict:
    return {"check": check, "class": CLASS_OF[check], "item": item, "detail": detail, **extra}


# ------------------------------------------------------------------ 1. ladder


@dataclass
class Item:
    label: str
    concept: str | None
    source: str
    dialect: str  # "php" or "hack"
    #: Other readings of ``source`` tried in order when it does not parse;
    #: each is a list of programs that must all parse (a card's lettered
    #: options are one program each).
    variants: list[list[str]] = field(default_factory=list)
    #: A card chunk read on its own only when the run of chunks it belongs to
    #: (the item labelled ``part_of``) does not parse as one program.
    part_of: str | None = None


#: The waiver list of the ladder check (`ladder_waivers.json`): findings
#: (concept + construct) excused by name, each with its reason.
WAIVERS = Path(php_patterns.__file__).with_name("ladder_waivers.json")


def load_waivers(path: Path | None = None) -> dict[tuple[str, str], str]:
    target = path or WAIVERS
    if not target.is_file():
        return {}
    rows = json.loads(target.read_text("utf-8")).get("waivers") or []
    return {(row["concept"], row["feature"]): row["reason"] for row in rows}


def _code_chunks(text: str) -> list[str]:
    """The parts of a card's text that may be code: blank-line separated blocks."""
    return [chunk for chunk in re.split(r"\n\s*\n", text) if chunk.strip()]


def _looks_like_code(chunk: str) -> bool:
    return bool(re.search(r"[;{}]|==>|^\s*<<|^\s*\$", chunk, re.MULTILINE))


_OPTION = re.compile(r"^\s*[A-F][):]\s+")
_NUMBERED = re.compile(r"^\s*\d+ ?")
_MEMBER = re.compile(r"^\s*(?:/\*\*.*?\*/\s*)?(?:(?:public|protected|private|static|abstract|final)\s+)+"
                     r"(?:function|const|readonly|\??[\w\\]+\s+\$|\$)", re.DOTALL)
#: The class a card's lone method or property is read inside; its own node
#: is not a construct of the card.
FRAGMENT_CLASS = "PyladderFragment"


def card_readings(chunk: str) -> list[list[str]]:
    """Ways to read a card chunk that does not parse as it stands: a numbered
    listing without its line numbers, lettered options (``A) ...``, ``B: ...``)
    one program each, and a class member shown alone inside a class."""
    lines = [line for line in chunk.splitlines() if line.strip()]
    readings: list[list[str]] = []
    if lines and all(_NUMBERED.match(line) for line in lines):
        readings.append(["\n".join(_NUMBERED.sub("", line, count=1) for line in chunk.splitlines())])
    if lines and _OPTION.match(lines[0]):
        options: list[list[str]] = []
        for line in chunk.splitlines():
            if _OPTION.match(line):
                options.append([_OPTION.sub("", line, count=1)])
            elif options:
                options[-1].append(line)
        # An option may be a bare expression (`A) array_map($f, $gen)`).
        readings.append([text if text.rstrip().endswith((";", "}")) else text.rstrip() + ";"
                         for text in ("\n".join(option) for option in options)])
    if _MEMBER.match(chunk):
        readings.append([f"class {FRAGMENT_CLASS} {{\n{chunk}\n}}"])
    return readings


def _card_items(deck: str, card: dict, key: str | None, dialect: str) -> list[Item]:
    """A card front's code: each run of adjacent code chunks is read as one
    program first (a class body is often split by a blank line), then chunk by
    chunk, each with its :func:`card_readings`."""
    chunks = _code_chunks(str(card.get("front") or ""))
    runs: list[list[int]] = []
    for index, chunk in enumerate(chunks):
        if not _looks_like_code(chunk):
            continue
        if runs and runs[-1][-1] == index - 1:
            runs[-1].append(index)
        else:
            runs.append([index])
    items: list[Item] = []
    for run in runs:
        label = f"card {deck}:{card.get('id')} chunk {run[0] + 1}" + (f"-{run[-1] + 1}" if len(run) > 1 else "")
        joined = "\n\n".join(chunks[i] for i in run)
        if dialect == "hack" or len(run) == 1:
            items.append(Item(label, key, joined, dialect, card_readings(joined)))
            continue
        # The joined run, else each chunk on its own with its readings.
        items.append(Item(label, key, joined, dialect))
        items += [Item(f"card {deck}:{card.get('id')} chunk {i + 1}", key, chunks[i], dialect,
                       card_readings(chunks[i]), part_of=label) for i in run]
    return items


def ladder_items(curriculum: Curriculum) -> list[Item]:
    """Every piece of code the curriculum shows, with the concept it belongs to."""
    items: list[Item] = []
    for concept in curriculum.concepts:
        key = concept["key"]
        for index, section in enumerate(concept.get("entry", {}).get("sections", [])):
            code = section.get("code")
            if code:
                hack_code = section.get("runtime") == predict.HHVM or key.startswith("hack-")
                items.append(Item(f"concept {key} section {index + 1}", key, code,
                                  "hack" if hack_code else "php"))
        php = (concept.get("php_contrast") or {}).get("php")
        if php:
            items.append(Item(f"concept {key} php_contrast", key, php, "php"))
    for record in curriculum.atoms:
        key = curriculum.owner.get(record["id"])
        name, value = (draws(record) or [("f", 0)])[0]
        dialect = "hack" if is_hack_atom(record) else "php"
        if record.get("grader_type") == predict.GRADER_TYPE:
            sources = [("snippet", predict.shown_code(record))]
        else:
            sources = correct_answers(record)
        for label, source in sources:
            items.append(Item(f"atom {record['id']} {label}", key,
                              answer_gate.fill(source, name, value), dialect))
    for deck, card in curriculum.cards:
        key = card.get("concept")
        dialect = "hack" if str(key or "").startswith("hack-") else "php"
        items.extend(_card_items(deck, card, key, dialect))
        for language, program in (card.get("runs") or {}).items():
            if language in ("php", "hack") and program:
                items.append(Item(f"card {deck}:{card.get('id')} runs.{language}", key, program, language))
    return items


def _read_php(items: list[Item]) -> tuple[dict[str, set[str]], list[dict]]:
    """Each PHP item's features, from the first reading of it that parses;
    and the items no reading parses, with php-parser's message."""
    readings = {item.label: [[item.source], *item.variants] for item in items}
    wholes = {item.part_of for item in items if item.part_of}
    sources = sorted({source for options in readings.values() for option in options for source in option})
    parsed = dict(zip(sources, php_patterns.php_features(sources), strict=True))
    features: dict[str, set[str]] = {}
    unparsed: list[dict] = []
    for item in sorted(items, key=lambda item: item.part_of is not None):
        if item.part_of is not None and item.part_of in features:
            continue  # its run parsed whole
        for option in readings[item.label]:
            results = [parsed[source] for source in option]
            if any(isinstance(result, str) for result in results):
                continue
            used = set().union(*results)
            if item.label.startswith("card ") and "node:Stmt_Label" in used:
                continue  # prose or output (`1) FooTest::testBar` parses as a label)
            if any(FRAGMENT_CLASS in source for source in option):
                used.discard("node:Stmt_Class")
            features[item.label] = used
            break
        else:
            if item.label in wholes:
                continue  # read chunk by chunk instead
            first = parsed[item.source]
            unparsed.append({"item": item.label, "concept": item.concept,
                             "error": first if isinstance(first, str) else "reads as a label: prose or output"})
    return features, unparsed


def check_ladder(curriculum: Curriculum, catalog: dict[str, str] | None = None, *,
                 previews: dict[str, frozenset[str]] | None = None,
                 waivers: dict[tuple[str, str], str] | None = None) -> tuple[list[dict], dict]:
    """Every construct used before its concept teaches it.

    A construct counts as taught when its teacher (``teaches.json``) is in the
    item's prerequisite closure, or a concept of that closure previews it
    (``previews``, each prescribed by the design). A finding whose concept and
    construct are on the waiver list is moved to ``stats.waived``, never to
    the findings, and a waiver no finding uses is listed as ``stats.unused_waivers``.
    """
    catalog = php_patterns.teaching_catalog() if catalog is None else catalog
    previews = php_patterns.teaching_previews() if previews is None else previews
    waivers = load_waivers() if waivers is None else waivers
    allowed, _ = closures(curriculum.concepts)
    items = ladder_items(curriculum)
    features, unparsed = _read_php([item for item in items if item.dialect == "php"])
    for item in items:
        if item.dialect == "hack":
            features[item.label] = php_patterns.hack_features(item.source)

    findings: list[dict] = []
    waived: list[dict] = []
    uncatalogued: dict[str, list[str]] = defaultdict(list)
    for item in items:
        used = features.get(item.label)
        if used is None or item.concept is None or item.concept not in allowed:
            continue
        closure = allowed[item.concept]
        for feature in sorted(used):
            teacher = catalog.get(feature)
            if teacher is None:
                uncatalogued[feature].append(item.label)
            elif teacher not in closure and not any(feature in previews.get(c, ()) for c in closure):
                row = finding(
                    "ladder", item.label,
                    f"uses {feature}, taught by {teacher}, which is not in the "
                    f"prerequisite closure of {item.concept}",
                    kind="before-taught", feature=feature, teacher=teacher, concept=item.concept)
                if (item.concept, feature) in waivers:
                    waived.append({**row, "waiver": waivers[(item.concept, feature)]})
                else:
                    findings.append(row)
    for feature, labels in sorted(uncatalogued.items()):
        findings.append(finding(
            "ladder", labels[0],
            f"{feature} is used by {len(labels)} item(s) but no concept in teaches.json teaches it",
            kind="uncatalogued", feature=feature, items=labels))
    used_waivers = {(row["concept"], row["feature"]) for row in waived}
    stats = {"items": len(items), "php_unparsed": unparsed,
             "hack_items": sum(1 for item in items if item.dialect == "hack"),
             "waived": waived,
             "unused_waivers": [f"{concept} {feature}" for concept, feature in sorted(set(waivers) - used_waivers)]}
    return findings, stats


# ------------------------------------------------------------------ running PHP


class Runner:
    """Grades and raw runs through the language's plug-in, as the gate does."""

    def __init__(self, jobs: int = 4) -> None:
        self.plugin = plugins.get(PLUGIN)
        self.grader = Grader(self.plugin)
        self.jobs = jobs

    def grade(self, record: dict, source: str, name: Any, value: Any) -> tuple[bool, str]:
        filled = answer_gate.fill(source, name, value)
        result = self.grader.grade(GradeRequest(
            atom=to_atom(record), source=filled, bindings={"name": name, "value": value}))
        return result.passed, result.reason or ""

    def passes_any_draw(self, record: dict, source: str,
                        fixtures: list[tuple[Any, Any]]) -> tuple[Any, Any] | None:
        """The first draw ``source`` passes on, or None when it fails every one."""
        for name, value in fixtures:
            passed, _ = self.grade(record, source, name, value)
            if passed:
                return name, value
        return None

    def run(self, run_spec: dict, source: str, name: Any, value: Any, *,
            checks: bool = True, collect_all: bool = False, live: bool = False):
        spec = dict(run_spec)
        if live:
            setup = list(spec.get("setup") or [])
            # A setup made of braced `namespace { }` blocks admits no code outside
            # them, before or after: the line then goes in a block of its own.
            if re.search(r"^\s*namespace\b[^;]*\{", "\n".join(setup), re.MULTILINE):
                spec["setup"] = [*setup, f"namespace {{ {LIVE_SETUP} }}"]
            else:
                spec["setup"] = [LIVE_SETUP, *setup]
        if not checks:
            spec["checks"] = []
        filled = answer_gate.fill(source, name, value)
        payload = run_payload(spec, filled, {"name": name, "value": value}, collect_all=collect_all)
        return self.plugin.run_checks(payload)

    def map(self, function, items: Iterable) -> list:
        with ThreadPoolExecutor(max_workers=self.jobs) as pool:
            return list(pool.map(function, items))


def run_atoms(curriculum: Curriculum, wanted: set[int] | None) -> list[dict]:
    """The ``run`` atoms (PHP-graded, not predict) the run-based checks look at."""
    return [record for record in curriculum.atoms
            if record.get("grader_type") == "run" and record.get("run_spec")
            and (wanted is None or record["id"] in wanted)]


# ------------------------------------------------------------------ 2. dead-construct

_HOISTED = re.compile(r"^\s*(?:declare\s*\(|namespace\s|use\s+[\\\w]+[^(]*;)", re.IGNORECASE)


def hoisted_split(source: str) -> tuple[list[str], list[str]]:
    """``source`` as (what must stay first: declare, namespace, use; the rest)."""
    text = source.strip()
    text = text.removeprefix("<?php")
    head: list[str] = []
    body: list[str] = []
    for line in text.splitlines():
        (head if not body and (not line.strip() or _HOISTED.match(line)) else body).append(line)
    return [line for line in head if line.strip()], body


def dead_wrapped(source: str) -> str:
    """``source`` under ``if (false)``, with what must stay first (declare, use) kept before."""
    head, body = hoisted_split(source)
    return "\n".join([*head, "if (false) {", *body, "}"]) + "\n"


def hoisted_only(source: str) -> str:
    """Only the statements ``dead_wrapped`` keeps outside ``if (false)``."""
    head, _ = hoisted_split(source)
    return "\n".join(head) + "\n"


def _results(verdict) -> dict[int, bool] | None:
    raw = verdict.verdict if verdict is not None else None
    if not isinstance(raw, dict) or "results" not in raw:
        return None
    return {row["ordinal"]: bool(row["passed"]) for row in raw["results"]}


def check_dead(curriculum: Curriculum, runner: Runner, wanted: set[int] | None) -> tuple[list[dict], dict]:
    targets = [record for record in run_atoms(curriculum, wanted)
               if any("Pyladder::" in check for check in record["run_spec"].get("checks") or [])]

    def audit(record: dict) -> list[dict]:
        run_spec = record["run_spec"]
        checks = list(run_spec.get("checks") or [])
        construct = [i for i, check in enumerate(checks) if "Pyladder::" in check]
        name, value = draws(record)[0]
        reference = str((record.get("example") or {}).get("correct") or "")
        empty = _results(runner.run(run_spec, "", name, value, collect_all=True))
        plain = _results(runner.run(run_spec, reference, name, value, collect_all=True))
        live_ref = _results(runner.run(run_spec, reference, name, value, collect_all=True, live=True))
        wrapped = dead_wrapped(reference)
        dead = _results(runner.run(run_spec, wrapped, name, value, collect_all=True))
        dead_live = _results(runner.run(run_spec, wrapped, name, value, collect_all=True, live=True))
        label = f"atom {record['id']} {record['rule']}"
        if plain is None or empty is None:
            return [{"skipped": label, "why": "reference or empty answer did not reach the checks"}]
        # A check the hoisted statements alone satisfy (`declare(strict_types=1)`,
        # `namespace App;`, `use ...;`) reads a statement that cannot sit under
        # `if (false)`: PHP requires it first, so it is never dead code.
        head = _results(runner.run(run_spec, hoisted_only(reference), name, value, collect_all=True)) \
            if hoisted_split(reference)[0] else {}
        required = [i for i in construct if plain.get(i) and not empty.get(i, False)
                    and not (head or {}).get(i, False)]
        out: list[dict] = []
        if live_ref is not None:
            unreachable = [i for i in required if not live_ref.get(i, False)]
            if unreachable:
                out.append(finding(
                    "dead-construct", label,
                    f"the reference fails construct check(s) {unreachable} with live: true: "
                    "its construct sits on code the analysis calls dead (a false positive of "
                    "reachability.php, or a reference that really skips it)",
                    kind="reference-not-live", checks=unreachable))
        if dead is None:
            return out + [{"skipped": label, "why": "the reference cannot be wrapped in if (false)"}]
        satisfied = [i for i in required if dead.get(i)]
        if satisfied:
            closed = dead_live is not None and all(not dead_live.get(i, False) for i in satisfied)
            out.append(finding(
                "dead-construct", label,
                f"construct check(s) {satisfied} pass when the whole reference sits under "
                f"if (false); live: true {'rejects' if closed else 'does NOT reject'} it",
                kind="presence-only", checks=satisfied, live_closes=closed))
        return out

    rows = [row for chunk in runner.map(audit, targets) for row in chunk]
    findings = [row for row in rows if "check" in row]
    skipped = [row for row in rows if "skipped" in row]
    return findings, {"atoms_with_construct_checks": len(targets), "skipped": skipped,
                      "hack_skipped": sum(1 for r in curriculum.atoms if r.get("grader_type") in hack.ROUTES)}


# ------------------------------------------------------------------ 3. cheat battery

#: A rewrite counts as a cheat only when the prompt names the construct it removes.
REWRITE_PROMPTS = {
    "match-to-ternary": r"\bmatch\b",
    "coalesce-to-isset": r"\?\?",
    "arrow-to-closure": r"(?<![$\w])fn\b|arrow function",
    "interpolation-to-concat": r"interpolat",
    "nullsafe-to-ternary": r"\?->|nullsafe",
    "intdiv-to-cast": r"\bintdiv\b",
    "str-contains-to-strpos": r"\bstr_contains\b|\bstr_starts_with\b",
    "instanceof-to-is-a": r"\binstanceof\b",
    "first-class-to-closure": r"\(\.\.\.\)|first-class",
    "drop-readonly": r"\breadonly\b",
    "drop-strict-types": r"strict_types",
    "yield-from-to-foreach": r"\byield from\b",
}
NAME_SENTINEL, VALUE_SENTINEL = "__PYL_NAME__", "__PYL_VALUE__"
_CALL_MARK = "@@PYL_CALL@@"


def prompt_calls(prompt: str) -> list[str]:
    """Functions the prompt names in backticks as calls: `restore_error_handler()`."""
    return sorted({m.lower() for m in re.findall(r"`\\?([a-z_][a-z0-9_]*)\(", prompt)})


def asked_text(record: dict) -> str:
    """The prompt without the lines of code it shows that the reference keeps as
    they are: a `??` or `intdiv` in given code the learner copies is not a
    construct the prompt asks for (B14 255 shows `?? []` in code to keep)."""
    reference = {line.strip() for line in str((record.get("example") or {}).get("correct") or "").splitlines()
                 if line.strip()}
    prompt = record.get("prompt_template") or ""
    return "\n".join(line for line in prompt.splitlines() if line.strip() not in reference)


def construct_free(records: list[dict]) -> dict[int, list[dict]]:
    """Per atom, the reference rewritten without each construct its prompt names."""
    items = []
    for record in records:
        prompt = asked_text(record)
        rewrites = [name for name, rule in REWRITE_PROMPTS.items() if re.search(rule, prompt)]
        calls = prompt_calls(prompt)
        if calls:
            rewrites.append("drop-call")
        if not rewrites:
            continue
        reference = str((record.get("example") or {}).get("correct") or "")
        items.append({"id": record["id"], "rewrites": rewrites, "calls": calls,
                      "source": reference.replace("{name}", NAME_SENTINEL).replace("{value}", VALUE_SENTINEL)})
    if not items:
        return {}
    out: dict[int, list[dict]] = {}
    for row in php_patterns.php_tool({"mode": "mutants", "items": items}):
        out[row["id"]] = [
            {"rewrite": m["rewrite"],
             "source": m["source"].replace(NAME_SENTINEL, "{name}").replace(VALUE_SENTINEL, "{value}")}
            for m in row.get("mutants", [])]
    return out


def _function_names(source: str) -> list[str]:
    return re.findall(r"\bfunction\s+&?\s*([A-Za-z_]\w*)\s*\(", source)


def _php_string(text: str) -> str:
    return "'" + text.replace("\\", "\\\\").replace("'", "\\'") + "'"


def recorded_calls(runner: Runner, record: dict, name: Any, value: Any) -> list[tuple[str, str]] | None:
    """Every call the checks make to ``{name}`` on this draw, as PHP source
    ``(var_export of the arguments, var_export of the result)``, in call order.

    None when the reference does not declare ``{name}``, or when a call passes
    or returns anything but scalars and arrays (an object cannot be written
    back as a literal).
    """
    reference = answer_gate.fill(str((record.get("example") or {}).get("correct") or ""), name, value)
    if str(name) not in _function_names(reference):
        return None
    renamed = re.sub(rf"\bfunction(\s+&?\s*){re.escape(str(name))}\s*\(",
                     rf"function\1__pyl_ref_{name}(", reference, count=1)
    wrapper = (
        f"\nfunction {name}(...$__a) {{ static $__n = 0; $__i = $__n++; "
        f"$__r = __pyl_ref_{name}(...$__a); "
        "$__plain = function ($v) use (&$__plain): bool { if (is_array($v)) { foreach ($v as $x) "
        "{ if (!$__plain($x)) { return false; } } return true; } return is_scalar($v) || $v === null; }; "
        f"echo '{_CALL_MARK}' . base64_encode(json_encode([$__i, $__plain($__a) && $__plain($__r), "
        f"var_export($__a, true), var_export($__r, true)])) . '{_CALL_MARK}'; "
        "return $__r; }\n")
    verdict = runner.run(record["run_spec"], renamed + wrapper, name, value, collect_all=True)
    calls = []
    for chunk in re.findall(rf"{_CALL_MARK}([A-Za-z0-9+/=]*){_CALL_MARK}", verdict.output or ""):
        try:
            index, plain, args, result = json.loads(base64.b64decode(chunk))
        except ValueError:
            return None
        if not plain:
            return None
        calls.append((index, args, result))
    return [(args, result) for _, args, result in sorted(calls)] or None


def table_cheat(calls: list[tuple[str, str]]) -> str:
    """``{name}`` as a lookup table of the calls it was checked with.

    A call the table has not seen throws: a default answer would be a guess
    that can match a correct function (B16 297: true for every text but '',
    which is the right answer, not a table).
    """
    arms = "".join(f"{_php_string(args)} => {result}, " for args, result in dict(calls).items())
    return (f"function {{name}}(...$args) {{ return match (var_export($args, true)) "
            f"{{ {arms}default => throw new \\Error('not in the table') }}; }}")


#: Constructs that can stand in for one another. A check that bans some
#: members of a family but not all leaves a door open: B15 266 banned if,
#: ternary, match, && and || but not switch, and `switch ($parts)` passed.
BAN_FAMILIES = {
    "branching": ("Stmt\\If_", "Expr\\Ternary", "Expr\\Match_", "Stmt\\Switch_",
                  "Expr\\BinaryOp\\BooleanAnd", "Expr\\BinaryOp\\BooleanOr",
                  "Expr\\BinaryOp\\LogicalAnd", "Expr\\BinaryOp\\LogicalOr",
                  "Expr\\BinaryOp\\Coalesce"),
    "key test": ("Expr\\Isset_", "Expr\\BinaryOp\\Coalesce", "Expr\\AssignOp\\Coalesce",
                 "fn:array_key_exists", "fn:key_exists"),
    "loop": ("Stmt\\For_", "Stmt\\Foreach_", "Stmt\\While_", "Stmt\\Do_", "fn:array_walk"),
}
#: How each family member is spelled, to leave out the ones the reference
#: itself uses (those are what the atom requires, not a way around it).
SPELLING = {
    "Stmt\\If_": r"\bif\s*\(", "Expr\\Match_": r"\bmatch\s*\(", "Stmt\\Switch_": r"\bswitch\s*\(",
    "Expr\\BinaryOp\\BooleanAnd": r"&&", "Expr\\BinaryOp\\BooleanOr": r"\|\|",
    "Expr\\BinaryOp\\LogicalAnd": r"\band\b", "Expr\\BinaryOp\\LogicalOr": r"\bor\b",
    "Expr\\BinaryOp\\Coalesce": r"\?\?(?!=)", "Expr\\AssignOp\\Coalesce": r"\?\?=",
    "Expr\\Isset_": r"\bisset\s*\(", "Stmt\\For_": r"\bfor\s*\(", "Stmt\\Foreach_": r"\bforeach\b",
    "Stmt\\While_": r"\bwhile\s*\(", "Stmt\\Do_": r"\bdo\s*\{",
}
_BANNED_NODE = re.compile(r"!\s*Pyladder::(?:uses|count)\(\s*'([A-Za-z_\\]+)'")


def banned(checks: Iterable[str]) -> set[str]:
    """The node classes (``Stmt\\If_``) and functions (``fn:in_array``) the checks forbid."""
    found: set[str] = set()
    for check in checks:
        for name in _BANNED_NODE.findall(check):
            name = re.sub(r"\\+", r"\\", name)
            found.add(name)
            if name == "Expr\\FuncCall":
                found.update(f"fn:{fn}" for fn in re.findall(r"'([a-z_][a-z0-9_]*)'", check))
    return found


def ban_gaps(record: dict) -> list[tuple[str, list[str]]]:
    """``(family, constructs left open)`` for each family the checks ban two or more of."""
    forbidden = banned((record.get("run_spec") or {}).get("checks") or [])
    reference = str((record.get("example") or {}).get("correct") or "")

    def used(member: str) -> bool:
        if member.startswith("fn:"):
            return re.search(rf"\b{member[3:]}\s*\(", reference) is not None
        return re.search(SPELLING.get(member, r"(?!)"), reference) is not None

    gaps = []
    for family, members in BAN_FAMILIES.items():
        shared = {m for other, ms in BAN_FAMILIES.items() if other != family for m in ms}
        own_hits = [m for m in members if m in forbidden and m not in shared]
        missing = [m for m in members if m not in forbidden and not used(m)]
        if len(own_hits) >= 2 and missing:
            gaps.append((family, missing))
    return gaps


def check_cheats(curriculum: Curriculum, runner: Runner, wanted: set[int] | None) -> tuple[list[dict], dict]:
    records = run_atoms(curriculum, wanted)
    mutants = construct_free(records)
    tried: dict[str, int] = defaultdict(int)

    def audit(record: dict) -> list[dict]:
        fixtures = draws(record)
        name, value = fixtures[0]
        label = f"atom {record['id']} {record['rule']}"
        reference = str((record.get("example") or {}).get("correct") or "")
        cheats: list[tuple[str, str]] = [("empty", "")]
        printed = runner.run(record["run_spec"], reference, name, value, checks=False).output or ""
        if printed.strip():
            quoted = printed.replace("\\", "\\\\").replace("'", "\\'")
            cheats.append(("echo-constant", f"echo '{quoted}';"))
        calls = recorded_calls(runner, record, name, value)
        if calls:
            cheats.append(("return-constant", f"function {{name}}(...$args) {{ return {calls[0][1]}; }}"))
        cheats += [(f"construct-free:{m['rewrite']}", m["source"]) for m in mutants.get(record["id"], [])]
        out = [finding("cheat", label,
                       f"the checks ban part of the {family} family but leave {', '.join(missing)} open",
                       kind="ban-gap", family=family, open=missing)
               for family, missing in ban_gaps(record)]
        tried["ban-gap"] += 1
        for kind, source in cheats:
            tried[kind.split(":")[0]] += 1
            draw = runner.passes_any_draw(record, source, fixtures)
            if draw is not None:
                out.append(finding(
                    "cheat", label,
                    f"the {kind} cheat passes (draw name={draw[0]!r} value={draw[1]!r})",
                    kind=kind, cheat=source))
        if calls and len(fixtures) > 1:
            # A table of draw 1's calls passes draw 1 by construction; it is a
            # finding only when it passes EVERY draw: the hidden checks are then
            # one fixed set of examples, whatever the prompt drew.
            tried["return-table"] += 1
            source = table_cheat(calls)
            if all(runner.grade(record, source, n, v)[0] for n, v in fixtures):
                out.append(finding(
                    "cheat", label,
                    f"the return-table cheat (a lookup of draw 1's {len(calls)} checked call(s)) "
                    f"passes all {len(fixtures)} draws: the checks never vary with the draw",
                    kind="return-table", cheat=source))
        return out

    findings = [row for chunk in runner.map(audit, records) for row in chunk]
    return findings, {"run_atoms": len(records), "cheats_tried": dict(tried),
                      "hack_skipped": sum(1 for r in curriculum.atoms if r.get("grader_type") in hack.ROUTES)}


# ------------------------------------------------------------------ 4. habit false positives


def check_habits(curriculum: Curriculum) -> tuple[list[dict], dict]:
    """Every habit over every correct answer.

    A fire on an answer of the habit's own concept is a finding: that is the
    note a learner of that concept is shown (``server.py`` picks habits from
    the atom's concept). A fire on another concept's answer is counted in the
    stats, not reported: no learner sees it, but it shows a matcher wider than
    its note (a Hack habit fires on most PHP, by design).
    """
    plugin = plugins.get(PLUGIN)
    habits = [(concept["key"], habit) for concept in curriculum.concepts
              for habit in concept.get("habits") or [] if habit.get("matcher")]
    findings: list[dict] = []
    elsewhere: dict[str, int] = defaultdict(int)
    answers = 0
    for record in curriculum.atoms:
        if record.get("grader_type") == predict.GRADER_TYPE:
            continue  # the answer is output, not code
        name, value = (draws(record) or [("f", 0)])[0]
        hack_answer = is_hack_atom(record) and hasattr(plugin, "match_hack_habit")
        match = plugin.match_hack_habit if hack_answer else plugin.match_habit
        home = curriculum.owner.get(record["id"])
        for label, source in correct_answers(record):
            answers += 1
            filled = answer_gate.fill(source, name, value)
            for concept, habit in habits:
                if concept == home and not habits_for([habit], record["id"]):
                    continue  # scoped to other atoms of its concept: never shown here
                if match(filled, [habit]) is None:
                    continue
                if concept != home:
                    elsewhere[f"{concept}:{habit.get('id')}"] += 1
                    continue
                findings.append(finding(
                    "habit", f"atom {record['id']} {label}",
                    f"habit {habit.get('id')!r} of its own concept {concept} fires on a correct answer",
                    habit=habit.get("id"), habit_concept=concept))
    top = dict(sorted(elsewhere.items(), key=lambda kv: -kv[1])[:10])
    return findings, {"habits": len(habits), "answers": answers,
                      "fires_on_other_concepts": sum(elsewhere.values()),
                      "widest_matchers": top}


# ------------------------------------------------------------------ 5. over-tight


def check_alternatives(curriculum: Curriculum, runner: Runner, wanted: set[int] | None) -> tuple[list[dict], dict]:
    findings: list[dict] = []
    without: list[int] = []
    gradable = [record for record in curriculum.atoms
                if record.get("grader_type") != predict.GRADER_TYPE
                and (wanted is None or record["id"] in wanted)]
    for record in gradable:
        alternatives = (record.get("example") or {}).get("alternatives") or []
        if not alternatives:
            without.append(record["id"])
            if record.get("grader_type") == "run" and record.get("run_spec"):
                findings.append(finding(
                    "over-tight", f"atom {record['id']} {record['rule']}",
                    "a run atom with no example.alternatives: no second correct answer "
                    "shows its checks are not over-tight", kind="no-alternative"))
            continue
        if record.get("grader_type") in hack.ROUTES:
            continue
        fixtures = draws(record)
        for index, alternative in enumerate(alternatives):
            for name, value in fixtures:
                passed, reason = runner.grade(record, str(alternative), name, value)
                if not passed:
                    findings.append(finding(
                        "over-tight", f"atom {record['id']} alternative {index + 1}",
                        f"a valid alternative is rejected (name={name!r} value={value!r}): {reason}",
                        kind="alternative-rejected"))
                    break
    return findings, {"atoms": len(gradable), "without_alternatives": without}


# ------------------------------------------------------------------ report


def audit(curriculum: Curriculum, checks: Iterable[str] = CHECKS, *, wanted: set[int] | None = None,
          jobs: int = 4, catalog: dict[str, str] | None = None) -> dict:
    runner = Runner(jobs)
    report: dict[str, Any] = {"findings": [], "stats": {}}
    for check in checks:
        if check == "ladder":
            found, stats = check_ladder(curriculum, catalog)
        elif check == "dead-construct":
            found, stats = check_dead(curriculum, runner, wanted)
        elif check == "cheat":
            found, stats = check_cheats(curriculum, runner, wanted)
        elif check == "habit":
            found, stats = check_habits(curriculum)
        elif check == "over-tight":
            found, stats = check_alternatives(curriculum, runner, wanted)
        else:
            raise SystemExit(f"unknown check {check!r}; choose from {', '.join(CHECKS)}")
        report["findings"] += found
        report["stats"][check] = stats
    counts: dict[str, int] = defaultdict(int)
    for row in report["findings"]:
        counts[f"{row['class']} {row['check']}"] += 1
    report["counts"] = dict(sorted(counts.items()))
    return report


def render(report: dict, top: int = 8) -> str:
    lines = ["quality audit (report only unless --strict)", ""]
    by_check: dict[str, list[dict]] = defaultdict(list)
    for row in report["findings"]:
        by_check[row["check"]].append(row)
    for check, stats in report["stats"].items():
        rows = by_check.get(check, [])
        lines.append(f"[{CLASS_OF[check]}] {check}: {len(rows)} finding(s)")
        kinds: dict[str, int] = defaultdict(int)
        for row in rows:
            kinds[str(row.get("kind", row["check"])).split(":")[0]] += 1
        if kinds:
            lines.append("    by kind: " + ", ".join(f"{k} {n}" for k, n in sorted(kinds.items())))
        summary = {k: (len(v) if isinstance(v, list) else v) for k, v in stats.items()}
        lines.append(f"    stats: {json.dumps(summary, sort_keys=True)}")
        for row in rows[:top]:
            lines.append(f"    - {row['item']}: {row['detail']}")
        if len(rows) > top:
            lines.append(f"    ... {len(rows) - top} more (--json for all)")
        lines.append("")
    return "\n".join(lines)


def _atom_range(text: str | None) -> set[int] | None:
    if not text:
        return None
    wanted: set[int] = set()
    for part in text.split(","):
        low, _, high = part.partition("-")
        wanted.update(range(int(low), int(high or low) + 1))
    return wanted


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--json", action="store_true", help="print the whole report as JSON")
    parser.add_argument("--strict", action="store_true", help="exit 1 on any finding")
    parser.add_argument("--checks", default=",".join(CHECKS),
                        help=f"comma-separated subset of {', '.join(CHECKS)}")
    parser.add_argument("--atoms", help="limit the run-based checks to these atom ids (250-271,3)")
    parser.add_argument("--jobs", type=int, default=4, help="php processes at once (default 4)")
    parser.add_argument("--top", type=int, default=8, help="items listed per check (default 8)")
    _language.add_arguments(parser)
    args = parser.parse_args(argv)
    if _language.explicit(args):
        _use(_language.from_args(args))
    if PLUGIN != "php":
        raise SystemExit("quality_audit reads PHP/Hack today: pass --language php")
    checks = [c.strip() for c in args.checks.split(",") if c.strip()]
    report = audit(load(), checks, wanted=_atom_range(args.atoms), jobs=args.jobs)
    print(json.dumps(report, indent=2, ensure_ascii=False) if args.json else render(report, args.top))
    return 1 if args.strict and report["findings"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
