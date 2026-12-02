"""Hack routes (engine items E7 and E8): hhvm runs the answer, hh_client checks it.

``hhvm-run`` (E7): the answer is a ``.hack`` file; hhvm 6.33 runs it in the
warm, digest-pinned container (``plugins/hack/sandbox.py``)::

    {"setup": ["$xs = vec[1, 2];"], "checks": ["assert(total($xs) === 3)"],
     "files": {"Money.hack": "final class Money { ... }"},   # optional fixtures
     "hhvm_flags": {"Eval.CoeffectEnforcementLevels.pure": "2"}}   # optional

The answer's ``<<__EntryPoint>>`` function, if it has one, runs first and its
output is ``Pyladder::output()``. Then each check runs, as in PHP: Hack has
no ``assert()``, so the runner defines one. Checks run with setup's variables
in scope and call the answer's functions by name. ``files`` are declaration
files loaded before the answer, beside it in ``root/``. Fixture files are
typechecked too. ``hhvm_flags`` are allow-listed ``-v`` settings
(``plugins.hack.sandbox.ALLOWED_FLAGS``). ``timing`` (E17,
:mod:`pyladder_sidecar.timing`) times the answer against a slow version a
fixture file defines, once the checks pass.

``hh-typecheck`` (E8): the same spec plus the exercise's typechecker
settings::

    {"hhconfig": "allowed_fixme_codes_strict = 4110\\n",   # optional, default empty
     "expect_errors": [],                                # optional, default []
     "checks": [...], ...}

The answer and its fixtures sit in a folder whose ``.hhconfig`` is
``hhconfig``; the typechecker checks that folder. With ``expect_errors``
empty the grade needs ``No errors``; otherwise the set of error codes must be
exactly that set (the answer is meant to show a type error). Then the
answer runs and the checks hold it to its behaviour: an empty file type
checks clean, so an ``hh-typecheck`` atom that expects no errors needs at
least one check. A failure shows the first error as ``hh_client`` lays it
out: ``Typing[4110] Invalid return type``, ``answer.hack:2:10``, then each
``->`` reason. "First" is by phase, then place: a ``Naming[2xxx]`` error (a
name that does not resolve) comes before the ``Typing[4xxx]`` errors it
causes, as concept #76 teaches.

Hack files run as written: there is no E16 namespace wrap. A construct
check reads the answer's syntax tree from HHVM's own full-fidelity parser
(``HH\\ffp_parse_string``), through ``Pyladder::uses``/``count``/``nodes``
and ``Pyladder::code`` (a node's tokens without trivia); see ``runner.hack``::

    assert(Pyladder::uses('function_call_expression',
      $c ==> Pyladder::code($c['function_call_receiver']) === '\\intdiv'));

Checks never read the answer's text (``tests/test_php_construct_checks.py``).

``hh-query`` (E8) is the third Hack route: the answer is an ``hh_client``
query run against the atom's fixture files; see :mod:`pyladder_sidecar.hh_query`.

The routes reach a language's plug-in through an optional ``run_hack`` (PHP's
plug-in carries it; Hack is taught inside the PHP language). A language
without one has no Hack route.
"""

from __future__ import annotations

from typing import Any

from pyladder_sidecar import timing
from pyladder_sidecar.plugins.base import (
    HackRun,
    HackVerdict,
    RunPayload,
    run_spec_files,
    run_spec_timing,
    split_run_spec,
)
from pyladder_sidecar.plugins.hack import sandbox, typecheck

HHVM_RUN = "hhvm-run"
HH_TYPECHECK = "hh-typecheck"
GRADER_TYPES = (HHVM_RUN, HH_TYPECHECK)
#: ``hh-query`` (E8, :mod:`pyladder_sidecar.hh_query`) runs in the same
#: container, but its answer is an ``hh_client`` command, not Hack code.
HH_QUERY = "hh-query"
ROUTES = (*GRADER_TYPES, HH_QUERY)

RUN_KEYS = {"setup", "checks", "files", "hhvm_flags"}
TYPECHECK_KEYS = RUN_KEYS | {"hhconfig", "expect_errors"}
#: ``timing`` (E17) is ``hhvm-run``'s alone: a typecheck atom grades types.
HHVM_RUN_KEYS = RUN_KEYS | {timing.KEY}


def job(run_spec: dict[str, Any], source: str, bindings: dict[str, Any], *,
        typechecked: bool, collect_all: bool = False) -> HackRun:
    """The :class:`HackRun` for one answer to one Hack ``run_spec``."""
    setup, checks = split_run_spec({"setup": run_spec.get("setup", []),
                                    "checks": run_spec.get("checks", [])}, bindings)
    payload = RunPayload(setup=setup, checks=checks, source=source, collect_all=collect_all,
                         files=run_spec_files(run_spec, bindings),
                         timing=None if typechecked else run_spec_timing(run_spec, bindings))
    flags = tuple((key, str(value)) for key, value in (run_spec.get("hhvm_flags") or {}).items())
    if not typechecked:
        return HackRun(payload=payload, flags=flags)
    return HackRun(payload=payload, flags=flags, hhconfig=str(run_spec.get("hhconfig") or ""),
                   stop_on_type_errors=not expected_codes(run_spec))


def expected_codes(run_spec: dict[str, Any]) -> frozenset[int]:
    return frozenset(int(code) for code in run_spec.get("expect_errors") or [])


def typecheck_failure(verdict: HackVerdict, run_spec: dict[str, Any]) -> str | None:
    """Why the typechecker's report fails the answer, or ``None`` when it passes."""
    errors = verdict.type_errors
    if errors is None:
        said = (verdict.typecheck_output.strip().splitlines() or ["no report"])[0]
        return f"the Hack runtime is unavailable: the typechecker gave no report ({said})"
    expected = expected_codes(run_spec)
    found = frozenset(error.code for error in errors)
    if found == expected:
        return None
    if not expected:
        count = f"{len(errors)} error{'s' if len(errors) != 1 else ''}"
        first = min(errors, key=lambda e: (e.code // 1000, e.file, e.line, e.column))
        return f"hh_client reports {count}; the first:\n{typecheck.render(first)}"
    wanted = ", ".join(str(code) for code in sorted(expected))
    got = ", ".join(str(code) for code in sorted(found)) or "No errors"
    return f"the typechecker should report error {wanted}, but it reports {got}"


def spec_problems(atom: dict[str, Any]) -> list[str]:
    """Every reason a Hack atom's spec cannot be graded; [] for other routes."""
    grader_type = atom.get("grader_type")
    if grader_type not in GRADER_TYPES:
        return []
    run_spec = atom.get("run_spec")
    if not isinstance(run_spec, dict):
        return [f"a {grader_type} atom needs a run_spec"]
    allowed = HHVM_RUN_KEYS if grader_type == HHVM_RUN else TYPECHECK_KEYS
    stray = sorted(set(run_spec) - allowed)
    problems = [f"a {grader_type} run_spec holds only {sorted(allowed)}, not {stray}"] if stray else []
    for key in ("setup", "checks"):
        entries = run_spec.get(key, [])
        if not isinstance(entries, list) or not all(isinstance(e, str) for e in entries):
            problems.append(f"run_spec.{key} must be a list of Hack statements")
    problems += sandbox.flag_problems(run_spec.get("hhvm_flags") or {})
    files = run_spec.get("files") or {}
    if not isinstance(files, dict):
        problems.append("run_spec.files must map a relative path to its text")
    else:
        problems += [f"files path {path!r} must be relative, with no '..', and not "
                     f"{sandbox.ANSWER} or .hhconfig" for path in files if sandbox.outside_root(path)]
    if grader_type == HH_TYPECHECK:
        problems += _typecheck_problems(run_spec)
    return problems + timing.spec_problems(atom)


def _typecheck_problems(run_spec: dict[str, Any]) -> list[str]:
    problems = []
    if not isinstance(run_spec.get("hhconfig", ""), str):
        problems.append("run_spec.hhconfig must be the text of the exercise's .hhconfig")
    expected = run_spec.get("expect_errors", [])
    if not isinstance(expected, list) or not all(isinstance(code, int) for code in expected):
        problems.append("run_spec.expect_errors must be a list of typechecker error codes")
    elif not expected and not run_spec.get("checks"):
        problems.append("an hh-typecheck atom that expects No errors needs checks: an empty "
                        "file type checks clean")
    return problems
