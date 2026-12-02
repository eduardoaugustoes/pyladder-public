"""PHP parse checks, line patterns and habits (plan S3.2, spec §6 step 3, C16).

tree-sitter-php parses in process, so none of these need a ``php`` binary.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from pyladder_sidecar import plugins
from pyladder_sidecar.plugins.php.matcher import concretize

php = plugins.get("php")


def node(node_type: str, *constraints: dict[str, Any]) -> dict[str, Any]:
    return {"kind": "node", "node": node_type, "constraints": list(constraints)}


def passes(source: str, spec: dict[str, Any], bindings: dict[str, Any] | None = None) -> bool:
    return php.parse_check(source, spec, bindings or {}).passed


STRICT = node("binary_expression", {"check": "operator_is", "operator": "==="})
LOOSE_EQUALITY = {
    "id": "loose-equality",
    "matcher": node("binary_expression", {"check": "operator_is", "operator": "=="}),
    "note": "PHP's == juggles types: \"0\" == false. Use ===.",
}


class DescribeTheOperator:
    def it_tells_strict_from_loose_equality(self):
        assert passes('$same = $a === "0";', STRICT)
        assert not passes('$same = $a == "0";', STRICT)

    def it_accepts_a_leading_open_tag(self):
        assert passes('<?php\n$same = $a === "0";\n', STRICT)


class DescribeTheStructureChecks:
    def it_detects_an_arrow_function(self):
        spec = node("arrow_function")
        assert passes("$double = fn($x) => $x * 2;", spec)
        assert not passes("$double = function ($x) { return $x * 2; };", spec)

    def it_detects_a_capture_by_reference(self):
        spec = node("anonymous_function_use_clause", {"check": "has_child", "node": "by_ref"})
        assert passes("$add = function () use (&$total) { $total++; };", spec)
        assert not passes("$add = function () use ($total) { return $total; };", spec)

    def it_detects_a_call_to_a_function_case_insensitively(self):
        spec = node("expression_statement", {"check": "uses_function", "name": "array_values"})
        assert passes("$kept = ARRAY_VALUES(array_filter($xs));", spec)
        assert not passes("$kept = array_filter($xs);", spec)

    def it_counts_descendants(self):
        spec = node("formal_parameters", {"check": "count_at_least",
                                          "node": "simple_parameter", "count": 2})
        assert passes("function f($a, $b) {}", spec)
        assert not passes("function f($a) {}", spec)

    def it_detects_a_variadic_parameter(self):
        spec = node("formal_parameters", {"check": "contains", "node": "variadic_parameter"})
        assert passes("function total(int ...$xs) { return array_sum($xs); }", spec)

    def it_combines_specs_and_reads_comments(self):
        spec = {"kind": "all", "children": [
            {"kind": "comment", "says": "strict"}, STRICT,
        ]}
        assert passes("// strict\n$ok = $a === $b;", spec)
        assert passes("/* strict */ $ok = $a === $b;", spec)
        assert not passes("# lenient\n$ok = $a === $b;", spec)

    def it_applies_nested_constraints_to_a_child_or_descendant(self):
        void_return = node("function_definition", {
            "check": "has_child", "node": "primitive_type", "field": "return_type",
            "constraints": [{"check": "value_is", "value": "void"}],
        })
        assert passes("function f(): void { return; }", void_return)
        assert not passes("function f(): int { return 1; }", void_return)
        reads_count = node("function_definition", {
            "check": "contains", "node": "variable_name",
            "constraints": [{"check": "name_is", "name": "count"}],
        })
        assert passes("function f() { return $count; }", reads_count)
        assert not passes("function f() { return $total; }", reads_count)

    def it_negates_a_descendant_or_a_whole_spec(self):
        no_count_param = node("function_definition", {
            "check": "lacks", "node": "simple_parameter",
            "constraints": [{"check": "name_is", "name": "count"}],
        })
        assert passes("function f($n) { return $n; }", no_count_param)
        assert not passes("function f($count) { return $count; }", no_count_param)
        no_cast = {"kind": "not", "child": node("cast_expression")}
        assert passes("$n = $s + 0;", no_cast)
        assert not passes("$n = (int) $s;", no_cast)

    def it_fails_closed_on_an_unknown_tag_or_kind(self):
        assert not passes("$x = 1;", node("assignment_expression", {"check": "no_such_tag"}))
        assert not passes("$x = 1;", {"kind": "nope"})


class DescribeThePositionalChecks:
    def it_reads_a_call_argument_by_position(self):
        glue_last = node("function_call_expression", {"check": "name_is", "name": "implode"},
                         {"check": "argument", "index": 0,
                          "constraints": [{"check": "has_child", "node": "variable_name"}]})
        assert passes('$d = implode($parts, "-");', glue_last)
        assert not passes('$d = implode("-", $parts);', glue_last)

    def it_fails_closed_on_a_missing_argument_or_a_bad_index(self):
        third = node("function_call_expression", {"check": "argument", "index": 2})
        assert not passes('$d = implode("-", $parts);', third)
        assert not passes('$d = implode("-", $parts);',
                          node("function_call_expression", {"check": "argument", "index": "0"}))

    def it_finds_text_inside_a_node(self):
        braces = node("encapsed_string", {"check": "text_contains", "text": "{"})
        assert passes('$s = sprintf("Total: {:.2f}", $p);', braces)
        assert not passes('$s = sprintf("Total: %.2f", $p);', braces)


class DescribeTheSyntaxError:
    def it_reports_a_broken_source_with_its_line_and_column(self):
        result = php.parse_check("$x = 1;\n$y = (2 + ;\n", STRICT, {})
        assert not result.passed
        assert result.shape_matched is False
        error = result.parse_error
        assert error is not None
        assert error.kind == "ParseError"
        assert error.lineno == 2
        assert error.offset is not None and error.offset >= 1
        assert error.text == "$y = (2 + ;"
        assert result.reason.startswith("syntax error (line 2)")


class DescribeTheBindings:
    def it_fills_placeholders_with_dollarless_names(self):
        spec = node("assignment_expression",
                    {"check": "name_is", "name": "{name}"}, {"check": "value_is", "value": "{value}"})
        bindings = {"name": "count", "value": 7}
        assert concretize(spec, bindings)["constraints"] == [
            {"check": "name_is", "name": "count"}, {"check": "value_is", "value": 7},
        ]
        assert passes("$count = 7;", spec, bindings)
        assert not passes("$total = 7;", spec, bindings)
        assert not passes("$count = 8;", spec, bindings)

    def it_synthesises_the_concrete_checks_for_a_shape_only_spec(self):
        spec = node("assignment_expression")
        bindings = {"name": "greeting", "value": "hello"}
        assert passes("$greeting = 'hello';", spec, bindings)
        assert passes('$greeting = "hello";', spec, bindings)
        assert not passes("$greeting = 'bye';", spec, bindings)
        assert not passes("$other = 'hello';", spec, bindings)

    def it_pins_a_function_name(self):
        spec = node("function_definition")
        assert passes("function area($w, $h) { return $w * $h; }", spec, {"name": "area"})
        assert not passes("function size($w, $h) { return $w * $h; }", spec, {"name": "area"})

    def it_leaves_a_spec_alone_with_no_bindings(self):
        spec = node("assignment_expression")
        assert concretize(spec, {}) is spec


class DescribeTheLinePatterns:
    def it_gives_one_stable_pattern_per_line(self):
        source = (
            "<?php\n"
            "$total = 7;\n"
            "$ok = $a === \"0\";\n"
            "$xs = array_filter($items, fn($x) => $x > 0);\n"
            "function double(int $n): int {\n"
            "    return $n * 2;\n"
            "}\n"
            "// a note\n"
            "echo count($xs), PHP_EOL;\n"
            "$p = new Point(1.5, null);\n"
            "$this->size = strlen(\"ab{$c}\");\n"
            "if (isset($m['k']) && $flag !== false) {\n"
            "}\n"
        )
        assert php.line_patterns(source) == [
            "$N = INT;",
            "$N = $N === STR;",
            "$N = array_filter($N, fn($N) => $N > INT);",
            "function F(int $N): int {",
            "return $N * INT;",
            "echo count($N), PHP_EOL;",
            "$N = new C(FLOAT, NULL);",
            "$this->ATTR = strlen(STR);",
            "if (isset($N[STR]) && $N !== BOOL) {",
        ]

    def it_merges_lines_that_differ_only_in_chosen_names(self):
        assert php.line_patterns("$total = 7;") == php.line_patterns("$count = 42;")
        assert php.line_patterns("sort($a);") != php.line_patterns("rsort($a);")

    def it_gives_nothing_for_a_broken_source(self):
        assert php.line_patterns("$x = (1 + ;") == []


class DescribeTheHabits:
    def it_names_loose_equality_on_a_loose_comparison(self):
        assert php.match_habit('$same = $a == "0";', [LOOSE_EQUALITY]) == LOOSE_EQUALITY

    def it_stays_quiet_on_a_strict_comparison(self):
        assert php.match_habit('$same = $a === "0";', [LOOSE_EQUALITY]) is None

    def it_returns_the_first_habit_that_matches(self):
        arrow = {"id": "arrow", "matcher": node("arrow_function"), "note": "n"}
        source = '$f = fn($a) => $a == "0";'
        assert php.match_habit(source, [arrow, LOOSE_EQUALITY]) == arrow
        assert php.match_habit(source, [LOOSE_EQUALITY, arrow]) == LOOSE_EQUALITY

    def it_shows_no_habit_on_a_broken_source(self):
        assert php.match_habit('$same = $a == "0"\n$x = ;', [LOOSE_EQUALITY]) is None


PHP_CONCEPTS = Path(__file__).resolve().parents[2] / "curriculum" / "languages" / "php" / "concepts.json"
HABITS = {
    concept["key"]: concept.get("habits", [])
    for concept in json.loads(PHP_CONCEPTS.read_text())["concepts"]
}


# A habit note shows on a failed attempt, so it must name a mistake the
# attempt really makes, not one it already avoided.
@pytest.mark.parametrize(("concept", "source", "expected"), [
    ("php-variable-scope", 'function f() {\n    return "count=$count";\n}', "outer-variable-is-invisible"),
    ("php-variable-scope", 'function f($n) {\n    return "count: $n";\n}\n$label = f($count);', None),
    ("php-variable-scope", "function f() {\n    static $count = 0;\n    return $count;\n}", None),
    ("php-void-and-mixed", "function f(string $m): void {\n    return null;\n}", "void-returns-no-value"),
    ("php-void-and-mixed", "function f(mixed $x): int {\n    if (!is_int($x)) {\n        return null;\n    }\n    return $x * 2;\n}", None),
    ("php-void-and-mixed", "function f(mixed $x): int {\n    return $x * 2;\n}", "mixed-used-unchecked"),
    ("php-void-and-mixed", "function f(mixed $x) {\n    return is_int($x) ? $x * 2 : 0;\n}", None),
    ("php-type-predicates", "function f($s) {\n    return (int) $s;\n}", "cast-never-fails"),
    ("php-type-predicates", "function f($s) {\n    return is_numeric($s) ? (float) $s : null;\n}", None),
    ("php-default-and-named-args", '$tagged = wrap("note", null, ">");', "null-for-skipped-default"),
    ("php-default-and-named-args", '$tagged = wrap("note", close: ">");', None),
    ("php-default-and-named-args", 'function greet(?string $nick = null): string {\n    return $nick ?? "guest";\n}\n$hello = greet(null);', None),
    ("php-default-and-named-args", "$found = in_array(null, $xs, true);", None),
    ("php-variadics-and-spread", "$merged = $first + $second;", "plus-joins-lists"),
    ("php-variadics-and-spread", "$merged = $first + [3, 4];", "plus-joins-lists"),
    ("php-variadics-and-spread", "$merged = [...$first, ...$second];", None),
    ("php-variadics-and-spread", "function f(int ...$xs): int {\n    $sum = 0;\n    foreach ($xs as $x) {\n        $sum = $sum + $x;\n    }\n    return $sum;\n}", None),
    ("php-docblocks", 'function f(array $xs): int {\n    "Sum of ints.";\n    return 0;\n}', "docstring-in-body"),
    ("php-docblocks", "/**\n * @param list<int> $xs\n */\nfunction f(array $xs): int {\n    return 0;\n}", None),
    ("php-python-inverse-friends", "function f($item, $list = null) {\n    $list ??= [];\n    $list[] = $item;\n    return $list;\n}", "null-default-defence"),
    ("php-python-inverse-friends", "function f($item, $list = null) {\n    if ($list === null) {\n        $list = [];\n    }\n    $list[] = $item;\n    return $list;\n}", "null-default-defence"),
    ("php-python-inverse-friends", 'function f(?string $nick = null): string {\n    return $nick ?? "guest";\n}', None),
    ("php-python-inverse-friends", "function f($xs) {\n    $xs[0] = 0;\n}\nf($raw);", "in-place-change-is-lost"),
    ("php-python-inverse-friends", 'function f(): void {\n    echo "hi";\n}', None),
    ("php-python-inverse-friends", "function f($xs) {\n    $xs[0] = 0;\n    return $xs;\n}\n$clean = f($raw);", None),
    ("php-references", "foreach ($prices as $price) {\n    $price = $price * 2;\n}", "loop-variable-is-a-copy"),
    ("php-references", "foreach ($prices as &$price) {\n    $price = $price * 2;\n}\nunset($price);", None),
    ("php-references", "foreach ($prices as $i => $price) {\n    $prices[$i] = $price * 2;\n}", None),
    ("php-references", "function bump($n) {\n    return $n + 1;\n}\nbump($count);", "copy-parameter-change-is-lost"),
    ("php-references", "function bump($n) {\n    $n++;\n}\nbump($count);", "copy-parameter-change-is-lost"),
    ("php-references", "function bump(&$n) {\n    $n++;\n}\nbump($count);", None),
    ("php-references", "function bump($n) {\n    return $n + 1;\n}\n$count = bump($count);", None),
    ("php-closures-use", "$tick = function () use ($count) {\n    $count++;\n    return $count;\n};", "use-copy-cannot-count"),
    ("php-closures-use", "$tick = function () use ($count) {\n    $count += 1;\n    return $count;\n};", "use-copy-cannot-count"),
    ("php-closures-use", "$tick = function () use (&$count) {\n    $count++;\n    return $count;\n};", None),
    ("php-closures-use", "$fns = [];\nforeach ($bases as $base) {\n    $fns[] = function () use (&$base) {\n        return $base * 10;\n    };\n}", "loop-closure-shares-reference"),
    ("php-closures-use", "$fns = [];\nforeach ($bases as $base) {\n    $fns[] = function () use ($base) {\n        return $base * 10;\n    };\n}", None),
    ("php-arrow-fn", "$addK = function ($x) {\n    return $x + $k;\n};", "closure-without-use"),
    ("php-arrow-fn", "$addK = fn($x) => $x + $k;", None),
    ("php-arrow-fn", "$add = fn($price) => $total += $price;", "arrow-assignment-stays-inside"),
    ("php-arrow-fn", "$add = fn($price) => $total = $total + $price;", "arrow-assignment-stays-inside"),
    ("php-arrow-fn", "$add = fn($sum, $price) => $sum + $price;\nforeach ($prices as $price) {\n    $total = $add($total, $price);\n}", None),
    ("php-callables", "$loud = applyTo(strtoupper, $word);", "bare-function-name"),
    ("php-callables", "$loud = applyTo(strtoupper(...), $word);", None),
    ("php-callables", "$loud = applyTo('strtoupper', $word);", None),
    ("php-callables", "$tagged = wrap(text: $word, close: \">\");", None),
    ("php-callables", "function each(callable $f, array $xs): array {\n    return map($f, $xs);\n}", "python-map"),
    ("php-callables", "function each(callable $f, array $xs): array {\n    $out = [];\n    foreach ($xs as $x) {\n        $out[] = $f($x);\n    }\n    return $out;\n}", None),
    ("php-array-inspection", "if (array_search($who, $queue)) {\n    $position = array_search($who, $queue);\n} else {\n    $position = -1;\n}", "search-result-as-condition"),
    ("php-array-inspection", "$position = array_search($who, $queue) ? array_search($who, $queue) : -1;", "search-result-as-condition"),
    ("php-array-inspection", "$found = array_search($who, $queue);\n$position = $found !== false ? $found : -1;", None),
    ("php-array-inspection", "$hits = 0;\nforeach ($typed as $t) {\n    if (in_array($t, $allowed)) {\n        $hits++;\n    }\n}", "in-array-without-strict"),
    ("php-array-inspection", "$hits = 0;\nforeach ($typed as $t) {\n    if (in_array($t, $allowed, true)) {\n        $hits++;\n    }\n}", None),
    ("php-array-transform", "$kept = array_filter($scores, fn($s) => $s >= 50);", "filter-keeps-keys"),
    ("php-array-transform", "$kept = array_values(array_filter($scores, fn($s) => $s >= 50));", None),
    ("php-array-transform", "$tmp = array_filter($scores, fn($s) => $s >= 50);\n$kept = array_values($tmp);", None),
    ("php-array-transform", "$size = reduce(fn($carry, $w) => $carry + strlen($w), $words, 0);", "python-reduce"),
    ("php-array-transform", "$size = array_reduce($words, fn($carry, $w) => $carry + strlen($w), 0);", None),
    ("php-array-transform", "$doubled = array_map($prices, fn($p) => $p * 2);", None),
    ("php-array-sorting", "$scores = sort($scores);\n$lowest = $scores[0];", "sort-result-assigned"),
    ("php-array-sorting", "$stock = asort($stock);", "sort-result-assigned"),
    ("php-array-sorting", "sort($scores);\n$lowest = $scores[0];", None),
    ("php-array-sorting", "$lowest = sorted($scores)[0];", "python-sorted"),
    ("php-array-sorting", "usort($people, key: fn($p) => $p[\"age\"]);", "sort-key-argument"),
    ("php-array-sorting", "usort($people, fn($a, $b) => $a[\"age\"] <=> $b[\"age\"]);", None),
    ("php-array-sorting", "$label = str_pad($s, 5, pad_type: STR_PAD_LEFT);", None),
    ("php-array-combining", "$settings = $defaults + $overrides;", "plus-right-side-wins"),
    ("php-array-combining", "$settings = $overrides + $defaults;", None),
    ("php-array-combining", "$total = $defaults + 1;", None),
    ("php-array-combining", "$byId = array_combine(...zip($ids, $names));", "python-zip"),
    ("php-array-combining", "$byId = array_column($rows, \"name\", \"id\");", None),
    ("php-regex", "preg_match('/(?P<year>\\d{4})/', $stamp, $m);\n$year = (int) $m->group('year');", "match-object-group"),
    ("php-regex", "preg_match('/(?<year>\\d{4})/', $stamp, $m);\n$year = (int) $m['year'];", None),
    ("php-regex", "$masked = preg_replace('/' . re.escape($needle) . '/', '***', $text);", "python-re-escape"),
    ("php-regex", "$masked = preg_replace('/' . preg_quote($needle, '/') . '/', '***', $text);", None),
    ("php-regex", "$m = re.search('(\\d+)-(\\d+)', $range);", "python-re-functions"),
    ("php-regex", "preg_match('^(\\d+)-(\\d+)$', $range, $m);\n$upper = (int) $m[2];", None),
    ("capstone-php-semver-normalize", "function normalize(string $version): ?string {\n    return $version . \".0\" * 2;\n}", "string-times-int"),
    ("capstone-php-semver-normalize", "function normalize(string $version): ?string {\n    return $version . str_repeat(\".0\", 2);\n}", None),
    ("capstone-php-semver-normalize", "function normalize(string $version): ?string {\n    return $version . '.0' * 2;\n}", "string-times-int"),
    ("capstone-php-semver-normalize", "$pad = 2 * '.0';", "string-times-int"),
    ("capstone-php-semver-normalize", "$total = $price * 2;", None),
    ("capstone-php-semver-normalize", "if ($version->startswith('dev-')) {\n    return 'dev-' . substr($version, 4);\n}", "string-method-call"),
    ("capstone-php-semver-normalize", "if (strtolower(substr($version, 0, 4)) === 'dev-') {\n    return 'dev-' . substr($version, 4);\n}", None),
    ("php-classes-and-objects", "class Point {\n    public function __construct(int $x) {\n        $this->x = $x;\n    }\n}", "assign-in-constructor-body"),
    ("php-classes-and-objects", "class Point {\n    public function __construct(public int $x) {}\n}", None),
    ("php-classes-and-objects", "class Point {\n    public function __init__(int $x) {\n    }\n}", "python-init-name"),
    ("php-classes-and-objects", "class Rect {\n    public function __construct(public int $width, public int $height) {}\n\n    public function area(): int {\n        return $width * $height;\n    }\n}", "property-without-this"),
    ("php-classes-and-objects", "class Rect {\n    public function __construct(public int $width, public int $height) {}\n\n    public function area(): int {\n        return $this->width * $this->height;\n    }\n}", None),
    ("php-value-and-handle-model", "function relabel(Tag $tag, string $label): void {\n    $tag = new Tag($label);\n}", "reassign-object-parameter"),
    ("php-value-and-handle-model", "function relabel(Tag $tag, string $label): void {\n    $tag->label = $label;\n}", None),
    ("php-value-and-handle-model", "$edited = $team;\n$edited[0]->score = 9;", "array-copy-shares-objects"),
    ("php-value-and-handle-model", "$edited = $team;\n$edited[0] = clone $team[0];\n$edited[0]->score = 9;", None),
    ("php-value-and-handle-model", "$edited = deepcopy($team);\n$edited[0]->score = 9;", "python-copy-module"),
    ("php-visibility", "class Wallet {\n    public function __construct(public int $_balance) {}\n\n    public function getBalance(): int {\n        return $this->_balance;\n    }\n}", "public-promoted-state"),
    ("php-visibility", "class Wallet {\n    public function __construct(private int $balance) {}\n\n    public function getBalance(): int {\n        return $this->balance;\n    }\n}", None),
    ("php-visibility", "class Money {\n    public function __construct(private int $cents) {}\n\n    public function cents(): int {\n        return $this->cents;\n    }\n\n    public function plus(Money $other): Money {\n        return new Money($this->cents + $other->cents());\n    }\n}", "getter-on-same-class"),
    ("php-visibility", "class Money {\n    public function __construct(private int $cents) {}\n\n    public function cents(): int {\n        return $this->cents;\n    }\n\n    public function plus(Money $other): Money {\n        return new Money($this->cents + $other->cents);\n    }\n}", None),
    ("php-static-and-class-constants", "class Dial {\n    const MAX = 10;\n\n    public function cap(int $n): int {\n        return $n > $this->MAX ? $this->MAX : $n;\n    }\n}", "constant-through-this"),
    ("php-static-and-class-constants", "class Dial {\n    const MAX = 10;\n\n    public function cap(int $n): int {\n        return $n > self::MAX ? self::MAX : $n;\n    }\n}", None),
    ("php-static-and-class-constants", "class Point {\n    public function __construct(public int $x, public int $y) {}\n\n    public function fromString(string $s): Point {\n        $parts = explode(\",\", $s);\n        return new Point((int) $parts[0], (int) $parts[1]);\n    }\n}", "factory-not-static"),
    ("php-static-and-class-constants", "class Point {\n    public function __construct(public int $x, public int $y) {}\n\n    public static function fromString(string $s): Point {\n        $parts = explode(\",\", $s);\n        return new Point((int) $parts[0], (int) $parts[1]);\n    }\n}", None),
    ("php-namespaces", "namespace App\\Http;\n\n$user = new User($who);", "bare-class-in-namespace"),
    ("php-namespaces", "namespace App\\Http;\n\nuse App\\Models\\User;\n\n$user = new User($who);", None),
    ("php-namespaces", "namespace App;\n\n$price = new Money($cents);", "bare-class-in-namespace"),
    ("php-namespaces", "namespace App;\n\n$price = new \\Money($cents);", None),
    ("php-include-and-autoload", "require_once 'helper';\n\n$slug = slugify($title);", "require-without-extension"),
    ("php-include-and-autoload", "require 'helper.php';\n\n$slug = slugify($title);", "plain-require-twice"),
    ("php-include-and-autoload", "require_once 'helper.php';\n\n$slug = slugify($title);", None),
    ("php-include-and-autoload", "$loader = function (string $class): void {\n};\nrequire_once \"src/Models/User.php\";\nspl_autoload_register($loader);", "eager-class-require"),
    ("php-include-and-autoload", "$loader = function (string $class): void {\n    $path = \"src/\" . str_replace(\"\\\\\", \"/\", substr($class, 4)) . \".php\";\n    require $path;\n};\nspl_autoload_register($loader);", None),
    ("php-nullsafe", "$email = $order && $order->customer() && $order->customer()->email;", "and-chain-returns-bool"),
    ("php-nullsafe", "$email = $order?->customer()?->email;", None),
    ("php-nullsafe", "$sendTo = $order->customer()->email ?? \"none\";", "coalesce-over-method-call"),
    ("php-nullsafe", "$sendTo = $order?->customer()?->email ?? \"none\";", None),
    ("php-json", "$data = json_decode($payload);\n$who = $data[\"user\"][\"name\"];", "decode-without-assoc"),
    ("php-json", "$data = json_decode($payload, true);\n$who = $data[\"user\"][\"name\"];", None),
    ("php-json", "$kept = json_encode(array_filter($scores, fn($s) => $s >= 50));", "encode-filter-keeps-keys"),
    ("php-json", "$kept = json_encode(array_values(array_filter($scores, fn($s) => $s >= 50)));", None),
    ("php-json", "$data = loads($payload);\n$who = $data[\"user\"][\"name\"];", "python-json-module"),
    ("php-files-and-streams", "$handle = fopen($path, \"r\");\n$count = 0;\nforeach ($handle as $line) {\n    $count++;\n}\nfclose($handle);", "foreach-over-handle"),
    ("php-files-and-streams", "$handle = fopen($path, \"r\");\n$count = 0;\nwhile (($line = fgets($handle)) !== false) {\n    $count++;\n}\nfclose($handle);", None),
    ("php-files-and-streams", "$path = sys_get_temp_dir() . \"/list.txt\";\nfile_put_contents($path, \"$first\\n$second\\n\");\n$lines = file($path);", "file-keeps-newlines"),
    ("php-files-and-streams", "$path = sys_get_temp_dir() . \"/list.txt\";\nfile_put_contents($path, \"$first\\n$second\\n\");\n$lines = file($path, FILE_IGNORE_NEW_LINES);", None),
    ("php-files-and-streams", "$f = open($path);\n$lines = 0;", "python-open"),
    ("php-error-output-reading", "function cost(array $row): int {\n    return $row[\"price\"] * @$row[\"qty\"];\n}", "silence-with-at"),
    ("php-error-output-reading", "function cost(array $row): int {\n    return $row[\"price\"] * ($row[\"qty\"] ?? 1);\n}", None),
    ("php-output-escaping", "echo \"<p>Hello, \" . strip_tags($user) . \"</p>\";", "strip-tags-not-escaping"),
    ("php-output-escaping", "$link = \"<a title='\" . str_replace(\"'\", \"&#x27;\", $title) . \"'>profile</a>\";", "hand-made-entity"),
    ("php-output-escaping", "$slug = str_replace(\" \", \"-\", $title);", None),
    ("php-output-escaping", "echo \"<p>Hello, \" . html.escape($user) . \"</p>\";", "python-html-escape"),
    ("php-output-escaping", "echo \"<p>Hello, \" . htmlspecialchars($user) . \"</p>\";", None),
    ("php-psr4-autoloader", "$loader = function (string $class): void {\n    $prefix = \"App\";\n    if (!str_starts_with($class, $prefix)) {\n        return;\n    }\n};", "prefix-without-backslash"),
    ("php-psr4-autoloader", "$loader = function (string $class): void {\n    $prefix = \"App\\\\\";\n    if (!str_starts_with($class, $prefix)) {\n        return;\n    }\n    $path = \"src/\" . substr($class, 4) . \".php\";\n    if (file_exists($path)) {\n        require $path;\n    }\n};", None),
    ("php-psr4-autoloader", "$loader = function (string $class) use ($prefixes): void {\n    foreach ($prefixes as $prefix => $dir) {\n        require $dir . substr($class, strlen($prefix)) . \".php\";\n    }\n};", "require-without-check"),
    ("capstone-php-classloader-psr4", "if (file_exists($file = $dir . $pathEnd) && realpath($file) === getcwd() . '/' . $file) {\n    return $file;\n}", "realpath-keeps-case"),
    ("capstone-php-classloader-psr4", "if (file_exists($file = $dir . $pathEnd) && in_array(basename($file), scandir(dirname($file)), true)) {\n    return $file;\n}", None),
    ("php-inheritance-and-abstract", "class Dog extends Animal {\n    public function __construct(string $name, private int $legs) {\n        super()->__construct($name);\n    }\n}", "python-super"),
    ("php-inheritance-and-abstract", "class Dog extends Animal {\n    public function __construct(string $name, private int $legs) {\n        parent::__init__($name);\n    }\n}", "parent-init"),
    ("php-inheritance-and-abstract", "class Dog extends Animal {\n    public function __construct(string $name, private int $legs) {\n        parent::__construct($name);\n    }\n}", None),
    ("php-interfaces", "class Greeter extends Protocol {\n    public function greet(string $who): string {\n        return $who;\n    }\n}", "python-protocol"),
    ("php-interfaces", "interface Shape {\n    public function area(): int;\n}\n\nclass Rect {\n    public function area(): int {\n        return 1;\n    }\n}", "method-without-implements"),
    ("php-interfaces", "interface Shape {\n    public function area(): int;\n}\n\nclass Rect implements Shape {\n    public function area(): int {\n        return 1;\n    }\n}", None),
    ("php-traits", "class SlugMixin {\n    public function slug(): string {\n        return strtolower($this->title);\n    }\n}\n\nclass Article extends SlugMixin {\n    public function __construct(public string $title) {}\n}", "mixin-as-base-class"),
    ("php-traits", "class Article {\n    use Sluggable;\n\n    public function __construct(public string $title) {}\n}", None),
    ("php-traits", "class Greeter {\n    use English, Spanish;\n}", "trait-collision-unresolved"),
    ("php-traits", "class Greeter {\n    use English, Spanish {\n        Spanish::hi insteadof English;\n        English::hi as other;\n    }\n}", None),
    ("php-late-static-binding", "class Model {\n    public static function create(int $id): self {\n        return new self($id);\n    }\n}", "new-self-in-factory"),
    ("php-late-static-binding", "class Model {\n    public static function create($cls, int $id) {\n        return new $cls($id);\n    }\n}", "python-classmethod-cls"),
    ("php-late-static-binding", "class Model {\n    public static function create(int $id): static {\n        return new static($id);\n    }\n}", None),
    ("php-magic-methods", "class Quantity {\n    public function __str__(): string {\n        return \"x\";\n    }\n}", "python-dunder-str"),
    ("php-magic-methods", "class Record {\n    public function __getattr__(string $key) {\n        return $this->fields[$key] ?? null;\n    }\n}", "python-dunder-getattr"),
    ("php-magic-methods", "class Record {\n    public function __get(string $key) {\n        return $this->fields[$key];\n    }\n}", "get-without-default"),
    ("php-magic-methods", "class Record {\n    public function __get(string $key) {\n        return $this->fields[$key] ?? null;\n    }\n}", None),
    ("php-signature-variance", "class Walker extends Vet {\n    public function treat(Dog $p): string {\n        return $p->name . \": walked\";\n    }\n}", "narrowed-parameter"),
    ("php-signature-variance", "class Walker extends Vet {\n    public function treat(Pet $p): string {\n        return parent::treat($p);\n    }\n}", None),
    ("php-signature-variance", "class Rescue extends Shelter {\n    public function adopt(string $name) {\n        return new Pet($name);\n    }\n}", "dropped-return-type"),
    ("php-signature-variance", "class Rescue extends Shelter {\n    public function adopt(string $name): Pet {\n        return new Pet($name);\n    }\n}", None),
    ("php-anonymous-classes", "$lines = [];\ncheckout($items, function ($msg) use (&$lines) {\n    $lines[] = $msg;\n});", "closure-for-interface"),
    ("php-anonymous-classes", "class FixedClock implements Clock {\n    public function now(): int {\n        return 100;\n    }\n}\n$clock = new FixedClock();", "named-throwaway-class"),
    ("php-anonymous-classes", "$clock = new class(100) implements Clock {\n    public function __construct(private int $t) {}\n\n    public function now(): int {\n        return $this->t;\n    }\n};", None),
    ("php-object-callables", "class Price {\n    public function all($xs) {\n        return array_map($this->format, $xs);\n    }\n}", "property-not-method"),
    ("php-object-callables", "class Price {\n    public function all($xs) {\n        return array_map($this->format(...), $xs);\n    }\n}", None),
    ("php-object-callables", "class Price {\n    public function all() {\n        return array_map(fn($x) => $x * 2, $this->items);\n    }\n}", None),
    ("php-object-callables", "class Price {\n    public function all() {\n        return array_map('strtoupper', $this->items);\n    }\n}", None),
    ("php-closure-binding", "function cents_of(Wallet $w): int {\n    return $w->cents;\n}", "private-read-from-outside"),
    ("php-closure-binding", "function cents_of(Wallet $w): int {\n    $read = fn() => $this->cents;\n    return Closure::bind($read, $w, Wallet::class)();\n}", None),
    ("php-closure-binding", "class Maths {\n    public function doubler() {\n        return fn(int $n) => $n * 2;\n    }\n}", "closure-keeps-this"),
    ("php-closure-binding", "class Maths {\n    public function doubler() {\n        return static fn(int $n) => $n * 2;\n    }\n}", None),
    ("php-exceptions", "try {\n    $qty = parse_qty($input);\n} catch (ValueError $e) {\n    $qty = 0;\n}", "python-valueerror"),
    ("php-exceptions", "try {\n    $qty = parse_qty($input);\n} catch (InvalidArgumentException $e) {\n    $qty = 0;\n}", None),
    ("php-exceptions", "function safe_area($w, $h): int {\n    try {\n        return area($w, $h);\n    } catch (Exception $e) {\n        return -1;\n    }\n}", "exception-misses-error"),
    ("php-exceptions", "function safe_area($w, $h): int {\n    try {\n        return area($w, $h);\n    } catch (TypeError $e) {\n        return -1;\n    }\n}", None),
    ("php-exceptions", "function port_of(string $s): int {\n    try {\n        return parse_port($s);\n    } catch (InvalidArgumentException $e) {\n        throw new RuntimeException(\"config error\");\n    }\n}", "rethrow-drops-cause"),
    ("php-exceptions", "function port_of(string $s): int {\n    try {\n        return parse_port($s);\n    } catch (InvalidArgumentException $e) {\n        throw new RuntimeException(\"config error\", 0, $e);\n    }\n}", None),
    ("php-attributes", "class Since {\n    public function __construct(public int $version) {}\n}\n\nclass Api {\n    #[Since(8)]\n    public function users(): string {\n        return \"list\";\n    }\n}", "attribute-class-unmarked"),
    ("php-attributes", "#[Attribute]\nclass Since {\n    public function __construct(public int $version) {}\n}\n\nclass Api {\n    #[Since(8)]\n    public function users(): string {\n        return \"list\";\n    }\n}", None),
    ("php-attributes", "function route_of(string $class, string $method): string {\n    return (new $class())->$method();\n}", "attribute-never-read"),
    ("php-attributes", "function route_of(string $class, string $method): string {\n    $found = (new ReflectionMethod($class, $method))->getAttributes(Route::class);\n    return count($found) === 0 ? \"\" : $found[0]->newInstance()->path;\n}", None),
    ("php-phpunit-first-test", "function test_add(): void {\n    assert(add(2, 3) === 5);\n}", "bare-test-function"),
    ("php-phpunit-first-test", "use PHPUnit\\Framework\\TestCase;\n\nclass AddTest extends TestCase {\n    public function testAddsTwoNumbers(): void {\n        $this->assertSame(5, add(2, 3));\n    }\n}", None),
    ("php-phpunit-first-test", "class DiscountTest extends TestCase {\n    public function testDiscount(): void {\n        assert(discount(100) === 90);\n    }\n}", "bare-assert-in-test"),
    ("php-phpunit-first-test", "class DiscountTest extends TestCase {\n    public function testDiscount(): void {\n        $this->assertSame(90, discount(100));\n    }\n}", None),
    ("php-phpunit-assertions", "class QtyTest extends TestCase {\n    public function testReadsAnInt(): void {\n        $this->assertEquals(3, parse_qty(\" 3 \"));\n    }\n}", "assert-equals-is-loose"),
    ("php-phpunit-assertions", "class QtyTest extends TestCase {\n    public function testReadsAnInt(): void {\n        $this->assertSame(3, parse_qty(\" 3 \"));\n    }\n}", None),
    ("php-phpunit-assertions", "class TotalTest extends TestCase {\n    public function testAdds(): void {\n        $this->assertAlmostEqual(0.3, total([0.1, 0.2]));\n    }\n}", "python-assert-almost-equal"),
    ("php-phpunit-assertions", "class TotalTest extends TestCase {\n    public function testAdds(): void {\n        $this->assertEqualsWithDelta(0.3, total([0.1, 0.2]), 0.0001);\n    }\n}", None),
    ("reading-unified-diffs", "function added_line(string $hunk): int {\n    $line = 1;\n    foreach (explode(\"\\n\", $hunk) as $text) {\n        if ($text[0] === \"+\") {\n            return $line;\n        }\n        $line++;\n    }\n    return -1;\n}", "counts-removed-lines"),
    ("reading-unified-diffs", "function added_line(string $hunk): int {\n    $line = 1;\n    foreach (explode(\"\\n\", $hunk) as $text) {\n        if ($text[0] === \"+\") {\n            return $line;\n        }\n        if ($text[0] === \" \") {\n            $line++;\n        }\n    }\n    return -1;\n}", None),
    ("reading-unified-diffs", "function cart_total(array $prices, int $percent_off): int {\n    $sum = array_sum($prices);\n    return $sum - intdiv($sum, 100) * $percent_off;\n}", "divide-before-multiply"),
    ("reading-unified-diffs", "function cart_total(array $prices, int $percent_off): int {\n    $sum = array_sum($prices);\n    return $sum - intdiv($sum * $percent_off, 100);\n}", None),
    ("capstone-php-laravel-pipeline", "function pipeline(array $pipes, Closure $destination): Closure {\n    return array_reduce($pipes, $carry, $destination);\n}", "reduce-without-reverse"),
    ("capstone-php-laravel-pipeline", "function pipeline(array $pipes, Closure $destination): Closure {\n    return array_reduce(array_reverse($pipes), $carry, $destination);\n}", None),
    ("php-error-plumbing", "function f(array $row, string $key, $d) {\n    try {\n        return $row[$key];\n    } catch (Exception $e) {\n        return $d;\n    }\n}", "catch-without-handler"),
    ("php-error-plumbing", "set_error_handler(function (int $s, string $m): bool {\n    throw new ErrorException($m);\n});\ntry {\n    $v = $row[$key];\n} catch (ErrorException $e) {\n    $v = 0;\n}\nrestore_error_handler();", None),
    ("php-error-plumbing", "load_plugins();\necho \"bye\";", "code-after-the-fatal"),
    ("php-error-plumbing", "register_shutdown_function(function () {\n    echo \"bye\";\n});\nload_plugins();", None),
    ("php-exception-design", "function f(array $users, int $id): string {\n    throw new NotFound(\"User $id not found\");\n}", "message-at-throw-site"),
    ("php-exception-design", "function f(array $users, int $id): string {\n    throw NotFound::forId($id);\n}", None),
    ("php-exception-design", "class UserNotFound extends RuntimeException {\n    public function __construct(int $id) {\n        parent::__construct(\"User $id not found\");\n    }\n}", "constructor-takes-the-id"),
    ("php-exception-design", "class UserNotFound extends RuntimeException {\n    public static function forId(int $id): self {\n        return new self(\"User $id not found\");\n    }\n}", None),
    ("php-generators", "function f($n) {\n    $out = [];\n    for ($i = 1; $i <= $n; $i++) {\n        $out[] = $i * $i;\n    }\n    return $out;\n}", "returns-a-built-list"),
    ("php-generators", "function f($n) {\n    for ($i = 1; $i <= $n; $i++) {\n        yield $i * $i;\n    }\n}", None),
    ("php-generators", "function f($a, $b) {\n    $out = [];\n    foreach (iterator_to_array(chain_all($a, $b), false) as $x) {\n        $out[] = $x;\n    }\n    return $out;\n}", None),
    ("php-generators", "function f($xs) {\n    foreach ($xs as $k => $v) {\n        yield [$k, $v];\n    }\n}", "yields-a-pair"),
    ("php-generators", "$all = iterator_to_array(chain_all($a, $b));", "keys-overwrite"),
    ("php-generators", "$all = iterator_to_array(chain_all($a, $b), false);", None),
    ("php-iterators-and-arrayaccess", "class Songs {\n    public function __len__() {\n        return 2;\n    }\n}", "python-protocol-method"),
    ("php-iterators-and-arrayaccess", "class Songs implements Countable {\n    public function count(): int {\n        return 2;\n    }\n}", None),
    ("php-iterators-and-arrayaccess", "class C {\n    public function offsetExists(mixed $o): bool {\n        return array_key_exists($o, $this->data);\n    }\n}", "exists-ignores-null"),
    ("php-numeric-edges", "try {\n    $n = intdiv($a, $b);\n} catch (ZeroDivisionError $e) {\n    $n = 0;\n}", "python-zerodivisionerror"),
    ("php-numeric-edges", "try {\n    $n = intdiv($a, $b);\n} catch (DivisionByZeroError $e) {\n    $n = 0;\n}", None),
    ("php-numeric-edges", "$r = fdiv($a, $b);", None),
    ("php-type-algebra", "function f(string $m): NoReturn {\n    throw new RuntimeException($m);\n}", "typing-module-name"),
    ("php-type-algebra", "function f(string $m): never {\n    throw new RuntimeException($m);\n}", None),
    ("php-type-algebra", "function f(?Countable $items): int {\n    return 0;\n}", "optional-of-one-interface"),
    ("php-type-algebra", "function f((Countable&Traversable)|null $items): int {\n    return 0;\n}", None),
    ("php-type-algebra", "function f(?string $name): int {\n    return 0;\n}", None),
    ("php-type-algebra", "function f(?Traversable $items): int {\n    return 0;\n}", "optional-of-one-interface"),
    ("php-coercion-rules", "function f($id) {\n    return $id;\n}", "untyped-passes-through"),
    ("php-coercion-rules", "function f(int|string $id) {\n    return $id;\n}", None),
    ("php-coercion-rules", "function f($cells) {\n    $out = [];\n    foreach ($cells as $c) {\n        $out[] = to_number($c);\n    }\n    return $out;\n}", None),
    ("php-coercion-rules", "$n = (float) $cell;", "float-cast-loses-the-int"),
    ("php-string-number-comparison", "function f(string $typed, int $stock): bool {\n    return $typed <= $stock;\n}", "compares-text-with-number"),
    ("php-string-number-comparison", "function f(string $typed, int $stock): bool {\n    return (int) $typed <= $stock;\n}", None),
    ("php-string-number-comparison", "function f(array $codes): array {\n    sort($codes);\n    return $codes;\n}", "default-sort-of-mixed-values"),
    ("php-string-number-comparison", "function f(array $codes): array {\n    usort($codes, fn($a, $b) => strcmp($a, $b));\n    return $codes;\n}", None),
    ("php-foreach-snapshot-and-ref-edges", "foreach ($tasks as $task) {\n    foreach ($deps[$task] ?? [] as $need) {\n        $tasks[] = $need;\n    }\n}", "by-value-foreach-walks-a-snapshot"),
    ("php-foreach-snapshot-and-ref-edges", "foreach ($prices as &$price) {\n    $prices[] = intdiv($price, 2);\n}", "by-ref-foreach-walks-the-live-array"),
    ("php-foreach-snapshot-and-ref-edges", "foreach ($prices as $price) {\n    $total += $price;\n}", None),
    ("php-copy-on-write-cost", "function f(array &$prices): int {\n    sort($prices);\n    return $prices[0];\n}", "reference-for-speed"),
    ("php-copy-on-write-cost", "function f(array $prices): int {\n    sort($prices);\n    return $prices[0];\n}", None),
    ("php-copy-on-write-cost", "$copy = [...$big];", "spread-makes-a-real-copy"),
    ("php-copy-on-write-cost", "$copy = $big;", None),
    ("php-copy-on-write-cost", "for ($i = 0; $i < $n; $i++) {\n    $out = array_merge($out, [$i]);\n}", "array-merge-accumulation"),
    ("php-copy-on-write-cost", "for ($i = 0; $i < $n; $i++) {\n    $out[] = $i;\n}", None),
    ("php-copy-on-write-cost", "function f(array $prices, int $i): int {\n    $prices[$i] -= 1;\n    return $prices[$i];\n}", "writes-a-by-value-parameter"),
    ("php-copy-on-write-cost", "function f(array $prices, int $i): int {\n    return $prices[$i] - 1;\n}", None),
    ("php-strict-types-boundaries", "function f(array $row): int {\n    return $row['qty'];\n}", "returns-the-raw-string"),
    ("php-strict-types-boundaries", "function f(array $row): int {\n    return (int) $row['qty'];\n}", None),
    ("php-strict-types-boundaries", "$t = total($form['qty'], $form['price']);", "passes-strings-from-a-strict-file"),
    ("php-strict-types-boundaries", "$t = total((int) $form['qty'], (int) $form['price']);", None),
    ("php-lazy-pipelines", "function lazy_map(callable $f, iterable $xs) {\n    return array_map($f, $xs);\n}", "eager-array-function"),
    ("php-lazy-pipelines", "function lazy_map(callable $f, iterable $xs) {\n    foreach ($xs as $k => $x) {\n        yield $k => $f($x);\n    }\n}", None),
    ("php-lazy-pipelines", "$all = iterator_to_array($lines);", "forces-the-stream"),
    ("php-lazy-pipelines", "foreach ($lines as $line) {\n    $amounts[] = (int) $line;\n}", "collects-every-item"),
    ("php-request-lifecycle-shared-nothing", "function f(string $path): int {\n    static $n = 0;\n    return ++$n;\n}", "static-counts-one-request"),
    ("php-request-lifecycle-shared-nothing", "function f(string $path): int {\n    global $requests;\n    return ++$requests;\n}", "global-counts-one-request"),
    ("php-request-lifecycle-shared-nothing", "function f(string $path): int {\n    $n = (int) file_get_contents($path) + 1;\n    file_put_contents($path, (string) $n);\n    return $n;\n}", None),
    ("php-python-contrast-review", "function f(array $a, array $b): array {\n    return $a + $b;\n}", "plus-is-a-union"),
    ("php-python-contrast-review", "function f(array $a, array $b): array {\n    return array_merge($a, $b);\n}", None),
    ("php-python-contrast-review", "function f(string $field): bool {\n    return (bool) $field;\n}", "bool-cast-drops-zero"),
    ("php-python-contrast-review", "function f(string $field): bool {\n    return $field !== '';\n}", None),
    ("php-python-contrast-review", "function f(array $xs): array {\n    return sort($xs);\n}", "returns-what-sort-returns"),
    ("php-python-contrast-review", "function f(array $xs): array {\n    sort($xs);\n    return $xs;\n}", None),
    ("capstone-php-laravel-lazy-collection", "$mapped = array_map($callback, $this->all());", "eager-step-in-a-collection"),
    ("capstone-php-laravel-lazy-collection", "foreach ($this as $key => $value) {\n    if ($count >= $limit) {\n        break;\n    }\n    yield $key => $value;\n    $count++;\n}", "count-then-break-pulls-one-more"),
    ("capstone-php-laravel-lazy-collection", "$iterator = $this->getIterator();\nwhile ($limit--) {\n    if (!$iterator->valid()) {\n        break;\n    }\n    yield $iterator->key() => $iterator->current();\n    if ($limit) {\n        $iterator->next();\n    }\n}", None),
])
def test_a_curriculum_habit_names_only_a_mistake_the_source_makes(concept, source, expected):
    habit = php.match_habit(source, HABITS[concept])
    assert (habit and habit["id"]) == expected
