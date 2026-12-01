"""Python's authoring checks: how much a prompt leaks, and what it promises.

Moved verbatim from ``tools/atomctl.py`` (constraint C9), so atomctl asks the
language's plug-in instead of applying Python regexes to every language.
``tests/goldens/authoring.json`` pins every Python atom's result byte for byte.
"""

from __future__ import annotations

import re
from typing import Any

from pyladder_sidecar.complexity import validate_complexity
from pyladder_sidecar.plugins.base import GIVEN_PHRASE

# ------------------------------------------------------------------ leak scoring

# Signals that the prompt hands over the mechanism (the answer), not just the goal.
_LEAK_SIGNALS = [
    (r'@\w+', 25, "names a decorator"),
    (r'\b\w+\.\w+\(', 15, "names an exact method/constructor call"),
    (r'\b(?:using|via)\s+`?[\w.]+', 20, "says 'using/via <mechanism>'"),
    (r'`[\w.]+\([^)]*\)`', 20, "quotes an exact API call"),
    (r'\b[A-Za-z_]\w*\s*=\s*(?:True|False|\d+|\w+)\b', 12, "dictates an exact keyword/value"),
    (r'\b(?:enum|collections|dataclasses|itertools|functools)\.\w+', 22, "names the exact stdlib class"),
    (r'\b__\w+__\b', 8, "names a dunder to write"),
    (r'\bsuper\(\)', 18, "spells out super() call"),
    (r'\bself\.\w+\s*=', 10, "dictates the exact attribute assignment"),
]


def leak_score(atom: dict[str, Any]) -> tuple[int, list[str]]:
    """0 (pure goal/recall) .. 100 (answer dictated). Deterministic heuristic."""
    text = atom.get("prompt_template", "")
    # signature scaffolding is HANDED to the learner -> counts heavily as leak
    sig = (atom.get("run_spec") or {}).get("signature", "") if isinstance(atom.get("run_spec"), dict) else ""
    score = 0
    reasons = []
    for pat, weight, why in _LEAK_SIGNALS:
        hits = len(re.findall(pat, text))
        if hits:
            score += weight * min(hits, 2)
            reasons.append(why)
    # a signature that already names the mechanism (class X(enum.IntEnum): / @dataclass(...)) is a big giveaway
    if re.search(r'@\w+\(|enum\.\w+|\bclass\s+\{name\}\([\w.]+\)', sig):
        score += 30
        reasons.append("run_spec.signature scaffolds the mechanism")
    return min(100, score), reasons


# ------------------------------------------------------------------ promise checking

def _preamble_lines(atom: dict[str, Any]) -> list[str]:
    """The run_spec entries that RUN as setup rather than as checks.

    Per the run-grader contract (``grader.build_run_payload``), every ``asserts``
    entry that does not start with ``assert`` is concatenated as a preamble that
    runs alongside the learner's code. That preamble -- and nothing else -- is
    what the grader actually supplies.
    """
    run_spec = atom.get("run_spec")
    if not isinstance(run_spec, dict):
        return []
    return [e for e in run_spec.get("asserts", []) if not str(e).lstrip().startswith("assert")]


def promise_gap(atom: dict[str, Any]) -> tuple[bool, list[str]]:
    """Does the prompt promise a global the grader never supplies?

    Returns ``(clean, reasons)``. A name is a BROKEN PROMISE when all three hold:
    the reference solution assigns it at module level, the run_spec preamble does
    not define it, and the prompt calls it GIVEN (or assumed, or already defined).

    The submitted source is the whole program: the grader prepends only the
    preamble, so a name no one defines is a NameError no answer can avoid. A
    prompt that merely mentions a name is fine -- the beginner rungs name the
    variable they are asking for ("to a variable named `tail`"). Only claiming it
    ALREADY EXISTS is the lie, because that is what stops the learner writing it.
    """
    prompt = atom.get("prompt_template", "") or ""
    correct = (atom.get("example") or {}).get("correct", "") or ""
    preamble = _preamble_lines(atom)
    reasons = []
    for name in sorted(set(re.findall(r'^([A-Za-z_]\w*)\s*=', correct, re.MULTILINE))):
        if any(re.match(rf'\s*{re.escape(name)}\s*=', str(line)) for line in preamble):
            continue
        # Either order: "Given UNITS keyed in lowercase" puts the claim first,
        # "a Node type is already defined" puts it after.
        if not (re.search(rf'{GIVEN_PHRASE}[^.]{{0,40}}\b{re.escape(name)}\b', prompt, re.IGNORECASE)
                or re.search(rf'\b{re.escape(name)}\b[^.]{{0,40}}{GIVEN_PHRASE}', prompt, re.IGNORECASE)):
            continue
        reasons.append(
            f"{name}: prompt calls it GIVEN but nothing defines it — "
            f"every answer dies on NameError"
        )
    return (not reasons), reasons


# ------------------------------------------------------------------ complexity

def complexity_problems(complexity: object) -> list[str]:
    """Every problem with an atom's ``complexity`` field (see ``complexity.py``)."""
    return validate_complexity(complexity)


class PythonAuthoring:
    """The authoring hooks atomctl calls for a Python atom."""

    id = "python"

    def leak_score(self, atom: dict[str, Any]) -> tuple[int, list[str]]:
        return leak_score(atom)

    def promise_gap(self, atom: dict[str, Any]) -> tuple[bool, list[str]]:
        return promise_gap(atom)

    def complexity_problems(self, complexity: object) -> list[str]:
        return complexity_problems(complexity)
