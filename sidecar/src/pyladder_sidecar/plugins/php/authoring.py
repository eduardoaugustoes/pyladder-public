"""PHP's authoring checks: how much a prompt leaks, and what it promises (C9).

The same two questions atomctl asks of a Python atom, asked in PHP's terms:

* **Leak.** The signals are PHP's ways of handing over the mechanism: an exact
  ``->method(`` or ``Class::method(`` call, an attribute (``#[Override]``, the
  counterpart of a decorator), a magic method, ``parent::__construct(``, the
  exact ``$this->prop =`` to write. The prose signals (``using``/``via``, a
  quoted call) are the same as Python's. Weights follow the Python table, so a
  score means the same thing in both languages.
* **Promise.** A prompt that calls a name GIVEN, while only the reference
  solution defines it, sends every learner into an undefined name. PHP names a
  variable ``$NAME =`` and a constant ``const NAME =`` or ``define('NAME', …)``.
  The setup is read with :func:`split_run_spec`, the one rule the grader uses,
  so the check and the grader cannot disagree about what is supplied.
* **Complexity.** :func:`validate_complexity` is language-neutral: bounds are
  maths over size letters, and each size's description (``count($items)``) is
  prose for the reader, never parsed. So PHP uses it unchanged; there is no
  PHP-specific part to check.
"""

from __future__ import annotations

import re
from typing import Any

from pyladder_sidecar.complexity import validate_complexity
from pyladder_sidecar.plugins.base import GIVEN_PHRASE, split_run_spec

_LEAK_SIGNALS = [
    (r'#\[\w+', 25, "names an attribute"),
    (r'->\w+\(', 15, "names an exact method call"),
    (r'\b\w+::\w+\(', 15, "names an exact static call"),
    (r'\b(?:using|via)\s+`?[\w$>:\\-]+', 20, "says 'using/via <mechanism>'"),
    (r'`[\w$>:\\-]+\([^)]*\)`', 20, "quotes an exact API call"),
    (r'\$\w+\s*=\s*(?:true|false|null|\d+|\w+)\b', 12, "dictates an exact value"),
    (r'\b__\w+\b', 8, "names a magic method to write"),
    (r'\bparent::__construct\(', 18, "spells out the parent constructor call"),
    (r'\$this->\w+\s*=', 10, "dictates the exact property assignment"),
]

#: A signature that already declares the mechanism: an attribute, the parent
#: class or interface, or a backed enum's type.
_SCAFFOLDED_SIGNATURE = r'#\[\w+|\b(?:extends|implements)\s+\\?\w+|\benum\s+\{name\}\s*:'


def leak_score(atom: dict[str, Any]) -> tuple[int, list[str]]:
    """0 (pure goal/recall) .. 100 (answer dictated). Deterministic heuristic."""
    text = atom.get("prompt_template", "") or ""
    run_spec = atom.get("run_spec")
    signature = run_spec.get("signature", "") if isinstance(run_spec, dict) else ""
    score = 0
    reasons = []
    for pattern, weight, why in _LEAK_SIGNALS:
        hits = len(re.findall(pattern, text, re.IGNORECASE))
        if hits:
            score += weight * min(hits, 2)
            reasons.append(why)
    if re.search(_SCAFFOLDED_SIGNATURE, signature or ""):
        score += 30
        reasons.append("run_spec.signature scaffolds the mechanism")
    return min(100, score), reasons


_DEFINED = (
    r'^\s*\$([A-Za-z_]\w*)\s*=(?!=)',
    r'^\s*const\s+([A-Za-z_]\w*)\s*=',
    r'^\s*define\(\s*[\'"]([A-Za-z_]\w*)[\'"]',
)


def _defined_names(code: str) -> set[str]:
    return {name for pattern in _DEFINED for name in re.findall(pattern, code, re.MULTILINE)}


def _setup(atom: dict[str, Any]) -> tuple[str, ...]:
    run_spec = atom.get("run_spec")
    if not isinstance(run_spec, dict):
        return ()
    try:
        setup, _ = split_run_spec(run_spec, {})
    except ValueError:
        return ()
    return setup


def promise_gap(atom: dict[str, Any]) -> tuple[bool, list[str]]:
    """Does the prompt promise a variable or constant the grader never supplies?

    Returns ``(clean, reasons)``. A name is a broken promise when the reference
    solution defines it at the top level, the setup does not, and the prompt
    calls it GIVEN (or assumed, or already defined), before or after the name.
    """
    prompt = atom.get("prompt_template", "") or ""
    correct = (atom.get("example") or {}).get("correct", "") or ""
    supplied = _defined_names("\n".join(_setup(atom)))
    reasons = []
    for name in sorted(_defined_names(correct) - supplied):
        named = rf'\$?\b{re.escape(name)}\b'
        if not (re.search(rf'{GIVEN_PHRASE}[^.]{{0,40}}{named}', prompt, re.IGNORECASE)
                or re.search(rf'{named}[^.]{{0,40}}{GIVEN_PHRASE}', prompt, re.IGNORECASE)):
            continue
        reasons.append(
            f"{name}: prompt calls it GIVEN but nothing defines it — "
            f"every answer reads an undefined name"
        )
    return (not reasons), reasons


class PhpAuthoring:
    """The authoring hooks atomctl calls for a PHP atom."""

    id = "php"

    def leak_score(self, atom: dict[str, Any]) -> tuple[int, list[str]]:
        return leak_score(atom)

    def promise_gap(self, atom: dict[str, Any]) -> tuple[bool, list[str]]:
        return promise_gap(atom)

    def complexity_problems(self, complexity: object) -> list[str]:
        return validate_complexity(complexity)
