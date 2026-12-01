"""Structure harvesting — which structures a solution actually uses.

The point is that *"which atoms use a deque?"* should be a query, not an
inference. It cannot be answered from the stored curriculum: across all 349
atoms, ``run_spec`` mentions ``deque`` in two and ``defaultdict`` in **none** —
yet A258 ``graph-build-adjacency`` is unsolvable without a defaultdict. The
structure lives in the *solution*, and solutions are not stored.

``atomctl add`` already collects a known-correct solution to gate on, runs it to
prove it passes, and then discards it. This module harvests from that verified
code, so the metadata costs nothing new and is never derived from an unverified
guess.

**The vocabulary is closed.** An identifier outside it is ignored rather than
recorded. That is what keeps the output a small, queryable set instead of an
open-ended bag of local variable names, and what makes a bad entry *detectable*
(an unknown term) rather than merely implausible — the property that lets a
machine check the data instead of a human judging it.
"""

from __future__ import annotations

import ast

# Callables and types reached by NAME. Mapping term -> the identifiers that mean
# it, so `collections.deque` and a bare `deque` both count as one structure.
_NAMED: dict[str, set[str]] = {
    # containers
    "deque": {"deque"},
    "defaultdict": {"defaultdict"},
    "counter": {"Counter"},
    "namedtuple": {"namedtuple"},
    "heap": {"heapq", "heappush", "heappop", "heapify", "nlargest", "nsmallest"},
    "set": {"set", "frozenset"},
    "dict": {"dict"},
    "list": {"list"},
    "tuple": {"tuple"},
    # iteration helpers
    "enumerate": {"enumerate"},
    "zip": {"zip"},
    "range": {"range"},
    "reversed": {"reversed"},
    "sorted": {"sorted"},
    # aggregation
    "min-max": {"min", "max"},
    "sum": {"sum"},
    "any-all": {"any", "all"},
    "len": {"len"},
    # object model
    "dataclass": {"dataclass", "field"},
    "enum": {"Enum", "IntEnum", "StrEnum", "auto"},
    "abc": {"ABC", "abstractmethod"},
    "property": {"property", "cached_property"},
    # domain shapes the curriculum uses by convention
    "tree-node": {"TreeNode"},
    "list-node": {"ListNode"},
}

# Syntax rather than names: constructs that carry meaning but have no identifier.
_SYNTACTIC = {
    "while-loop",
    "for-loop",
    "comprehension",
    "indexing",
    "slicing",
    "unpacking",
    "ternary",
    "recursion",
    "generator",
    "with-statement",
    "try-except",
    "f-string",
    "lambda",
    "decorator",
    "class-def",
    "yield",
}

VOCABULARY: frozenset[str] = frozenset(_NAMED) | frozenset(_SYNTACTIC)


# What an INTERVIEWER names. These are declared, never harvested — an AST can
# see a while loop and a deque but cannot see that together they are a sliding
# window. Naming one is LOCAL recognition with the solution in hand, which a
# model does reliably; it is nothing like inferring a dependency graph across
# the whole corpus, which is the expensive thing this design avoids asking for.
#
# Small on purpose. Twelve patterns that each mean something beat forty that
# blur, and the cap forces a written justification before the list grows into an
# ontology.
#
# Sized against the corpus rather than guessed: a first 12-term draft left 57 of
# the 96 Algorithms atoms unnameable, and the gap was not noise — `stack`,
# `intervals`, `dp`, `topological-order`, `trie`, `union-find` and `bit-trick`
# are all patterns an interviewer names outright. Nineteen covers the ladder
# without blurring.
PATTERNS: frozenset[str] = frozenset({
    "two-pointer",
    "sliding-window",
    "fast-slow-pointer",
    "binary-search-on-index",
    "frontier-queue",          # BFS
    "depth-first-walk",        # DFS / recursion over a structure
    "seen-set",
    "frequency-count",
    "memoisation",
    "backtracking",
    "prefix-accumulation",
    "greedy-choice",
    "stack-discipline",        # LIFO: matching, monotonic, undo
    "interval-merge",
    "heap-selection",          # top-k / k-way merge
    "topological-order",
    "trie-walk",
    "union-find",
    "bit-trick",
})

# Substrings that reliably indicate a pattern in a rule name. Used ONLY to seed
# a suggestion for review — never to write the field. `slots-memory` matches a
# naive "memo" probe and has nothing to do with memoisation, which is exactly
# why a model reads the atom instead of a regex deciding.
_RULE_HINTS: list[tuple[str, str]] = [
    ("two-pointer", "two-pointer"),
    ("sliding-window", "sliding-window"),
    ("window-", "sliding-window"),
    ("fast-slow", "fast-slow-pointer"),
    ("binary-search", "binary-search-on-index"),
    ("bfs", "frontier-queue"),
    ("dfs", "depth-first-walk"),
    ("backtrack", "backtracking"),
    ("prefix-sum", "prefix-accumulation"),
    ("greedy", "greedy-choice"),
    ("-seen", "seen-set"),
    ("frequency", "frequency-count"),
    ("memoize", "memoisation"),
    ("memoise", "memoisation"),
    ("stack", "stack-discipline"),
    ("intervals", "interval-merge"),
    ("heap", "heap-selection"),
    ("topo", "topological-order"),
    ("trie", "trie-walk"),
    ("union", "union-find"),
    ("bit", "bit-trick"),
    ("dp", "memoisation"),
]


def unknown_patterns(patterns: list[str]) -> list[str]:
    """Patterns not in the vocabulary — the guard on declared data.

    Structures can be re-harvested if they go wrong; a declared pattern cannot,
    so this check is the only thing between a typo and a permanently wrong query
    result.
    """
    return sorted(p for p in patterns if p not in PATTERNS)


# Beyond this, a label stops discriminating: an atom tagged with four patterns
# matches every query and identifies nothing.
MAX_PATTERNS_PER_ATOM = 2


def validate_declarations(declarations: list[dict]) -> list[str]:
    """Check a batch of declared patterns before any of it is written.

    Patterns are authored, not harvested, so this is the only thing between a
    model's typo and a permanently wrong query result — and unlike a structure,
    a bad pattern cannot be re-derived later. Returns human-readable problems;
    an empty list means the batch is safe to apply.
    """
    problems: list[str] = []
    for entry in declarations:
        atom_id = entry.get("id")
        patterns = entry.get("patterns") or []
        unknown = unknown_patterns(patterns)
        if unknown:
            problems.append(f"A{atom_id}: not in the vocabulary: {', '.join(unknown)}")
        if len(patterns) > MAX_PATTERNS_PER_ATOM:
            problems.append(
                f"A{atom_id}: {len(patterns)} patterns, at most {MAX_PATTERNS_PER_ATOM}"
            )
        if len(set(patterns)) != len(patterns):
            problems.append(f"A{atom_id}: repeats a pattern")
    return problems


def patterns_from_rule(rule: str) -> list[str]:
    """Patterns a rule name already states — a SUGGESTION, not an answer.

    79 of 349 rules name their pattern outright (`two-pointer-init-both-ends`,
    `bfs-init-and-pop`), so this recovers most of the corpus for free. It is
    deliberately conservative: hints must match a hyphen-delimited segment, so
    `slots-memory` does not read as memoisation. A human or model still confirms.
    """
    segments = set(rule.lower().split("-"))
    found: set[str] = set()
    for hint, pattern in _RULE_HINTS:
        needle = hint.strip("-")
        if "-" in needle:
            if needle in rule.lower():
                found.add(pattern)
        elif needle in segments:
            found.add(pattern)
    return sorted(found)


# Above this share of the corpus, a term stops telling you anything about the
# atom that carries it. Measured on the real harvest: `indexing` reached 64% and
# `for-loop` 55%, so a synthesis briefing built from the raw list would open with
# "you already own indexing" — true of two atoms in three, and therefore no
# information at all. Applying the ceiling drops the median from 4 terms to 2 and
# leaves the ones that characterise: deque for BFS, heap for Dijkstra.
# A term appearing in more than this fraction of the corpus says nothing about
# a particular atom. 0.40 was too loose to do its job: `indexing` is the single
# most common structure (103 of 279 atoms, 36%) and slipped under the bar, so an
# abstract-classmethod atom greeted the learner with "you already own Indexing
# and slicing" — true, useless, and confusing, because nothing in the atom is
# about indexing beyond an incidental cfg['n'] lookup.
#
# 0.30 drops exactly `indexing` and `for-loop`, the two terms that are genuinely
# everywhere, and keeps `class-def` (27%), which still distinguishes an atom.
NOISE_CEILING = 0.30


# The bridge: a harvested structure -> the concept that TEACHES it.
#
# This is the link that makes a synthesis briefing possible. Structures are
# vocabulary terms read out of a solution; concepts are declared clusters of
# atoms with a briefing and a mastery award. Without this map the two layers
# never meet, and a briefing can describe what an algorithm uses but not what
# the learner already owns.
#
# Deliberately partial. A structure with no entry means "no declared concept
# teaches this", and a briefing must then stay silent about it rather than
# claim credit the learner never earned. A test forbids mapping onto a concept
# that is not declared, so this cannot promise a briefing that does not exist.
STRUCTURE_CONCEPT: dict[str, str] = {
    # loops
    "for-loop": "loops",
    "while-loop": "loops",
    "range": "loops",
    "enumerate": "loops",
    "zip": "loops",
    # indexing & slicing
    "indexing": "indexing-and-slicing",
    "slicing": "indexing-and-slicing",
    "len": "indexing-and-slicing",
    # the three collections
    "list": "collection-literals",
    "set": "collection-literals",
    "defaultdict": "collection-literals",
    # tuples & unpacking
    "unpacking": "tuples",
    # conditionals
    "ternary": "conditionals",
    # functions
    "recursion": "functions",
    "lambda": "functions",
    # arithmetic
    "sum": "arithmetic",
    "min-max": "arithmetic",
    # class mechanics
    "class-def": "classes-and-instances",
    "property": "properties",
    "dataclass": "dataclasses",
    "abc": "interfaces",
    # decorators & teardown
    "decorator": "function-wrapping-decorators",
    "with-statement": "deterministic-teardown",
    "try-except": "raising-failure-early",
    # specialised containers
    "deque": "deque-both-ends",
    "heap": "heapq-priority",
    "counter": "collections-specialized-containers",
    "namedtuple": "collections-specialized-containers",
    "dict": "collection-literals",
    "enum": "enums",
    "comprehension": "comprehensions",
    # NOT mapped, on purpose — no declared concept teaches these yet:
    #   generator, yield, sorted, f-string, any-all
}


def concept_for_structure(structure: str) -> str | None:
    """The concept that teaches ``structure``, or None if none does yet."""
    return STRUCTURE_CONCEPT.get(structure)


def concepts_behind(structures: list[str]) -> list[str]:
    """The declared concepts behind a set of structures, deduplicated.

    `for-loop` and `while-loop` are both `loops`; a briefing must name it once.
    Sorted so the sentence a view builds is stable between runs.
    """
    found = {c for s in structures if (c := concept_for_structure(s))}
    return sorted(found)


def characteristic(terms: list[str], corpus: list[list[str]]) -> list[str]:
    """The terms in ``terms`` that actually distinguish this atom.

    A briefing should name what makes an atom different, not what it shares with
    everything. Returns ``[]`` when every term is ubiquitous — honest emptiness
    beats a sentence built from noise.

    The ceiling is recomputed from ``corpus`` on every call rather than frozen,
    so it stays a query over current data instead of a judgement that silently
    ages as atoms are added.
    """
    if not corpus:
        return sorted(terms)
    counts: dict[str, int] = {}
    for entry in corpus:
        for term in set(entry):
            counts[term] = counts.get(term, 0) + 1
    limit = len(corpus) * NOISE_CEILING
    return sorted(t for t in set(terms) if counts.get(t, 0) <= limit)


def unknown_terms(terms: list[str]) -> list[str]:
    """Terms not in the vocabulary — the guard against typos and drift.

    A hand-authored or agent-supplied list is checkable against this instead of
    being trusted, which is the whole reason the vocabulary is closed.
    """
    return sorted(t for t in terms if t not in VOCABULARY)


def harvest(source: str) -> list[str]:
    """The structures ``source`` uses, as a sorted list of vocabulary terms.

    Sorted because the result is written to the curriculum and diffed in git;
    set iteration order would produce a spurious diff on every re-harvest.

    Returns ``[]`` for source that does not parse. A harvest failure must never
    block authoring — these are metadata, and the gradeability gate is the real
    quality bar.
    """
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return []

    found: set[str] = set()
    found |= _named_structures(tree)
    found |= _syntactic_structures(tree)
    return sorted(found)


def _named_structures(tree: ast.AST) -> set[str]:
    """Vocabulary terms reached through a name that is actually USED.

    Import statements are deliberately not counted: importing ``deque`` and never
    calling it is not using a deque, and counting it would let a copied import
    header inflate every record.
    """
    used: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Name):
            used.add(node.id)
        elif isinstance(node, ast.Attribute):
            # `collections.deque(...)` — the structure is the attribute, and the
            # module name is noise.
            used.add(node.attr)
    return {term for term, names in _NAMED.items() if used & names}


def _syntactic_structures(tree: ast.AST) -> set[str]:
    """Constructs that are syntax, not identifiers."""
    found: set[str] = set()
    if _is_recursive(tree):
        found.add("recursion")
    for node in ast.walk(tree):
        match node:
            case ast.While():
                found.add("while-loop")
            case ast.For() | ast.AsyncFor():
                found.add("for-loop")
            case ast.ListComp() | ast.SetComp() | ast.DictComp():
                found.add("comprehension")
            case ast.GeneratorExp():
                found.add("generator")
            case ast.IfExp():
                found.add("ternary")
            case ast.With() | ast.AsyncWith():
                found.add("with-statement")
            case ast.Try():
                found.add("try-except")
            case ast.JoinedStr():
                found.add("f-string")
            case ast.Lambda():
                found.add("lambda")
            case ast.Yield() | ast.YieldFrom():
                found.add("yield")
            case ast.ClassDef():
                found.add("class-def")
                if node.decorator_list:
                    found.add("decorator")
            case ast.FunctionDef() | ast.AsyncFunctionDef():
                if node.decorator_list:
                    found.add("decorator")
            case ast.Subscript():
                # A slice reads very differently from a single-element lookup, so
                # they are separate terms even though both are Subscript nodes.
                found.add("slicing" if isinstance(node.slice, ast.Slice) else "indexing")
            case ast.Assign(targets=[ast.Tuple()]):
                found.add("unpacking")
            case ast.For(target=ast.Tuple()):
                found.add("unpacking")
    return found


def _is_recursive(tree: ast.AST) -> bool:
    """True when some function calls ITSELF.

    Checked per function rather than against every local name: calling a helper
    is not recursion, and treating it as such would stamp the term on most
    multi-function solutions. Mutual recursion (a calls b calls a) is not
    detected — rare in this curriculum, and worth a false negative to keep the
    signal honest.
    """
    for node in ast.walk(tree):
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        for inner in ast.walk(node):
            if isinstance(inner, ast.Call) and isinstance(inner.func, ast.Name):
                if inner.func.id == node.name:
                    return True
    return False
