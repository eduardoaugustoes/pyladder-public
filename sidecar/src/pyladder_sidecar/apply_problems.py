"""APPLY problems: an atom, the constraints its prompt withholds, and the traps.

A problem is authored data. The prompt states less than the tests enforce, and
each withheld constraint owns the assert ordinals that enforce it — which is
what lets a failing run tell the learner that *some* unasked-about constraint is
being tested without naming which.

Ordinals rather than named keys because ``run_spec`` carries exactly
``['asserts', 'signature']`` across all 393 atoms: assert *keys* do not exist in
this repo, so the constraint -> check mapping has to be positional and authored.
That makes it the one part of a problem that can silently rot — an atom gains a
setup line, every ordinal after it shifts, and a constraint quietly points at
the wrong check. :func:`validate_problem` is what stands between that and a
session that trains the wrong thing.

Red herrings implement §4's G6 defence. Their rotation is deliberately a pure
function of ``(problem_id, attempt)`` rather than a random draw: a ledger stores
the attempt number, not the herrings shown, so a random selection could never be
recovered when rescoring a stored session offline — and offline rescoring is
what makes the rubric revisable at all (§8).
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from pyladder_sidecar.curriculum_root import default_root
from pyladder_sidecar.plugins.base import split_run_spec

# §4 G6. The learner is the author and will see the full disclosure at every
# verdict (C19), so a fixed trap set is memorised after one sitting and every
# later attempt scores precision against questions already known to be traps.
MIN_RED_HERRING_POOL = 5
MIN_RED_HERRINGS_PER_ATTEMPT = 2

# How long a session runs. One value for every problem in v1: the interview
# format is what is being trained, not per-problem difficulty pacing, and a
# per-problem duration would be another asserted placeholder with no data
# behind it. A problem may still override it.
DEFAULT_SESSION_SECONDS = 900


class ProblemValidationError(Exception):
    """A problem that would train the wrong thing. Names the problem and the rule."""


@dataclass(frozen=True)
class Withheld:
    key: str
    critical: bool
    asserts: tuple[int, ...]
    reveal: str

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> Withheld:
        return cls(
            key=raw["key"],
            critical=bool(raw["critical"]),
            asserts=tuple(raw["asserts"]),
            reveal=raw["reveal"],
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "key": self.key,
            "critical": self.critical,
            "asserts": list(self.asserts),
            "reveal": self.reveal,
        }


@dataclass(frozen=True)
class ApplyProblem:
    id: str
    atom_id: int
    prompt: str
    withheld: tuple[Withheld, ...]
    red_herring_pool: tuple[str, ...]
    red_herrings_per_attempt: int
    duration_seconds: int = DEFAULT_SESSION_SECONDS
    #: Names from the atom's pool that would give a withheld constraint away.
    #:
    #: Atoms author their name pools for normal drills, where nothing is
    #: withheld and naming the technique *helps*. APPLY inverts that:
    #: ``bounded-knapsack`` withholds "each item at most once" as critical, and
    #: atom 92's pool offers ``zero_one_knapsack`` — the standard term for
    #: exactly that constraint.
    #:
    #: Authored rather than computed because the overlap is semantic: "0/1" and
    #: "at most once" share no substring, and no lexical rule catches it. The
    #: author knows which technique name spells out their own withheld
    #: constraint; a heuristic would either miss this or disqualify half of
    #: every pool.
    telling_names: tuple[str, ...] = ()

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> ApplyProblem:
        return cls(
            id=raw["id"],
            atom_id=raw["atom_id"],
            prompt=raw["prompt"],
            withheld=tuple(Withheld.from_dict(w) for w in raw["withheld"]),
            red_herring_pool=tuple(raw["red_herring_pool"]),
            red_herrings_per_attempt=raw["red_herrings_per_attempt"],
            duration_seconds=raw.get("duration_seconds", DEFAULT_SESSION_SECONDS),
            telling_names=tuple(raw.get("telling_names", ())),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "atom_id": self.atom_id,
            "prompt": self.prompt,
            "withheld": [w.to_dict() for w in self.withheld],
            "red_herring_pool": list(self.red_herring_pool),
            "red_herrings_per_attempt": self.red_herrings_per_attempt,
            "duration_seconds": self.duration_seconds,
            "telling_names": list(self.telling_names),
        }


def assert_count_of(run_spec_asserts: list[str]) -> int:
    """How many ordinals an atom actually has.

    Counts the POST-split list. ``split_run_spec`` (the one split rule) routes every entry that
    does not start with ``assert`` into the preamble, and 196 of the 334 live
    run atoms carry at least one such line — so counting raw authored entries
    would over-count for most of the curriculum and let an out-of-range ordinal
    validate cleanly.
    """
    return len(split_run_spec({"asserts": run_spec_asserts}, {})[1])


def validate_problem(raw: dict[str, Any], assert_count: int | None = None) -> None:
    """Raise unless the problem would produce a session that trains the right thing.

    ``assert_count`` is optional because the atom is not always loaded when a
    problem is checked; when supplied, ordinals are bounds-checked against it.
    """
    problem_id = raw.get("id", "<unnamed>")

    def reject(message: str) -> None:
        raise ProblemValidationError(f"{problem_id}: {message}")

    withheld = [Withheld.from_dict(w) for w in raw["withheld"]]
    if not withheld:
        reject("has no withheld constraints, so there is nothing to discover")

    owners: dict[int, str] = {}
    for entry in withheld:
        if not entry.asserts:
            # The learner asks, the constraint is revealed, they handle it, and
            # the run passes exactly as it would have anyway. The problem has
            # taught that asking changes nothing.
            reject(f"withheld key {entry.key!r} owns no asserts, so no test enforces it")
        for ordinal in entry.asserts:
            if ordinal < 0:
                reject(f"withheld key {entry.key!r} has negative ordinal {ordinal}")
            if assert_count is not None and ordinal >= assert_count:
                reject(
                    f"withheld key {entry.key!r} claims ordinal {ordinal}, but the "
                    f"atom has {assert_count} asserts"
                )
            if ordinal in owners:
                # A5's qualifying rule decides from a failure's keys whether it
                # was already revealed. Two owners make that undecidable.
                reject(
                    f"ordinal {ordinal} is claimed by both {owners[ordinal]!r} "
                    f"and {entry.key!r}"
                )
            owners[ordinal] = entry.key

    pool = list(raw["red_herring_pool"])
    shown = raw["red_herrings_per_attempt"]
    if len(pool) < MIN_RED_HERRING_POOL:
        reject(
            f"red herring pool has {len(pool)}, needs at least "
            f"{MIN_RED_HERRING_POOL} to rotate without repeating"
        )
    if shown < MIN_RED_HERRINGS_PER_ATTEMPT:
        reject(f"shows {shown} red herrings per attempt, needs at least 2")
    if shown > len(pool):
        reject(f"shows {shown} red herrings but the pool holds {len(pool)}")
    if len(set(pool)) != len(pool):
        reject("red herring pool contains duplicates")

    telling = list(raw.get("telling_names", ()))
    if len(set(telling)) != len(telling):
        reject("telling_names contains duplicates")

    withheld_keys = {entry.key for entry in withheld}
    overlap = withheld_keys & set(pool)
    if overlap:
        # A trap that is secretly real teaches distrust of the answers rather
        # than tolerance for ambiguity.
        reject(f"{sorted(overlap)!r} is both a withheld constraint and a red herring")


def red_herrings_for_attempt(problem: ApplyProblem, attempt: int) -> tuple[str, ...]:
    """Which traps this attempt shows — deterministic, and different each time.

    Both properties are required and they pull against each other. Varying is
    G6's defence against memorisation; reproducible is what lets a stored
    session be rescored later, since the ledger records the attempt number
    rather than the herrings themselves.

    Rotating by a hashed offset rather than ``attempt % len(pool)`` keeps the
    sequence from being guessable by eye, and seeding with the problem id stops
    every problem from showing its pool in the same order.
    """
    pool = list(problem.red_herring_pool)
    digest = hashlib.sha256(f"{problem.id}:{attempt}".encode()).digest()
    offset = int.from_bytes(digest[:8], "big") % len(pool)
    rotated = pool[offset:] + pool[:offset]
    return tuple(rotated[: problem.red_herrings_per_attempt])


def symbol_name_for(problem: ApplyProblem, name_pool: list[str]) -> str:
    """Which symbol this problem's checks will call, and its prompt must state.

    Atoms are templates: ``run_spec`` reads ``def {name}(s):`` or ``class
    {name}:`` with the name drawn from the atom's own ``name_pool``. A normal
    drill draws that name per *seed*, so the learner sees it in the assembled
    prompt. APPLY has no assembled prompt — its prompt is authored — so until
    this existed the name was bound nowhere and every check in every problem
    failed, including for provably correct solutions.

    Drawn from the pool rather than invented, so the graded symbol is always one
    the curriculum declared. Keyed on the problem id alone and **not** on the
    attempt: red herrings must rotate per attempt (G6) and the calling
    convention must not, or a learner rereading the prompt on their second
    attempt would be told something different from what their code is graded
    against.

    Hashed rather than ``pool[0]`` for the same reason
    :func:`red_herrings_for_attempt` is: the first entry of a name pool is the
    author's favourite, and every APPLY problem would otherwise state the most
    guessable name in it.

    Ordering the pool by each *name's* hash, rather than indexing into it with
    ``% len(pool)``, is what keeps the choice stable when the atom is
    re-authored. A modulo over the length moves the symbol the moment a name is
    added — the prompt of every stored session would then describe a symbol the
    grader no longer looks for, and rescoring them would be scoring a different
    problem. Sorting by ``hash(problem_id, name)`` changes only if *that* name
    leaves the pool.
    """
    if not name_pool:
        raise ProblemValidationError(
            f"{problem.id}: atom {problem.atom_id} has an empty name pool, so no "
            f"symbol can be stated or graded"
        )

    candidates = [name for name in name_pool if name not in problem.telling_names]
    if not candidates:
        raise ProblemValidationError(
            f"{problem.id}: every name in atom {problem.atom_id}'s pool is marked "
            f"as giving a withheld constraint away, so there is nothing to state"
        )

    def rank(name: str) -> bytes:
        return hashlib.sha256(f"{problem.id}:symbol:{name}".encode()).digest()

    return min(candidates, key=rank)


def prompt_with_symbol(problem: ApplyProblem, symbol_name: str) -> str:
    """The authored prompt, plus the one thing it is not allowed to withhold.

    Appended rather than folded into the authored text so the withheld
    constraints stay entirely the author's business: this adds a calling
    convention and can never accidentally restate a constraint.

    Idempotent on a prompt that already names the symbol, so an author who
    writes it in by hand does not get told twice.
    """
    if symbol_name in problem.prompt:
        return problem.prompt
    return f"{problem.prompt}\n\nName it `{symbol_name}`."


def find_problems_path() -> Path:
    """The default curriculum's APPLY problems, for callers with no root to hand."""
    return default_root().apply_problems_path()


def load_problems(path: Path | None = None) -> list[ApplyProblem]:
    """Read and validate the problem file. Raises on the first bad problem.

    Validation happens on load rather than on use: a malformed problem is not a
    crash but a session that trains the wrong thing, and it would otherwise be
    discovered by a learner mid-attempt.
    """
    raw = json.loads(Path(path or find_problems_path()).read_text(encoding="utf-8"))

    seen: set[str] = set()
    problems = []
    for entry in raw:
        problem_id = entry.get("id", "<unnamed>")
        if problem_id in seen:
            raise ProblemValidationError(f"duplicate problem id {problem_id!r}")
        seen.add(problem_id)
        validate_problem(entry)
        problems.append(ApplyProblem.from_dict(entry))
    return problems

def apply_problem_title(problem: "ApplyProblem") -> str:
    """A human title derived from the id -- deliberately not a stored field.

    A separate title column is one more thing to keep in sync with the id, and
    the ids are already written to read well. `sw-04-longest-at-most-k` becomes
    "Longest at most k": the `sw-NN` ordering prefix is dropped because it says
    nothing to a learner picking a problem.
    """
    parts = problem.id.split("-")
    if len(parts) > 2 and parts[0].isalpha() and len(parts[0]) <= 3 and parts[1].isdigit():
        parts = parts[2:]                     # drop an "sw-04" style prefix
    words = " ".join(parts)
    # A few ids use compact spellings that read badly when title-cased.
    for compact, spelled in (("topk", "top-k"), ("atmost", "at most")):
        words = words.replace(compact, spelled)
    return words[:1].upper() + words[1:]


def apply_problem_blurb(problem: "ApplyProblem") -> str:
    """One short line for the picker: what goes in, what comes out.

    Taken from the prompt's own opening, with the "Write a function/class that"
    scaffolding stripped, so the picker can never disagree with the prompt. It
    carries nothing withheld -- the prompt is already the public half.
    """
    text = problem.prompt.strip().split("\n")[0]
    for opener in (
        "Write a function that returns ",
        "Write a function that ",
        "Write a class that stores ",
        "Write a class that ",
        "Write a function ",
    ):
        if text.startswith(opener):
            text = text[len(opener):]
            break
    # Keep only the first sentence: later ones restate constraints the prompt
    # already carries, and a picker card has one line of room.
    text = text.split(". ")[0].rstrip(".")
    if len(text) > 78:
        text = text[:75].rsplit(" ", 1)[0] + "..."
    return text[:1].upper() + text[1:] + "."


# The nine sliding-window families, in the order the ladder teaches them, plus
# the fallbacks for problems that predate the ladder. Order matters: the picker
# renders groups in this sequence, so it walks fixed -> variable -> counting ->
# the shapes that are not windows at all.
# Two levels, because a problem has two independent answers to "what kind of
# thing is this?". TECHNIQUE is how you move through the data — the level at
# which recognition happens, and the level a learner must reach for before
# writing a line. VARIANT is which shape of that technique, which only means
# anything once the technique is settled.
#
# Difficulty is deliberately NOT a level here. It cuts across both, so making
# it a grouping axis would mix an attribute with a hierarchy.
TECHNIQUE_LABELS: tuple[tuple[str, str], ...] = (
    ("sliding-window", "Sliding window"),
    ("two-pointer", "Two pointers"),
    ("seen-set", "Hash map / seen set"),
    ("prefix-accumulation", "Prefix sums"),
    ("memoisation", "Dynamic programming"),
    ("binary-search-on-index", "Binary search on index"),
    ("stack-discipline", "Monotonic stack"),
    ("heap-selection", "Heap selection"),
    ("interval-merge", "Interval merging"),
    ("fast-slow-pointer", "Fast and slow pointers"),
    ("greedy-choice", "Greedy choice"),
    ("bit-trick", "Bit manipulation"),
    ("depth-first-walk", "Depth-first walk"),
    ("frontier-queue", "Breadth-first / frontier queue"),
    ("topological-order", "Topological order"),
    ("union-find", "Union-find"),
    ("trie-walk", "Trie walk"),
    ("backtracking", "Backtracking"),
    ("recognition", "Recognition: which technique?"),
    ("running-extremes", "Running extremes"),
    ("type-annotations", "Type annotations"),
    ("defensive-copy", "Defensive copy"),
    # Not an algorithm shape like the entries above, but the picker groups by
    # whatever tag an atom carries and "Other problems" is an admission rather
    # than a category. The `Strings` chains (A453-A474) teach which of two
    # near-identical library calls is the right one -- removeprefix over lstrip,
    # casefold over lower -- so the label names the choice, not a traversal.
    ("string-method", "String methods"),
)

# Every technique tag in atoms-live.json is labelled above, so a problem
# authored on any existing atom groups correctly on the day it is added.
# The "Other problems" fallback below is therefore unreachable for current
# data -- which is the point: it is a tripwire for a NEW tag nobody labelled,
# not a bucket the picker is expected to use. A test asserts it stays empty.

# Variants are namespaced under their technique ("sliding-window/fixed-size"),
# so the same word can mean different things under different techniques without
# collision — and an untagged variant cannot silently borrow another's label.
VARIANT_LABELS: dict[str, str] = {
    "bit-trick/subset-masks": "subset masks",
    "running-extremes/top-two": "keep the top two",
    "sliding-window/fixed-size": "fixed size",
    "sliding-window/shrink-while": "shrink while bad",
    "sliding-window/jump-left": "jump the left edge",
    "sliding-window/shortest": "shortest",
    "sliding-window/what-it-carries": "what it carries",
    "sliding-window/counting": "counting",
    "sliding-window/matching": "matching a target",
    "sliding-window/monotonic-deque": "monotonic deque",
    "memoisation/lis": "subsequence, not substring",
    "seen-set/pair-sum": "unordered pair",
    "prefix-accumulation/signed-sum": "sums that can fall",
    "recognition/recogniser": "name the technique",
}

# The marker that carries this ladder's actual lesson. These problems look like
# windows and are not; filing them *under* sliding window would make the
# navigation teach the wrong answer, so they sit under the technique they truly
# need and wear this flag instead.
WINDOW_LIKE = "window-like"

DIFFICULTY_BANDS: tuple[tuple[int, str], ...] = (
    (4, "easy"),
    (6, "medium"),
    (8, "hard"),
    (99, "advanced"),
)


def difficulty_band(difficulty: int) -> str:
    """Map an atom's 1-10 difficulty onto the four words a learner thinks in.

    The atom scale is finer than anyone needs when choosing what to attempt
    next; four bands is the granularity of the decision being made.
    """
    for ceiling, label in DIFFICULTY_BANDS:
        if difficulty <= ceiling:
            return label
    return "advanced"


def problem_technique(patterns: list[str]) -> tuple[str, str]:
    """(sort key, human label) for the technique this problem needs.

    Sorted by the order in TECHNIQUE_LABELS, which is teaching order, not
    alphabetical: the picker should read as a curriculum, not an index.
    """
    for index, (tag, label) in enumerate(TECHNIQUE_LABELS):
        if tag in patterns:
            return f"{index:02d}", label
    return "99", "Other problems"


def problem_variant(patterns: list[str]) -> str:
    """The short caption naming which shape of the technique this is.

    Empty when the problem carries no variant tag — a technique with a single
    member needs no sub-label, and inventing one would be noise.
    """
    for tag in patterns:
        if "/" in tag:
            return VARIANT_LABELS.get(tag, tag.split("/", 1)[1].replace("-", " "))
    return ""
