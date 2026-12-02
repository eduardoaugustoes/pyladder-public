"""Engine items E7 (``hhvm-run``) and E8 (``hh-typecheck``): grading Hack with HHVM.

Every Hack grade runs in one warm container of ``hhvm/hhvm:nightly`` pinned
by digest (HHVM 6.33.0-dev), one ``docker exec`` per answer::

    "run_spec": {"setup": [...], "checks": ["assert(total(vec[1, 2]) === 3)"],
                 "files": {...}, "hhvm_flags": {...}}                  # hhvm-run
    "run_spec": {..., "hhconfig": "...", "expect_errors": [4110]}      # hh-typecheck

The facts these tests lean on were run on 6.33 first: a ``.hack`` file with
top-level code or ``<?php`` is a fatal error naming its line; ``'5' + 3``
throws ``InvalidOperationException``; ``Eval.CoeffectEnforcementLevels.pure=2``
turns an impure call from a ``[]`` function into ``CoeffectViolationException``;
``allowed_fixme_codes_strict`` in the root's ``.hhconfig`` decides whether an
``HH_FIXME[4110]`` silences 4110.

The parser and spec cases need no Docker. The rest skip without a Docker that
has the pinned image.
"""

from __future__ import annotations

import subprocess
from typing import ClassVar

import pytest

from pyladder_sidecar import answer_gate, hack, plugins
from pyladder_sidecar.exercise_db import Atom
from pyladder_sidecar.grader import Grader, GradeRequest
from pyladder_sidecar.plugins.base import HackRun, RunPayload
from pyladder_sidecar.plugins.hack import sandbox, typecheck

HELLO = '<<__EntryPoint>>\nfunction main(): void {\n  echo "hello\\n";\n}\n'
SAYS_HELLO = 'assert(Pyladder::output() === "hello\\n")'

WRONG_RETURN = "function label(int $n): string {\n  return $n;\n}\n"
RIGHT_RETURN = "function label(int $n): string {\n  return (string)$n;\n}\n"
LABEL_CHECKS = ['assert(label({value}) === "{value}")', 'assert(label(-1) === "-1")']

#: The text form, captured from ``hh_server --check`` on 6.33.
REPORT = """\
File "/tmp/pyladder.ab12/root/answer.hack", line 2, characters 10-11:
Invalid return type (Typing[4110])
  File "/tmp/pyladder.ab12/root/answer.hack", line 1, characters 21-26:
  Expected `string`
  File "/tmp/pyladder.ab12/root/answer.hack", line 1, characters 12-14:
  But got `int`

File "/tmp/pyladder.ab12/root/answer.hack", line 5, characters 3-5:
Unbound name: `foo` (a global function) (Naming[2049])

"""


def docker_ready() -> bool:
    docker = sandbox.find_docker()
    if docker is None:
        return False
    try:
        found = subprocess.run([docker, "image", "inspect", sandbox.IMAGE], capture_output=True,
                               timeout=30, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return False
    return found.returncode == 0


needs_hhvm = pytest.mark.skipif(not docker_ready(), reason="no docker with the pinned hhvm image")


def atom(grader_type: str, run_spec: dict) -> Atom:
    return Atom(
        id=1, rule="r", grader_type=grader_type, name_pool=["label"], value_pool=[7],
        difficulty=3, ladder_order=1, prerequisites=[], ast_matcher_spec={},
        prompt_template="p", run_spec=run_spec,
    )


def grade(grader_type: str, run_spec: dict, source: str, **request) -> object:
    return Grader(plugins.get("php")).grade(GradeRequest(
        atom=atom(grader_type, run_spec), source=source,
        bindings={"name": "label", "value": 7}, **request))


class DescribeTheTypecheckReport:
    def it_reads_each_error_with_its_phase_code_place_and_reasons(self):
        errors = typecheck.parse(REPORT)
        assert errors is not None
        assert [(e.phase, e.code, e.file, e.line, e.column) for e in errors] == [
            ("Typing", 4110, "answer.hack", 2, 10), ("Naming", 2049, "answer.hack", 5, 3)]
        assert errors[0].message == "Invalid return type"
        assert errors[0].reasons == (("answer.hack", 1, 21, "Expected `string`"),
                                     ("answer.hack", 1, 12, "But got `int`"))
        assert errors[1].message == "Unbound name: `foo` (a global function)"

    def it_reads_a_clean_root_as_no_errors(self):
        assert typecheck.parse("No errors!\n") == ()

    def it_refuses_a_report_it_cannot_read(self):
        assert typecheck.parse("hh_server: out of memory\n") is None
        assert typecheck.parse("") is None

    def it_renders_an_error_the_way_hh_client_lays_it_out(self):
        errors = typecheck.parse(REPORT)
        assert errors is not None
        assert typecheck.render(errors[0]) == (
            "Typing[4110] Invalid return type\nanswer.hack:2:10\n"
            "-> Expected `string` (answer.hack:1:21)\n-> But got `int` (answer.hack:1:12)")


class DescribeTheSpecGate:
    def it_accepts_a_well_formed_spec(self):
        assert hack.spec_problems({"grader_type": "hhvm-run", "run_spec": {
            "setup": [], "checks": [SAYS_HELLO], "hhvm_flags": {
                "Eval.CoeffectEnforcementLevels.pure": "2"}}}) == []
        assert hack.spec_problems({"grader_type": "hh-typecheck", "run_spec": {
            "checks": LABEL_CHECKS, "hhconfig": "", "expect_errors": []}}) == []

    def it_says_nothing_about_other_routes(self):
        assert hack.spec_problems({"grader_type": "run", "run_spec": {"bogus": 1}}) == []

    def it_refuses_a_flag_that_is_not_allow_listed(self):
        problems = hack.spec_problems({"grader_type": "hhvm-run", "run_spec": {
            "checks": [SAYS_HELLO], "hhvm_flags": {"Eval.Jit": "1"}}})
        assert any("not allow-listed" in p for p in problems)
        problems = hack.spec_problems({"grader_type": "hhvm-run", "run_spec": {
            "checks": [SAYS_HELLO], "hhvm_flags": {"Eval.CoeffectEnforcementLevels.pure": "9"}}})
        assert any("takes" in p for p in problems)

    def it_refuses_a_typecheck_atom_an_empty_file_would_pass(self):
        problems = hack.spec_problems({"grader_type": "hh-typecheck", "run_spec": {"hhconfig": ""}})
        assert any("empty file type checks clean" in p for p in problems)

    def it_refuses_stray_keys_and_files_outside_the_root(self):
        problems = hack.spec_problems({"grader_type": "hhvm-run", "run_spec": {
            "checks": [SAYS_HELLO], "expect_errors": [], "files": {"../x.hack": "", "answer.hack": ""}}})
        assert any("holds only" in p for p in problems)
        assert sum("must be relative" in p for p in problems) == 2


class DescribeTheEngineFailures:
    def it_counts_a_missing_route_or_runtime_as_the_engine_not_the_answer(self):
        assert answer_gate.engine_failure("no Hack route for python")
        assert answer_gate.engine_failure("the Hack runtime is unavailable: no docker")

    def it_has_no_hack_route_for_python(self):
        result = Grader(plugins.get("python")).grade(GradeRequest(
            atom=atom("hhvm-run", {"checks": [SAYS_HELLO]}), source=HELLO, bindings={}))
        assert not result.passed
        assert result.reason == "no Hack route for python"

    def it_reports_a_missing_docker_as_the_runtime_being_unavailable(self, monkeypatch):
        monkeypatch.setattr(sandbox, "find_docker", lambda: None)
        result = grade("hhvm-run", {"checks": [SAYS_HELLO]}, HELLO)
        assert not result.passed
        assert result.reason.startswith("the Hack runtime is unavailable: no docker")

    def it_refuses_a_container_that_runs_another_image(self, monkeypatch):
        def fake(_docker, *args, **_kwargs):
            out = "true sha256:other" if args[0] == "inspect" else "sha256:pinned"
            return subprocess.CompletedProcess(args, 0, stdout=out, stderr="")

        monkeypatch.setattr(sandbox, "_docker", fake)
        with pytest.raises(sandbox.RuntimeUnavailable, match="not the pinned"):
            sandbox.ensure_container("docker")


@needs_hhvm
class DescribeHhvmRun:
    def it_passes_an_entry_point_whose_output_the_checks_expect(self):
        result = grade("hhvm-run", {"checks": [SAYS_HELLO]}, HELLO)
        assert result.passed, result.reason
        assert result.output == "hello\n"

    def it_names_the_check_that_failed(self):
        result = grade("hhvm-run", {"checks": ['assert(Pyladder::output() === "bye\\n")']}, HELLO)
        assert not result.passed
        assert result.reason == 'assertion failed: assert(Pyladder::output() === "bye\\n")'

    def it_reports_top_level_code_and_a_php_open_tag_with_their_line(self):
        top = grade("hhvm-run", {"checks": [SAYS_HELLO]}, 'echo "hello\\n";\n')
        assert top.parse_error is not None and top.parse_error.lineno == 1
        assert "Found top-level code" in top.reason
        php = grade("hhvm-run", {"checks": [SAYS_HELLO]}, "<?php\n" + HELLO)
        assert php.parse_error is not None and php.parse_error.msg == "Not a Hack file"

    def it_reports_a_syntax_error_on_its_line(self):
        source = '<<__EntryPoint>>\nfunction main(): void {\n  echo "x"\n}\n'
        result = grade("hhvm-run", {"checks": [SAYS_HELLO]}, source)
        assert result.parse_error is not None
        assert result.parse_error.lineno == 4
        assert result.reason == "syntax error (line 4): A semicolon `;` is expected here."

    def it_reports_what_the_entry_point_threw(self):
        source = '<<__EntryPoint>>\nfunction main(): void {\n  echo "5" + 3;\n}\n'
        result = grade("hhvm-run", {"checks": [SAYS_HELLO]}, source)
        assert result.reason == ("InvalidOperationException: Cannot perform mathematical "
                                 "operation on string and int")

    def it_runs_checks_with_setup_in_scope_and_bindings_filled(self):
        spec = {"setup": ["$n = {value};"], "checks": ["assert(twice($n) === 14)"]}
        assert grade("hhvm-run", spec, "function twice(int $n): int { return 2 * $n; }\n").passed
        assert not grade("hhvm-run", spec, "function twice(int $n): int { return $n + 2; }\n").passed

    def it_loads_fixture_files_before_the_answer(self):
        spec = {"files": {"Money.hack": "final class Money { public function __construct("
                          "public int $cents) {} }\n"},
                "checks": ["assert(cents(new Money(250)) === 250)"]}
        assert grade("hhvm-run", spec, "function cents(Money $m): int { return $m->cents; }\n").passed

    def it_applies_an_allow_listed_flag(self):
        source = ("function g(): int { return 1; }\nfunction f()[]: int { return g(); }\n"
                  "<<__EntryPoint>>\nfunction main(): void { echo f(); }\n")
        assert grade("hhvm-run", {"checks": ['assert(Pyladder::output() === "1")']}, source).passed
        enforced = grade("hhvm-run", {"checks": ['assert(Pyladder::output() === "1")'],
                                      "hhvm_flags": {"Eval.CoeffectEnforcementLevels.pure": "2"}},
                         source)
        assert enforced.reason.startswith("CoeffectViolationException: Call to g() requires")

    def it_kills_a_loop_on_the_containers_clock(self):
        source = "<<__EntryPoint>>\nfunction main(): void { while (true) {} }\n"
        result = grade("hhvm-run", {"checks": [SAYS_HELLO]}, source)
        assert result.reason == "execution timed out (possible infinite loop)"

    def it_reports_every_check_by_ordinal_alone_under_collect_all(self):
        spec = {"setup": ["$n = 2;"], "checks": ["assert($n === 2)", "assert($n === 3)"]}
        result = grade("hhvm-run", spec, HELLO, collect_all=True)
        assert [(r.ordinal, r.passed) for r in result.assert_results] == [(0, True), (1, False)]
        assert result.reason == ""

    def it_calls_a_check_that_does_not_compile_a_broken_atom(self):
        result = grade("hhvm-run", {"checks": ["assert(main( === "]}, HELLO)
        assert result.reason.startswith("the atom is broken: its setup or checks do not compile")
        assert answer_gate.engine_failure(result.reason)

    def it_reaps_the_typecheckers_workers(self):
        # Without a reaper at PID 1 each hh_server --check left zombies until
        # the PID limit refused every docker exec.
        assert "--init" in sandbox.CONTAINER_FLAGS

    def it_reuses_one_warm_container(self):
        grade("hhvm-run", {"checks": [SAYS_HELLO]}, HELLO)
        docker = sandbox.find_docker()
        assert docker is not None
        before = sandbox._docker(docker, "inspect", "-f", "{{.State.StartedAt}}", sandbox.CONTAINER)
        grade("hhvm-run", {"checks": [SAYS_HELLO]}, HELLO)
        after = sandbox._docker(docker, "inspect", "-f", "{{.State.StartedAt}}", sandbox.CONTAINER)
        assert before.returncode == 0 and before.stdout == after.stdout


@needs_hhvm
class DescribeHackTreeChecks:
    """Construct checks read HHVM's own parse of the answer, never its text."""

    CALLS_STRLEN = ("assert(Pyladder::uses('function_call_expression', "
                    "$c ==> Pyladder::code($c['function_call_receiver']) === '\\strlen'))")

    def it_finds_a_call_by_its_callee(self):
        source = "function size(string $s): int {\n  return \\strlen($s);\n}\n"
        result = grade("hhvm-run", {"checks": [self.CALLS_STRLEN]}, source)
        assert result.passed, result.reason

    def it_does_not_see_a_call_in_a_comment_or_a_string(self):
        source = ("// \\strlen($s)\nfunction size(string $s): int {\n"
                  "  return \\HH\\Lib\\Str\\length('\\strlen($s)');\n}\n")
        assert not grade("hhvm-run", {"checks": [self.CALLS_STRLEN]}, source).passed

    def it_counts_and_scopes_a_search(self):
        source = ("function f(): int { return 1; }\n\n<<__EntryPoint>>\n"
                  "function main(): void {\n  echo f(), \"\\n\";\n}\n")
        in_entry = ("assert(Pyladder::uses('function_call_expression', "
                    "$c ==> Pyladder::code($c['function_call_receiver']) === 'f', "
                    "Pyladder::nodes('function_declaration', "
                    "$d ==> Pyladder::code($d['function_attribute_spec']) === '<<__EntryPoint>>')))")
        checks = ["assert(Pyladder::count('function_declaration') === 2)", in_entry]
        assert grade("hhvm-run", {"checks": checks}, source).passed
        outside = source.replace("echo f(), ", "echo 1, ")
        assert not grade("hhvm-run", {"checks": [in_entry]}, outside).passed

    def it_keeps_the_tree_the_answer_was_parsed_from(self):
        source = ("<<__EntryPoint>>\nfunction main(): void {\n"
                  "  \\Pyladder::parse('function g(): int { return \\\\strlen(\\'\\'); }');\n}\n")
        assert not grade("hhvm-run", {"checks": [self.CALLS_STRLEN]}, source).passed


@needs_hhvm
class DescribeHackLiveChecks:
    """A fourth argument `true` sees only reachable code (review B19, class A)."""

    # Which g(n) calls a live search finds, as the output of one check.
    LIVE_CALLS = ("assert(\\implode(' ', \\array_map($n ==> Pyladder::code($n['function_call_argument_list']), "
                  "Pyladder::nodes('function_call_expression', "
                  "$c ==> Pyladder::code($c['function_call_receiver']) === 'g', null, true))) === '{live}')")

    def calls(self, body: str, live: str) -> bool:
        source = f"function g(int $n): int {{ return $n; }}\n\nfunction f(int $x): void {{\n{body}\n}}\n"
        return grade("hhvm-run", {"checks": [self.LIVE_CALLS.replace("{live}", live)]}, source).passed

    def it_skips_a_branch_under_a_constant_condition(self):
        body = ("  if (false) { g(1); } else if ($x) { g(2); } else { g(3); }\n"
                "  if ((true)) { g(4); } else { g(5); }\n  if (!true) { g(6); }\n"
                "  while (false) { g(7); }\n  for ($i = 0; false; $i++) { g(8); }\n"
                "  $y = true ? g(9) : g(10);\n  $z = false && g(11) > 0;\n  $w = true || g(12) > 0;")
        assert self.calls(body, "2 3 4 9")

    def it_skips_what_follows_a_statement_that_always_leaves(self):
        body = ("  if ($x) { return; } else { throw new \\Exception('x'); }\n  g(1);")
        assert self.calls(body, "")
        assert self.calls("  if ($x) { return; }\n  g(1);\n  return;\n  g(2);", "1")
        assert self.calls("  switch ($x) {\n    case 1:\n      g(1);\n      break;\n      g(2);\n"
                          "    default:\n      g(3);\n  }", "1 3")

    def it_sees_every_node_without_the_argument(self):
        source = "function g(int $n): int { return $n; }\n\nfunction f(): void {\n  if (false) { g(1); }\n}\n"
        check = "assert(Pyladder::uses('function_call_expression', null, null))"
        assert grade("hhvm-run", {"checks": [check]}, source).passed


@needs_hhvm
class DescribeHhTypecheck:
    SPEC: ClassVar[dict] = {"checks": LABEL_CHECKS}

    def it_passes_an_answer_the_typechecker_and_the_checks_accept(self):
        result = grade("hh-typecheck", self.SPEC, RIGHT_RETURN)
        assert result.passed, result.reason

    def it_fails_an_answer_that_runs_but_does_not_typecheck(self):
        # hhvm alone coerces nothing here; it is the typechecker that objects.
        result = grade("hh-typecheck", self.SPEC, WRONG_RETURN)
        assert not result.passed
        assert result.reason == (
            "hh_client reports 1 error; the first:\nTyping[4110] Invalid return type\n"
            "answer.hack:2:10\n-> Expected `string` (answer.hack:1:25)\n"
            "-> But got `int` (answer.hack:1:16)")

    def it_shows_a_naming_error_before_the_typing_error_it_causes(self):
        # hh_server prints Typing[4107] first; Naming[2049] is the one to fix.
        source = RIGHT_RETURN + "function shout(string $s): string { return strtoupperr($s); }\n"
        result = grade("hh-typecheck", self.SPEC, source)
        assert result.reason.startswith("hh_client reports 2 errors; the first:\nNaming[2049]")

    def it_holds_a_clean_answer_to_its_checks(self):
        result = grade("hh-typecheck", self.SPEC, 'function label(int $n): string { return "7"; }\n')
        assert result.reason == 'assertion failed: assert(label(-1) === "-1")'

    def it_reads_the_exercises_own_hhconfig(self):
        # vec<string> passed as vec<int>: 4110 for the typechecker, and
        # nothing at run time, since hhvm does not check generics.
        source = ("function label(int $n): string {\n  $names = vec[(string)$n];\n"
                  "  /* HH_FIXME[4110] trusted */\n  count_ints($names);\n  return $names[0];\n}\n"
                  "function count_ints(vec<int> $xs): int { return \\count($xs); }\n")
        refused = grade("hh-typecheck", self.SPEC, source)
        assert "You cannot use `HH_FIXME`" in refused.reason
        allowed = grade("hh-typecheck", {**self.SPEC, "hhconfig": "allowed_fixme_codes_strict = 4110\n"},
                        source)
        assert allowed.passed, allowed.reason

    def it_grades_an_expected_error_set_exactly(self):
        spec = {"checks": [], "expect_errors": [4110]}
        assert grade("hh-typecheck", spec, WRONG_RETURN).passed
        result = grade("hh-typecheck", spec, RIGHT_RETURN)
        assert result.reason == "the typechecker should report error 4110, but it reports No errors"

    def it_typechecks_the_fixture_files_too(self):
        spec = {**self.SPEC, "files": {"Helper.hack": "function helper(): int { return 'x'; }\n"}}
        result = grade("hh-typecheck", spec, RIGHT_RETURN)
        assert "Helper.hack" in result.reason

    def it_never_sends_the_runner_to_the_typechecker(self):
        verdict = sandbox.run(HackRun(RunPayload(setup=(), checks=("assert(label(1) === \"1\")",),
                                                 source=RIGHT_RETURN), hhconfig=""))
        assert verdict.type_errors == ()
        assert verdict.run is not None and verdict.run.verdict == {"passed": True}


def load_tool(name: str):
    import importlib.util
    from pathlib import Path

    from pyladder_sidecar.languages import resolve

    path = Path(__file__).resolve().parents[1] / "tools" / f"{name}.py"
    spec = importlib.util.spec_from_file_location(f"hack_{name}", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    module._use(resolve("php"))
    return module


def briefing(section: dict) -> dict:
    return {
        "key": "demo", "title": "Demo", "atoms": [1],
        "entry": {"headline": "h", "why": "w", "source": {"url": "https://docs.hhvm.com/hack/"},
                  "sections": [{"heading": "Example", **section}],
                  "questions": [{"q": "q?", "options": ["aa", "bb"], "why": ["x", "y"], "answer": 0}]},
        "mastery": {"headline": "m", "earned": "e"},
    }


class DescribeHackBriefings:
    HACK = "<<__EntryPoint>>\nfunction main(): void {\n  invariant(1 + 1 === 2, 'sum');\n}\n"

    def it_leaves_a_hack_section_to_hhvm_instead_of_the_php_parser(self):
        validate = load_tool("validate_concepts")
        assert validate.check([briefing({"code": self.HACK, "runtime": "hhvm"})], {1: {}}, {}) == []
        assert any("does not parse" in p
                   for p in validate.check([briefing({"code": self.HACK})], {1: {}}, {}))

    def it_refuses_an_unknown_runtime(self):
        validate = load_tool("validate_concepts")
        found = validate.check([briefing({"code": "$x = 1;", "runtime": "jvm"})], {1: {}}, {})
        assert found == ["demo: section 'Example' runtime 'jvm' is not 'hhvm'"]

    @needs_hhvm
    def it_runs_a_hack_block_on_hhvm_and_wants_an_invariant(self):
        verify = load_tool("verify_briefings")
        assert verify.grade_block(self.HACK, runtime="hhvm") == ("verified", "")
        inert = "<<__EntryPoint>>\nfunction main(): void {\n  echo 1;\n}\n"
        assert verify.grade_block(inert, runtime="hhvm")[0] == "inert"
        broken = self.HACK.replace("=== 2", "=== 3")
        assert verify.grade_block(broken, runtime="hhvm") == ("broken", "HH\\InvariantException: sum")

    @needs_hhvm
    def it_loads_a_hack_blocks_setup_as_a_declaration_file(self):
        verify = load_tool("verify_briefings")
        code = "<<__EntryPoint>>\nfunction main(): void {\n  invariant(double(2) === 4, 'double');\n}\n"
        setup = "function double(int $n): int { return 2 * $n; }\n"
        assert verify.grade_block(code, setup, runtime="hhvm") == ("verified", "")
