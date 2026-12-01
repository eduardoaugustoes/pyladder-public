"""Diagnostic and stdout matching (engine item E2): ``run+stderr`` and ``run+stdout``.

A ``run`` atom may also grade what the language itself reports while the
answer runs, not only its asserts::

    "expect_diagnostics": [{"level": "Warning", "contains": "Undefined variable"}],
    "expect_stdout": "bye"

Either key puts the run in diagnostics mode (:attr:`RunPayload.diagnostics`):
for PHP, ``display_errors=stderr``, so the diagnostics arrive on stderr apart
from the output, and the learner's top-level code runs as a script would (an
uncaught exception is a real ``Fatal error``). The grade then passes only when

* the checks pass; when the program died of a listed Fatal (#109: a shutdown
  callback prints ``bye``), the runner runs the checks from its shutdown hook
  instead, in function scope, so they read the tree (or ``$GLOBALS``);
* every listed entry matches a diagnostic of its level whose text contains
  ``contains``, each entry its own diagnostic, so listing a Warning once means
  exactly one such Warning;
* no Warning or Fatal is left unlisted (an unlisted Notice or Deprecated is
  allowed, per the draft spec: "no unlisted Warning");
* the output equals ``expect_stdout`` after trimming (CRLF to LF, no outer
  whitespace), as a predict answer is compared.

``{name}``/``{value}`` fill ``contains`` and ``expect_stdout`` like any
run_spec entry. The diagnostic text is PHP's own: the grader parses what php
printed, never a message it composed. A learner who writes a line shaped like a
diagnostic to stderr themselves (``fwrite(STDERR, ...)``) is printing, not
triggering; an atom where that matters bans the call with a tree check.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, replace
from typing import Any

from pyladder_sidecar import predict
from pyladder_sidecar.plugins.base import (
    DIAGNOSTIC_KEYS,
    GradeResult,
    RunVerdict,
    substitute_bindings,
)

#: The levels an entry may name.
LEVELS = ("Warning", "Notice", "Deprecated", "Fatal")
#: The levels a run may not print unlisted.
UNLISTED_FAILS = ("Warning", "Fatal")
#: How php's CLI labels each level on stderr.
PHP_LABELS = {"Warning": "Warning", "Notice": "Notice", "Deprecated": "Deprecated",
              "Fatal error": "Fatal"}

HEADER = re.compile(r"^(?P<label>Warning|Notice|Deprecated|Fatal error): (?P<rest>.*)$")
#: `` in <absolute path> on line N`` and, for an uncaught exception, `` in <path>:N``.
#: Greedy, so a message that itself says " in /" keeps it.
AT_LINE = re.compile(r"^(?P<message>.*) in (?P<file>/.+) on line (?P<line>\d+)$")
AT_COLON = re.compile(r"^(?P<message>.*) in (?P<file>/.+):(?P<line>\d+)$")


@dataclass(frozen=True)
class Diagnostic:
    """One diagnostic php printed: its level, message and line, and the raw text."""

    level: str
    message: str
    line: int | None
    text: str

    def described(self) -> str:
        where = f" on line {self.line}" if self.line is not None else ""
        return f"{self.level}{where}: {self.message}"


def parse(stderr: str) -> list[Diagnostic]:
    """Every diagnostic in ``stderr``; a stack trace stays with its Fatal."""
    blocks: list[tuple[str, str, list[str]]] = []
    for line in stderr.splitlines():
        header = HEADER.match(line)
        if header:
            blocks.append((PHP_LABELS[header["label"]], header["rest"], [line]))
        elif blocks:
            blocks[-1][2].append(line)
    found = []
    for level, rest, lines in blocks:
        located = AT_LINE.match(rest) or AT_COLON.match(rest)
        message = located["message"] if located else rest
        line_number = int(located["line"]) if located else None
        found.append(Diagnostic(level=level, message=message, line=line_number,
                                text="\n".join(lines)))
    return found


def expectations(
    run_spec: dict[str, Any], bindings: dict[str, Any]
) -> tuple[list[tuple[str, str]], str | None]:
    """The listed ``(level, contains)`` pairs and the expected stdout, bindings filled.

    A malformed spec is a ``TypeError``, the way a bad ``namespace`` is.
    """
    raw = run_spec.get("expect_diagnostics", [])
    if not isinstance(raw, list):
        raise TypeError("run_spec expect_diagnostics must be a list of {level, contains}")
    listed = []
    for entry in raw:
        if not isinstance(entry, dict) or set(entry) != {"level", "contains"}:
            raise TypeError(f"an expect_diagnostics entry is exactly {{level, contains}}, not {entry!r}")
        level, contains = entry["level"], entry["contains"]
        if level not in LEVELS:
            raise TypeError(f"expect_diagnostics level must be one of {LEVELS}, not {level!r}")
        if not isinstance(contains, str) or not contains:
            raise TypeError("expect_diagnostics contains must be non-empty text")
        listed.append((level, substitute_bindings(contains, bindings)))
    stdout = run_spec.get("expect_stdout")
    if stdout is not None and not isinstance(stdout, str):
        raise TypeError(f"run_spec expect_stdout must be text, not {stdout!r}")
    return listed, (substitute_bindings(stdout, bindings) if stdout is not None else None)


def spec_problems(atom: dict[str, Any]) -> list[str]:
    """Every reason an atom's E2 keys cannot be graded (atomctl's gate)."""
    run_spec = atom.get("run_spec")
    if not isinstance(run_spec, dict) or not any(key in run_spec for key in DIAGNOSTIC_KEYS):
        return []
    if atom.get("grader_type") != "run":
        return [f"{'/'.join(DIAGNOSTIC_KEYS)} belong to a run atom only"]
    try:
        expectations(run_spec, {})
    except TypeError as error:
        return [str(error)]
    return []


def _claims(listed: list[tuple[str, str]], found: list[Diagnostic]) -> dict[int, int]:
    """A largest matching of entries to diagnostics: ``{diagnostic index: entry index}``.

    Each entry claims a diagnostic of its own (augmenting paths), so a broad
    entry never takes the only diagnostic a narrower one could match.
    """
    owner: dict[int, int] = {}

    def place(entry: int, seen: set[int]) -> bool:
        level, contains = listed[entry]
        for index, diagnostic in enumerate(found):
            if index in seen or diagnostic.level != level or contains not in diagnostic.text:
                continue
            seen.add(index)
            if index not in owner or place(owner[index], seen):
                owner[index] = entry
                return True
        return False

    for entry in range(len(listed)):
        place(entry, set())
    return owner


def judge(
    result: GradeResult, run: RunVerdict, run_spec: dict[str, Any], bindings: dict[str, Any]
) -> GradeResult:
    """``result`` (the checks' grade) held to the atom's E2 expectations."""
    if run.timed_out or run.verdict is None:
        return result
    listed, stdout = expectations(run_spec, bindings)
    found = parse(run.stderr)
    owner = _claims(listed, found)
    claimed = {listed[entry][0] for entry in owner.values()}
    died_as_listed = bool(run.verdict.get("fatal")) and "Fatal" in claimed
    if not result.passed and not died_as_listed:
        return result
    missing = [listed[e] for e in range(len(listed)) if e not in owner.values()]
    if missing:
        level, contains = missing[0]
        return _failed(result, f"PHP printed no {level} containing {contains!r}")
    unlisted = [d for i, d in enumerate(found) if i not in owner and d.level in UNLISTED_FAILS]
    if unlisted:
        return _failed(result, f"PHP printed an unexpected {unlisted[0].described()}")
    if stdout is not None and predict.normalize(run.output) != predict.normalize(stdout):
        printed = predict.normalize(run.output)
        return _failed(result, f"it printed {printed!r}, not {predict.normalize(stdout)!r}")
    return replace(result, passed=True, reason="")


def _failed(result: GradeResult, reason: str) -> GradeResult:
    return replace(result, passed=False, reason=reason)
