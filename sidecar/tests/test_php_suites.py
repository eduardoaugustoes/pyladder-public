"""Engine items E4 (``phpunit``) and E5 (``mutants``): grading through PHPUnit.

``phpunit`` grades the learner's code with hidden PHPUnit tests::

    "run_spec": {"tests": {"PriceTest.php": "<?php ... class PriceTest extends TestCase ..."}}

``mutants`` grades a test the learner writes. It must pass on the atom's
reference code, with at least one PHPUnit assertion (``--fail-on-risky``, so a
bare ``assert()``, the Python habit, fails), and fail on every hidden mutant::

    "run_spec": {"subject": "<?php function add...", "test_class": "AddTest",
                 "mutants": [{"name": "adds one too many", "code": "<?php ..."}]}

Both run the vendored PHPUnit phar under the grader's ``php -n`` flags and
grade from its JUnit XML, never from its text.
"""

from __future__ import annotations

import hashlib
from pathlib import Path

import pytest

from pyladder_sidecar import plugins, suites
from pyladder_sidecar.exercise_db import Atom
from pyladder_sidecar.grader import Grader, GradeRequest
from pyladder_sidecar.plugins.base import SuiteRun
from pyladder_sidecar.plugins.php import sandbox

ADD = "<?php\nfunction add(int $a, int $b): int { return $a + $b; }\n"

HIDDEN = {"AddTest.php": (
    "<?php\nuse PHPUnit\\Framework\\TestCase;\n"
    "final class AddTest extends TestCase {\n"
    "    public function testAddsTwoNumbers(): void { $this->assertSame({value}, add(2, {value} - 2)); }\n"
    "    public function testAddsNegatives(): void { $this->assertSame(-3, add(-1, -2)); }\n"
    "}\n"
)}

PHPUNIT_SPEC = {"tests": HIDDEN}

MUTANTS_SPEC = {
    "subject": "<?php\nfunction clip(int $n, int $low, int $high): int { return max($low, min($high, $n)); }\n",
    "test_class": "{name}",
    "mutants": [
        {"name": "ignores the upper bound",
         "code": "<?php\nfunction clip(int $n, int $low, int $high): int { return max($low, $n); }\n"},
        {"name": "ignores the lower bound",
         "code": "<?php\nfunction clip(int $n, int $low, int $high): int { return min($high, $n); }\n"},
    ],
}


def learner_test(*bodies: str, name: str = "ClipTest") -> str:
    methods = "\n".join(
        f"    public function test{i}(): void {{ {body} }}" for i, body in enumerate(bodies)
    )
    return (f"<?php\nuse PHPUnit\\Framework\\TestCase;\n\nfinal class {name} extends TestCase\n"
            f"{{\n{methods}\n}}\n")


STRONG = learner_test("$this->assertSame(5, clip(5, 0, 10));",
                      "$this->assertSame(10, clip(99, 0, 10));",
                      "$this->assertSame(0, clip(-4, 0, 10));")
WEAK = learner_test("$this->assertSame(5, clip(5, 0, 10));",
                    "$this->assertSame(0, clip(-4, 0, 10));")
BARE_ASSERT = learner_test("assert(clip(5, 0, 10) === 5);",
                           "assert(clip(99, 0, 10) === 10);",
                           "assert(clip(-4, 0, 10) === 0);")


def atom(grader_type: str, run_spec: dict) -> Atom:
    return Atom(
        id=1, rule="r", grader_type=grader_type, name_pool=["ClipTest"], value_pool=[7],
        difficulty=3, ladder_order=1, prerequisites=[], ast_matcher_spec={},
        prompt_template="p", run_spec=run_spec,
    )


@pytest.fixture
def grade():
    if sandbox.find_php() is None:
        pytest.skip("no php to run")
    grader = Grader(plugins.get("php"))

    def run(grader_type: str, run_spec: dict, source: str, value: int = 7):
        bindings = {"name": "ClipTest", "value": value}
        return grader.grade(GradeRequest(atom=atom(grader_type, run_spec), source=source,
                                         bindings=bindings))

    return run


class DescribeTheVendoredPhar:
    def it_is_the_release_the_vendor_readme_pins(self):
        readme = (sandbox.PHPUNIT_PHAR.parent.parent / "README.md").read_text()
        digest = hashlib.sha256(sandbox.PHPUNIT_PHAR.read_bytes()).hexdigest()
        assert sandbox.PHPUNIT_PHAR.name == "phpunit-13.4.8.phar"
        assert digest in readme

    def it_ships_its_licence(self):
        assert (sandbox.PHPUNIT_PHAR.parent / "LICENSE").read_text().startswith("BSD 3-Clause")


class DescribeTheSuiteSandbox:
    @pytest.fixture(autouse=True)
    def needs_php(self):
        if sandbox.find_php() is None:
            pytest.skip("no php to run")

    def it_reports_each_case_from_the_junit_xml(self):
        verdict = sandbox.run_suite(SuiteRun(
            files=(("src/subject.php", ADD), ("tests/AddTest.php", HIDDEN["AddTest.php"].replace("{value}", "7"))),
            bootstrap="src/subject.php", tests=("tests/AddTest.php",),
        ))
        assert verdict.exit_code == 0
        assert verdict.cases is not None
        assert [(c.name, c.status, c.assertions) for c in verdict.cases] == [
            ("AddTest::testAddsTwoNumbers", "passed", 1), ("AddTest::testAddsNegatives", "passed", 1)]
        assert verdict.green

    def it_keeps_a_failure_message_without_the_run_folder(self):
        verdict = sandbox.run_suite(SuiteRun(
            files=(("src/subject.php", ADD.replace("$a + $b", "$a - $b")),
                   ("tests/AddTest.php", HIDDEN["AddTest.php"].replace("{value}", "7"))),
            bootstrap="src/subject.php", tests=("tests/AddTest.php",),
        ))
        assert not verdict.green
        failed = [c for c in verdict.cases or () if c.status == "failed"]
        assert failed and "Failed asserting that" in failed[0].message
        assert "pyladder-php-" not in failed[0].message

    def it_fails_on_risky_only_when_asked(self):
        files = (("src/subject.php", MUTANTS_SPEC["subject"]), ("tests/ClipTest.php", BARE_ASSERT))
        lenient = sandbox.run_suite(SuiteRun(files=files, bootstrap="src/subject.php",
                                             tests=("tests/ClipTest.php",)))
        strict = sandbox.run_suite(SuiteRun(files=files, bootstrap="src/subject.php",
                                            tests=("tests/ClipTest.php",), fail_on_risky=True))
        assert lenient.exit_code == 0
        assert strict.exit_code == 1
        assert [c.assertions for c in strict.cases or ()] == [0, 0, 0]

    def it_has_no_cases_when_phpunit_never_ran_the_tests(self):
        verdict = sandbox.run_suite(SuiteRun(
            files=(("src/subject.php", "<?php function add( {"),
                   ("tests/AddTest.php", HIDDEN["AddTest.php"])),
            bootstrap="src/subject.php", tests=("tests/AddTest.php",),
        ))
        assert not verdict.green
        assert not verdict.cases
        assert "ParseError" in verdict.output

    def it_refuses_a_file_outside_the_run_folder(self):
        verdict = sandbox.run_suite(SuiteRun(files=(("../x.php", ADD),), bootstrap="../x.php",
                                             tests=()))
        assert verdict.refused == "../x.php"
        assert not verdict.green


class DescribeThePhpunitRoute:
    def it_passes_code_the_hidden_tests_accept(self, grade):
        result = grade("phpunit", PHPUNIT_SPEC, ADD)
        assert result.passed, result.reason

    def it_fills_bindings_in_the_hidden_tests(self, grade):
        assert grade("phpunit", PHPUNIT_SPEC, ADD, value=11).passed

    def it_names_the_failing_test_and_its_message(self, grade):
        result = grade("phpunit", PHPUNIT_SPEC, "<?php\nfunction add(int $a, int $b): int { return abs($a) + abs($b); }\n")
        assert not result.passed
        assert result.reason.startswith("AddTest::testAddsNegatives: ")
        assert "Failed asserting that 3 is identical to -3" in result.reason

    def it_reports_an_error_in_a_test(self, grade):
        result = grade("phpunit", PHPUNIT_SPEC, "<?php\nfunction add(array $a, int $b): int { return 0; }\n")
        assert not result.passed
        assert "TypeError" in result.reason

    def it_reports_a_syntax_error_in_the_answer(self, grade):
        result = grade("phpunit", PHPUNIT_SPEC, "<?php\nfunction add(int $a, int $b): int { return $a + $b }\n")
        assert not result.passed
        assert result.reason.startswith("PHPUnit did not run the tests: Parse error: ")
        assert "in src/subject.php on line 2" in result.reason

    def it_accepts_an_answer_without_an_opening_tag(self, grade):
        assert grade("phpunit", PHPUNIT_SPEC, "function add(int $a, int $b): int { return $a + $b; }").passed

    def it_fails_an_answer_that_exits_before_the_tests(self, grade):
        result = grade("phpunit", PHPUNIT_SPEC, ADD + "exit(0);\n")
        assert not result.passed

    def it_has_no_route_in_a_language_without_one(self):
        result = Grader(plugins.get("python")).grade(GradeRequest(
            atom=atom("phpunit", PHPUNIT_SPEC), source="def add(a, b): return a + b"))
        assert not result.passed
        assert "no test-suite route" in result.reason


class DescribeTheMutantRoute:
    def it_passes_a_test_that_kills_every_mutant(self, grade):
        result = grade("mutants", MUTANTS_SPEC, STRONG)
        assert result.passed, result.reason

    def it_names_the_surviving_mutant_without_its_code(self, grade):
        result = grade("mutants", MUTANTS_SPEC, WEAK)
        assert not result.passed
        assert "ignores the upper bound" in result.reason
        assert "ignores the lower bound" not in result.reason
        assert "max($low, $n)" not in result.reason

    def it_fails_a_bare_assert_test_the_python_habit(self, grade):
        # Under php -n a bare assert() throws on every mutant, so "reference
        # green, mutants red" alone would pass it (critique-pedagogy M4).
        result = grade("mutants", MUTANTS_SPEC, BARE_ASSERT)
        assert not result.passed
        assert "performed no assertions" in result.reason
        assert "ClipTest::test0" in result.reason

    def it_fails_a_test_that_fails_on_the_correct_code(self, grade):
        wrong = learner_test("$this->assertSame(6, clip(5, 0, 10));",
                             "$this->assertSame(10, clip(99, 0, 10));",
                             "$this->assertSame(0, clip(-4, 0, 10));")
        result = grade("mutants", MUTANTS_SPEC, wrong)
        assert not result.passed
        assert result.reason.startswith("your tests fail on the correct code: ClipTest::test0")

    def it_fails_a_test_class_named_other_than_asked(self, grade):
        result = grade("mutants", MUTANTS_SPEC, STRONG.replace("ClipTest", "MyTest"))
        assert not result.passed
        assert "Class ClipTest cannot be found" in result.reason

    def it_fails_a_test_with_a_syntax_error(self, grade):
        result = grade("mutants", MUTANTS_SPEC, STRONG.replace("clip(5, 0, 10));", "clip(5, 0, 10))"))
        assert not result.passed
        assert result.reason.startswith("PHPUnit did not run your tests: ")
        assert "syntax error" in result.reason

    def it_holds_the_answer_to_its_construct_checks_before_any_suite(self, grade):
        uses_assert_same = (
            "assert(Pyladder::uses('Expr\\\\MethodCall', fn($c) => $c->name instanceof "
            "PhpParser\\Node\\Identifier && $c->name->toString() === 'assertSame'));")
        spec = {**MUTANTS_SPEC, "checks": [uses_assert_same]}
        loose = STRONG.replace("assertSame", "assertEquals")
        assert grade("mutants", MUTANTS_SPEC, loose).passed
        result = grade("mutants", spec, loose)
        assert not result.passed
        assert "assertSame" in result.reason
        assert grade("mutants", spec, STRONG).passed

    def it_fails_a_python_test_function(self, grade):
        result = grade("mutants", MUTANTS_SPEC, "def test_clip():\n    assert clip(5, 0, 10) == 5\n")
        assert not result.passed


class DescribeTheSpecGate:
    def it_accepts_well_formed_specs(self):
        assert suites.spec_problems({"grader_type": "phpunit", "run_spec": PHPUNIT_SPEC}) == []
        assert suites.spec_problems({"grader_type": "mutants", "run_spec": MUTANTS_SPEC}) == []

    def it_ignores_other_routes(self):
        assert suites.spec_problems({"grader_type": "run", "run_spec": {}}) == []

    @pytest.mark.parametrize(("grader_type", "run_spec", "problem"), [
        ("phpunit", {}, "needs run_spec.tests"),
        ("phpunit", {"tests": {"add-test.php": "<?php"}}, "must be a class name"),
        ("phpunit", {"tests": {"tests/AddTest.php": "<?php"}}, "must be a class name"),
        ("phpunit", {"tests": HIDDEN, "checks": []}, "not ['checks']"),
        ("phpunit", {"tests": HIDDEN, "files": {"src/subject.php": "x"}}, "reserved"),
        ("mutants", {**MUTANTS_SPEC, "mutants": MUTANTS_SPEC["mutants"][:1]}, "2 to 5 mutants"),
        ("mutants", {**MUTANTS_SPEC, "mutants": MUTANTS_SPEC["mutants"] * 3}, "2 to 5 mutants"),
        ("mutants", {**MUTANTS_SPEC, "mutants": [MUTANTS_SPEC["mutants"][0]] * 2}, "repeat"),
        ("mutants", {**MUTANTS_SPEC, "mutants": [
            MUTANTS_SPEC["mutants"][0], {"name": "same", "code": MUTANTS_SPEC["subject"]}]},
         "is the subject"),
        ("mutants", {**MUTANTS_SPEC, "mutants": [MUTANTS_SPEC["mutants"][0], {"name": "x"}]},
         "name and code"),
        ("mutants", {**MUTANTS_SPEC, "test_class": "Clip Test"}, "must be a class name"),
        ("mutants", {k: v for k, v in MUTANTS_SPEC.items() if k != "subject"}, "needs run_spec.subject"),
        ("mutants", {**MUTANTS_SPEC, "files": {"tests/Other.php": "x"}}, "reserved"),
    ])
    def it_names_what_is_wrong(self, grader_type, run_spec, problem):
        found = suites.spec_problems({"grader_type": grader_type, "run_spec": run_spec})
        assert any(problem in p for p in found), found


def test_the_phar_sits_inside_the_plugin_folder():
    assert sandbox.PHPUNIT_PHAR.is_relative_to(Path(sandbox.__file__).parent)


class DescribeAtomctl:
    def it_gates_a_real_mutants_atom_with_php(self, grade, monkeypatch):
        import importlib.util

        path = Path(__file__).resolve().parents[1] / "tools" / "atomctl.py"
        spec = importlib.util.spec_from_file_location("atomctl_suites_real", path)
        assert spec is not None and spec.loader is not None
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        monkeypatch.setattr(module, "PLUGIN", "php")
        record = {"rule": "phpunit-kills-mutants", "grader_type": "mutants", "name_pool": ["ClipTest"],
                  "value_pool": [7], "prompt_template": "Write {name}.", "run_spec": MUTANTS_SPEC}
        assert module.gate(record, STRONG, BARE_ASSERT) == (True, [])
        passed, notes = module.gate(record, WEAK, STRONG)
        assert not passed and len(notes) == 2
