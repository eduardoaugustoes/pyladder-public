"""Run many independent grades at once, and get the results back in input order.

A grade spends its time waiting on a child process (php, a Python sandbox,
``docker exec``), so threads overlap that wait. The sweeps that replay every
atom and the briefing verifier use this. ``pool.map`` returns the results in
the order of the inputs, so a report built from them is the same at any worker
count.
"""

from __future__ import annotations

import os
from collections.abc import Callable, Iterable
from concurrent.futures import ThreadPoolExecutor

#: Set to a positive integer to choose the worker count; ``1`` runs serially.
WORKERS_ENV = "PYLADDER_WORKERS"
MAXIMUM_DEFAULT_WORKERS = 8


def workers() -> int:
    """``PYLADDER_WORKERS`` if set, else ``min(8, cpu_count - 2)``, never below 1."""
    named = os.environ.get(WORKERS_ENV, "").strip()
    if named:
        return max(1, int(named))
    return max(1, min(MAXIMUM_DEFAULT_WORKERS, (os.cpu_count() or 1) - 2))


def ordered_map[Item, Result](function: Callable[[Item], Result], items: Iterable[Item]) -> list[Result]:
    """``[function(item) for item in items]``, run on up to :func:`workers` threads."""
    pending = list(items)
    count = min(workers(), len(pending))
    if count <= 1:
        return [function(item) for item in pending]
    with ThreadPoolExecutor(max_workers=count) as pool:
        return list(pool.map(function, pending))
