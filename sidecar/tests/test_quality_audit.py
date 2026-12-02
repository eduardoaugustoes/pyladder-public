"""``tools/quality_audit.py``: each check flags the defects the hostile reviews found.

The red proofs are the reviews' own examples (``fixtures/quality_audit/``):
the atom or concept as the reviewer read it, and the reviewer's probe answer.
A check that stopped flagging one of them would fail here. The live PHP
curriculum is audited ``--strict`` for every class, A to E: slice Q1 closed A,
C, D and E, slice Q2 closed B except the named waiver list
(``plugins/php/ladder_waivers.json``), which may not grow.
"""

from __future__ import annotations

import importlib.util
import json
import re
import sys
from pathlib import Path

import pytest

from pyladder_sidecar.languages import resolve
from pyladder_sidecar.plugins.php import sandbox

REPO = Path(__file__).resolve().parents[2]
FIXTURES = Path(__file__).resolve().parent / "fixtures" / "quality_audit"

_spec = importlib.util.spec_from_file_location("quality_audit", REPO / "sidecar" / "tools" / "quality_audit.py")
qa = importlib.util.module_from_spec(_spec)
sys.modules["quality_audit"] = qa  # its dataclasses look their module up by name
_spec.loader.exec_module(qa)
qa._use(resolve("php"))


def cases(name: str) -> list[dict]:
    return json.loads((FIXTURES / name).read_text())["cases"]


def curriculum(concepts=(), atoms=(), cards=()) -> qa.Curriculum:
    return qa.Curriculum(atoms=list(atoms), concepts=list(concepts), cards=[tuple(c) for c in cards])


@pytest.fixture
def php():
    if sandbox.find_php() is None:
        pytest.skip("no php to run")


def ids(case: dict) -> str:
    return case["review"].split(":")[0]


# ------------------------------------------------------------------ ladder (B)


class DescribeTheLadderCheck:
    @pytest.mark.parametrize("case", cases("ladder_cases.json"), ids=ids)
    def it_flags_what_the_review_found_before_its_concept(self, php, case):
        found, _ = qa.check_ladder(curriculum(case["concepts"], case["atoms"], case["cards"]))
        flagged = {(row["item"], row["feature"]) for row in found if row["kind"] == "before-taught"}
        for prefix, feature in case["expect"]:
            assert any(item.startswith(prefix) and f == feature for item, f in flagged), (prefix, feature)

    @pytest.mark.parametrize("case", [c for c in cases("ladder_cases.json") if "fixed" in c], ids=ids)
    def it_is_quiet_once_the_review_fix_landed(self, php, case):
        fixed = case["fixed"]
        found, _ = qa.check_ladder(curriculum(fixed["concepts"], fixed["atoms"], fixed["cards"]))
        flagged = {(row["item"], row["feature"]) for row in found if row["kind"] == "before-taught"}
        for prefix, feature in case["expect"]:
            assert not any(item.startswith(prefix) and f == feature for item, f in flagged), (prefix, feature)

    def it_reports_a_construct_no_concept_teaches(self, php):
        concepts = [{"key": "php-a", "prerequisite_concepts": [], "atoms": [],
                     "entry": {"sections": [{"code": "echo str_word_count('a b');"}]}}]
        found, _ = qa.check_ladder(curriculum(concepts), catalog={"node:Stmt_Echo": "php-a", "node:Expr_FuncCall": "php-a"})
        assert [(row["kind"], row["feature"]) for row in found] == [("uncatalogued", "fn:str_word_count")]

    def it_skips_the_assert_scaffold_of_a_code_block(self, php):
        concepts = [{"key": "php-a", "prerequisite_concepts": [], "atoms": [],
                     "entry": {"sections": [{"code": "$x = 1;\nassert(str_word_count('a b') === 2);"}]}}]
        found, _ = qa.check_ladder(curriculum(concepts), catalog={"node:Expr_Assign": "php-a"})
        assert found == []

    def it_credits_a_construct_to_the_concept_that_teaches_it(self):
        # Q2: preg_match was credited to php-array-combining, array_map and
        # usort to php-callables, the first concepts that happened to use them.
        catalog = qa.php_patterns.teaching_catalog()
        assert catalog["fn:preg_match"] == "php-regex"
        assert catalog["fn:array_map"] == catalog["fn:array_filter"] == "php-array-transform"
        assert catalog["fn:usort"] == catalog["fn:sort"] == "php-array-sorting"
        assert catalog["syntax:short-ternary"] == "php-null-coalescing"

    def it_reads_the_short_ternary_as_its_own_construct(self, php):
        [features] = qa.php_patterns.php_features(["$x = $a ?: $b;"])
        assert "syntax:short-ternary" in features and "node:Expr_Ternary" not in features

    def it_accepts_a_preview_the_design_prescribes_and_nothing_wider(self, php):
        concepts = [{"key": "php-a", "prerequisite_concepts": [], "atoms": [],
                     "entry": {"sections": [{"code": "$xs = [1];"}]}},
                    {"key": "php-b", "prerequisite_concepts": ["php-a"], "atoms": [],
                     "entry": {"sections": [{"code": "$ys = [2];"}]}},
                    {"key": "php-c", "prerequisite_concepts": [], "atoms": [],
                     "entry": {"sections": [{"code": "$zs = [3];"}]}},
                    {"key": "php-arrays", "prerequisite_concepts": [], "atoms": []}]
        catalog = {"node:Expr_Assign": "php-a", "node:Expr_Array": "php-arrays"}
        found, _ = qa.check_ladder(curriculum(concepts), catalog,
                                   previews={"php-a": frozenset({"node:Expr_Array"})}, waivers={})
        assert [row["item"] for row in found if row["feature"] == "node:Expr_Array"] == ["concept php-c section 1"]

    def it_reads_a_class_a_card_splits_with_a_blank_line_as_one_program(self, php):
        card = {"id": "split", "concept": "php-a",
                "front": "What prints?\n\nclass Tile {\n    public int $size = 4;\n\n"
                         "    public function twice(): int {\n        return $this->size * 2;\n    }\n}\n"
                         "echo (new Tile())->twice();"}
        concepts = [{"key": "php-a", "prerequisite_concepts": [], "atoms": []}]
        found, stats = qa.check_ladder(curriculum(concepts, cards=[("d.json", card)]),
                                       {"node:Stmt_Echo": "php-a"}, previews={}, waivers={})
        assert stats["php_unparsed"] == []
        assert {"node:Stmt_Class", "node:Stmt_ClassMethod"} <= {row["feature"] for row in found}

    def it_reads_lettered_options_and_a_lone_method(self):
        options = qa.card_readings("A) $c = $big;\nB) $c = [...$big];\nC) array_values($big)")
        assert options == [["$c = $big;", "$c = [...$big];", "array_values($big);"]]
        [[method]] = qa.card_readings("public function testAdds(): void {\n    $this->assertSame(5, 5);\n}")
        assert method.startswith(f"class {qa.FRAGMENT_CLASS} {{")
        [[listing]] = qa.card_readings("1 <?php\n2 $x = 1;")[:1]
        assert listing == "<?php\n$x = 1;"

    def it_moves_a_waived_finding_out_and_names_a_waiver_nothing_uses(self):
        concepts = [{"key": "hack-a", "prerequisite_concepts": [], "atoms": [],
                     "entry": {"sections": [{"runtime": "hhvm", "code": "invariant(true, 'x');"}]}},
                    {"key": "hack-invariant", "prerequisite_concepts": [], "atoms": []}]
        waivers = {("hack-a", "hack:invariant"): "pending", ("hack-b", "hack:invariant"): "pending"}
        found, stats = qa.check_ladder(curriculum(concepts), {"hack:invariant": "hack-invariant"},
                                       previews={}, waivers=waivers)
        assert found == []
        assert [(row["concept"], row["waiver"]) for row in stats["waived"]] == [("hack-a", "pending")]
        assert stats["unused_waivers"] == ["hack-b hack:invariant"]

    def it_reads_hack_by_token_rules(self):
        features = qa.php_patterns.hack_features(
            "function f(mixed $x): int {\n  // vec[ in a comment is not code\n"
            "  invariant($x is int, 'no');\n  return \\strlen('vec[');\n}")
        assert {"hack:is", "hack:invariant", "hack:global-call", "fn:strlen"} <= features
        assert "hack:vec" not in features

    def it_reads_a_namespaced_hack_call_as_the_namespace_s_function(self):
        features = qa.php_patterns.hack_features("function f(): int { return Math\\max(vec[1]) ?? 0; }")
        assert "fn:max" not in features

    @pytest.mark.parametrize(("source", "feature"), [
        ("newtype UserID = int;", "hack:newtype"),
        ("type Point = shape('x' => int);", "hack:type-alias"),
        ("abstract class A { abstract const type TValue; }", "hack:type-constant"),
        ("function v(): this::TValue {}", "hack:type-constant"),
        ("final class Box<+T> {}", "hack:variance"),
        ("final class Sink<-T> {}", "hack:variance"),
        ("function w<Tu super T>(Tu $v): void {}", "hack:variance"),
        ("function f<reify T>(): void {}", "hack:reify"),
        ("function f(dynamic $d): void {}", "hack:dynamic"),
        ("function f(<<__Soft>> int $n): void {}", "hack:soft"),
        ("Regex\\first_match($s, re\"/(\\d+)/\");", "hack:regex"),
        ("\\HH\\FIXME\\UNSAFE_CAST<mixed, int>($x);", "hack:unsafe-cast"),
    ])
    def it_reads_the_h5_constructs(self, source, feature):
        assert feature in qa.php_patterns.hack_features(source)

    @pytest.mark.parametrize("source", [
        "if ($x < -1) { return $a < +2; }",
        "$dynamic = 1; $o->dynamic(); // dynamic in a comment",
        "$s = 'type Point = shape(...)';",
    ])
    def it_does_not_read_an_h5_construct_in_lookalikes(self, source):
        h5 = {"hack:newtype", "hack:type-alias", "hack:type-constant", "hack:variance", "hack:reify",
              "hack:dynamic", "hack:soft", "hack:regex", "hack:unsafe-cast"}
        assert not h5 & qa.php_patterns.hack_features(source)


# ------------------------------------------------------------------ dead-construct (A)


class DescribeTheDeadConstructCheck:
    @pytest.mark.parametrize("case", cases("dead_cases.json"), ids=ids)
    def it_shows_the_cheat_passes_today_and_fails_live(self, php, case):
        atom = case["atom"]
        name, value = qa.draws(atom)[0]
        runner = qa.Runner()
        assert runner.run(atom["run_spec"], case["cheat"], name, value).verdict["passed"]
        assert not runner.run(atom["run_spec"], case["cheat"], name, value, live=True).verdict["passed"]
        reference = atom["example"]["correct"]
        assert runner.run(atom["run_spec"], reference, name, value, live=True).verdict["passed"]

    @pytest.mark.parametrize("case", cases("dead_cases.json")[:3], ids=ids)
    def it_flags_the_atom_as_presence_only(self, php, case):
        found, _ = qa.check_dead(curriculum(atoms=[case["atom"]]), qa.Runner(), None)
        assert [row["kind"] for row in found] == ["presence-only"]
        assert found[0]["live_closes"]

    def it_ignores_a_check_the_hoisted_statements_alone_satisfy(self, php):
        # B2 83: `declare(strict_types=1)` must stay first, so it is never dead code.
        atom = _synthetic(9010, "Start with the strict types declaration and write {name}($n).",
                          "declare(strict_types=1);\nfunction {name}($n) { return $n; }",
                          ["assert({name}(2) === 2);", "assert(Pyladder::uses('Stmt\\Declare_'));"])
        found, _ = qa.check_dead(curriculum(atoms=[atom]), qa.Runner(), None)
        assert found == []

    def it_runs_live_beside_a_setup_of_braced_namespaces(self, php):
        # B6 127: `\Pyladder::$live = true;` before `namespace { }` was a fatal error.
        atom = _synthetic(9011, "Set ${name} to a new \\Money.", "namespace App;\n${name} = new \\Money();",
                          ["assert(${name} instanceof \\Money);", "assert(Pyladder::uses('Expr\\New_'));"])
        atom["run_spec"]["setup"] = ["namespace {\n    class Money {}\n}"]
        found, _ = qa.check_dead(curriculum(atoms=[atom]), qa.Runner(), None)
        assert [(row["kind"], row["checks"], row["live_closes"]) for row in found] == [("presence-only", [1], True)]

    def it_keeps_declare_and_use_before_the_dead_branch(self):
        wrapped = qa.dead_wrapped("<?php\ndeclare(strict_types=1);\nuse Foo\\Bar;\nfunction f() {}\n")
        assert wrapped.splitlines() == ["declare(strict_types=1);", "use Foo\\Bar;", "if (false) {",
                                        "function f() {}", "}"]


# ------------------------------------------------------------------ cheat battery (C)


def _synthetic(atom_id: int, prompt: str, correct: str, checks: list[str]) -> dict:
    return {"id": atom_id, "rule": f"synthetic-{atom_id}", "grader_type": "run",
            "name_pool": ["pick", "choose"], "value_pool": [2, 3], "difficulty": 3,
            "prerequisites": [], "ast_matcher_spec": {}, "prompt_template": prompt,
            "run_spec": {"setup": [], "checks": checks},
            "example": {"correct": correct, "wrong": "function {name}($n) { return 0; }"}}


class DescribeTheCheatBattery:
    def it_finds_the_ban_gap_of_266_and_not_once_fixed(self):
        broken, fixed = cases("cheat_cases.json")[:2]
        assert qa.ban_gaps(broken["atom"]) == [("branching", ["Stmt\\Switch_", "Expr\\BinaryOp\\Coalesce"])]
        assert qa.ban_gaps(fixed["atom"]) == []

    def it_reports_the_review_switch_cheat_as_passing_the_broken_atom(self, php):
        broken = cases("cheat_cases.json")[0]
        name, value = qa.draws(broken["atom"])[0]
        assert qa.Runner().grade(broken["atom"], broken["cheat"], name, value)[0]

    def it_finds_checks_that_a_lookup_table_passes_on_every_draw(self, php):
        case = cases("cheat_cases.json")[2]
        found, _ = qa.check_cheats(curriculum(atoms=[case["atom"]]), qa.Runner(), None)
        assert "return-table" in {row["kind"] for row in found}

    def it_finds_a_hard_coded_echo_and_a_constant_return(self, php):
        echo = _synthetic(9001, "Echo the word ok.", "echo 'ok';", ["assert(true);"])
        const = _synthetic(9002, "Write {name}($n) returning 7.", "function {name}($n) { return 7; }",
                           ["assert({name}(1) === 7);"])
        found, _ = qa.check_cheats(curriculum(atoms=[echo, const]), qa.Runner(), None)
        kinds = {(row["item"].split()[1], row["kind"]) for row in found}
        assert ("9001", "echo-constant") in kinds
        assert ("9002", "return-constant") in kinds

    def it_finds_a_construct_the_prompt_names_but_no_check_requires(self, php):
        atom = _synthetic(9003, "Write {name}($n) with a match expression: 1 gives 'one', else 'many'.",
                          "function {name}($n) { return match ($n) { 1 => 'one', default => 'many' }; }",
                          ["assert({name}(1) === 'one' && {name}({value}) === 'many');"])
        found, _ = qa.check_cheats(curriculum(atoms=[atom]), qa.Runner(), None)
        assert "construct-free:match-to-ternary" in {row["kind"] for row in found}

    def it_reads_no_construct_off_code_the_prompt_shows_to_keep(self):
        # B14 255: the `?? []` is in the given code, not something the prompt asks for.
        atom = _synthetic(9006, "Change dispatch:\n    $byPriority = $this->listeners[$name] ?? [];\nKeep that line.",
                          "$byPriority = $this->listeners[$name] ?? [];", [])
        assert "??" not in qa.asked_text(atom)
        assert "Keep that line." in qa.asked_text(atom)

    def it_does_not_read_a_variable_named_fn_as_an_arrow_function(self):
        rule = qa.REWRITE_PROMPTS["arrow-to-closure"]
        assert not re.search(rule, "bind it with `Closure::bind($fn, $w, Wallet::class)`")
        assert re.search(rule, "with array_map and an arrow function") and re.search(rule, "write it with fn")

    def it_gives_a_lookup_table_no_default_answer(self):
        # B16 297: a default of `true` was the correct function, not a table.
        cheat = qa.table_cheat([("array (\n  0 => '0',\n)", "true"), ("array (\n  0 => '',\n)", "false")])
        assert "default => throw" in cheat and "default => true" not in cheat

    def it_lets_an_atom_with_a_construct_check_and_varied_checks_through(self, php):
        atom = _synthetic(9004, "Write {name}($n) with a match expression: 1 gives 'one', else 'many'.",
                          "function {name}($n) { return match ($n) { 1 => 'one', default => 'many' }; }",
                          ["assert({name}(1) === 'one' && {name}({value}) === 'many');",
                           "assert(Pyladder::uses('Expr\\\\Match_', live: true));"])
        found, _ = qa.check_cheats(curriculum(atoms=[atom]), qa.Runner(), None)
        assert found == []


# ------------------------------------------------------------------ habit false positives (D)


class DescribeTheHabitCheck:
    @pytest.mark.parametrize("case", cases("habit_cases.json"), ids=ids)
    def it_flags_a_habit_that_fires_on_a_correct_answer(self, case):
        found, _ = qa.check_habits(curriculum([case["concept"]], [case["atom"]]))
        fired = {(row["item"], row["habit"]) for row in found}
        assert (f"atom {case['atom']['id']} alternative 1", case["habit"]) in fired


# ------------------------------------------------------------------ over-tight (E)


class DescribeTheOverTightProbe:
    @pytest.mark.parametrize("case", cases("alternative_cases.json"), ids=ids)
    def it_flags_every_valid_alternative_the_atom_rejects(self, php, case):
        found, stats = qa.check_alternatives(curriculum(atoms=[case["atom"]]), qa.Runner(), None)
        rejected = {row["item"] for row in found}
        count = len(case["atom"]["example"]["alternatives"])
        assert rejected == {f"atom {case['atom']['id']} alternative {i + 1}" for i in range(count)}
        assert stats["without_alternatives"] == []

    def it_flags_a_run_atom_with_no_alternatives(self, php):
        atom = _synthetic(9005, "Write {name}($n).", "function {name}($n) { return $n; }", ["assert(true);"])
        found, stats = qa.check_alternatives(curriculum(atoms=[atom]), qa.Runner(), None)
        assert [row["kind"] for row in found] == ["no-alternative"]
        assert stats["without_alternatives"] == [9005]

    def it_only_lists_an_atom_of_another_route_with_no_alternatives(self, php):
        atom = {**_synthetic(9007, "Write {name}($n).", "x", []), "grader_type": "hhvm-run"}
        found, stats = qa.check_alternatives(curriculum(atoms=[atom]), qa.Runner(), None)
        assert found == [] and stats["without_alternatives"] == [9007]

    def it_leaves_every_hack_route_to_docker_including_hh_query(self):
        # An hh-query answer is an hh_client command; only the hhvm container runs it.
        assert qa.is_hack_atom({"grader_type": "hh-query", "run_spec": {"query": "find-refs"}})


# ------------------------------------------------------------------ modes


class DescribeTheModes:
    @pytest.fixture
    def habit_fixture(self, monkeypatch):
        case = cases("habit_cases.json")[1]
        monkeypatch.setattr(qa, "load", lambda: curriculum([case["concept"]], [case["atom"]]))

    def it_reports_only_by_default(self, habit_fixture, capsys):
        assert qa.main(["--language", "php", "--checks", "habit"]) == 0
        assert "[D] habit: 1 finding(s)" in capsys.readouterr().out

    def it_fails_under_strict(self, habit_fixture, capsys):
        assert qa.main(["--language", "php", "--checks", "habit", "--strict"]) == 1

    def it_prints_json(self, habit_fixture, capsys):
        qa.main(["--language", "php", "--checks", "habit", "--json"])
        report = json.loads(capsys.readouterr().out)
        assert report["counts"] == {"D habit": 1}


# ------------------------------------------------------------------ the live curriculum


class DescribeTheLiveCurriculum:
    """Slices Q1 and Q2: every class, A to E, is closed on the live PHP
    curriculum and stays closed. The ladder (B) excuses only the named waiver
    list, which may not grow and may not keep an entry that no longer fires."""

    #: Q2's waiver list: Hack concepts taught before hack-invariant prove their
    #: blocks with invariant() (owner decision pending). Lower it, never raise it.
    WAIVER_CEILING = 20

    def it_has_no_finding_of_class_a_c_d_or_e(self, php):
        report = qa.audit(qa.load(), ("dead-construct", "cheat", "habit", "over-tight"), jobs=8)
        assert report["findings"] == [], json.dumps(report["findings"][:10], indent=2)

    def it_has_no_ladder_finding_outside_the_waiver_list(self, php):
        report = qa.audit(qa.load(), ("ladder",))
        assert report["findings"] == [], json.dumps(report["findings"][:10], indent=2)
        assert report["stats"]["ladder"]["unused_waivers"] == [], "a waiver no longer fires: remove it"

    def it_keeps_the_waiver_list_from_growing(self):
        waivers = qa.load_waivers()
        assert len(waivers) <= self.WAIVER_CEILING, "the ladder waiver list grew"
        assert {feature for _, feature in waivers} == {"hack:invariant"}
        assert set(waivers.values()) == {"owner decision pending: scaffold exemption vs teaching invariant earlier"}
