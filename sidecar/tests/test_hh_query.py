"""Engine item E8, ``hh-query`` mode: the learner asks the typechecker a question.

The answer is one ``hh_client`` command, never a file. The grader runs it
against the atom's fixture code base in the warm hhvm container::

    "run_spec": {"query": "type-at-pos", "files": {"a.hack": "..."},
                 "target": "a.hack:7:3"}                       # the grader's own query
    "run_spec": {"query": "find-refs", "files": {...}, "target": "total"}
    "run_spec": {"query": "refactor", "files": {...}, "checks": [...]}

``type-at-pos`` and ``find-refs`` pass when the learner's query prints what
the grader's own query prints; ``refactor`` passes when it rewrote a file,
the code base still typechecks ("No errors"), and the checks hold the
renamed code to its behaviour.

Facts run first on HHVM 6.33.0-dev: ``--type-at-pos a.hack:7:3`` prints
``vec<int>``, and so does ``./a.hack:7:3``; a position on no expression
prints ``(unknown)``;
``--type-at-pos /etc/passwd:1:1`` prints ``#0`` (it reads outside the root,
so the grader refuses such a path); ``--find-refs total`` lists each use,
``total<>`` included, then ``N total results``; ``--refactor Function total
sum_all`` prints ``Rewrote 1 file.``; ``--refactor Method 'Box::get'
'Box::fetch'`` is the method form; a new name with a space is accepted and
written; a rename onto a bound name typechecks as Naming[2012].
"""

from __future__ import annotations

import importlib.util
from pathlib import Path
from typing import ClassVar

import pytest
from test_hack_runtime import docker_ready

from pyladder_sidecar import answer_gate, hh_query, plugins
from pyladder_sidecar.exercise_db import Atom
from pyladder_sidecar.grader import Grader, GradeRequest
from pyladder_sidecar.plugins.hack import sandbox

CODE = """\
function total(vec<int> $xs): int {
  $sum = 0;
  foreach ($xs as $x) {
    $sum += $x;
  }
  return $sum;
}

function use_it(): int {
  $v = vec[1, {value}];
  $f = total<>;
  return total($v) + $f(vec[3]);
}
"""
CALLER = "function other(): int {\n  return total(vec[1]);\n}\n"
FILES = {"a.hack": CODE, "lib/b.hack": CALLER}

TYPE_SPEC = {"query": "type-at-pos", "files": FILES, "target": "a.hack:10:3"}
REFS_SPEC = {"query": "find-refs", "files": FILES, "target": "total"}
RENAME_SPEC = {"query": "refactor", "files": FILES, "checks": [
    "assert(sum_all(vec[2, {value}]) === 2 + {value})",
    "assert(!\\function_exists('total'))",
    "assert(other() === 1)",
]}


needs_hhvm = pytest.mark.skipif(not docker_ready(), reason="no docker with the pinned hhvm image")


def atom(run_spec: dict) -> Atom:
    return Atom(
        id=1, rule="r", grader_type=hh_query.GRADER_TYPE, name_pool=["label"], value_pool=[7],
        difficulty=3, ladder_order=1, prerequisites=[], ast_matcher_spec={},
        prompt_template="p", run_spec=run_spec,
    )


def grade(run_spec: dict, source: str, language: str = "php") -> object:
    return Grader(plugins.get(language)).grade(GradeRequest(
        atom=atom(run_spec), source=source, bindings={"name": "label", "value": 7}))


class DescribeTheCommand:
    """The answer is read as argv, never through a shell."""

    @pytest.mark.parametrize(("answer", "argv"), [
        ("hh_client --type-at-pos a.hack:10:3", ("--type-at-pos", "a.hack:10:3")),
        ("  hh_client --type-at-pos a.hack:10:3 .\n", ("--type-at-pos", "a.hack:10:3")),
        ("hh_client --type-at-pos=lib/b.hack:2:10", ("--type-at-pos", "lib/b.hack:2:10")),
    ])
    def it_reads_a_type_at_pos_query(self, answer, argv):
        assert hh_query.command(answer, "type-at-pos") == argv

    @pytest.mark.parametrize(("answer", "argv"), [
        ("hh_client --find-refs total", ("--find-refs", "total")),
        ("hh_client --find-refs 'Box::get' .", ("--find-refs", "Box::get")),
        ("hh_client --find-refs '\\App\\total'", ("--find-refs", "\\App\\total")),
    ])
    def it_reads_a_find_refs_query(self, answer, argv):
        assert hh_query.command(answer, "find-refs") == argv

    @pytest.mark.parametrize(("answer", "argv"), [
        ("hh_client --refactor Function total sum_all",
         ("--refactor", "Function", "total", "sum_all")),
        ("hh_client --refactor Method 'Box::get' 'Box::fetch' .",
         ("--refactor", "Method", "Box::get", "Box::fetch")),
        ("hh_client --refactor Class Box Crate", ("--refactor", "Class", "Box", "Crate")),
    ])
    def it_reads_a_refactor_command(self, answer, argv):
        assert hh_query.command(answer, "refactor") == argv

    @pytest.mark.parametrize(("answer", "query", "said"), [
        ("grep -rn total .", "find-refs", "only an hh_client command runs here, not 'grep'"),
        ("", "find-refs", "the answer is one hh_client command"),
        ("hh_client --find-refs 'total", "find-refs", "the answer is one hh_client command"),
        ("hh_client --search total", "find-refs", "--search is not one of"),
        ("hh_client --find-refs total", "type-at-pos", "this exercise asks for a --type-at-pos"),
        ("hh_client --type-at-pos a.hack:10", "type-at-pos", "FILE:LINE:COLUMN"),
        ("hh_client --type-at-pos /etc/passwd:1:1", "type-at-pos", "relative to the root"),
        ("hh_client --type-at-pos ../x.hack:1:1", "type-at-pos", "relative to the root"),
        ("hh_client --type-at-pos a.hack:1:1 b.hack:2:2", "type-at-pos", "takes one argument"),
        ("hh_client --find-refs 'total;ls'", "find-refs", "not a name"),
        ("hh_client --find-refs total --json", "find-refs", "--json is not one of"),
        ("hh_client --refactor Function total 'sum all'", "refactor", "not a name"),
        ("hh_client --refactor Constant A B", "refactor", "Class, Function or Method"),
        ("hh_client --refactor Function total", "refactor", "takes three arguments"),
    ])
    def it_refuses_anything_but_one_safe_query_of_the_asked_kind(self, answer, query, said):
        with pytest.raises(hh_query.Refused) as refused:
            hh_query.command(answer, query)
        assert said in str(refused.value)


class DescribeTheSpecGate:
    def it_accepts_each_well_formed_spec(self):
        for spec in (TYPE_SPEC, REFS_SPEC, RENAME_SPEC, {**TYPE_SPEC, "hhconfig": ""}):
            assert hh_query.spec_problems({"grader_type": "hh-query", "run_spec": spec}) == []

    def it_says_nothing_about_other_routes(self):
        assert hh_query.spec_problems({"grader_type": "hh-typecheck", "run_spec": {}}) == []

    @pytest.mark.parametrize(("spec", "said"), [
        ({**TYPE_SPEC, "query": "search"}, "run_spec.query must be one of"),
        ({**TYPE_SPEC, "files": {}}, "needs fixture files"),
        ({**TYPE_SPEC, "target": "c.hack:1:1"}, "not one of its files"),
        ({**TYPE_SPEC, "target": "a.hack:10"}, "FILE:LINE:COLUMN"),
        ({**REFS_SPEC, "target": "to tal"}, "not a name"),
        ({**REFS_SPEC, "target": None}, "needs a target"),
        ({**RENAME_SPEC, "checks": []}, "needs checks"),
        ({**RENAME_SPEC, "target": "total"}, "holds only"),
        ({**TYPE_SPEC, "checks": ["assert(true)"]}, "holds only"),
        ({**TYPE_SPEC, "files": {"../x.hack": "x"}}, "must be relative"),
        ({**TYPE_SPEC, "hhconfig": 3}, "run_spec.hhconfig"),
    ])
    def it_refuses_a_spec_it_cannot_grade(self, spec, said):
        problems = hh_query.spec_problems({"grader_type": "hh-query", "run_spec": spec})
        assert any(said in problem for problem in problems), problems


class DescribeTheJob:
    def it_sends_the_learners_query_and_the_graders_own_with_bindings_filled(self):
        job = hh_query.job(TYPE_SPEC, ("--type-at-pos", "a.hack:10:3"), {"value": 7})
        assert job.query == ("--type-at-pos", "a.hack:10:3")
        assert job.reference_query == ("--type-at-pos", "a.hack:10:3")
        assert job.query_only and job.hhconfig == ""
        assert dict(job.payload.files)["a.hack"].count("vec[1, 7]") == 1

    def it_typechecks_and_runs_after_a_refactor(self):
        job = hh_query.job(RENAME_SPEC, ("--refactor", "Function", "total", "sum_all"), {"value": 7})
        assert job.reference_query == () and not job.query_only
        assert job.stop_on_type_errors and job.hhconfig == ""
        assert job.payload.checks[0] == "assert(sum_all(vec[2, 7]) === 2 + 7)"
        assert job.payload.source == ""

    def it_writes_each_argument_on_its_own_line(self):
        job = hh_query.job(RENAME_SPEC, ("--refactor", "Method", "Box::get", "Box::fetch"), {})
        files = dict(sandbox.read_results(sandbox.run_folder(job)))
        assert files["query.args"] == "--refactor\nMethod\nBox::get\nBox::fetch\n"
        assert "reference.args" not in files and "query-only" not in files
        assert "typecheck" in files and "stop-on-errors" in files

    def it_skips_the_typechecker_and_hhvm_for_a_read_only_query(self):
        job = hh_query.job(REFS_SPEC, ("--find-refs", "total"), {})
        files = dict(sandbox.read_results(sandbox.run_folder(job)))
        assert files["reference.args"] == "--find-refs\ntotal\n"
        assert "query-only" in files and "typecheck" not in files


class DescribeTheEngineFailures:
    def it_has_no_hack_route_for_python(self):
        result = grade(REFS_SPEC, "hh_client --find-refs total", language="python")
        assert not result.passed
        assert result.reason == "no Hack route for python"

    def it_reports_a_missing_docker_as_the_runtime_being_unavailable(self, monkeypatch):
        monkeypatch.setattr(sandbox, "find_docker", lambda: None)
        result = grade(REFS_SPEC, "hh_client --find-refs total")
        assert result.reason.startswith("the Hack runtime is unavailable: no docker")

    def it_calls_a_spec_it_cannot_grade_a_broken_atom(self):
        result = grade({**REFS_SPEC, "target": None}, "hh_client --find-refs total")
        assert result.reason.startswith("the atom is broken")

    def it_counts_a_refused_command_against_the_answer(self):
        result = grade(REFS_SPEC, "grep -rn total .")
        assert not result.passed
        assert not answer_gate.engine_failure(result.reason)


@needs_hhvm
class DescribeTypeAtPos:
    def it_passes_a_query_that_prints_the_type_at_the_asked_position(self):
        result = grade(TYPE_SPEC, "hh_client --type-at-pos a.hack:10:3")
        assert result.passed, result.reason

    def it_fails_a_query_at_another_position_and_shows_both_types(self):
        result = grade(TYPE_SPEC, "hh_client --type-at-pos a.hack:11:3")
        assert not result.passed
        assert result.reason == ("hh_client printed:\n(readonly function(vec<int> $xs): int)\n"
                                 "The position the exercise asks about prints:\nvec<int>")

    def it_runs_the_path_as_hh_client_reads_it(self):
        assert grade(TYPE_SPEC, "hh_client --type-at-pos ./a.hack:10:3").passed
        result = grade(TYPE_SPEC, "hh_client --type-at-pos a.hack:8:1")
        assert not result.passed
        assert result.reason.startswith("hh_client printed:\n(unknown)\n")

    def it_shows_paths_relative_to_the_root(self):
        result = grade(TYPE_SPEC, "hh_client --type-at-pos nope.hack:1:1")
        assert not result.passed
        assert "File not found: nope.hack" in result.reason
        assert "/tmp/" not in result.reason

    def it_calls_a_target_on_no_expression_a_broken_atom(self):
        # Its own query prints (unknown), so a matching answer would teach nothing.
        result = grade({**TYPE_SPEC, "target": "a.hack:8:1"}, "hh_client --type-at-pos a.hack:8:1")
        assert result.reason == "the atom is broken: its own query does not run ((unknown))"
        assert answer_gate.engine_failure(result.reason)

    def it_leaves_no_typechecker_server_running(self):
        docker = sandbox.find_docker()
        assert docker is not None
        count = ["exec", sandbox.CONTAINER, "sh", "-c", "ps -eo comm | grep -c '^hh_server' || true"]
        before = sandbox._docker(docker, *count).stdout.strip()
        grade(TYPE_SPEC, "hh_client --type-at-pos a.hack:10:3")
        assert sandbox._docker(docker, *count).stdout.strip() == before


@needs_hhvm
class DescribeFindRefs:
    def it_passes_a_query_that_finds_every_use_including_a_function_reference(self):
        result = grade(REFS_SPEC, "hh_client --find-refs total .")
        assert result.passed, result.reason

    def it_fails_a_query_for_another_name(self):
        result = grade(REFS_SPEC, "hh_client --find-refs use_it")
        assert not result.passed
        assert result.reason.startswith("hh_client printed:\n0 total results\n")
        assert result.reason.endswith("3 total results")


@needs_hhvm
class DescribeRefactor:
    def it_passes_a_rename_that_typechecks_and_holds_its_checks(self):
        result = grade(RENAME_SPEC, "hh_client --refactor Function total sum_all")
        assert result.passed, result.reason

    def it_fails_a_rename_of_the_wrong_symbol_on_the_checks(self):
        result = grade(RENAME_SPEC, "hh_client --refactor Function other sum_all")
        assert not result.passed
        assert "assert" in result.reason

    def it_fails_a_rename_onto_a_bound_name_on_the_typechecker(self):
        result = grade(RENAME_SPEC, "hh_client --refactor Function total other")
        assert not result.passed
        assert result.reason.startswith("after the refactor hh_client reports")
        assert "Naming[2012]" in result.reason

    def it_fails_a_refactor_that_rewrote_no_file(self):
        result = grade(RENAME_SPEC, "hh_client --refactor Function nothing sum_all")
        assert not result.passed
        assert result.reason == "the refactor changed no file (hh_client: Rewrote 0 files.)"


@needs_hhvm
class DescribeTheWrongAnswerGate:
    EXAMPLE: ClassVar[dict] = {"correct": "hh_client --find-refs total",
                               "wrong": "grep -rn 'total(' ."}

    def it_proves_a_query_atom_discriminates(self):
        assert answer_gate.replay(Grader(plugins.get("php")), atom(REFS_SPEC), self.EXAMPLE,
                                  [answer_gate.AUTHORING_SEED]) is None


class DescribeTheTools:
    @pytest.fixture
    def atomctl(self, monkeypatch):
        path = Path(__file__).resolve().parents[1] / "tools" / "atomctl.py"
        spec = importlib.util.spec_from_file_location("atomctl_hh_query", path)
        assert spec is not None and spec.loader is not None
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        graded: list[str] = []
        monkeypatch.setattr(module, "_run_grader",
                            lambda atom, source: (graded.append(source), (source == "ok", ""))[1])
        module.graded = graded
        return module

    def it_refuses_a_malformed_query_spec_before_grading(self, atomctl):
        atom = {"grader_type": "hh-query", "run_spec": {**RENAME_SPEC, "checks": []}}
        passed, notes = atomctl.gate(atom, "ok", "bad")
        assert not passed and any("needs checks" in note for note in notes)
        assert atomctl.graded == []

    def it_grades_a_sound_query_spec_as_usual(self, atomctl):
        assert atomctl.gate({"grader_type": "hh-query", "run_spec": REFS_SPEC}, "ok", "bad") == (True, [])
