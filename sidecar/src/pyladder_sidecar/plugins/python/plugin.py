"""The Python plug-in: today's Python grading, behind :class:`LanguagePlugin`."""

from __future__ import annotations

import ast
from typing import Any

from pyladder_sidecar.plugins.base import (
    GradeResult,
    ParseError,
    RunPayload,
    RunVerdict,
    TypeVerdict,
)
from pyladder_sidecar.plugins.python import sandbox
from pyladder_sidecar.plugins.python.matcher import SpecMatcher, concretize
from pyladder_sidecar.plugins.python.patterns import patterns
from pyladder_sidecar.plugins.python.structures import harvest
from pyladder_sidecar.plugins.python.typecheck import assemble, check, worth_checking


class PythonPlugin:
    """Judges Python with Python: ``ast`` for shape, a child interpreter for runs."""

    id = "python"

    def parse_check(
        self, source: str, spec: dict[str, Any], bindings: dict[str, Any]
    ) -> GradeResult:
        try:
            tree = ast.parse(source)
        except SyntaxError as error:
            # Capture the structured parse failure — the exception subclass
            # (IndentationError/TabError vs plain SyntaxError) and the exact
            # location, so a "bad character" is pinpointed, not lost to a string.
            parse_error = ParseError(
                kind=type(error).__name__,
                msg=error.msg or "syntax error",
                lineno=error.lineno,
                offset=error.offset,
                text=error.text.rstrip("\n") if error.text else None,
            )
            return GradeResult(
                passed=False,
                reason=parse_error.summary(),
                parse_error=parse_error,
                shape_matched=False,
            )

        matcher = SpecMatcher(source, tree)
        if matcher.matches(concretize(spec, bindings)):
            return GradeResult(passed=True, shape_matched=True)
        return GradeResult(
            passed=False,
            reason="answer does not satisfy the atom's rule",
            shape_matched=False,
        )

    def run_checks(self, payload: RunPayload) -> RunVerdict:
        return sandbox.run(payload)

    def typecheck(self, payload: RunPayload) -> TypeVerdict | None:
        # Source first, then what exercises it: the runner executes in one
        # shared namespace, which is fine dynamically but reads as
        # use-before-definition to a static checker.
        if not worth_checking(payload.source):
            return None
        return check(assemble(payload.source, "\n".join(payload.setup), list(payload.checks)))

    def line_patterns(self, source: str) -> list[str]:
        return sorted(patterns(source, {}))

    def structures(self, source: str) -> list[str]:
        return harvest(source)

    def match_habit(
        self, source: str, habits: list[dict[str, Any]]
    ) -> dict[str, Any] | None:
        # Habits are not templated, so no bindings: each matcher is a plain
        # parse spec. A source that does not parse shows no habit.
        try:
            tree = ast.parse(source)
        except SyntaxError:
            return None
        spec_matcher = SpecMatcher(source, tree)
        return next(
            (
                habit for habit in habits
                if isinstance(habit.get("matcher"), dict) and spec_matcher.matches(habit["matcher"])
            ),
            None,
        )
