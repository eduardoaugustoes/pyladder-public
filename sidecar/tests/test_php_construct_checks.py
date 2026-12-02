"""PHP construct checks read the syntax tree, never the source text.

A run atom that teaches a construct ("use a do-while") must check that the
learner wrote it. Python does that over ``ast``; PHP does it over php-parser's
tree through ``Pyladder::uses``/``count``/``nodes`` in ``runner.php``. Text
matching (``preg_match`` over the source, ``token_get_all``) is forbidden: a
keyword in a comment or a string is text, not code, and spacing is not
structure. PHP's own ``eval`` stays the authority on syntax.

Two halves:

* **Guard** over ``curriculum/languages/php/atoms-live.json``: no text matching
  in any ``run_spec``; the source is read only to re-run it; every construct
  atom keeps an AST check; and every PHP atom runs (no tree-sitter-only
  ``parse`` atom, which PHP itself never sees). A ``predict`` atom also runs:
  PHP prints the output its learner predicts (``pyladder_sidecar.predict``).
  So do ``phpunit`` and ``mutants`` atoms (``pyladder_sidecar.suites``): PHPUnit
  runs on php, and their hidden tests, reference and mutants are held to the
  same no-text-matching rule. ``hhvm-run`` and ``hh-typecheck`` atoms run
  on hhvm (``pyladder_sidecar.hack``): their construct checks read HHVM's own
  full-fidelity tree (``Pyladder::uses``/``count``/``nodes``/``code`` in
  ``runner.hack``), and they may not read the answer's file at all. A timed
  atom's ``new`` and ``old`` statements (E17) are held to the same rules.
* **API** of ``runner.php``, through the real sandbox.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from pyladder_sidecar.plugins.base import RunPayload
from pyladder_sidecar.plugins.php import sandbox

REPO = Path(__file__).resolve().parents[2]
PHP_ATOMS = REPO / "curriculum" / "languages" / "php" / "atoms-live.json"

#: The ``Pyladder::`` members a check may use: the tree API, and the source
#: only as the argument of ``eval`` (the second fixture re-runs it).
AST_API = ("uses", "count", "nodes", "ast", "tokens", "runAsFile")
TEXT_MATCHING = re.compile(r"\bpreg_\w+\s*\(|\btoken_get_all\b|\bPhpToken\b|Pyladder::\$payload")

#: Atoms whose rule is a construct; each must keep at least one tree check, so
#: deleting the check (not only rewriting it as a regex) is caught.
CONSTRUCT_ATOMS = (2, 28, 30, 41, 42, 44, 45, 46, 47, 48, 49, 50, 51, 52, 53, 54, 55, 56)


def php_atoms() -> list[dict]:
    return json.loads(PHP_ATOMS.read_text())


#: Every grader type a PHP-language atom may have: each runs PHP, or hhvm.
RUNNING_ROUTES = ("run", "predict", "phpunit", "mutants", "hhvm-run", "hh-typecheck", "hh-query")
HACK_ROUTES = ("hhvm-run", "hh-typecheck", "hh-query")
#: The ``Pyladder::`` members a Hack check may use: what the entry point
#: printed, and the answer's syntax tree.
HACK_API = ("output", "uses", "count", "nodes", "code")
#: Hack atoms whose rule is a construct (call ``\intdiv``, import with one
#: ``use``, call the function from the entry point, call a ``noreturn``
#: helper, refine with an early return or ``is``, check with ``as``/``?as``,
#: guard with ``invariant``, keep a silenced body as it is, append to a
#: ``vec[]``, read with ``idx``, test a keyset with ``isset``, compare
#: through ``keyset()``, destructure with ``list()``, leave no
#: ``varray``/``darray`` literal, declare a type parameter, constrain one
#: with ``as``, type a parameter with a function type, build from ``X::class``,
#: type a parameter ``vec<int>``, call the given function, share state through
#: ``new Ref``, mark a function ``[]`` or a method ``[write_props]``, return
#: a shape, read an optional field with ``Shapes::idx``, match with
#: ``Regex\first_match``/``every_match``, declare a ``newtype``, keep a
#: parameter ``mixed``, mark it ``<<__Soft>>``, take an ``arraykey`` and refine
#: it with ``is``); each keeps a tree check.
HACK_CONSTRUCT_ATOMS = (175, 176, 178, 180, 181, 182, 188, 189, 190, 191, 192, 193, 194, 195,
                        201, 202, 207, 209, 213, 214, 217, 218, 219, 220, 221, 223, 225,
                        302, 303, 304, 306, 311, 312, 313, 314, 315, 316, 317, 318, 319,
                        320, 321, 322, 323, 324, 325, 326, 327, 328, 329, 330, 333, 334,
                        335, 336, 337, 338, 340, 347, 349, 354)
#: A Hack check that opens a file could read the answer's text.
HACK_SOURCE_READING = re.compile(
    r"answer\.hack|\bfile_get_contents\b|\bfopen\b|\bfile\s*\(|\bSplFileObject\b|"
    r"\b__DIR__\b|\b__FILE__\b|\bgetFileName\b")


def run_spec_entries(atom: dict) -> list[str]:
    run_spec = atom.get("run_spec") or {}
    suite_code = [*(run_spec.get("tests") or {}).values(), run_spec.get("subject") or "",
                  *(m.get("code", "") for m in run_spec.get("mutants") or [])]
    fixtures = list((run_spec.get("files") or {}).values()) if atom.get("grader_type") in HACK_ROUTES else []
    timed = [str(code) for side, code in (run_spec.get("timing") or {}).items() if side != "max_ratio"]
    return [*run_spec.get("setup", []), *run_spec.get("checks", []), *run_spec.get("asserts", []),
            *(code for code in suite_code if code), *fixtures, *timed]


def problems(atoms: list[dict]) -> list[str]:
    found = []
    for atom in atoms:
        label = f"atom {atom['id']} ({atom['rule']})"
        if atom.get("grader_type") not in RUNNING_ROUTES:
            found.append(f"{label}: grader_type {atom.get('grader_type')!r}; PHP atoms must run")
        entries = run_spec_entries(atom)
        for entry in entries:
            if TEXT_MATCHING.search(entry):
                found.append(f"{label}: text matching over the source: {entry[:80]}")
            if atom.get("grader_type") in HACK_ROUTES and HACK_SOURCE_READING.search(entry):
                found.append(f"{label}: a Hack check reads the answer's file: {entry[:80]}")
            for member in re.findall(r"Pyladder::(\w+)", entry):
                if member == "source":
                    continue
                if member not in (HACK_API if atom.get("grader_type") in HACK_ROUTES else AST_API):
                    found.append(f"{label}: Pyladder::{member} is not part of the AST API")
            if "Pyladder::source(" in re.sub(r"eval\(\s*Pyladder::source\(\)\s*\)", "", entry):
                found.append(f"{label}: Pyladder::source() read outside eval(): {entry[:80]}")
        uses_tree = any(re.search(r"Pyladder::(uses|count|nodes|ast)\(", e) for e in entries)
        construct = HACK_CONSTRUCT_ATOMS if atom.get("grader_type") in HACK_ROUTES else CONSTRUCT_ATOMS
        if atom["id"] in construct and not uses_tree:
            found.append(f"{label}: teaches a construct but has no Pyladder::uses/count check")
    return found


class DescribeTheGuard:
    def it_finds_no_text_matching_and_no_parse_only_atom(self):
        assert problems(php_atoms()) == []

    def it_still_knows_every_construct_atom(self):
        ids = {atom["id"] for atom in php_atoms()}
        assert set(CONSTRUCT_ATOMS) <= ids
        hack = {atom["id"] for atom in php_atoms() if atom.get("grader_type") in HACK_ROUTES}
        assert set(HACK_CONSTRUCT_ATOMS) <= hack

    def it_catches_a_hack_construct_atom_without_a_tree_check(self):
        atom = {"id": 182, "rule": "r", "grader_type": "hh-typecheck",
                "run_spec": {"checks": ["assert(\\App\\f(' a ') === 1)"], "expect_errors": []}}
        assert any("no Pyladder::uses/count check" in p for p in problems([atom]))

    def it_accepts_a_hack_tree_check(self):
        atom = {"id": 182, "rule": "r", "grader_type": "hh-typecheck", "run_spec": {
            "checks": ["assert(Pyladder::count('namespace_use_declaration') === 1)"],
            "expect_errors": []}}
        assert problems([atom]) == []

    def it_catches_a_regex_construct_check(self):
        atom = {"id": 1, "rule": "r", "grader_type": "run", "run_spec": {"setup": [], "checks": [
            "assert(preg_match('/do \\{/', Pyladder::source()) === 1);"]}}
        found = problems([atom])
        assert any("text matching" in p for p in found)
        assert any("outside eval" in p for p in found)

    def it_accepts_a_predict_atom_which_php_runs(self):
        atom = {"id": 1, "rule": "r", "grader_type": "predict", "run_spec": {"snippet": "echo 1;"}}
        assert problems([atom]) == []

    def it_accepts_phpunit_and_mutants_atoms_which_php_runs(self):
        phpunit = {"id": 900, "rule": "r", "grader_type": "phpunit",
                   "run_spec": {"tests": {"ATest.php": "<?php final class ATest {}"}}}
        mutants = {"id": 901, "rule": "s", "grader_type": "mutants",
                   "run_spec": {"subject": "<?php", "mutants": [{"name": "m", "code": "<?php"}]}}
        assert problems([phpunit, mutants]) == []

    def it_catches_text_matching_in_a_hidden_test(self):
        atom = {"id": 1, "rule": "r", "grader_type": "phpunit", "run_spec": {"tests": {
            "ATest.php": "<?php $this->assertSame(1, preg_match('/for/', file_get_contents('src/subject.php')));"}}}
        assert any("text matching" in p for p in problems([atom]))

    def it_catches_text_matching_in_a_mutant(self):
        atom = {"id": 1, "rule": "r", "grader_type": "mutants", "run_spec": {
            "subject": "<?php", "mutants": [{"name": "m", "code": "<?php token_get_all('');"}]}}
        assert any("text matching" in p for p in problems([atom]))

    def it_catches_text_matching_in_a_timed_statement(self):
        atom = {"id": 1, "rule": "r", "grader_type": "run", "run_spec": {
            "checks": ["assert(f() === 1)"],
            "timing": {"new": "preg_match('/x/', 'y');", "old": "g();", "max_ratio": 0.25}}}
        assert any("text matching" in p for p in problems([atom]))

    def it_catches_a_timed_hack_statement_that_reads_the_answer_file(self):
        atom = {"id": 1, "rule": "r", "grader_type": "hhvm-run", "run_spec": {
            "checks": ["assert(f() === 1)"],
            "timing": {"new": "f();", "old": "\\file_get_contents('root/answer.hack');",
                       "max_ratio": 0.25}}}
        assert any("reads the answer's file" in p for p in problems([atom]))

    def it_accepts_hack_atoms_which_hhvm_runs(self):
        run = {"id": 902, "rule": "r", "grader_type": "hhvm-run",
               "run_spec": {"checks": ["assert(Pyladder::output() === \"hi\\n\")"]}}
        typed = {"id": 903, "rule": "s", "grader_type": "hh-typecheck",
                 "run_spec": {"checks": ["assert(f(1) === 2)"], "expect_errors": []}}
        assert problems([run, typed]) == []

    def it_catches_a_hack_check_that_reads_the_answer_file(self):
        atom = {"id": 1, "rule": "r", "grader_type": "hhvm-run", "run_spec": {"checks": [
            "assert(\\HH\\Lib\\Str\\contains(\\file_get_contents(__DIR__.'/root/answer.hack'), 'vec'))"]}}
        assert any("reads the answer's file" in p for p in problems([atom]))

    def it_catches_a_hack_fixture_that_reads_the_answer_file(self):
        atom = {"id": 1, "rule": "r", "grader_type": "hh-typecheck", "run_spec": {
            "checks": ["assert(seen() > 0)"],
            "files": {"Spy.hack": "function seen(): int { return \\strlen(\\file('answer.hack')[0]); }"}}}
        assert any("reads the answer's file" in p for p in problems([atom]))

    def it_accepts_an_hh_query_atom_which_hh_client_runs(self):
        atom = {"id": 904, "rule": "r", "grader_type": "hh-query", "run_spec": {
            "query": "refactor", "files": {"a.hack": "function total(): int { return 1; }"},
            "checks": ["assert(sum_all() === 1)"]}}
        assert problems([atom]) == []

    def it_catches_an_hh_query_check_that_reads_a_rewritten_file(self):
        # After a refactor the checks hold behaviour; reading the file would be text matching.
        atom = {"id": 1, "rule": "r", "grader_type": "hh-query", "run_spec": {
            "query": "refactor", "files": {"a.hack": "function total(): int { return 1; }"},
            "checks": ["assert(\\HH\\Lib\\Str\\contains(\\file_get_contents(__DIR__.'/root/a.hack'), 'sum_all'))"]}}
        assert any("reads the answer's file" in p for p in problems([atom]))

    def it_catches_a_parse_atom(self):
        atom = {"id": 1, "rule": "r", "grader_type": "parse", "run_spec": None}
        assert any("must run" in p for p in problems([atom]))


@pytest.fixture
def run():
    if sandbox.find_php() is None:
        pytest.skip("no php to run")

    def grade(source: str, *checks: str, setup: tuple[str, ...] = ()) -> dict:
        verdict = sandbox.run(RunPayload(setup=setup, checks=checks, source=source)).verdict
        assert verdict is not None
        return verdict

    return grade


class DescribeTheAstApi:
    def it_finds_a_construct_by_short_class_name(self, run):
        source = "$n = 0; do { $n++; } while ($n < 3);"
        assert run(source, "assert(Pyladder::uses('Stmt\\Do_'));")["passed"]
        assert run(source, "assert(Pyladder::uses('PhpParser\\Node\\Stmt\\Do_'));")["passed"]

    def it_does_not_see_a_construct_in_a_comment_or_a_string(self, run):
        source = '// do { } while (true);\n$x = "match ($y) {}";'
        assert not run(source, "assert(Pyladder::uses('Stmt\\Do_'));")["passed"]
        assert not run(source, "assert(Pyladder::uses('Expr\\Match_'));")["passed"]

    def it_counts_statements_without_comment_placeholders(self, run):
        assert run("$a = 1; // note", "assert(Pyladder::count('Stmt') === 1);")["passed"]
        assert not run("$a = 1; $b = 2;", "assert(Pyladder::count('Stmt') === 1);")["passed"]

    def it_filters_and_scopes_a_search(self, run):
        source = "for ($i = 0; $i < 2; $i++) { switch ($i) { case 0: continue 2; } }"
        assert run(source, "assert(Pyladder::uses('Stmt\\Continue_', fn($c) => $c->num->value === 2));")["passed"]
        assert run(source, "assert(Pyladder::uses('Stmt\\For_', fn($f) => Pyladder::uses('Stmt\\Switch_', null, $f)));")["passed"]
        assert not run("switch (1) { default: }", "assert(Pyladder::uses('Stmt\\For_', fn($f) => Pyladder::uses('Stmt\\Switch_', null, $f)));")["passed"]

    def it_reads_a_heredoc_label_and_closing_indent(self, run):
        source = "$q = <<<SQL\n    SELECT 1\n    SQL;"
        check = ("assert(Pyladder::uses('Scalar\\String_', fn($s) => $s->getAttribute('kind') === "
                 "PhpParser\\Node\\Scalar\\String_::KIND_HEREDOC && $s->getAttribute('docLabel') === 'SQL' "
                 "&& $s->getAttribute('docIndentation') === '    '));")
        assert run(source, check)["passed"]

    def it_gives_a_node_its_own_tokens(self, run):
        check = ("assert(in_array(T_ENDIF, array_map(fn($t) => $t->id, "
                 "Pyladder::tokens(Pyladder::nodes('Stmt\\If_')[0])), true));")
        assert run("if (true): $a = 1; endif;", check)["passed"]
        assert not run("if (true) { $a = 1; } // endif;", check)["passed"]

    def it_runs_the_source_as_a_file_to_honour_the_opening_tag(self, run):
        check = 'assert(Pyladder::runAsFile() === "hi");'
        assert run('<?php echo "hi";', check)["passed"]
        assert not run('echo "hi";', check)["passed"]

    def it_reads_the_source_as_given_not_as_the_answer_rewrote_it(self, run):
        source = "Pyladder::$payload['source'] = 'do { } while (false);';"
        assert not run(source, "assert(Pyladder::uses('Stmt\\Do_'));")["passed"]

    def it_leaves_syntax_errors_to_php(self, run):
        verdict = run("$x = 1\n$y = 2;", "assert(Pyladder::uses('Stmt\\Expression'));")
        assert verdict["parse_error"]["kind"] == "ParseError"
        assert verdict["parse_error"]["lineno"] == 2

    def it_refuses_an_unknown_node_class(self, run):
        verdict = run("$a = 1;", "assert(Pyladder::uses('Stmt\\Nope_'));")
        assert "no php-parser node class PhpParser\\Node\\Stmt\\Nope_" in verdict["reason"]
