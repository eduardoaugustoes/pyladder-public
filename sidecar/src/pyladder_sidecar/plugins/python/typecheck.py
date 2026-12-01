"""Type-check a submission, because the run grader structurally cannot.

The run grader answers one question: does the code produce the right values?
That is the right question for almost every atom, and the wrong one for a
Protocol. ``isinstance`` against a Protocol compares method NAMES and ignores
signatures entirely, so this passes every assert:

    class Store(Protocol):
        def put(key: str, val: str) -> bool: ...   # `self` omitted

while being unimplementable — the declared contract takes two arguments and
every real method binds ``self`` first, so no class can satisfy it. mypy
reports four errors on it. Nothing at runtime notices.

**Advisory, not gating.** A type error does not fail an atom. Two live atoms
(A196, A201) carry unannotated collections *because their prompts dictate the
code*, and a checker that failed them would be wrong about the exercise rather
than right about the types. The verdict travels alongside the run result so the
learner sees it; deciding it should block is a separate call, made once the
corpus is clean enough that blocking is honest.

**Assembly order matters.** The source is placed FIRST, then the preamble, then
the asserts. The grader's own order puts the preamble first, which is fine at
runtime — everything shares one namespace — but reads as ``used-before-def`` to
a static checker in 96 of 312 atoms. Source-first matches how the learner's own
file would read, and drops the false positives to zero.
"""

from __future__ import annotations

import re
import subprocess
import sys
import tempfile
from pathlib import Path

from pyladder_sidecar.plugins.base import TypeError_, TypeVerdict

__all__ = ["TypeError_", "TypeVerdict", "assemble", "check", "worth_checking"]

TIMEOUT_SECONDS = 20
_ERROR = re.compile(r"^[^:]+:(\d+): error: (.*?)(?:\s*\[([a-z-]+)\])?$")


# Type-checking every submission costs ~0.5s and says nothing useful about
# `total = 0`. It earns that cost only where the answer makes a TYPE claim a
# checker can falsify — a Protocol, an annotated signature, a generic. Anything
# else is a correctness question the run grader already answers better.
_WORTH_CHECKING = (
    "Protocol", "TypeVar", "Generic", "overload", "TypedDict", "NamedTuple",
    "abstractmethod", "-> ", ": int", ": str", ": bool", ": float",
    ": list", ": dict", ": set", ": tuple", "Optional", "Callable", "Iterable",
)


def worth_checking(source: str) -> bool:
    """Whether this answer makes a type claim worth verifying statically."""
    return any(marker in source for marker in _WORTH_CHECKING)


def assemble(source: str, preamble: str, asserts: list[str]) -> str:
    """The program to check: the learner's code, then what exercises it."""
    return "\n".join(part for part in (source, preamble, *asserts) if part)


def check(program: str) -> TypeVerdict:
    """Run mypy over one assembled program."""
    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory) / "submission.py"
        path.write_text(program)
        try:
            result = subprocess.run(
                [sys.executable, "-m", "mypy", "--no-error-summary",
                 "--ignore-missing-imports", "--no-color-output", str(path)],
                capture_output=True, text=True, timeout=TIMEOUT_SECONDS, cwd=directory,
            )
        except subprocess.TimeoutExpired:
            return TypeVerdict(ran=False, ok=True,
                               detail=f"type check exceeded {TIMEOUT_SECONDS}s")
        except (OSError, ValueError) as exc:      # mypy absent or unrunnable
            return TypeVerdict(ran=False, ok=True, detail=f"type check unavailable: {exc}")

    errors: list[TypeError_] = []
    for line in result.stdout.splitlines():
        match = _ERROR.match(line.strip())
        if match:
            errors.append(TypeError_(
                line=int(match.group(1)),
                message=match.group(2).strip(),
                code=match.group(3) or "",
            ))
    # A non-zero exit with no parsed diagnostic means mypy itself failed —
    # a crash or a bad flag. Reporting that as a learner error would be a lie.
    if result.returncode != 0 and not errors:
        return TypeVerdict(ran=False, ok=True,
                           detail=f"type check failed to run: {result.stderr.strip()[:120]}")
    return TypeVerdict(ran=True, ok=not errors, errors=errors)
