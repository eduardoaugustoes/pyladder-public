"""The PHP plug-in: real ``php`` runs the checks; tree-sitter-php reads the shape.

``run_checks`` spawns ``php`` (spec §7.3). ``parse_check``, ``line_patterns``
and ``match_habit`` parse in process with tree-sitter-php, which needs no PHP
install and takes well under a millisecond per parse. The matcher's check tags
are documented in :mod:`pyladder_sidecar.plugins.php.matcher`.
"""

from __future__ import annotations

from typing import Any

from pyladder_sidecar.plugins.base import (
    GradeResult,
    HackRun,
    HackVerdict,
    RunPayload,
    RunVerdict,
    SuiteRun,
    SuiteVerdict,
    TypeVerdict,
)
from pyladder_sidecar.plugins.hack import sandbox as hack_sandbox
from pyladder_sidecar.plugins.php import matcher, patterns, sandbox


class PhpPlugin:
    """Judges PHP with PHP."""

    id = "php"

    def parse_check(
        self, source: str, spec: dict[str, Any], bindings: dict[str, Any]
    ) -> GradeResult:
        tree = matcher.parse(source)
        parse_error = matcher.parse_error(source, tree)
        if parse_error is not None:
            return GradeResult(
                passed=False,
                reason=parse_error.summary(),
                parse_error=parse_error,
                shape_matched=False,
            )
        if matcher.SpecMatcher(source, tree).matches(matcher.concretize(spec, bindings)):
            return GradeResult(passed=True, shape_matched=True)
        return GradeResult(
            passed=False,
            reason="answer does not satisfy the atom's rule",
            shape_matched=False,
        )

    def run_checks(self, payload: RunPayload) -> RunVerdict:
        return sandbox.run(payload)

    def run_suite(self, job: SuiteRun) -> SuiteVerdict:
        # PHPUnit, for the ``phpunit`` and ``mutants`` routes (E4, E5). Not in
        # the LanguagePlugin protocol: a language without a test framework
        # simply has no such route (``pyladder_sidecar.suites``).
        return sandbox.run_suite(job)

    def run_hack(self, job: HackRun) -> HackVerdict:
        # hhvm and its typechecker, for the ``hhvm-run`` and ``hh-typecheck``
        # routes (E7, E8): Hack is taught inside the PHP language, after P9.
        # Not in the LanguagePlugin protocol, like ``run_suite``.
        return hack_sandbox.run(job)

    def typecheck(self, payload: RunPayload) -> TypeVerdict | None:
        # Advisory types for PHP (PHPStan) are not in the first slice (spec §7.3).
        return None

    def line_patterns(self, source: str) -> list[str]:
        return patterns.line_patterns(source)

    def structures(self, source: str) -> list[str]:
        # Empty means synthesis briefings skip PHP (spec §5.3).
        return []

    def match_habit(
        self, source: str, habits: list[dict[str, Any]]
    ) -> dict[str, Any] | None:
        # A source that does not parse gets its syntax error, not a habit note:
        # a matcher over a recovered tree could name a habit the learner never
        # wrote.
        tree = matcher.parse(source)
        if tree.root_node.has_error:
            return None
        spec_matcher = matcher.SpecMatcher(source, tree)
        return next((habit for habit in habits if spec_matcher.matches(habit.get("matcher"))), None)

    def match_hack_habit(
        self, source: str, habits: list[dict[str, Any]]
    ) -> dict[str, Any] | None:
        # A Hack answer (E16): its own syntax (vec<int>, inout, ==>, <<...>>)
        # is an ERROR to tree-sitter-php, so the whole-tree rule above would
        # never name a PHP habit on it. A habit is named only through a node
        # with no error inside it: the learner wrote every token of it. Not in
        # the LanguagePlugin protocol, like ``run_hack``.
        tree = matcher.parse(source)
        spec_matcher = matcher.SpecMatcher(source, tree, clean_only=True)
        return next((habit for habit in habits if spec_matcher.matches(habit.get("matcher"))), None)
