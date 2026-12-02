"""The language plug-in contract (spec §5.3), and the verdict shapes it returns.

The engine (``grader``, ``server``, the schedulers) is language-neutral. Anything
that has to *understand* a language -- parse it, run it, type-check it, collapse
its lines into patterns -- sits behind :class:`LanguagePlugin`. Python is the
first plug-in (``plugins/python``) and the only code in ``src/`` that imports
``ast``.

The verdict dataclasses live here, not in ``grader``, because plug-ins build them
and the grader imports plug-ins; one neutral home breaks the cycle. Their field
names are the wire and golden format, so they do not change.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Protocol, runtime_checkable


@dataclass(frozen=True)
class ParseError:
    """A structured parse failure — enough to see EXACTLY what broke and where.

    ``kind`` distinguishes ``SyntaxError`` from its ``IndentationError`` subclass
    (the tactics axis needs this); ``lineno``/``offset`` locate the offending
    character (answers "what was the bad char"); ``text`` is the source line.
    """

    kind: str          # "SyntaxError" | "IndentationError" | "TabError"
    msg: str
    lineno: int | None = None
    offset: int | None = None
    text: str | None = None

    def summary(self) -> str:
        """The one-line human reason: what broke, and on which line.

        Clients that render only ``reason`` still get the location — without it a
        syntax failure reads as a bare "invalid syntax" with nothing to act on."""
        label = "indentation error" if "Indent" in self.kind else "syntax error"
        where = f" (line {self.lineno})" if self.lineno else ""
        return f"{label}{where}: {self.msg}"

    def caret_view(self) -> str | None:
        """The offending line with a ``^`` under the offending character.

        ``offset`` is 1-based and counted against the ORIGINAL line, so leading
        whitespace must be stripped from both the line and the caret position
        together — otherwise a tab-indented line (which the learner sees as one
        column) pushes the caret far past the character it should mark. Returns
        None when there is no line or no usable offset to point at."""
        if not self.text or self.offset is None:
            return None
        stripped = self.text.lstrip()
        indent = len(self.text) - len(stripped)
        column = self.offset - 1 - indent
        if not 0 <= column <= len(stripped):
            return stripped or None
        return f"{stripped}\n{' ' * column}^"


@dataclass(frozen=True)
class TypeError_:
    """One type-checker diagnostic, with the code that names its kind."""

    line: int
    message: str
    code: str = ""


@dataclass(frozen=True)
class TypeVerdict:
    """What a type checker found. ``ok`` is False only when it actually ran.

    The advisory a plug-in's ``typecheck`` returns. It never gates a grade.
    """

    ran: bool
    ok: bool
    errors: list[TypeError_] = field(default_factory=list)
    detail: str = ""

    @property
    def summary(self) -> str:
        if not self.ran:
            return self.detail or "type check unavailable"
        if self.ok:
            return "types check out"
        first = self.errors[0]
        extra = f" (+{len(self.errors) - 1} more)" if len(self.errors) > 1 else ""
        return f"{first.message}{extra}"


@dataclass(frozen=True)
class AssertResult:
    """One check's outcome, identified only by where it sits.

    Deliberately two fields. The assert source *is* the constraint an APPLY
    problem withholds, so a ``reason`` here — or a name, or a key, or anything
    derived from the check's text — would hand over the answer the learner is
    supposed to uncover by asking. ``ordinal`` indexes the post-split check
    list; the constraint it belongs to is authored data joined downstream, never
    carried here.
    """

    ordinal: int
    passed: bool


@dataclass(frozen=True)
class GradeResult:
    """Outcome of grading one typed answer.

    ``passed`` is the load-bearing bit. The rest is a STRUCTURED verdict so a
    failure is fully inspectable rather than a flat string: ``parse_error`` (if the
    source didn't parse) pinpoints the bad character; ``shape_matched`` says whether
    the parsed tree satisfied the atom's rule. ``reason`` stays as a human summary.
    """

    passed: bool
    reason: str = ""
    parse_error: ParseError | None = None
    shape_matched: bool | None = None
    # Advisory only — never consulted for ``passed``. A Protocol whose method
    # omits ``self`` satisfies every runtime assert while being unimplementable,
    # and the type checker is the only thing that can say so. It does not gate,
    # because two live atoms (A196, A201) carry unannotated collections at their
    # own prompts' instruction; failing those would be wrong about the exercise.
    type_verdict: TypeVerdict | None = None
    # Present only when the request asked for it (APPLY). ``None`` everywhere
    # else, so the existing run atoms are unaffected by construction.
    assert_results: tuple[AssertResult, ...] | None = None

    #: Whatever the submitted code printed, verbatim. Empty when it printed
    #: nothing.
    #:
    #: Kept because a real interview lets you run your code and read its output,
    #: and tracing a loop with ``print`` is the ordinary way to find out what it
    #: is doing. Withholding it withholds nothing about the hidden asserts --
    #: this is the learner's own text, echoed back.
    output: str = ""


@dataclass(frozen=True)
class RunPayload:
    """One program to run: setup, then the learner's source, then each check.

    The split is explicit. Today's curriculum stores one flat ``asserts`` list
    and leaves the split to a rule; :func:`run_payload` applies that rule once,
    here, so every plug-in receives the same shape. ``checks`` is positional:
    its index is the assert ordinal APPLY problems refer to.

    ``scratch`` is the learner's own expression to evaluate instead of the
    checks (``checks`` is then empty); ``collect_all`` asks for a positional
    result per check instead of stopping at the first failure (APPLY).

    ``namespace`` is the namespace a language that has them runs setup, source
    and checks in (PHP: design D20, engine item E16), so an answer never
    defines a global name a new release could take; ``None`` runs them at the
    top level. Python has no such thing and ignores it.

    ``files`` are ``(relative path, content)`` pairs a plug-in writes into the
    run's own folder before the run (PHP: engine item E3, ``multi`` exercises);
    Python ignores them.

    ``diagnostics`` asks for the language's own diagnostics on stderr, apart
    from the output, and for the learner's code to run as a script would (PHP:
    engine item E2, ``run_spec.expect_diagnostics``/``expect_stdout``); Python
    ignores it.

    ``timing`` is ``(new, old)``: two statements the runner times in turn once
    every check has passed, reporting each round's seconds as the verdict's
    ``timing`` (engine item E17, :mod:`pyladder_sidecar.timing`); Python
    ignores it.
    """

    setup: tuple[str, ...]
    checks: tuple[str, ...]
    source: str
    collect_all: bool = False
    scratch: str | None = None
    namespace: str | None = None
    files: tuple[tuple[str, str], ...] = ()
    diagnostics: bool = False
    timing: tuple[str, str] | None = None


@dataclass(frozen=True)
class RunVerdict:
    """What running a :class:`RunPayload` produced, before any wording.

    ``verdict`` is the runner's JSON verdict, in the contract
    ``plugins/python/sandbox_runner`` documents; ``None`` when there is none to
    read. The engine turns this into a ``GradeResult`` or a scratch result, so
    the rules about what a learner may see (no reason on APPLY) live in one
    language-neutral place.

    ``stderr`` is what the run wrote to stderr, kept only for a payload that
    asked for ``diagnostics``.
    """

    verdict: dict[str, Any] | None
    output: str = ""
    timed_out: bool = False
    exit_code: int = 0
    stderr: str = ""


@dataclass(frozen=True)
class SuiteRun:
    """One run of a test framework over files (PHP: PHPUnit, engine items E4, E5).

    ``files`` are ``(relative path, content)`` pairs written into the run's own
    folder; ``bootstrap`` names the one loaded before the tests (the code under
    test); ``tests`` name the test files, in order. ``fail_on_risky`` makes a
    test that performs no assertion fail the run (E5's reference run).
    """

    files: tuple[tuple[str, str], ...]
    bootstrap: str
    tests: tuple[str, ...]
    fail_on_risky: bool = False


@dataclass(frozen=True)
class CaseResult:
    """One test case as the framework's report gives it.

    ``status`` is ``passed``, ``failed`` (an assertion), ``errored`` (an
    exception) or ``skipped``; ``message`` is the report's text, without the
    run folder's path.
    """

    name: str
    status: str
    assertions: int
    message: str = ""


@dataclass(frozen=True)
class SuiteVerdict:
    """What a :class:`SuiteRun` produced.

    ``cases`` is ``None`` when the framework wrote no report, or an empty one:
    the tests never ran (a syntax error, a test class not found), and
    ``output`` says why. ``refused`` is a file path that would land outside the
    run folder; nothing ran.
    """

    exit_code: int = 0
    timed_out: bool = False
    output: str = ""
    cases: tuple[CaseResult, ...] | None = None
    refused: str | None = None

    @property
    def green(self) -> bool:
        """The run exited cleanly and every case it reported passed."""
        return (not self.timed_out and self.refused is None and self.exit_code == 0
                and bool(self.cases) and all(c.status == "passed" for c in self.cases or ()))


class RuntimeUnavailable(RuntimeError):
    """A grading runtime the engine needs cannot be reached (Hack: Docker, E7).

    The grader turns it into an engine failure, never a verdict on the answer.
    """


@dataclass(frozen=True)
class HackRun:
    """One answer for the Hack runtime (engine items E7, E8).

    ``payload`` is a run like any other: setup statements, the answer, then
    each check. ``flags`` are allow-listed HHVM ``-v`` settings. ``hhconfig``
    is the text of the exercise's own ``.hhconfig``: when it is not ``None``
    the typechecker runs over the answer's folder before the answer runs, and
    ``stop_on_type_errors`` skips the run when it reports any error.

    ``query`` (E8 ``hh-query``) is the learner's ``hh_client`` arguments, run
    in the root before anything else, and ``reference_query`` the grader's
    own, run beside it; ``query_only`` stops there, with no typecheck and no
    run.
    """

    payload: RunPayload
    flags: tuple[tuple[str, str], ...] = ()
    hhconfig: str | None = None
    stop_on_type_errors: bool = False
    query: tuple[str, ...] = ()
    reference_query: tuple[str, ...] = ()
    query_only: bool = False


@dataclass(frozen=True)
class QueryOutput:
    """What one ``hh_client`` query printed, with paths relative to the root."""

    code: int
    output: str


@dataclass(frozen=True)
class TypecheckError:
    """One typechecker error, as its text form gives it.

    ``phase`` and ``code`` are the ``Typing[4110]`` prefix; ``reasons`` are
    the indented ``(file, line, column, message)`` lines under the error,
    each saying where a type came from. Paths are relative to the root.
    """

    phase: str
    code: int
    message: str
    file: str
    line: int
    column: int
    reasons: tuple[tuple[str, int, int, str], ...] = ()


@dataclass(frozen=True)
class HackVerdict:
    """What a :class:`HackRun` produced.

    ``run`` is ``None`` when the answer never ran (the typechecker stopped
    it). ``type_errors`` is ``None`` when no typecheck was asked for, or when
    the typechecker produced no report (``typecheck_output`` says why).
    ``query`` and ``reference`` are what the two ``hh_client`` queries
    printed, ``None`` when the run asked for none or they never ran.
    """

    run: RunVerdict | None
    type_errors: tuple[TypecheckError, ...] | None = None
    typecheck_output: str = ""
    query: QueryOutput | None = None
    reference: QueryOutput | None = None


#: Phrasings that hand a name to the learner as ALREADY EXISTING -- the defect
#: itself, and the ONLY thing this check fires on. A451 shipped saying "Given
#: UNITS keyed in lowercase" while nothing defined UNITS, so every correct answer
#: died on `NameError: name 'UNITS' is not defined`. The stored example defined it
#: itself, so `test_stored_correct_examples_still_pass` stayed green and the lie
#: reached a learner mid-drill.
#:
#: An earlier cut inverted this: flag every named global UNLESS a define-verb sat
#: near it. That is guessing at prose, and it failed in both directions at once --
#: 10 false positives on beginner rungs ("assign a slice ... to a variable named
#: `tail`"), and then, once the verb list was widened enough to clear them, it
#: went blind to A451 itself because "write {name}(u)" sat within the window of
#: "UNITS". Proximity to a verb does not mean ownership. Saying GIVEN does.
GIVEN_PHRASE = (r'\b(?:given|assume|assuming|already\s+defined|already\s+exists|'
                r'provided|you\s+have|there\s+is|you\s+are\s+given)\b')


@runtime_checkable
class LanguagePlugin(Protocol):
    """Everything the engine needs to know about one language."""

    id: str

    def parse_check(
        self, source: str, spec: dict[str, Any], bindings: dict[str, Any]
    ) -> GradeResult:
        """Syntax validity plus the atom's matcher spec, pinned to ``bindings``."""
        ...

    def run_checks(self, payload: RunPayload) -> RunVerdict:
        """Run setup, source and checks under the OS-level sandbox."""
        ...

    def typecheck(self, payload: RunPayload) -> TypeVerdict | None:
        """An advisory type check, or ``None`` when the source makes no type claim."""
        ...

    def line_patterns(self, source: str) -> list[str]:
        """``source``'s lines normalised into patterns, for the coverage ratchet."""
        ...

    def structures(self, source: str) -> list[str]:
        """The structures ``source`` uses. Empty means synthesis briefings skip it."""
        ...

    def match_habit(
        self, source: str, habits: list[dict[str, Any]]
    ) -> dict[str, Any] | None:
        """The first habit (false friend) ``source`` shows, or ``None``.

        The habit format is pinned (constraint C16):
        ``{"id": str, "matcher": <parse spec>, "note": str}``. ``matcher`` is
        the same spec shape ``parse_check`` takes, in this plug-in's own node
        types and check tags, with no bindings. Habits are tried in order and
        the first whose matcher matches ``source`` is returned as given. A
        source that does not parse matches no habit.
        """
        ...



@runtime_checkable
class AuthoringHooks(Protocol):
    """The language-specific checks ``atomctl`` runs on an atom before writing it (C9).

    Kept apart from :class:`LanguagePlugin` on purpose: the engine never calls
    these, and the sandbox child imports the plug-in package on every grade.
    """

    id: str

    def leak_score(self, atom: dict[str, Any]) -> tuple[int, list[str]]:
        """0 (pure goal) .. 100 (answer dictated), with the signals that fired."""
        ...

    def promise_gap(self, atom: dict[str, Any]) -> tuple[bool, list[str]]:
        """``(clean, reasons)``: does the prompt call a name GIVEN that nothing supplies?"""
        ...

    def complexity_problems(self, complexity: object) -> list[str]:
        """Every problem with the atom's ``complexity`` field; empty means valid."""
        ...

def substitute_bindings(text: str, bindings: dict[str, Any]) -> str:
    """Fill ``{name}`` / ``{value}`` placeholders in a run_spec entry.

    The curriculum's run_spec entries are templated with the same ``{name}`` and
    ``{value}`` placeholders the PromptAssembler drew concretes for, so the same
    bindings that pin the prompt also pin the checks to the concrete callable the
    user was asked to write. With no bindings the text is returned unchanged, so a
    fully-concrete run_spec still works.

    Substitution replaces only the exact ``{<field>}`` tokens for each binding,
    never :meth:`str.format` — a check may embed a *literal* dict/set with
    single braces (``== {'a': ['apple']}``), which ``str.format`` would misread as
    a field reference and raise, silently leaving ``{name}`` unsubstituted.
    """
    if not bindings:
        return text
    for placeholder, value in bindings.items():
        text = text.replace("{" + placeholder + "}", str(value))
    return text


def substitute_placeholders(node: Any, bindings: dict[str, Any]) -> Any:
    """Recursively replace ``{name}``/``{value}`` tokens using ``bindings``.

    Walks dicts, lists, and strings. A string that is exactly one placeholder is
    replaced by the binding's native value (type preserved); a placeholder inside
    a larger string is textually interpolated. Any other value is returned as-is.
    """
    if not bindings:
        return node
    if isinstance(node, dict):
        return {
            key: substitute_placeholders(value, bindings)
            for key, value in node.items()
        }
    if isinstance(node, list):
        return [substitute_placeholders(item, bindings) for item in node]
    if isinstance(node, str):
        return _substitute_string(node, bindings)
    return node


def _substitute_string(text: str, bindings: dict[str, Any]) -> Any:
    for placeholder, value in bindings.items():
        if text == "{" + placeholder + "}":
            return value
    for placeholder, value in bindings.items():
        text = text.replace("{" + placeholder + "}", str(value))
    return text


def split_run_spec(
    run_spec: dict[str, Any], bindings: dict[str, Any]
) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """``run_spec`` as ``(setup, checks)``, with bindings filled in.

    Two forms are accepted:

    * **explicit** ``{"setup": [...], "checks": [...]}`` — taken as written. New
      languages must use this form.
    * **legacy** ``{"asserts": [...]}`` — today's Python curriculum. Every entry
      that does **not** start with ``assert`` (after filling and left-stripping)
      is setup, kept in order; only the ``assert`` entries are checks. A
      ``# comment`` line is therefore setup.

    A spec carrying both forms is refused rather than guessed at: dropping one
    half silently would grade against the wrong checks.
    """
    explicit = "setup" in run_spec or "checks" in run_spec
    if explicit and "asserts" in run_spec:
        raise ValueError("run_spec mixes 'asserts' with 'setup'/'checks'")
    if explicit:
        return (
            tuple(substitute_bindings(entry, bindings) for entry in run_spec.get("setup", [])),
            tuple(substitute_bindings(entry, bindings) for entry in run_spec.get("checks", [])),
        )

    setup: list[str] = []
    checks: list[str] = []
    for entry in run_spec.get("asserts", []):
        filled = substitute_bindings(entry, bindings)
        if filled.lstrip().startswith("assert"):
            checks.append(filled)
        else:
            setup.append(filled)
    return tuple(setup), tuple(checks)


#: Where :func:`run_payload` puts an atom's code unless its ``run_spec`` says
#: ``"namespace": false`` (PHP, E16).
LEARNER_NAMESPACE = "Learner"


def run_spec_namespace(run_spec: dict[str, Any]) -> str | None:
    """The namespace an atom's code runs in: :data:`LEARNER_NAMESPACE` unless it opts out."""
    wrap = run_spec.get("namespace", True)
    if not isinstance(wrap, bool):
        raise TypeError(f"run_spec namespace must be true or false, not {wrap!r}")
    return LEARNER_NAMESPACE if wrap else None


def run_spec_timing(
    run_spec: dict[str, Any], bindings: dict[str, Any]
) -> tuple[str, str] | None:
    """``run_spec.timing``'s ``(new, old)`` statements, filled, or ``None`` (E17)."""
    spec = run_spec.get("timing")
    if not isinstance(spec, dict):
        return None
    new, old = (substitute_bindings(str(spec.get(side) or ""), bindings) for side in ("new", "old"))
    return new, old


#: The ``run_spec`` keys that grade what the language itself reports (E2).
DIAGNOSTIC_KEYS = ("expect_diagnostics", "expect_stdout")


def run_spec_files(
    run_spec: dict[str, Any], bindings: dict[str, Any]
) -> tuple[tuple[str, str], ...]:
    """``run_spec.files`` as ``(path, content)`` pairs, with bindings filled in.

    Only the shape is checked here; whether a path stays inside the run folder
    is the plug-in's call, made where it writes.
    """
    files = run_spec.get("files", {})
    if not isinstance(files, dict) or not all(
        isinstance(path, str) and isinstance(content, str) for path, content in files.items()
    ):
        raise TypeError("run_spec files must map a relative path to its text")
    return tuple(
        (substitute_bindings(path, bindings), substitute_bindings(content, bindings))
        for path, content in files.items()
    )


def run_payload(
    run_spec: dict[str, Any],
    source: str,
    bindings: dict[str, Any],
    *,
    collect_all: bool = False,
    scratch: str | None = None,
) -> RunPayload:
    """The :class:`RunPayload` for one answer to one ``run_spec``.

    A scratch run carries no checks at all: the hidden asserts are not withheld
    from the reply, they never reach the runner.
    """
    setup, checks = split_run_spec(run_spec, bindings)
    if scratch is not None:
        checks = ()
    return RunPayload(
        setup=setup, checks=checks, source=source,
        collect_all=collect_all, scratch=scratch,
        namespace=run_spec_namespace(run_spec),
        files=run_spec_files(run_spec, bindings),
        diagnostics=any(key in run_spec for key in DIAGNOSTIC_KEYS),
        timing=None if scratch is not None else run_spec_timing(run_spec, bindings),
    )
