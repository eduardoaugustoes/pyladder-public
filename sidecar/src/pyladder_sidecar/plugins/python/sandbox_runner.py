"""Child-process entry point that executes one grading payload under limits.

This module is never imported by the grader for its behaviour — it is spawned as
a *separate* interpreter (``python -m pyladder_sidecar.sandbox_runner``) so that
user-typed code runs in its own address space, killable by the parent. It reads
one JSON payload on stdin, executes it in a restricted namespace, and writes one
JSON verdict to stdout. It never raises out to the shell: every failure mode
(user syntax error, user exception, failing assert) becomes a structured verdict
so the parent can report *which* check failed rather than guessing from an exit
code.

The parent (:func:`pyladder_sidecar.plugins.python.sandbox.run`) is the second
half of the sandbox: it imposes the wall-clock timeout and kills the child if
this process spins forever, because an in-process ``RLIMIT_CPU`` alone cannot
bound wall time spent blocked (e.g. on I/O) and a runaway loop must never hang
the sidecar.

Payload shape::

    {"preamble": "<setup code>", "source": "<user source>",
     "asserts": ["assert f(1) == 1", ...],
     "collect_all": false}

Verdict shape::

    {"passed": true}
    {"passed": false, "reason": "<human-readable diagnosis>"}

``collect_all`` is APPLY's opt-in and defaults to absent. When set, every assert
runs and the verdict carries a positional result per check instead of a reason::

    {"passed": false, "results": [{"ordinal": 0, "passed": true},
                                  {"ordinal": 1, "passed": false}]}

It is opt-in rather than the default because fail-fast is *correct* for the
existing curriculum: roughly a quarter of the live run atoms share one mutable
object across their asserts (A183 chains 13 checks through a single LRU cache),
so once a check fails the object's state is undefined and every later result is
a consequence rather than a finding. Counting those would misinform.

``results`` never carries a reason. Naming the failing check is the whole point
outside APPLY — and precisely what APPLY withholds, since the assert source *is*
the constraint the learner is meant to discover by asking.
"""

from __future__ import annotations

import json
import os
import sys
import types
from typing import Any

DEFAULT_CPU_SECONDS = 2
DEFAULT_ADDRESS_SPACE_BYTES = 512 * 1024 * 1024


def apply_resource_limits(
    cpu_seconds: int = DEFAULT_CPU_SECONDS,
    address_space_bytes: int = DEFAULT_ADDRESS_SPACE_BYTES,
) -> None:
    """Cap CPU time and address space for this process.

    Best-effort: on platforms without ``resource`` (Windows) this is a no-op and
    the parent's wall-clock timeout remains the backstop. ``RLIMIT_CPU`` turns a
    pure-compute infinite loop into a ``SIGXCPU`` kill; ``RLIMIT_AS`` turns a
    memory bomb into a ``MemoryError``. Neither bounds wall time spent blocked,
    which is why the parent also enforces a wall-clock timeout.
    """
    try:
        import resource
    except ImportError:
        return

    for limit, soft, hard in (
        (resource.RLIMIT_CPU, cpu_seconds, cpu_seconds + 1),
        (resource.RLIMIT_AS, address_space_bytes, address_space_bytes),
    ):
        try:
            resource.setrlimit(limit, (soft, hard))
        except (ValueError, OSError):
            continue


SUBMISSION_MODULE_NAME = "__pyladder_submission__"


def _restricted_namespace() -> dict[str, Any]:
    """A fresh module namespace for executing the payload.

    Full builtins are provided deliberately: many curriculum atoms need real
    imports (``collections.Counter``, ``types``) and builtins (``max``, ``sorted``,
    ``set``). The security boundary is the OS-level subprocess + resource limits,
    not a hand-rolled builtins allowlist, which is notoriously bypassable and
    would reject legitimate answers. ``__name__`` is set so decorators and
    ``if __name__`` guards behave.

    The namespace is also registered as a real module in ``sys.modules`` under
    that ``__name__``. ``@dataclass`` (and other introspecting decorators) resolve
    field types via ``sys.modules.get(cls.__module__).__dict__``; without a
    registered module that lookup returns ``None`` and raises
    ``AttributeError: 'NoneType' object has no attribute '__dict__'``, which would
    reject every otherwise-correct dataclass answer. Backing the namespace with a
    live module object makes such introspection resolve to this same namespace.
    """
    module = types.ModuleType(SUBMISSION_MODULE_NAME)
    module.__dict__["__builtins__"] = __builtins__
    sys.modules[SUBMISSION_MODULE_NAME] = module
    return module.__dict__


def evaluate(payload: dict[str, Any]) -> dict[str, Any]:
    """Run preamble + source, then each assert, returning a verdict dict.

    Setup (preamble) and the user's source share one namespace with the asserts,
    so helpers like ``_build`` and classes like ``Node`` defined in setup are
    visible to the checks. The first assert that raises or is falsy stops the run
    and is named in the reason.
    """
    namespace = _restricted_namespace()

    # The user's source is defined first so that setup helpers (a ``@memoize``
    # decorator applied to a probe function, a ``_build`` that constructs inputs)
    # can reference the submitted callable. Setup that is independent of the
    # submission (class Node, plain helpers) is order-insensitive, so leading with
    # the source satisfies both shapes in one namespace.
    setup_code = payload["source"] + "\n" + payload["preamble"]
    try:
        compiled = compile(setup_code, "<submission>", "exec")
        exec(compiled, namespace)
    except AssertionError as error:
        return {"passed": False, "reason": _assertion_reason(error)}
    except SyntaxError as error:
        # Carry the location, not just the message. ``source`` is concatenated
        # BEFORE the preamble, so a syntax error in user code always reports a
        # line within their own source — the number needs no adjustment.
        kind = type(error).__name__
        return {
            "passed": False,
            "reason": f"{kind.lower()}: {error.msg}",
            "parse_error": {
                "kind": kind,
                "msg": error.msg or "syntax error",
                "lineno": error.lineno,
                "offset": error.offset,
                "text": error.text.rstrip("\n") if error.text else None,
            },
        }
    except BaseException as error:  # noqa: BLE001 - report any user failure
        return {"passed": False, "reason": _exception_reason(error)}

    # The learner's own expression, evaluated against their own code. No assert
    # is compiled on this path -- the hidden checks are not merely withheld from
    # the reply, they never run -- so a scratch call can neither pass nor fail a
    # check, and nothing about them can be inferred from what comes back.
    if "scratch" in payload:
        return _scratch(payload["scratch"], namespace)

    if payload.get("collect_all"):
        return _collect_every_check(payload["asserts"], namespace)

    for check in payload["asserts"]:
        try:
            exec(compile(check, "<assert>", "exec"), namespace)
        except AssertionError:
            return {
                "passed": False,
                "reason": f"assertion failed: {_one_line(check)}",
            }
        except BaseException as error:  # noqa: BLE001 - report any user failure
            return {
                "passed": False,
                "reason": f"error while checking `{_one_line(check)}`: "
                f"{_exception_reason(error)}",
            }

    return {"passed": True}


def _collect_every_check(
    checks: list[str], namespace: dict[str, Any]
) -> dict[str, Any]:
    """Run every check and report each by position, saying nothing about any.

    ``ordinal`` indexes this list — the asserts as the parent already split them,
    setup entries having gone to the preamble. Roughly three in five live atoms
    carry setup lines, so numbering from the raw authored spec instead would
    point at the wrong check for most of them.

    A crash counts as a failed check rather than ending the run: the parent's
    fail-fast path treats any exception as fatal, but here an exception is just
    one check that did not hold, and stopping would under-report the count.
    """
    results = []
    for ordinal, check in enumerate(checks):
        try:
            exec(compile(check, "<assert>", "exec"), namespace)
        except BaseException:  # noqa: BLE001 - a failed check, not a runner fault
            results.append({"ordinal": ordinal, "passed": False})
        else:
            results.append({"ordinal": ordinal, "passed": True})

    return {
        "passed": all(entry["passed"] for entry in results),
        "results": results,
    }


def _scratch(expression: str, namespace: dict[str, Any]) -> dict[str, Any]:
    """Evaluate one expression the learner typed, and describe what came back.

    This is "try it on a small list" made available: the thing a real interview
    lets you do at a REPL, and the thing that turns a failing check from a
    mystery into an observation.

    An exception here is a *result*, not a grading failure -- seeing
    ``IndexError: list index out of range`` for an input you chose is the point
    of trying it. So ``passed`` is about whether the expression was evaluated,
    never about whether the answer was right; nothing on this path knows what
    right would be.
    """
    try:
        compiled = compile(expression, "<scratch>", "eval")
    except SyntaxError as error:
        # Their expression never ran, so this is not a result about their code.
        # Reported as unavailable, the same as a sandbox that could not start.
        return {"passed": False, "scratch_unavailable": f"SyntaxError: {error.msg}"}

    try:
        value = eval(compiled, namespace)  # noqa: S307 - the sandbox IS the boundary
    except BaseException as error:  # noqa: BLE001 - any user failure is a result
        return {"passed": True, "scratch_error": _exception_reason(error)}

    try:
        rendered = repr(value)
    except BaseException:  # noqa: BLE001 - a __repr__ that raises is still an answer
        rendered = f"<{type(value).__name__} whose repr() raised>"
    return {"passed": True, "scratch_value": rendered}


def _assertion_reason(error: AssertionError) -> str:
    message = str(error)
    return f"assertion failed: {message}" if message else "assertion failed in setup"


def _exception_reason(error: BaseException) -> str:
    return f"{type(error).__name__}: {error}"


def _one_line(text: str) -> str:
    return " ".join(text.split())


def main() -> None:
    """Read a payload, grade it, and write the verdict on a stream nobody else has.

    The verdict goes to a *duplicate* of the original stdout, taken before the
    learner's code can reach it, and ``sys.stdout`` is then pointed at stderr.

    Without this, a single ``print`` inside the submitted code lands in the same
    stream the parent parses as JSON, so ``json.loads`` fails and the run is
    reported as "the code did not run" -- blaming the learner for code that ran
    perfectly. Printing to see what a loop is doing is the most ordinary
    debugging move there is, and it must not break grading.

    stderr rather than a null sink because the parent captures it, so the output
    stays available for diagnostics instead of vanishing.
    """
    apply_resource_limits()
    payload = json.load(sys.stdin)

    verdict_stream = os.fdopen(os.dup(sys.stdout.fileno()), "w")
    sys.stdout = sys.stderr

    try:
        verdict = evaluate(payload)
    finally:
        sys.stdout = verdict_stream

    json.dump(verdict, verdict_stream)
    verdict_stream.flush()


if __name__ == "__main__":
    main()
