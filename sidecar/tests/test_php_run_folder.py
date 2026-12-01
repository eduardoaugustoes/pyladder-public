"""Engine item E3: multi-file PHP exercises and a writable run folder.

``run_spec.files`` maps a relative path to its content (``{name}``/``{value}``
filled like setup and checks). The PHP sandbox writes them into a fresh folder
per run, starts ``php`` there, and points ``sys_get_temp_dir()`` at it, so an
answer can ``require_once 'helper.php'``, autoload ``src/Models/User.php`` or
write a file and read it back (#52, #55, #58). The folder holds nothing else:
the verdict file lives outside it. An absolute path or a ``..`` part is refused
as a broken atom, never written.
"""

from __future__ import annotations

import pytest

from pyladder_sidecar import plugins
from pyladder_sidecar.exercise_db import Atom
from pyladder_sidecar.grader import Grader, GradeRequest
from pyladder_sidecar.plugins.base import LEARNER_NAMESPACE, RunPayload, run_payload
from pyladder_sidecar.plugins.php import sandbox


@pytest.fixture
def run():
    if sandbox.find_php() is None:
        pytest.skip("no php to run")

    def grade(source: str, *checks: str, files: dict[str, str] | None = None) -> dict:
        payload = RunPayload(setup=(), checks=checks, source=source,
                             namespace=LEARNER_NAMESPACE,
                             files=tuple((files or {}).items()))
        verdict = sandbox.run(payload).verdict
        assert verdict is not None
        return verdict

    return grade


class DescribeRunPayload:
    def it_carries_the_files_with_bindings_filled(self):
        spec = {"checks": [], "files": {"{name}.php": "<?php function {name}() { return {value}; }"}}
        payload = run_payload(spec, "", {"name": "tally", "value": 3})
        assert payload.files == (("tally.php", "<?php function tally() { return 3; }"),)

    def it_has_no_files_by_default(self):
        assert run_payload({"checks": []}, "", {}).files == ()

    def it_refuses_files_that_are_not_a_map_of_text(self):
        with pytest.raises(TypeError, match="files"):
            run_payload({"checks": [], "files": ["helper.php"]}, "", {})
        with pytest.raises(TypeError, match="files"):
            run_payload({"checks": [], "files": {"a.php": 1}}, "", {})


class DescribeTheRunFolder:
    def it_lets_the_answer_require_a_given_file(self, run):
        files = {"helper.php": "<?php\nfunction helper(): string { return 'hi'; }\n"}
        assert run("require_once 'helper.php';\n$said = helper();", "assert($said === 'hi');",
                   files=files)["passed"]
        assert not run("$said = 'hi';", "assert(function_exists('helper'));", files=files)["passed"]

    def it_writes_nested_paths_for_an_autoloader(self, run):
        files = {"src/Models/User.php": (
            "<?php\nnamespace App\\Models;\n\nfinal class User\n{\n"
            "    public function name(): string { return 'ada'; }\n}\n")}
        source = (
            "spl_autoload_register(function (string $class): void {\n"
            "    $file = 'src/' . str_replace('\\\\', '/', substr($class, strlen('App\\\\'))) . '.php';\n"
            "    if (is_file($file)) {\n        require $file;\n    }\n});\n"
            "$name = (new \\App\\Models\\User())->name();")
        assert run(source, "assert($name === 'ada');", files=files)["passed"]

    def it_is_writable_and_is_the_temp_dir(self, run):
        source = "file_put_contents('out.txt', \"a\\nb\\n\");"
        assert run(source, "assert(file('out.txt', FILE_IGNORE_NEW_LINES) === ['a', 'b']);")["passed"]
        assert run("$t = sys_get_temp_dir();",
                   "assert($t === getcwd() && is_writable($t));")["passed"]

    def it_starts_empty_on_every_run(self, run):
        assert run("file_put_contents('left.txt', 'x');", "assert(is_file('left.txt'));")["passed"]
        assert run("$seen = scandir('.');", "assert($seen === ['.', '..']);")["passed"]

    def it_keeps_the_verdict_file_outside_the_folder(self, run):
        assert run("$here = getcwd();", "assert(dirname($GLOBALS['argv'][1]) !== $here);")["passed"]

    @pytest.mark.parametrize("path", ["/tmp/x.php", "../x.php", "a/../../x.php", "a/./../b.php", ""])
    def it_refuses_a_path_outside_the_folder(self, run, path):
        verdict = run("$a = 1;", "assert(true);", files={path: "<?php"})
        assert not verdict["passed"]
        assert "file path" in verdict["reason"]


class DescribeTheGrader:
    def it_grades_a_multi_file_atom_end_to_end(self):
        if sandbox.find_php() is None:
            pytest.skip("no php to run")
        atom = Atom(
            id=1, rule="r", grader_type="run", name_pool=["greet"], value_pool=["ada"],
            difficulty=3, ladder_order=1, prerequisites=[], ast_matcher_spec={},
            prompt_template="p", run_spec={
                "files": {"lib/{name}.php": "<?php\nfunction {name}(): string { return '{value}'; }\n"},
                "checks": ["assert($said === '{value}');"],
            },
        )
        grader = Grader(plugins.get("php"))
        bindings = {"name": "greet", "value": "ada"}
        right = "require_once 'lib/greet.php';\n$said = greet();"
        assert grader.grade(GradeRequest(atom=atom, source=right, bindings=bindings)).passed
        wrong = "import lib.greet\n$said = greet();"
        assert not grader.grade(GradeRequest(atom=atom, source=wrong, bindings=bindings)).passed
