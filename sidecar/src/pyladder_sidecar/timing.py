"""The timing-ratio grader (engine item E17).

A ``run`` or ``hhvm-run`` atom that teaches a speed-up (#118: stop copying an
array inside a hot loop; #135, #157: the Hack forms) also holds the answer to
its speed, against the atom's own slow version::

    "timing": {"new": "for ($i = 0; $i < 800; $i++) { first($rows); }",
               "old": "for ($i = 0; $i < 800; $i++) { old_first($rows); }",
               "max_ratio": 0.25}

``old`` calls the slow version, which the atom defines (in ``setup`` for PHP,
in a fixture file for Hack); ``new`` calls the learner's. Both are
statements run where the checks run, so they read setup's variables and call
names as a check does. Once every check has passed, the runner times them in
turn, ``new`` then ``old``, for :data:`ROUNDS` rounds (``hrtime`` in PHP,
``microtime`` in Hack, which has no usable ``hrtime``), and reports the
seconds of each round as the verdict's ``timing``.

The grade compares the fastest round of each, so one scheduling hiccup does
not decide it, and passes only when ``new / old < max_ratio``. The design
allows two thresholds and nothing else: 0.25 for a quadratic fix and 0.75
for overlapped waits (course design §6; runtime-and-performance.md §4).
Never an absolute time: the machine that grades is not the machine that
wrote the atom, and the HHVM container runs emulated. The old version must
take at least :data:`MIN_OLD_SECONDS`, or the ratio is noise; a shorter one is
the atom's fault. The learner is told the ratio, never a time.

A timed atom needs checks: speed alone would pass a fast wrong answer. A
memoizing answer can beat the ratio on its second round; an atom where that
matters bans ``static`` with a tree check. The APPLY path (``collect_all``)
is never timed.
"""

from __future__ import annotations

from dataclasses import replace
from typing import Any

from pyladder_sidecar.plugins.base import GradeResult, RunVerdict

KEY = "timing"
#: The routes whose runner times (``runner.php``, ``runner.hack``).
ROUTES = ("run", "hhvm-run")
#: The design's two thresholds: a quadratic fix, overlapped waits.
THRESHOLDS = (0.25, 0.75)
#: Rounds of each statement the runner times.
ROUNDS = 3
#: The old version's fastest round must take at least this long.
MIN_OLD_SECONDS = 0.1
SIDES = ("new", "old")


def max_ratio(run_spec: dict[str, Any]) -> float:
    return float(run_spec[KEY]["max_ratio"])


def spec_problems(atom: dict[str, Any]) -> list[str]:
    """Every reason an atom's ``timing`` cannot be graded; [] for an untimed atom."""
    run_spec = atom.get("run_spec")
    if not isinstance(run_spec, dict) or KEY not in run_spec:
        return []
    if atom.get("grader_type") not in ROUTES:
        return ["timing belongs to a run or hhvm-run atom only"]
    spec = run_spec[KEY]
    if not isinstance(spec, dict):
        return ["run_spec.timing must be {new, old, max_ratio}"]
    problems = []
    stray = sorted(set(spec) - {*SIDES, "max_ratio"})
    if stray:
        problems.append(f"run_spec.timing holds only new, old and max_ratio, not {stray}")
    for side in SIDES:
        value = spec.get(side)
        if not isinstance(value, str) or not value.strip():
            problems.append(f"run_spec.timing.{side} must be a statement to time")
    ratio = spec.get("max_ratio")
    if isinstance(ratio, bool) or ratio not in THRESHOLDS:
        problems.append(f"run_spec.timing.max_ratio must be one of {list(THRESHOLDS)}, "
                        f"not {ratio!r}")
    if not run_spec.get("checks"):
        problems.append("a timed atom needs checks: speed alone would pass a fast wrong answer")
    return problems


def _rounds(timing: Any, side: str) -> list[float] | None:
    rounds = timing.get(side) if isinstance(timing, dict) else None
    if not isinstance(rounds, list) or not rounds:
        return None
    if not all(isinstance(r, int | float) and not isinstance(r, bool) for r in rounds):
        return None
    return [float(r) for r in rounds]


def judge(result: GradeResult, run: RunVerdict, threshold: float) -> GradeResult:
    """``result`` (the checks' grade) held to ``new / old < threshold``."""
    if not result.passed:
        return result
    timing = (run.verdict or {}).get(KEY)
    new, old = _rounds(timing, "new"), _rounds(timing, "old")
    if new is None or old is None:
        return replace(result, passed=False,
                       reason="grader could not read the sandbox verdict: no timing came back")
    fastest_old = min(old)
    if fastest_old < MIN_OLD_SECONDS:
        return replace(result, passed=False, reason=(
            "the atom is broken: its old version ran in under 100 ms, too short to time; "
            "give it a bigger workload"))
    ratio = min(new) / fastest_old
    if ratio < threshold:
        return result
    return replace(result, passed=False, reason=(
        f"it is not fast enough: it takes {ratio:.2f}x the old version's time, "
        f"and it must take under {threshold}x"))
