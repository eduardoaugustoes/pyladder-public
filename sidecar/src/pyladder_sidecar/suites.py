"""Test-suite routes (engine items E4 and E5): PHPUnit grades, or is graded.

``phpunit`` (E4): hidden PHPUnit tests grade the learner's code::

    {"tests": {"PriceTest.php": "<?php ... final class PriceTest extends TestCase ..."},
     "files": {...}}                                    # files optional (E3)

The answer is written to :data:`SUBJECT` and loaded as PHPUnit's bootstrap;
each hidden test file goes under ``tests/``. PHPUnit (since 10) loads a test
file only when it declares a class named like the file, so each key is
``<ClassName>.php``. The grade passes when PHPUnit exits 0 and its JUnit
report lists at least one case, every one passed.

``mutants`` (E5): the learner writes the test::

    {"subject": "<?php reference code", "test_class": "AddTest",
     "mutants": [{"name": "adds one too many", "code": "<?php ..."}, ...],   # 2 to 5
     "files": {...}, "checks": [...]}                  # files, checks optional

The answer is written to ``tests/<test_class>.php``. Optional ``checks`` are
construct checks (``Pyladder::uses``) over the answer's syntax tree, run before
any suite, with a stand-in ``TestCase`` so the class declares but no test runs:
they hold the answer to the assertion the prompt names, which a mutant cannot
(an exact float, or ``assertEquals`` where ``assertSame`` is asked for, kills
the same mutants). It runs first against the
subject, with ``--fail-on-risky``: it must pass, and a test that performs no
PHPUnit assertion fails the run. Under ``php -n`` a bare ``assert()`` (the
Python habit) throws on every mutant, so without this rule it would kill them
all and pass (critique-pedagogy M4). Then it runs against each mutant, in place
of the subject, and must fail on every one. A failure names the mutants that
survived, never their code.

Files run as written: no E16 namespace wrap, because PHPUnit loads them as
files, the way a project's tests are loaded. The answer's ``<?php`` is
optional, as in a run atom; when missing it is added on the first line, so
line numbers hold. ``{name}``/``{value}`` fill every string. The routes run
through a plug-in's ``run_suite`` (PHP: ``plugins/php/sandbox.py``); a language
without one has no such route.
"""

from __future__ import annotations

import re
from typing import Any

from pyladder_sidecar.plugins.base import (
    GradeResult,
    SuiteRun,
    SuiteVerdict,
    run_spec_files,
    substitute_bindings,
)

PHPUNIT = "phpunit"
MUTANTS = "mutants"
GRADER_TYPES = (PHPUNIT, MUTANTS)

#: Where the code under test is written; PHPUnit loads it as its bootstrap.
SUBJECT = "src/subject.php"
TESTS = "tests/"
MIN_MUTANTS, MAX_MUTANTS = 2, 5
CLASS_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
#: How many lines of a failure message the learner is shown.
MESSAGE_LINES = 4

PHPUNIT_KEYS = {"tests", "files"}
MUTANT_KEYS = {"subject", "test_class", "mutants", "files", "checks"}
#: Lets a mutants answer declare its test class when only its tree is checked.
TESTCASE_STAND_IN = r"eval('namespace PHPUnit\Framework; abstract class TestCase {}');"


def php_file(source: str) -> str:
    """``source`` as a file PHP runs: ``<?php`` added on its first line when missing."""
    return source if source.lstrip().startswith("<?php") else "<?php " + source


def phpunit_job(run_spec: dict[str, Any], source: str, bindings: dict[str, Any]) -> SuiteRun:
    """The answer as the subject, under the atom's hidden tests."""
    tests = {TESTS + substitute_bindings(name, bindings): substitute_bindings(code, bindings)
             for name, code in run_spec["tests"].items()}
    files = (*run_spec_files(run_spec, bindings), (SUBJECT, php_file(source)), *tests.items())
    return SuiteRun(files=files, bootstrap=SUBJECT, tests=tuple(tests))


def mutant_jobs(
    run_spec: dict[str, Any], source: str, bindings: dict[str, Any]
) -> tuple[SuiteRun, list[tuple[str, SuiteRun]]]:
    """The answer's tests over the subject (risky fails), then over each mutant."""
    test = TESTS + substitute_bindings(str(run_spec["test_class"]), bindings) + ".php"
    shared = (*run_spec_files(run_spec, bindings), (test, php_file(source)))

    def over(code: str, *, fail_on_risky: bool = False) -> SuiteRun:
        subject = (SUBJECT, substitute_bindings(code, bindings))
        return SuiteRun(files=(*shared, subject), bootstrap=SUBJECT, tests=(test,),
                        fail_on_risky=fail_on_risky)

    reference = over(str(run_spec["subject"]), fail_on_risky=True)
    mutants = [(substitute_bindings(m["name"], bindings), over(m["code"]))
               for m in run_spec["mutants"]]
    return reference, mutants


def construct_spec(run_spec: dict[str, Any]) -> dict[str, Any] | None:
    """A run spec that checks a mutants answer's tree without running its tests."""
    checks = run_spec.get("checks")
    if not checks:
        return None
    return {"setup": [TESTCASE_STAND_IN], "namespace": False, "checks": checks}


def not_run(verdict: SuiteVerdict) -> str:
    """Why the tests never ran, from PHPUnit's own words (stack frames dropped)."""
    if verdict.timed_out:
        return "the tests timed out (possible infinite loop)"
    if verdict.refused is not None:
        return (f"the atom is broken: file path {verdict.refused!r} must be relative, "
                "with no '..', inside the run folder")
    lines = [line.strip() for line in verdict.output.splitlines()]
    kept = [line for line in lines if line and not line.startswith(("#", "PHPUnit ", "Runtime:",
                                                                     "Time:", "Stack trace"))]
    if kept and kept[0].startswith("Parse error:"):
        return kept[0]
    return " ".join(kept[:MESSAGE_LINES]) or f"PHPUnit exited with code {verdict.exit_code}"


def first_failure(verdict: SuiteVerdict) -> str:
    """The first case that did not pass, and its message; else why nothing ran."""
    for case in verdict.cases or ():
        if case.status != "passed":
            body = [line for line in case.message.splitlines() if line.strip()]
            if body and body[0] == case.name:
                body = body[1:]
            # The last lines are file:line locations; the message comes first.
            body = [line for line in body if not re.match(r"^\S+\.php:\d+$", line)]
            detail = " ".join(body[:MESSAGE_LINES]) or case.status
            return f"{case.name}: {detail}"
    return not_run(verdict)


def unrun(verdict: SuiteVerdict) -> bool:
    """The suite never reached its tests (or could not report on them)."""
    return verdict.timed_out or verdict.refused is not None or not verdict.cases


def grade_phpunit(verdict: SuiteVerdict) -> GradeResult:
    if verdict.green:
        return GradeResult(passed=True)
    if unrun(verdict):
        return GradeResult(passed=False, reason=f"PHPUnit did not run the tests: {not_run(verdict)}")
    if all(case.status == "passed" for case in verdict.cases or ()):
        return GradeResult(passed=False, reason=f"PHPUnit reported a problem: {not_run(verdict)}")
    return GradeResult(passed=False, reason=first_failure(verdict))


def reference_failure(verdict: SuiteVerdict) -> str | None:
    """Why the learner's tests are not green on the subject, or ``None`` if they are."""
    if verdict.green and sum(case.assertions for case in verdict.cases or ()) > 0:
        return None
    if unrun(verdict):
        return f"PHPUnit did not run your tests: {not_run(verdict)}"
    failing = [case for case in verdict.cases or () if case.status != "passed"]
    if failing:
        return f"your tests fail on the correct code: {first_failure(verdict)}"
    idle = [case.name for case in verdict.cases or () if case.assertions == 0]
    if idle:
        return (f"{', '.join(idle)} performed no assertions: PHPUnit counts only "
                "$this->assert...() calls, and a bare assert() is not one")
    return f"PHPUnit reported a problem: {not_run(verdict)}"


def grade_mutants(survivors: list[str]) -> GradeResult:
    if not survivors:
        return GradeResult(passed=True)
    return GradeResult(passed=False, reason=(
        "your tests pass on code with a bug they should catch: " + "; ".join(survivors)))


def _test_names(tests: Any) -> list[str]:
    if not isinstance(tests, dict) or not tests:
        return ["a phpunit atom needs run_spec.tests: {\"<ClassName>.php\": \"<code>\"}"]
    problems = []
    for name, code in tests.items():
        if not (isinstance(name, str) and name.endswith(".php") and CLASS_NAME.match(name[:-4])):
            problems.append(f"test file {name!r} must be a class name plus .php (PHPUnit loads "
                            "a file only when it declares the class it is named after)")
        if not isinstance(code, str) or not code.strip():
            problems.append(f"test file {name!r} must hold code")
    return problems


def _reserved_files(run_spec: dict[str, Any]) -> list[str]:
    files = run_spec.get("files") or {}
    if not isinstance(files, dict):
        return ["run_spec.files must map a relative path to its text"]
    return [f"files path {path!r} is reserved for the route ({SUBJECT} and {TESTS})"
            for path in files if path == SUBJECT or str(path).startswith(TESTS)]


def _mutant_problems(run_spec: dict[str, Any]) -> list[str]:
    problems = []
    subject = run_spec.get("subject")
    if not isinstance(subject, str) or not subject.strip():
        problems.append("a mutants atom needs run_spec.subject (the reference code)")
    test_class = run_spec.get("test_class")
    if not isinstance(test_class, str) or not CLASS_NAME.match(test_class.replace("{name}", "N")):
        problems.append("run_spec.test_class must be a class name (or {name}); the answer is "
                        "written to tests/<test_class>.php")
    mutants = run_spec.get("mutants")
    if not isinstance(mutants, list) or not MIN_MUTANTS <= len(mutants) <= MAX_MUTANTS:
        return [*problems, f"a mutants atom needs {MIN_MUTANTS} to {MAX_MUTANTS} mutants"]
    shaped = [m for m in mutants if isinstance(m, dict) and set(m) == {"name", "code"}
              and all(isinstance(m[k], str) and m[k].strip() for k in ("name", "code"))]
    if len(shaped) != len(mutants):
        return [*problems, "each mutant needs exactly a non-empty name and code"]
    if len({m["name"] for m in shaped}) != len(shaped) or len({m["code"] for m in shaped}) != len(shaped):
        problems.append("mutant names or codes repeat")
    problems += [f"mutant {m['name']!r} is the subject itself" for m in shaped
                 if isinstance(subject, str) and m["code"].strip() == subject.strip()]
    return problems


def spec_problems(atom: dict[str, Any]) -> list[str]:
    """Every reason a phpunit or mutants atom's spec cannot be graded; [] for other routes."""
    grader_type = atom.get("grader_type")
    if grader_type not in GRADER_TYPES:
        return []
    run_spec = atom.get("run_spec")
    if not isinstance(run_spec, dict):
        return [f"a {grader_type} atom needs a run_spec"]
    allowed = PHPUNIT_KEYS if grader_type == PHPUNIT else MUTANT_KEYS
    stray = sorted(set(run_spec) - allowed)
    problems = [f"a {grader_type} run_spec holds only {sorted(allowed)}, not {stray}"] if stray else []
    problems += _reserved_files(run_spec)
    if grader_type == PHPUNIT:
        return problems + _test_names(run_spec.get("tests"))
    return problems + _mutant_problems(run_spec)
