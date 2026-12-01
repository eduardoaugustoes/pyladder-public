"""The parent half of Python's sandbox: spawn the runner, enforce wall time.

The subprocess is the security boundary: user-typed code never touches the
sidecar process. :mod:`sandbox_runner` caps CPU time and address space from
inside the child; here the wall-clock timeout kills an infinite loop that a CPU
limit alone cannot bound (a child blocked on I/O spends no CPU). A crash, a
timeout or an unreadable verdict comes back as data, never as an exception;
the engine decides what each means to the learner.
"""

from __future__ import annotations

import json
import subprocess
import sys
from typing import Any

from pyladder_sidecar.plugins.base import RunPayload, RunVerdict

RUN_WALL_CLOCK_SECONDS = 5.0
RUNNER_MODULE = "pyladder_sidecar.plugins.python.sandbox_runner"


def wire_payload(payload: RunPayload) -> dict[str, Any]:
    """The JSON ``sandbox_runner`` reads: setup joined into one preamble.

    ``collect_all`` and ``scratch`` are sent only when asked for, exactly as
    before the plug-in split; the runner treats an absent key as off.
    """
    wire: dict[str, Any] = {
        "preamble": "\n".join(payload.setup),
        "source": payload.source,
        "asserts": list(payload.checks),
    }
    if payload.collect_all:
        wire["collect_all"] = True
    if payload.scratch is not None:
        wire["scratch"] = payload.scratch
    return wire


def run(payload: RunPayload) -> RunVerdict:
    """Run one payload in a resource-limited child interpreter."""
    try:
        completed = subprocess.run(
            [sys.executable, "-m", RUNNER_MODULE],
            input=json.dumps(wire_payload(payload)),
            capture_output=True,
            text=True,
            timeout=RUN_WALL_CLOCK_SECONDS,
        )
    except subprocess.TimeoutExpired:
        return RunVerdict(verdict=None, timed_out=True)

    # The child points ``sys.stdout`` at stderr for the duration of the user's
    # code, so this stream is exactly what the submission printed -- and the
    # verdict, which travels on a private descriptor, is never mixed into it.
    output = completed.stderr or ""
    if completed.returncode != 0:
        return RunVerdict(verdict=None, output=output, exit_code=completed.returncode)
    try:
        verdict = json.loads(completed.stdout)
    except json.JSONDecodeError:
        return RunVerdict(verdict=None, output=output)
    if not isinstance(verdict, dict):
        return RunVerdict(verdict=None, output=output)
    return RunVerdict(verdict=verdict, output=output)
