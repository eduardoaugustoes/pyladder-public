"""fitted_exponent tells linear from quadratic by running the code."""

from __future__ import annotations

import importlib.util
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
_spec = importlib.util.spec_from_file_location("growth", REPO / "sidecar" / "tools" / "growth.py")
assert _spec is not None and _spec.loader is not None
growth = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(growth)


def test_linear_is_near_one():
    e = growth.fitted_exponent(lambda s: s.count("a"), lambda n: "b" * n,
                               sizes=(100_000, 400_000, 1_600_000))
    assert 0.7 < e < 1.3


def test_quadratic_is_near_two():
    def pairs(xs):
        return sum(1 for a in xs for b in xs if a < b)
    e = growth.fitted_exponent(pairs, lambda n: list(range(n)), sizes=(200, 400, 800), repeats=3)
    assert 1.7 < e < 2.3


def test_each_run_gets_a_fresh_input():
    """A function that empties its input must not be timed on the emptied copy."""
    def drain(xs):
        while xs:
            xs.pop()
    e = growth.fitted_exponent(drain, lambda n: list(range(n)), sizes=(50_000, 200_000, 800_000))
    assert 0.7 < e < 1.3
