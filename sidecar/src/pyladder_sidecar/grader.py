"""Grading: judge a typed answer against an atom's declarative spec.

The :class:`Grader` is the general dispatch surface. It selects a *strategy* by
``atom.grader_type`` and never branches on which atom it is looking at — the
atom's spec (plus the concrete values the PromptAssembler chose) drives the
whole judgement.

Three strategies ship, and all go through the language plug-in (spec §5.3):

* ``parse`` asks ``plugin.parse_check`` whether the source is valid and has the
  shape the atom's ``ast_matcher_spec`` demands (for Python:
  ``plugins/python/matcher``).
* ``run`` turns the atom's ``run_spec`` into a :class:`RunPayload` and asks
  ``plugin.run_checks`` to execute it under the OS-level sandbox (for Python:
  ``plugins/python/sandbox`` and ``sandbox_runner``). An atom with
  ``expect_diagnostics`` or ``expect_stdout`` is also held to what the
  language reported and printed (:mod:`pyladder_sidecar.diagnostics`, E2),
  and an atom with ``timing`` to its speed against the atom's slow version,
  as a ratio (:mod:`pyladder_sidecar.timing`, E17).
* ``predict`` runs the atom's snippet through ``plugin.run_checks`` and compares
  the typed answer to what it printed (:mod:`pyladder_sidecar.predict`). The
  answer itself never runs.
* ``phpunit`` and ``mutants`` run a test framework through the plug-in's
  ``run_suite`` (:mod:`pyladder_sidecar.suites`, E4 and E5): hidden tests grade
  the answer, or the answer is a test that must pass on the atom's reference
  code and fail on each of its mutants.
* ``hhvm-run`` and ``hh-typecheck`` run a Hack answer through the plug-in's
  ``run_hack`` (:mod:`pyladder_sidecar.hack`, E7 and E8): hhvm runs it with
  the checks, and for ``hh-typecheck`` the typechecker first checks it under
  the exercise's own ``.hhconfig``.
* ``hh-query`` (:mod:`pyladder_sidecar.hh_query`, E8) runs the answer, one
  ``hh_client`` command, against the atom's fixture code base through the
  same ``run_hack``, and compares what it printed with the grader's own
  query, or, after a refactor, typechecks and runs the checks.

What a learner may be told is decided here, not in the plug-in, so every
language gets the same rule: on the APPLY path (``collect_all``) a failed run
carries no reason and no check text, only positional results.

This module never imports ``ast``. The names that moved into the Python
plug-in are re-exported below so existing imports keep working.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field, replace
from typing import Any

from pyladder_sidecar import (
    diagnostics,
    hack,
    hh_query,
    plugins,
    predict,
    suites,
    timing,
)
from pyladder_sidecar.exercise_db import Atom
from pyladder_sidecar.plugins.base import (
    AssertResult,
    GradeResult,
    LanguagePlugin,
    ParseError,
    RunPayload,
    RuntimeUnavailable,
    RunVerdict,
    SuiteRun,
    SuiteVerdict,
    TypeVerdict,
    run_payload,
    substitute_bindings,
)
from pyladder_sidecar.plugins.python.matcher import (
    SpecMatcher,
    concretize,
    concretize_run_spec,
)
from pyladder_sidecar.plugins.python.sandbox import RUN_WALL_CLOCK_SECONDS

__all__ = [
    "RUN_WALL_CLOCK_SECONDS",
    "AssertResult",
    "GradeRequest",
    "GradeResult",
    "Grader",
    "ParseError",
    "ScratchResult",
    "SpecMatcher",
    "TypeVerdict",
    "build_run_payload",
    "concretize",
    "concretize_run_spec",
    "evaluate_scratch",
    "execute_in_sandbox",
    "grade_from_run",
]

#: Until the registry selects by language (S2.1), every atom is Python.
DEFAULT_LANGUAGE = "python"


@dataclass(frozen=True)
class GradeRequest:
    """One thing to grade: an atom, the typed source, and the concrete values.

    ``bindings`` are the exact name/value the PromptAssembler drew from the
    atom's pools for this prompt (``{"name": "total", "value": 7}``). They let
    the parse strategy pin the answer to the generated values rather than only
    its structural shape. An empty ``bindings`` grades structure alone.
    """

    atom: Atom
    source: str
    bindings: dict[str, Any] = field(default_factory=dict)
    # APPLY's opt-in: report every check by position instead of stopping at the
    # first failure. Off for all live run atoms, whose asserts frequently
    # share mutable state — see ``sandbox_runner._collect_every_check``.
    collect_all: bool = False


class Grader:
    """Dispatches to a grading strategy chosen by ``atom.grader_type``."""

    def __init__(self, plugin: LanguagePlugin | None = None) -> None:
        self.plugin = plugin if plugin is not None else plugins.get(DEFAULT_LANGUAGE)

    def grade(self, request: GradeRequest) -> GradeResult:
        strategy = self._strategies.get(request.atom.grader_type)
        if strategy is None:
            return GradeResult(
                passed=False,
                reason=f"no grading strategy for grader_type {request.atom.grader_type!r}",
            )
        return strategy(self, request)

    def _grade_parse(self, request: GradeRequest) -> GradeResult:
        return self.plugin.parse_check(
            request.source, request.atom.ast_matcher_spec, request.bindings
        )

    def _grade_run(self, request: GradeRequest) -> GradeResult:
        run_spec = request.atom.run_spec
        if not run_spec:
            return GradeResult(
                passed=False, reason="atom has no run_spec to execute against"
            )
        problems = timing.spec_problems(_atom_record(request.atom))
        if problems:
            return GradeResult(passed=False, reason=f"the atom is broken: {problems[0]}")

        payload = run_payload(
            run_spec, request.source, request.bindings, collect_all=request.collect_all
        )
        run = self.plugin.run_checks(payload)
        result = grade_from_run(run)
        if payload.diagnostics:
            result = diagnostics.judge(result, run, run_spec, request.bindings)
        if payload.timing is not None and not request.collect_all:
            result = timing.judge(result, run, timing.max_ratio(run_spec))
        advisory = self.plugin.typecheck(payload)
        if advisory is None:
            return result
        return replace(result, type_verdict=advisory)

    def _grade_predict(self, request: GradeRequest) -> GradeResult:
        """Run the snippet, never the answer, and compare the answer to its output."""
        run_spec = request.atom.run_spec or {}
        snippet = substitute_bindings(str(run_spec.get("snippet") or ""), request.bindings)
        choices = [substitute_bindings(c, request.bindings) for c in run_spec.get("choices") or []]
        runtime = run_spec.get("runtime")
        if runtime == predict.HHVM and getattr(self.plugin, "run_hack", None) is None:
            return GradeResult(passed=False, reason=f"no Hack route for {self.plugin.id}")
        try:
            run = predict.run_snippet(self.plugin, snippet, runtime)
        except RuntimeUnavailable as error:
            return GradeResult(passed=False, reason=f"the Hack runtime is unavailable: {error}")
        ran = grade_from_run(run)
        if not snippet.strip() or not ran.passed:
            return GradeResult(passed=False, reason=f"the atom's snippet did not run: {ran.reason}")
        expected = predict.expected_answer(run.output, choices)
        if expected is None:
            return GradeResult(
                passed=False,
                reason="the atom is broken: exactly one choice must be what the snippet prints",
            )
        if predict.matches(request.source or "", expected, lettered=bool(choices)):
            return GradeResult(passed=True)
        shown = f"{expected}: {predict.normalize(run.output)}" if choices else expected
        return GradeResult(passed=False, reason=f"it prints {shown}")

    def _run_suite(self, job: SuiteRun) -> SuiteVerdict | None:
        run_suite = getattr(self.plugin, "run_suite", None)
        return run_suite(job) if run_suite is not None else None

    def _grade_phpunit(self, request: GradeRequest) -> GradeResult:
        """Hidden tests grade the answer (E4)."""
        problems = suites.spec_problems(_atom_record(request.atom))
        if problems:
            return GradeResult(passed=False, reason=f"the atom is broken: {problems[0]}")
        job = suites.phpunit_job(request.atom.run_spec or {}, request.source, request.bindings)
        verdict = self._run_suite(job)
        if verdict is None:
            return _no_suite_route(self.plugin)
        return suites.grade_phpunit(verdict)

    def _grade_mutants(self, request: GradeRequest) -> GradeResult:
        """The answer is a test: green on the subject, red on every mutant (E5)."""
        problems = suites.spec_problems(_atom_record(request.atom))
        if problems:
            return GradeResult(passed=False, reason=f"the atom is broken: {problems[0]}")
        construct = suites.construct_spec(request.atom.run_spec or {})
        if construct is not None:
            shaped = grade_from_run(self.plugin.run_checks(
                run_payload(construct, request.source, request.bindings)))
            if not shaped.passed:
                return shaped
        reference, mutants = suites.mutant_jobs(
            request.atom.run_spec or {}, request.source, request.bindings)
        verdict = self._run_suite(reference)
        if verdict is None:
            return _no_suite_route(self.plugin)
        failure = suites.reference_failure(verdict)
        if failure is not None:
            return GradeResult(passed=False, reason=failure)
        survivors = []
        for name, job in mutants:
            ran = self._run_suite(job)
            if ran is not None and ran.green:
                survivors.append(name)
        return suites.grade_mutants(survivors)

    def _grade_hack(self, request: GradeRequest) -> GradeResult:
        """hhvm runs the answer; for hh-typecheck the typechecker checks it first (E7, E8)."""
        problems = hack.spec_problems(_atom_record(request.atom))
        if problems:
            return GradeResult(passed=False, reason=f"the atom is broken: {problems[0]}")
        run_hack = getattr(self.plugin, "run_hack", None)
        if run_hack is None:
            return GradeResult(passed=False, reason=f"no Hack route for {self.plugin.id}")
        run_spec = request.atom.run_spec or {}
        typechecked = request.atom.grader_type == hack.HH_TYPECHECK
        job = hack.job(run_spec, request.source, request.bindings,
                       typechecked=typechecked, collect_all=request.collect_all)
        try:
            verdict = run_hack(job)
        except RuntimeUnavailable as error:
            return GradeResult(passed=False, reason=f"the Hack runtime is unavailable: {error}")
        if typechecked:
            failure = hack.typecheck_failure(verdict, run_spec)
            if failure is not None:
                return GradeResult(passed=False, reason=failure)
        if verdict.run is None:
            return GradeResult(passed=False, reason="grader could not read the sandbox verdict")
        result = grade_from_run(verdict.run)
        if job.payload.timing is not None and not request.collect_all:
            result = timing.judge(result, verdict.run, timing.max_ratio(run_spec))
        return result

    def _grade_hh_query(self, request: GradeRequest) -> GradeResult:
        """The answer is an ``hh_client`` command, run against the atom's fixtures (E8)."""
        problems = hh_query.spec_problems(_atom_record(request.atom))
        if problems:
            return GradeResult(passed=False, reason=f"the atom is broken: {problems[0]}")
        run_hack = getattr(self.plugin, "run_hack", None)
        if run_hack is None:
            return GradeResult(passed=False, reason=f"no Hack route for {self.plugin.id}")
        run_spec = request.atom.run_spec or {}
        try:
            query = hh_query.command(request.source or "", run_spec["query"])
        except hh_query.Refused as refused:
            return GradeResult(passed=False, reason=str(refused))
        job = hh_query.job(run_spec, query, request.bindings, collect_all=request.collect_all)
        try:
            verdict = run_hack(job)
        except RuntimeUnavailable as error:
            return GradeResult(passed=False, reason=f"the Hack runtime is unavailable: {error}")
        failure = hh_query.failure(verdict, run_spec)
        if failure is not None:
            return GradeResult(passed=False, reason=failure)
        if job.query_only:
            return GradeResult(passed=True)
        if verdict.run is None:
            return GradeResult(passed=False, reason="grader could not read the sandbox verdict")
        return grade_from_run(verdict.run)

    _strategies: dict[str, Callable[[Grader, GradeRequest], GradeResult]] = {
        "parse": _grade_parse,
        "run": _grade_run,
        predict.GRADER_TYPE: _grade_predict,
        suites.PHPUNIT: _grade_phpunit,
        suites.MUTANTS: _grade_mutants,
        hack.HHVM_RUN: _grade_hack,
        hack.HH_TYPECHECK: _grade_hack,
        hh_query.GRADER_TYPE: _grade_hh_query,
    }


def _atom_record(atom: Atom) -> dict[str, Any]:
    return {"grader_type": atom.grader_type, "run_spec": atom.run_spec}


def _no_suite_route(plugin: LanguagePlugin) -> GradeResult:
    return GradeResult(passed=False, reason=f"no test-suite route for {plugin.id}")


def build_run_payload(
    run_spec: dict[str, Any], source: str, bindings: dict[str, Any]
) -> dict[str, Any]:
    """The legacy dict form of :func:`run_payload`: setup joined into a preamble.

    Kept for callers that predate :class:`RunPayload` (``test_typecheck``).
    The split rule itself lives in ``plugins.base.split_run_spec``.
    """
    payload = run_payload(run_spec, source, bindings)
    return {
        "preamble": "\n".join(payload.setup),
        "source": payload.source,
        "asserts": list(payload.checks),
    }


def execute_in_sandbox(payload: dict[str, Any]) -> GradeResult:
    """Run a legacy ``{preamble, source, asserts}`` dict through the Python plug-in."""
    run = plugins.get(DEFAULT_LANGUAGE).run_checks(RunPayload(
        setup=(payload["preamble"],),
        checks=tuple(payload["asserts"]),
        source=payload["source"],
        collect_all=bool(payload.get("collect_all")),
        scratch=payload.get("scratch"),
    ))
    return grade_from_run(run)


def grade_from_run(run: RunVerdict) -> GradeResult:
    """Map what a run produced to the verdict the learner sees.

    A crash, a timeout or an unreadable verdict is itself a failed grade, never
    an exception out of the grader.
    """
    if run.timed_out:
        return GradeResult(
            passed=False,
            reason="execution timed out (possible infinite loop)",
        )
    if run.exit_code != 0:
        return _verdict_from_crash(run.exit_code, run.output)

    output = run.output
    verdict = run.verdict
    if verdict is None:
        return GradeResult(
            passed=False,
            reason="grader could not read the sandbox verdict",
            output=output,
        )
    passed = bool(verdict.get("passed"))
    parse_error = _parse_error_from_verdict(verdict.get("parse_error"))
    assert_results = _assert_results_from_verdict(verdict.get("results"))
    if passed:
        reason = ""
    elif parse_error is not None:
        # Prefer the structured summary so a run atom's syntax failure names its
        # line exactly like a parse atom's does, rather than two phrasings.
        reason = parse_error.summary()
    elif assert_results is not None:
        # The APPLY path deliberately has nothing to say. A reason here would
        # name the failing check, which is the constraint being withheld — and
        # this field is rendered to the learner, so leaving it populated would
        # suppress nothing.
        reason = ""
    else:
        reason = verdict.get("reason", "run failed")
    return GradeResult(
        passed=passed,
        reason=reason,
        parse_error=parse_error,
        assert_results=assert_results,
        output=output,
    )


def _assert_results_from_verdict(raw: Any) -> tuple[AssertResult, ...] | None:
    """Rebuild the child's per-check results, or ``None`` when it sent none.

    Absent for every non-APPLY grade, which is what keeps the existing run
    atoms untouched. Rebuilt field by field rather than splatted, so a child that
    someday returns extra keys cannot widen what reaches the caller.
    """
    if not isinstance(raw, list):
        return None
    return tuple(
        AssertResult(ordinal=int(entry["ordinal"]), passed=bool(entry["passed"]))
        for entry in raw
    )


def _parse_error_from_verdict(raw: Any) -> ParseError | None:
    """Rebuild the child's structured syntax failure, so a run atom pinpoints a
    bad line the way a parse atom already does. Malformed or absent → None; the
    flat ``reason`` still carries the message, so a missing location degrades to
    the old behaviour rather than failing the grade."""
    if not isinstance(raw, dict):
        return None
    message = raw.get("msg")
    if not isinstance(message, str):
        return None
    lineno = raw.get("lineno")
    offset = raw.get("offset")
    text = raw.get("text")
    kind = raw.get("kind")
    return ParseError(
        kind=kind if isinstance(kind, str) else "SyntaxError",
        msg=message,
        lineno=lineno if isinstance(lineno, int) else None,
        offset=offset if isinstance(offset, int) else None,
        text=text if isinstance(text, str) else None,
    )


def _verdict_from_crash(exit_code: int, stderr: str) -> GradeResult:
    """A nonzero child exit means a resource-limit kill or an interpreter crash.

    A ``SIGXCPU`` from ``RLIMIT_CPU`` (compute-bound infinite loop) or ``SIGKILL``
    from an OOM shows up here as a negative return code; anything else is an
    interpreter-level failure. Either way the grade fails with a diagnosis rather
    than propagating.
    """
    if exit_code < 0:
        return GradeResult(
            passed=False,
            reason="execution timed out on its CPU or memory limit "
            "(possible infinite loop)",
        )
    detail = stderr.strip().splitlines()
    tail = detail[-1] if detail else "sandbox exited abnormally"
    # The output goes back even here. A run that died mid-loop is precisely when
    # the learner most needs to see how far their trace got.
    return GradeResult(
        passed=False,
        reason=f"sandbox error: {tail}",
        output=stderr,
    )


@dataclass(frozen=True)
class ScratchResult:
    """What one learner-typed expression produced.

    Deliberately NOT a ``GradeResult``. Nothing here passed or failed a check --
    no check ran. An exception is as legitimate an outcome as a value: finding
    out that your function raises on ``[]`` is the reason to try it.
    """

    #: ``repr()`` of what the expression evaluated to. Empty when it raised.
    value: str = ""
    #: The exception it raised, as "TypeName: message". Empty when it returned.
    error: str = ""
    #: Anything the code printed while evaluating.
    output: str = ""
    #: Set when the expression could not be evaluated at all (bad syntax, the
    #: submission itself does not run, the sandbox died). Distinct from
    #: ``error``: that one means their expression ran and raised, which is a
    #: result; this means nothing ran.
    unavailable: str = ""


def evaluate_scratch(
    run_spec: dict[str, Any],
    source: str,
    bindings: dict[str, Any],
    expression: str,
    plugin: LanguagePlugin | None = None,
) -> ScratchResult:
    """Run the learner's own expression against their own code.

    The hidden asserts are not passed to the child at all, so this path cannot
    report on them even by accident, and no timing or error difference can leak
    which of them would have failed.
    """
    plugin = plugin if plugin is not None else plugins.get(DEFAULT_LANGUAGE)
    run = plugin.run_checks(run_payload(run_spec, source, bindings, scratch=expression))

    if run.timed_out:
        return ScratchResult(unavailable="that expression did not finish in time")
    output = run.output
    if run.exit_code != 0:
        return ScratchResult(
            unavailable="the code could not be run", output=output
        )
    verdict = run.verdict
    if verdict is None:
        return ScratchResult(unavailable="the sandbox produced no answer", output=output)

    if "scratch_value" in verdict:
        return ScratchResult(value=str(verdict["scratch_value"]), output=output)
    if "scratch_error" in verdict:
        return ScratchResult(error=str(verdict["scratch_error"]), output=output)
    if "scratch_unavailable" in verdict:
        return ScratchResult(
            unavailable=str(verdict["scratch_unavailable"]), output=output
        )

    # The submission itself failed to define anything -- a syntax error in their
    # own code, say. Their expression never got a chance to run.
    reason = verdict.get("reason") or "the code did not run"
    return ScratchResult(unavailable=str(reason), output=output)
