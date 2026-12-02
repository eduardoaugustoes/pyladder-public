"""The ``hh-query`` route (engine item E8): the learner asks the typechecker a question.

The answer is one ``hh_client`` command, not a file. The grader runs it in
the warm hhvm container against the atom's fixture code base, which sits in
a root with the exercise's own ``.hhconfig``::

    {"query": "type-at-pos", "files": {"a.hack": "..."}, "target": "a.hack:7:3"}
    {"query": "find-refs", "files": {...}, "target": "total"}
    {"query": "refactor", "files": {...}, "setup": [...], "checks": [...]}

``target`` is the grader's own query, run beside the learner's: a
``type-at-pos`` or ``find-refs`` answer passes when it prints exactly what
that query prints (the type, or every use and the ``N total results`` line),
so the answer is never stored (a target that prints ``(unknown)`` or nothing
is a broken atom) and ``{name}``/``{value}`` in the files flip
it. A ``refactor`` answer passes when ``hh_client`` rewrote at least one
file, the root then typechecks with ``No errors``, and the checks (run by
hhvm as in ``hhvm-run``, over the rewritten fixture files) hold the renamed
code to its behaviour; checks are required, since any rename of anything
would otherwise pass.

The command is read as arguments, never by a shell: ``hh_client``, one mode
of the asked kind and its arguments, and an optional root ``.``. A position
is ``FILE:LINE:COLUMN`` with the file relative to the root (on 6.33
``--type-at-pos /etc/passwd:1:1`` reads outside it); a name is a Hack name,
``Class::method`` for a method. ``hh_client`` itself decides the rest, so
a position on no expression prints ``(unknown)``, as it would at the
learner's prompt.
A refused command is a wrong answer, not an engine failure.
"""

from __future__ import annotations

import re
import shlex
from typing import Any

from pyladder_sidecar import hack
from pyladder_sidecar.plugins.base import (
    HackRun,
    HackVerdict,
    RunPayload,
    run_spec_files,
    split_run_spec,
    substitute_bindings,
)
from pyladder_sidecar.plugins.hack import sandbox

GRADER_TYPE = hack.HH_QUERY
TYPE_AT_POS = "type-at-pos"
FIND_REFS = "find-refs"
REFACTOR = "refactor"
QUERIES = (TYPE_AT_POS, FIND_REFS, REFACTOR)
#: How many arguments each mode takes after its flag.
ARITY = {TYPE_AT_POS: 1, FIND_REFS: 1, REFACTOR: 3}
REFACTOR_KINDS = ("Class", "Function", "Method")

READ_KEYS = {"query", "files", "hhconfig", "target"}
REFACTOR_KEYS = {"query", "files", "hhconfig", "setup", "checks"}

POSITION = re.compile(r"^(?P<file>[A-Za-z0-9_.\-/]+):(?P<line>\d+):(?P<column>\d+)$")
NAME = re.compile(r"^\\?[A-Za-z_][A-Za-z0-9_]*(?:\\[A-Za-z_][A-Za-z0-9_]*)*"
                  r"(?:::[A-Za-z_][A-Za-z0-9_]*)?$")
REWROTE_NOTHING = "Rewrote 0 files."
#: What ``--type-at-pos`` prints for a position on no expression.
UNKNOWN = "(unknown)"


class Refused(ValueError):
    """The answer is not one ``hh_client`` query this exercise can run."""


def command(source: str, query: str) -> tuple[str, ...]:
    """The ``hh_client`` arguments in ``source``, after the program name and without a root."""
    try:
        tokens = shlex.split(source)
    except ValueError as error:
        raise Refused(f"the answer is one hh_client command; this one does not split ({error})") from error
    if not tokens:
        raise Refused("the answer is one hh_client command, and it is empty")
    if tokens[0] != "hh_client":
        raise Refused(f"only an hh_client command runs here, not {tokens[0]!r}")
    rest = tokens[1:]
    if rest and rest[-1] == ".":
        rest = rest[:-1]
    if not rest:
        raise Refused(f"this exercise asks for a --{query} query")
    flag, _, inline = rest[0].partition("=")
    arguments = ([inline] if inline else []) + rest[1:]
    modes = ", ".join(f"--{mode}" for mode in QUERIES)
    if flag.removeprefix("--") not in QUERIES:
        raise Refused(f"{flag} is not one of the queries this exercise runs ({modes})")
    if flag != f"--{query}":
        raise Refused(f"this exercise asks for a --{query} query, not {flag}")
    stray = next((arg for arg in arguments if arg.startswith("-")), None)
    if stray is not None:
        raise Refused(f"{stray} is not one of the queries this exercise runs ({modes})")
    if len(arguments) != ARITY[query]:
        count = "one argument" if ARITY[query] == 1 else "three arguments"
        raise Refused(f"--{query} takes {count}, not {len(arguments)}")
    problem = argument_problem(query, arguments)
    if problem is not None:
        raise Refused(problem)
    return (flag, *arguments)


def argument_problem(query: str, arguments: list[str]) -> str | None:
    """Why ``arguments`` cannot follow ``--query``, or ``None``."""
    if query == TYPE_AT_POS:
        return position_problem(arguments[0])
    if query == REFACTOR:
        kind, *names = arguments
        if kind not in REFACTOR_KINDS:
            return f"--refactor renames a Class, Function or Method, not {kind!r}"
        arguments = names
    bad = next((arg for arg in arguments if not NAME.match(arg)), None)
    return f"{bad!r} is not a name" if bad is not None else None


def position_problem(position: str) -> str | None:
    found = POSITION.match(position)
    if found is None:
        return f"--type-at-pos takes FILE:LINE:COLUMN, not {position!r}"
    if found["file"].startswith("/") or ".." in found["file"].split("/"):
        return f"the file in {position!r} must be relative to the root, with no '..'"
    return None


def job(run_spec: dict[str, Any], query: tuple[str, ...], bindings: dict[str, Any], *,
        collect_all: bool = False) -> HackRun:
    """The :class:`HackRun` for one query: the learner's, and the grader's own beside it."""
    kind = run_spec["query"]
    files = run_spec_files(run_spec, bindings)
    hhconfig = str(run_spec.get("hhconfig") or "")
    if kind == REFACTOR:
        setup, checks = split_run_spec({"setup": run_spec.get("setup", []),
                                        "checks": run_spec.get("checks", [])}, bindings)
        payload = RunPayload(setup=setup, checks=checks, source="", collect_all=collect_all,
                             files=files)
        return HackRun(payload=payload, hhconfig=hhconfig, stop_on_type_errors=True, query=query)
    target = substitute_bindings(str(run_spec["target"]), bindings)
    return HackRun(payload=RunPayload(setup=(), checks=(), source="", files=files),
                   hhconfig=hhconfig, query=query, reference_query=(f"--{kind}", target),
                   query_only=True)


def failure(verdict: HackVerdict, run_spec: dict[str, Any]) -> str | None:
    """Why the query fails the answer, or ``None`` when it passes (a refactor's checks aside)."""
    said = verdict.query
    if said is None:
        return "the Hack runtime is unavailable: hh_client gave no answer"
    output = said.output.strip()
    if run_spec["query"] == REFACTOR:
        if said.code != 0:
            return f"hh_client exited with code {said.code}: {output or 'no output'}"
        if output.endswith(REWROTE_NOTHING):
            return f"the refactor changed no file (hh_client: {REWROTE_NOTHING})"
        typed = hack.typecheck_failure(verdict, {"expect_errors": []})
        if typed is not None and typed.startswith("hh_client reports"):
            return "after the refactor " + typed
        return typed
    reference = verdict.reference
    if (reference is None or reference.code != 0
            or reference.output.strip() in ("", UNKNOWN)):
        shown = reference.output.strip() if reference is not None else "no output"
        return f"the atom is broken: its own query does not run ({shown or 'no output'})"
    if output == reference.output.strip():
        return None
    return (f"hh_client printed:\n{output or '(nothing)'}\n"
            f"The position the exercise asks about prints:\n{reference.output.strip()}"
            if run_spec["query"] == TYPE_AT_POS else
            f"hh_client printed:\n{output or '(nothing)'}\n"
            f"The query the exercise asks for prints:\n{reference.output.strip()}")


def spec_problems(atom: dict[str, Any]) -> list[str]:
    """Every reason an ``hh-query`` atom's spec cannot be graded; [] for other routes."""
    if atom.get("grader_type") != GRADER_TYPE:
        return []
    run_spec = atom.get("run_spec")
    if not isinstance(run_spec, dict):
        return [f"a {GRADER_TYPE} atom needs a run_spec"]
    query = run_spec.get("query")
    if query not in QUERIES:
        return [f"run_spec.query must be one of {list(QUERIES)}, not {query!r}"]
    allowed = REFACTOR_KEYS if query == REFACTOR else READ_KEYS
    stray = sorted(set(run_spec) - allowed)
    problems = [f"a {query} run_spec holds only {sorted(allowed)}, not {stray}"] if stray else []
    files = run_spec.get("files")
    if not isinstance(files, dict) or not files or not all(
            isinstance(path, str) and isinstance(text, str) for path, text in files.items()):
        problems.append("an hh-query atom needs fixture files: a map of relative path to text")
        files = {}
    problems += [f"files path {path!r} must be relative, with no '..', and not "
                 f"{sandbox.ANSWER} or .hhconfig" for path in files if sandbox.outside_root(path)]
    if not isinstance(run_spec.get("hhconfig", ""), str):
        problems.append("run_spec.hhconfig must be the text of the exercise's .hhconfig")
    if query == REFACTOR:
        checks = run_spec.get("checks")
        for key in ("setup", "checks"):
            entries = run_spec.get(key, [])
            if not isinstance(entries, list) or not all(isinstance(e, str) for e in entries):
                problems.append(f"run_spec.{key} must be a list of Hack statements")
        if not checks:
            problems.append("a refactor atom needs checks: any rename of anything would pass")
        return problems
    target = run_spec.get("target")
    if not isinstance(target, str) or not target:
        return [*problems, f"a {query} atom needs a target: the query the grader runs itself"]
    # A drawn name or value fills the target; any draw must still be a query.
    drawn = target.replace("{name}", "x").replace("{value}", "1")
    if query == FIND_REFS:
        return problems + ([] if NAME.match(drawn) else [f"target {target!r} is not a name"])
    problem = position_problem(drawn)
    position = POSITION.match(drawn)
    if problem is None and position is not None and position["file"] not in files:
        problem = f"target {target!r} names a file that is not one of its files"
    return problems + ([problem] if problem else [])
