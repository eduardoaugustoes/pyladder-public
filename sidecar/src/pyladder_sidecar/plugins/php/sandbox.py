"""The parent half of PHP's sandbox: spawn ``php runner.php`` under limits.

Mirrors the Python sandbox (``plugins/python/sandbox.py``): the subprocess is
the security boundary, ``RLIMIT_CPU`` turns a compute-bound loop into a
``SIGXCPU`` kill, and the wall clock kills a child that spends no CPU (one
blocked in ``sleep``). A crash, a timeout or an unreadable verdict comes back as
data, never as an exception.

The verdict travels in a private temp file named on the command line, not on
stdout, so stdout is exactly what the learner's code echoed. A file rather than
an inherited pipe: the parent reads it once the child is gone, so no pipe buffer
can fill and stall the child, and a killed child simply leaves no verdict.

The grader's ``php`` is not any project's ``php``: it is found once, by
:func:`find_php`, from ``PYLADDER_PHP`` or the ``PATH``.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any
from xml.etree import ElementTree

from pyladder_sidecar.plugins.base import (
    CaseResult,
    RunPayload,
    RunVerdict,
    SuiteRun,
    SuiteVerdict,
)

RUN_WALL_CLOCK_SECONDS = 5.0
CPU_SECONDS = 2
ADDRESS_SPACE_BYTES = 512 * 1024 * 1024
MEMORY_LIMIT = "512M"
RUNNER = Path(__file__).with_name("runner.php")

#: The vendored PHPUnit (``vendor/README.md``), so grading works offline.
PHPUNIT_PHAR = Path(__file__).with_name("vendor") / "phpunit" / "phpunit-13.4.8.phar"
#: No project configuration is read and no run history is written; the
#: report, not the text, carries the result.
PHPUNIT_FLAGS = (
    "--no-configuration",
    "--do-not-record-test-run-history",
    "--colors=never",
    "--no-progress",
)

#: ``-n`` ignores every php.ini, so the grade never depends on how php was
#: installed. Assertions are compiled in and throw ``AssertionError``.
PHP_FLAGS = (
    "-n",
    "-d", "zend.assertions=1",
    "-d", "assert.exception=1",
    "-d", f"memory_limit={MEMORY_LIMIT}",
)

#: E2's diagnostics mode: PHP's own Warning, Deprecated and Fatal lines go to
#: stderr (not into the learner's output, where ``-n`` sends them), every level
#: is reported, and nothing is logged a second time.
DIAGNOSTIC_FLAGS = (
    "-d", "display_errors=stderr",
    "-d", "error_reporting=E_ALL",
    "-d", "log_errors=0",
)


class PhpNotFound(RuntimeError):
    """No ``php`` binary to grade with."""


def find_php() -> str | None:
    """The grader's ``php``: ``PYLADDER_PHP`` if set, else the first on ``PATH``."""
    named = os.environ.get("PYLADDER_PHP")
    if named:
        return named
    return shutil.which("php")


def apply_resource_limits() -> None:
    """Run in the child between fork and exec (``preexec_fn``).

    Best-effort for the address space, exactly like the Python runner: macOS
    refuses to lower ``RLIMIT_AS`` below the size a process already maps
    (``ValueError: current limit exceeds maximum limit``, measured on Darwin
    25), so there ``memory_limit`` is the memory bound. An exception here would
    abort the spawn, so a refused limit is skipped, never raised. Safe as a
    ``preexec_fn`` because the sidecar starts no threads.
    """
    import resource

    for limit, soft, hard in (
        (resource.RLIMIT_CPU, CPU_SECONDS, CPU_SECONDS + 1),
        (resource.RLIMIT_AS, ADDRESS_SPACE_BYTES, ADDRESS_SPACE_BYTES),
    ):
        try:
            resource.setrlimit(limit, (soft, hard))
        except (ValueError, OSError):
            continue


def wire_payload(payload: RunPayload) -> dict[str, Any]:
    """The JSON ``runner.php`` reads on stdin. Setup stays a list."""
    wire: dict[str, Any] = {
        "setup": list(payload.setup),
        "source": payload.source,
        "checks": list(payload.checks),
    }
    if payload.collect_all:
        wire["collect_all"] = True
    if payload.scratch is not None:
        wire["scratch"] = payload.scratch
    if payload.namespace is not None:
        wire["namespace"] = payload.namespace
    if payload.diagnostics:
        wire["diagnostics"] = True
    if payload.timing is not None:
        wire["timing"] = {"new": payload.timing[0], "old": payload.timing[1]}
    return wire


def command(php: str, verdict_path: Path, work: Path, *, diagnostics: bool = False) -> list[str]:
    """``work`` is the run folder; ``sys_get_temp_dir()`` names it too."""
    mode = DIAGNOSTIC_FLAGS if diagnostics else ()
    return [php, *PHP_FLAGS, *mode, "-d", f"sys_temp_dir={work}", str(RUNNER), str(verdict_path)]


def outside_folder(path: str) -> bool:
    """Would ``run_spec.files`` path ``path`` land outside the run folder?

    Refused, not normalised: an absolute path, an empty one, or any ``..``
    part (E3), so a file is written exactly where its atom says.
    """
    parts = Path(path).parts
    return not path or Path(path).is_absolute() or ".." in parts or not parts


def write_files(work: Path, files: tuple[tuple[str, str], ...]) -> str | None:
    """Write the atom's files into ``work``; the refused path, if any, else None."""
    for path, _ in files:
        if outside_folder(path):
            return path
    for path, content in files:
        target = work / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content)
    return None


def run(payload: RunPayload) -> RunVerdict:
    """Run one payload in a resource-limited ``php`` child.

    The child starts in a fresh, writable run folder holding only the atom's
    ``files`` (E3); the verdict file sits beside that folder, not in it.
    """
    php = find_php()
    if php is None:
        raise PhpNotFound("no php to grade with: set PYLADDER_PHP or put php on PATH")
    with tempfile.TemporaryDirectory(prefix="pyladder-php-") as folder:
        verdict_path = Path(folder) / "verdict.json"
        work = Path(folder).resolve() / "run"
        work.mkdir()
        refused = write_files(work, payload.files)
        if refused is not None:
            return RunVerdict(verdict={
                "passed": False,
                "reason": f"the atom is broken: file path {refused!r} must be relative, "
                          "with no '..', inside the run folder",
            })
        try:
            completed = subprocess.run(
                command(php, verdict_path, work, diagnostics=payload.diagnostics),
                input=json.dumps(wire_payload(payload)),
                capture_output=True,
                text=True,
                timeout=RUN_WALL_CLOCK_SECONDS,
                preexec_fn=apply_resource_limits,
                cwd=work,
                check=False,
            )
        except subprocess.TimeoutExpired:
            return RunVerdict(verdict=None, timed_out=True)
        written = verdict_path.read_text() if verdict_path.exists() else ""

    output = completed.stdout or ""
    stderr = (completed.stderr or "") if payload.diagnostics else ""
    try:
        verdict = json.loads(written) if written else None
    except json.JSONDecodeError:
        verdict = None
    # A fatal error (exhausted memory) exits 255 but still leaves the verdict
    # the runner's shutdown hook wrote; that verdict explains it better than
    # an exit code. A signal kill (SIGXCPU) leaves none.
    if isinstance(verdict, dict):
        return RunVerdict(verdict=verdict, output=output, stderr=stderr)
    if completed.returncode != 0:
        return RunVerdict(
            verdict=None, output=output + (completed.stderr or ""),
            exit_code=completed.returncode, stderr=stderr,
        )
    return RunVerdict(verdict=None, output=output, stderr=stderr)


def suite_command(php: str, job: SuiteRun, work: Path, junit: Path) -> list[str]:
    """PHPUnit over ``job``'s files, under the same ``php -n`` flags as a run."""
    risky = ("--fail-on-risky",) if job.fail_on_risky else ()
    return [php, *PHP_FLAGS, "-d", f"sys_temp_dir={work}", str(PHPUNIT_PHAR), *PHPUNIT_FLAGS,
            "--log-junit", str(junit), "--bootstrap", job.bootstrap, *risky, *job.tests]


def run_suite(job: SuiteRun) -> SuiteVerdict:
    """Run PHPUnit over one job in a fresh, resource-limited run folder (E4, E5).

    The grade reads the JUnit report, never PHPUnit's text; the text comes
    back only to say why no report was written. The report sits beside the run
    folder, out of reach of the code under test.
    """
    php = find_php()
    if php is None:
        raise PhpNotFound("no php to grade with: set PYLADDER_PHP or put php on PATH")
    with tempfile.TemporaryDirectory(prefix="pyladder-php-") as folder:
        junit = Path(folder).resolve() / "junit.xml"
        work = Path(folder).resolve() / "run"
        work.mkdir()
        refused = write_files(work, job.files)
        if refused is not None:
            return SuiteVerdict(exit_code=-1, refused=refused)
        try:
            completed = subprocess.run(
                suite_command(php, job, work, junit),
                capture_output=True, text=True, timeout=RUN_WALL_CLOCK_SECONDS,
                preexec_fn=apply_resource_limits, cwd=work, check=False,
            )
        except subprocess.TimeoutExpired:
            return SuiteVerdict(exit_code=-1, timed_out=True)
        report = junit.read_text() if junit.exists() else ""
        hide = (f"{work}/", f"{folder}/run/")
        cases = junit_cases(report, hide)
        output = (completed.stdout or "") + (completed.stderr or "")
        if cases is None:
            # PHPUnit's report of a syntax error drops its line; php -l keeps it.
            output = lint(php, work, (job.bootstrap, *job.tests)) + output
    return SuiteVerdict(exit_code=completed.returncode, output=without(hide, output), cases=cases)


def lint(php: str, work: Path, paths: tuple[str, ...]) -> str:
    """php's own syntax error for the first of ``paths`` that has one, else ''."""
    for path in paths:
        try:
            linted = subprocess.run([php, "-n", "-l", path], capture_output=True, text=True,
                                    timeout=RUN_WALL_CLOCK_SECONDS, cwd=work, check=False)
        except subprocess.TimeoutExpired:
            return ""
        if linted.returncode != 0:
            return next((line + "\n" for line in linted.stdout.splitlines()
                         if line.startswith("Parse error:")), "")
    return ""


def without(prefixes: tuple[str, ...], text: str) -> str:
    """``text`` with every run-folder prefix removed, so paths read ``tests/X.php``."""
    for prefix in prefixes:
        text = text.replace(prefix, "")
    return text


def junit_cases(report: str, hide: tuple[str, ...]) -> tuple[CaseResult, ...] | None:
    """Each ``<testcase>`` in a JUnit report, or ``None`` for no (or an empty) report.

    The report is PHPUnit's own file; a message the code under test chose is
    escaped inside it, so it cannot add or remove a case.
    """
    if not report.strip():
        return None
    try:
        root = ElementTree.fromstring(report)  # PHPUnit wrote it, in our folder
    except ElementTree.ParseError:
        return None
    cases = []
    for case in root.iter("testcase"):
        status, message = "passed", ""
        for tag, label in (("failure", "failed"), ("error", "errored"), ("skipped", "skipped")):
            found = case.find(tag)
            if found is not None:
                status, message = label, without(hide, found.text or "")
                break
        cases.append(CaseResult(
            name=f"{case.get('class', '')}::{case.get('name', '')}",
            status=status, assertions=int(case.get("assertions") or 0), message=message.strip(),
        ))
    return tuple(cases) or None
