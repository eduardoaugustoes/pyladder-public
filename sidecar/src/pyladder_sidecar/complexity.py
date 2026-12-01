"""The ``complexity`` field every atom carries: parsed, compared, validated.

Two questions, kept apart because they combine:

* **Which input?** -- the *case*: ``best``, ``average``, ``worst``, and optionally
  ``amortized``. Each case says ``when`` it happens: the data that produces it.
* **How exact is the bound?** -- the *notation*: ``Θ`` exact, ``O`` a ceiling,
  ``Ω`` a floor.

    "complexity": {
      "sizes": {"n": "len(items)"},
      "time": {
        "best":    {"bound": "Θ(n)",  "when": "items already sorted"},
        "average": {"bound": "Θ(n²)", "when": "items in random order"},
        "worst":   {"bound": "Θ(n²)", "when": "items in reverse order"}
      },
      "space": {
        "best":    {"bound": "Θ(1)", "when": "any input"},
        "average": {"bound": "Θ(1)", "when": "any input"},
        "worst":   {"bound": "Θ(1)", "when": "any input"}
      },
      "why": "...",
      "alternatives": [                                        # optional
        {"approach": "...", "note": "...",
         "time":  {"worst": {"bound": "Θ(n log n)", "when": "any input"}},
         "space": {"worst": {"bound": "Θ(n)", "when": "any input"}}}
      ]
    }

The bounds describe **this atom's reference solution**; faster or leaner ways go
in ``alternatives``. ``space`` is auxiliary space INCLUDING the output the
function builds, excluding the input.

Bounds are stored as strings, so the JSON stays readable, and parsed here into
:class:`Bound`, so code can compare them (:func:`compare`), check that best ≤
average ≤ worst, and check a claim against a measured growth exponent
(:meth:`Expr.degree`).

Lives in the runtime package, like the structure vocabulary, so atomctl and the
repo test can never disagree about what a valid field is.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from fractions import Fraction

#: Closed on purpose, like category/track/tier: a new letter is a decision, not
#: a typo that joins the set it is checked against.
SIZE_LETTERS = ("n", "m", "k", "L", "V", "E", "d", "w")
_LETTER_LIST = " ".join(SIZE_LETTERS)

KINDS = ("Θ", "O", "Ω")
CASES = ("best", "average", "worst")
OPTIONAL_CASES = ("amortized",)


class BoundError(ValueError):
    """A bound string that does not parse; the message says what to change."""


# ------------------------------------------------------------------ the model

#: How fast one size letter grows inside a term, compared lexicographically:
#: a factorial beats any exponential, an exponential beats any power, a power
#: beats any log. ``base`` 1 means "no exponential".
@dataclass(frozen=True, order=True)
class Growth:
    factorial: int = 0
    base: int = 1
    power: Fraction = Fraction(0)
    log: int = 0

    def times(self, other: Growth) -> Growth:
        return Growth(self.factorial + other.factorial, self.base * other.base,
                      self.power + other.power, self.log + other.log)


_NONE = Growth()


@dataclass(frozen=True)
class Term:
    """A product of factors, one Growth per letter; empty = the constant 1."""
    parts: tuple[tuple[str, Growth], ...] = ()

    def of(self, letter: str) -> Growth:
        return dict(self.parts).get(letter, _NONE)

    def letters(self) -> set[str]:
        return {letter for letter, _ in self.parts}

    def times(self, other: Term) -> Term:
        merged = dict(self.parts)
        for letter, growth in other.parts:
            merged[letter] = merged.get(letter, _NONE).times(growth)
        return Term(tuple(sorted(merged.items())))

    def at_most(self, other: Term) -> bool:
        """True when self grows no faster than other in EVERY letter."""
        return all(self.of(x) <= other.of(x) for x in self.letters() | other.letters())


@dataclass(frozen=True)
class Expr:
    """A sum of terms."""
    terms: tuple[Term, ...]

    def letters(self) -> set[str]:
        return set().union(*(t.letters() for t in self.terms))

    def at_most(self, other: Expr) -> bool:
        return all(any(t.at_most(u) for u in other.terms) for t in self.terms)

    def degree(self, letter: str) -> Fraction | None:
        """The power of ``letter`` in the fastest-growing term, other sizes fixed.

        What a growth measurement should find when only ``letter`` varies. None
        when the dominant growth in that letter is exponential or factorial: no
        single power describes it.
        """
        top = max((t.of(letter) for t in self.terms), default=_NONE)
        if top.factorial or top.base > 1:
            return None
        return top.power


@dataclass(frozen=True)
class Bound:
    kind: str
    expr: Expr


# ------------------------------------------------------------------ the parser

_SUPER = str.maketrans("⁰¹²³⁴⁵⁶⁷⁸⁹ⁿᵐᵏᴸⱽᴱᵈʷ", "0123456789nmkLVEdw")
_SUPER_RUN = re.compile(r"[⁰¹²³⁴⁵⁶⁷⁸⁹ⁿᵐᵏᴸⱽᴱᵈʷ]+")
_TOKEN = re.compile(r"\s*(\d+|[A-Za-z]+|[()^+·×*!√/])")


def _tokens(text: str) -> list[str]:
    text = _SUPER_RUN.sub(lambda m: "^" + m.group().translate(_SUPER), text)
    pos, out = 0, []
    while pos < len(text):
        if text[pos:].strip() == "":
            break
        match = _TOKEN.match(text, pos)
        if not match:
            raise BoundError(f"cannot read {text[pos:].strip()!r}")
        out.append(match.group(1))
        pos = match.end()
    return out


class _Parser:
    def __init__(self, tokens: list[str]):
        self.tokens, self.i = tokens, 0

    def peek(self) -> str | None:
        return self.tokens[self.i] if self.i < len(self.tokens) else None

    def take(self, expected: str | None = None) -> str:
        token = self.peek()
        if token is None or (expected is not None and token != expected):
            raise BoundError(f"expected {expected or 'more'}, found {token or 'the end'}")
        self.i += 1
        return token

    def expr(self) -> Expr:
        terms = list(self.term().terms)
        while self.peek() == "+":
            self.take()
            terms += self.term().terms
        return Expr(tuple(terms))

    def term(self) -> Expr:
        result = Expr((Term(),))
        first = True
        while self.peek() not in (None, "+", ")"):
            if self.peek() in ("·", "×", "*"):
                self.take()
            factor = self.factor(alone=first and self._factor_ends_term())
            result = Expr(tuple(a.times(b) for a in result.terms for b in factor.terms))
            first = False
        if first:
            raise BoundError(f"expected a term, found {self.peek() or 'the end'}")
        return result

    def _factor_ends_term(self) -> bool:
        """True when the next factor is the whole term (so a bare 1 is allowed)."""
        nxt = self.tokens[self.i + 1] if self.i + 1 < len(self.tokens) else None
        return nxt in (None, "+", ")")

    def _letter(self) -> str:
        word = self.take()
        if word not in SIZE_LETTERS:
            raise BoundError(f"{word} is not a size letter ({_LETTER_LIST})")
        return word

    def _int(self) -> int:
        token = self.take()
        if not token.isdigit():
            raise BoundError(f"expected a number, found {token}")
        return int(token)

    def factor(self, *, alone: bool) -> Expr:
        token = self.peek()
        if token == "(":
            self.take()
            inner = self.expr()
            self.take(")")
            return inner
        if token in ("√", "sqrt"):
            self.take()
            bracket = self.peek() == "("
            if bracket:
                self.take()
            letter = self._letter()
            if bracket:
                self.take(")")
            return Expr((Term(((letter, Growth(power=Fraction(1, 2))),)),))
        if token == "log":
            self.take()
            log_power = 1
            if self.peek() == "^":
                self.take()
                log_power = self._int()
            bracket = self.peek() == "("
            if bracket:
                self.take()
            letter = self._letter()
            if bracket:
                self.take(")")
            return Expr((Term(((letter, Growth(log=log_power)),)),))
        if token is not None and token.isdigit():
            number = self._int()
            if self.peek() == "^":
                self.take()
                exponent = self.peek()
                if exponent in SIZE_LETTERS:
                    letter = self._letter()
                    if number < 2:
                        raise BoundError(f"{number}^{letter} is a constant; drop it")
                    return Expr((Term(((letter, Growth(base=number)),)),))
                raise BoundError(f"{number}^{exponent} is a constant factor; drop it")
            if number == 1 and alone:
                return Expr((Term(),))
            raise BoundError(f"constant factor {number}; drop constants")
        if token is not None and token.isalpha():
            letter = self._letter()
            if self.peek() == "!":
                self.take()
                return Expr((Term(((letter, Growth(factorial=1)),)),))
            power = Fraction(1)
            if self.peek() == "^":
                self.take()
                if self.peek() == "(":
                    self.take()
                    top = self._int()
                    self.take("/")
                    bottom = self._int()
                    if bottom == 0:
                        raise BoundError("an exponent's denominator cannot be 0")
                    power = Fraction(top, bottom)
                    self.take(")")
                else:
                    power = Fraction(self._int())
            return Expr((Term(((letter, Growth(power=power)),)),))
        raise BoundError(f"unexpected {token or 'end'}")


def parse_bound(text: str) -> Bound:
    """``"Θ(n log n)"`` -> :class:`Bound`; raises :class:`BoundError` with a fix."""
    text = text.strip()
    kind = text[:1]
    if kind not in KINDS or text[1:2] != "(" or not text.endswith(")"):
        raise BoundError("must look like Θ(...), O(...) or Ω(...)")
    parser = _Parser(_tokens(text[2:-1]))
    expr = parser.expr()
    if parser.peek() is not None:
        raise BoundError(f"unexpected {parser.peek()}")
    terms = expr.terms
    for i, t in enumerate(terms):
        for j, u in enumerate(terms):
            if i != j and t.at_most(u) and (not u.at_most(t) or i > j):
                raise BoundError("a term grows no faster than another term; drop it")
    return Bound(kind, expr)


def compare(a: Bound, b: Bound) -> str:
    """'less', 'equal', 'greater' or 'incomparable' -- growth only, kinds ignored.

    Incomparable is a real answer, not a failure: Θ(n·m) and Θ(n + m²) each win
    for some sizes, and which one is faster depends on the data.
    """
    le, ge = a.expr.at_most(b.expr), b.expr.at_most(a.expr)
    return {(True, True): "equal", (True, False): "less",
            (False, True): "greater"}.get((le, ge), "incomparable")


# ------------------------------------------------------------------ validation

def _cases(label: str, value: object, required: tuple[str, ...], problems: list[str]) -> dict[str, Bound]:
    if not isinstance(value, dict):
        problems.append(f"{label} must be an object of cases")
        return {}
    allowed = set(CASES) | set(OPTIONAL_CASES)
    for case in required:
        if case not in value:
            problems.append(f"{label}.{case} is required")
    unknown = sorted(set(value) - allowed)
    if unknown:
        problems.append(f"{label} has unknown cases: {', '.join(unknown)}")
    parsed: dict[str, Bound] = {}
    for case in [c for c in (*CASES, *OPTIONAL_CASES) if c in value]:
        entry = value[case]
        where = f"{label}.{case}"
        if not isinstance(entry, dict) or set(entry) != {"bound", "when"}:
            problems.append(f"{where} must be {{\"bound\": ..., \"when\": ...}}")
            continue
        if not isinstance(entry["when"], str) or not entry["when"].strip():
            problems.append(f"{where}.when must say which input gives this case")
        try:
            parsed[case] = parse_bound(entry["bound"])
        except (BoundError, AttributeError) as exc:
            problems.append(f"{where}.bound: {exc}")
    for low, high in (("best", "average"), ("average", "worst"), ("best", "worst"), ("amortized", "worst")):
        a, b = parsed.get(low), parsed.get(high)
        if a and b and a.kind == b.kind == "Θ" and compare(a, b) == "greater":
            problems.append(f"{label}: {low} grows faster than {high}")
    return parsed


def validate_complexity(c: object) -> list[str]:
    """Every problem with ``c``, as sentences; an empty list means valid."""
    if not isinstance(c, dict):
        return ["complexity must be an object"]
    problems: list[str] = []
    for key in ("sizes", "time", "space", "why"):
        if key not in c:
            problems.append(f"complexity.{key} is required")
    unknown = sorted(set(c) - {"sizes", "time", "space", "why", "alternatives"})
    if unknown:
        problems.append(f"complexity has unknown keys: {', '.join(unknown)}")
    if problems:
        return problems
    if not isinstance(c["why"], str) or not c["why"].strip():
        problems.append("complexity.why must not be empty")
    sizes = c["sizes"]
    if not isinstance(sizes, dict):
        return problems + ["complexity.sizes must be an object"]
    for letter in sizes:
        if letter not in SIZE_LETTERS:
            problems.append(f"complexity.sizes defines {letter}, which is not a size letter ({_LETTER_LIST})")

    if c["time"] == "n/a" or c["space"] == "n/a":
        if c["time"] != c["space"]:
            problems.append("complexity.time and complexity.space must both be n/a, or neither")
        if sizes:
            problems.append("complexity.sizes must be empty when time and space are n/a")
        return problems

    bounds = list(_cases("complexity.time", c["time"], CASES, problems).values())
    bounds += _cases("complexity.space", c["space"], CASES, problems).values()
    alternatives = c.get("alternatives", [])
    if not isinstance(alternatives, list):
        problems.append("complexity.alternatives must be a list")
        alternatives = []
    for i, alt in enumerate(alternatives):
        label = f"complexity.alternatives[{i}]"
        if not isinstance(alt, dict):
            problems.append(f"{label} must be an object")
            continue
        missing = [k for k in ("approach", "note", "time", "space") if k not in alt]
        problems += [f"{label}.{k} is required" for k in missing]
        if missing:
            continue
        bounds += _cases(f"{label}.time", alt["time"], ("worst",), problems).values()
        bounds += _cases(f"{label}.space", alt["space"], ("worst",), problems).values()

    used = set().union(*(b.expr.letters() for b in bounds)) if bounds else set()
    for letter in sorted(used - set(sizes)):
        problems.append(f"complexity uses {letter}, which sizes does not define")
    for letter in sizes:
        if letter in SIZE_LETTERS and letter not in used:
            problems.append(f"complexity.sizes defines {letter}, which no bound uses")
    return problems
