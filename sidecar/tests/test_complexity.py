"""The complexity field: bounds parse, compare, and validate."""

from __future__ import annotations

from fractions import Fraction

import pytest

from pyladder_sidecar.complexity import (
    BoundError,
    compare,
    parse_bound,
    validate_complexity,
)


def cases(best, average, worst, when="any input"):
    return {"best": {"bound": best, "when": when},
            "average": {"bound": average, "when": when},
            "worst": {"bound": worst, "when": when}}


INSERTION_SORT = {
    "sizes": {"n": "len(items)"},
    "time": {
        "best": {"bound": "Θ(n)", "when": "items already sorted"},
        "average": {"bound": "Θ(n²)", "when": "items in random order"},
        "worst": {"bound": "Θ(n²)", "when": "items in reverse order"},
    },
    "space": cases("Θ(1)", "Θ(1)", "Θ(1)"),
    "why": "Each item walks left past every larger item before it.",
}


class DescribeParseBound:
    @pytest.mark.parametrize("text", [
        "Θ(1)", "O(n)", "Ω(n log n)", "Θ(n²)", "Θ(n^2)", "Θ(V + E)", "Θ(n·m)",
        "Θ(n × m)", "Θ(m·(V + E))", "Θ(2ⁿ)", "Θ(n·2ⁿ)", "Θ(n!)", "Θ(√n)",
        "Θ(sqrt(n))", "Θ(log² n)", "Θ(log(n))", "Θ(n^(3/2))", "Θ(n·m + k)",
    ])
    def test_accepts(self, text):
        parse_bound(text)

    @pytest.mark.parametrize(("text", "message"), [
        ("linear", "must look like"),
        ("Θ(len)", "len is not a size letter"),
        ("Θ(q)", "q is not a size letter"),
        ("Θ(2n)", "constant factor 2"),
        ("Θ(2·n)", "constant factor 2"),
        ("Θ(n + n²)", "drop it"),
        ("Θ(n + n)", "drop it"),
        ("Θ(n +)", "expected a term"),
        ("Θ(1ⁿ)", "constant"),
        ("Θ(n + 1)", "drop it"),
    ])
    def test_rejects(self, text, message):
        with pytest.raises(BoundError, match=message):
            parse_bound(text)

    def test_brackets_distribute(self):
        assert compare(parse_bound("Θ(m·(V + E))"), parse_bound("Θ(m·V + m·E)")) == "equal"

    def test_degree_is_the_dominant_power(self):
        assert parse_bound("Θ(n² + m log m)").expr.degree("n") == 2
        assert parse_bound("Θ(n^(3/2))").expr.degree("n") == Fraction(3, 2)
        assert parse_bound("Θ(n·m)").expr.degree("m") == 1
        assert parse_bound("Θ(n·2ⁿ)").expr.degree("n") is None


class DescribeCompare:
    @pytest.mark.parametrize(("a", "b", "result"), [
        ("Θ(n)", "Θ(n²)", "less"),
        ("Θ(n log n)", "Θ(n)", "greater"),
        ("Θ(n log n)", "Θ(n^(3/2))", "less"),
        ("Θ(n³)", "Θ(2ⁿ)", "less"),
        ("Θ(3ⁿ)", "Θ(2ⁿ)", "greater"),
        ("Θ(n!)", "Θ(3ⁿ)", "greater"),
        ("Θ(V + E)", "Θ(V·E)", "less"),
        ("Θ(n·m)", "Θ(n + m²)", "incomparable"),
        ("O(n)", "Θ(n)", "equal"),
    ])
    def test_orders_growth(self, a, b, result):
        assert compare(parse_bound(a), parse_bound(b)) == result


class DescribeValidateComplexity:
    def test_accepts_insertion_sort(self):
        assert validate_complexity(INSERTION_SORT) == []

    def test_rejects_a_non_dict(self):
        assert validate_complexity("O(n)") == ["complexity must be an object"]

    @pytest.mark.parametrize("key", ["sizes", "time", "space", "why"])
    def test_rejects_a_missing_key(self, key):
        broken = {k: v for k, v in INSERTION_SORT.items() if k != key}
        assert f"complexity.{key} is required" in validate_complexity(broken)

    def test_rejects_an_unknown_key(self):
        assert "complexity has unknown keys: cost" in validate_complexity({**INSERTION_SORT, "cost": 1})

    @pytest.mark.parametrize("case", ["best", "average", "worst"])
    def test_every_case_is_required(self, case):
        time = {k: v for k, v in INSERTION_SORT["time"].items() if k != case}
        assert f"complexity.time.{case} is required" in validate_complexity({**INSERTION_SORT, "time": time})

    def test_amortized_is_optional_and_checked(self):
        time = {**cases("Θ(1)", "Θ(1)", "Θ(n)"), "amortized": {"bound": "Θ(1)", "when": "over many appends"}}
        ok = {**INSERTION_SORT, "time": time}
        assert validate_complexity(ok) == []

    def test_when_must_name_the_input(self):
        time = {**INSERTION_SORT["time"], "worst": {"bound": "Θ(n²)", "when": " "}}
        assert "complexity.time.worst.when must say which input gives this case" in \
            validate_complexity({**INSERTION_SORT, "time": time})

    def test_best_may_not_beat_worst(self):
        broken = {**INSERTION_SORT, "time": cases("Θ(n²)", "Θ(n²)", "Θ(n)")}
        problems = validate_complexity(broken)
        assert "complexity.time: average grows faster than worst" in problems

    def test_order_check_skips_non_exact_bounds(self):
        ok = {**INSERTION_SORT, "time": cases("O(n²)", "Θ(n²)", "Θ(n)")}
        assert "complexity.time: best grows faster than average" not in validate_complexity(ok)

    def test_reports_a_bad_bound_with_its_path(self):
        time = {**INSERTION_SORT["time"], "best": {"bound": "Θ(2n)", "when": "sorted"}}
        assert "complexity.time.best.bound: constant factor 2; drop constants" in \
            validate_complexity({**INSERTION_SORT, "time": time})

    def test_rejects_undefined_letter(self):
        broken = {**INSERTION_SORT, "space": cases("Θ(k)", "Θ(k)", "Θ(k)")}
        assert "complexity uses k, which sizes does not define" in validate_complexity(broken)

    def test_rejects_unused_size(self):
        broken = {**INSERTION_SORT, "sizes": {"n": "len(items)", "m": "unused"}}
        assert "complexity.sizes defines m, which no bound uses" in validate_complexity(broken)

    def test_rejects_letter_outside_vocabulary(self):
        broken = {**INSERTION_SORT, "sizes": {"n": "len(items)", "q": "queries"}}
        assert "complexity.sizes defines q, which is not a size letter (n m k L V E d w)" in validate_complexity(broken)

    def test_superscript_exponent_counts_as_use(self):
        ok = {**INSERTION_SORT, "time": cases("Θ(2ⁿ)", "Θ(2ⁿ)", "Θ(2ⁿ)")}
        assert validate_complexity(ok) == []

    def test_rejects_an_empty_why(self):
        assert "complexity.why must not be empty" in validate_complexity({**INSERTION_SORT, "why": " "})

    def test_accepts_na_for_both(self):
        ok = {"sizes": {}, "time": "n/a", "space": "n/a", "why": "A type annotation runs no code."}
        assert validate_complexity(ok) == []

    def test_na_must_be_both_or_neither(self):
        broken = {**INSERTION_SORT, "time": "n/a"}
        assert "complexity.time and complexity.space must both be n/a, or neither" in validate_complexity(broken)

    def test_alternatives_need_only_worst(self):
        ok = {**INSERTION_SORT, "alternatives": [{
            "approach": "sorted(items)", "note": "Timsort; also Θ(n) on sorted data.",
            "time": {"worst": {"bound": "Θ(n log n)", "when": "any input"}},
            "space": {"worst": {"bound": "Θ(n)", "when": "any input"}},
        }]}
        assert validate_complexity(ok) == []

    def test_alternative_letters_must_be_defined(self):
        broken = {**INSERTION_SORT, "alternatives": [{
            "approach": "x", "note": "y",
            "time": {"worst": {"bound": "Θ(k log k)", "when": "any"}},
            "space": {"worst": {"bound": "Θ(1)", "when": "any"}},
        }]}
        assert "complexity uses k, which sizes does not define" in validate_complexity(broken)


class DescribeValidatorNeverRaises:
    def test_zero_denominator_is_a_problem_not_a_crash(self):
        with pytest.raises(BoundError, match="denominator"):
            parse_bound("Θ(n^(1/0))")

    def test_zero_denominator_inside_a_field_is_reported(self):
        time = {**INSERTION_SORT["time"], "best": {"bound": "Θ(n^(1/0))", "when": "x"}}
        problems = validate_complexity({**INSERTION_SORT, "time": time})
        assert any("denominator" in p for p in problems)

    @pytest.mark.parametrize("value", [None, 3, "ab", {"approach": "x"}])
    def test_alternatives_must_be_a_list(self, value):
        assert "complexity.alternatives must be a list" in \
            validate_complexity({**INSERTION_SORT, "alternatives": value})
