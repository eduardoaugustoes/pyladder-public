"""Measure how a function's running time grows, to check a claimed bound.

Used by the complexity backfill: a claim like "s.count(sub) is O(n)" is checked
by running it at growing sizes, not only by reading it (memory: verify by
re-deriving). Best-of-``repeats`` timing keeps one slow run from bending the fit.
"""

from __future__ import annotations

import math
import time
from collections.abc import Callable
from typing import Any


def _best_time(fn: Callable[[Any], Any], make_input: Callable[[int], Any], n: int,
               repeats: int) -> float:
    """Best of ``repeats`` runs, each on a FRESH input built outside the timer.

    Reusing one input let a function that empties or sorts its argument be
    timed on the already-changed copy: a quadratic in-place removal once
    measured -0.18.
    """
    best = math.inf
    for _ in range(repeats):
        data = make_input(n)
        start = time.perf_counter()
        fn(data)
        best = min(best, time.perf_counter() - start)
    return best


def fitted_exponent(fn: Callable[[Any], Any], make_input: Callable[[int], Any],
                    sizes: tuple[int, ...] = (1_000, 4_000, 16_000), repeats: int = 5) -> float:
    """Least-squares slope of log(time) on log(size): ~1 linear, ~2 quadratic."""
    xs = [math.log(n) for n in sizes]
    ys = [math.log(_best_time(fn, make_input, n, repeats)) for n in sizes]
    mx, my = sum(xs) / len(xs), sum(ys) / len(ys)
    return sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / sum((x - mx) ** 2 for x in xs)
