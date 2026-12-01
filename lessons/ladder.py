#!/usr/bin/env python3
"""The sliding-window ladder: which rung to practise next, and what you've cleared.

Why this exists separately from PyLadder's own scheduler: the FSRS scheduler in
`sidecar/` spaces *atoms* by recall strength. This ladder tracks something the
atom scheduler cannot see -- whether the PATTERN has been recognised, which is
the diagnosed gap (see learning-records/0001). Two things differ:

  * **Interleaving across families.** Cleared rungs are re-tested from a
    DIFFERENT family than the one just practised. Blocked practice on one family
    produces fluency (the feeling of knowing); interleaved practice is what makes
    the pattern retrievable when the problem does not announce itself.
  * **Boundary and deque rungs count double.** Rungs 20-23 teach where the window
    does NOT apply -- the actual mission target, recognition rather than
    implementation. Rungs 18-19 are the only ones whose window carries
    candidates instead of a summary. Both bands are re-tested more often rather
    than retired sooner.

State lives in `lessons/ladder-state.json`, which is plain JSON and safe to edit
by hand. Nothing here writes to the PyLadder database.

Usage:
    python3 lessons/ladder.py              # what to do next
    python3 lessons/ladder.py status       # the whole ladder at a glance
    python3 lessons/ladder.py pass 8       # record rung 8 cleared
    python3 lessons/ladder.py fail 8       # record a miss (re-queues it sooner)
    python3 lessons/ladder.py why 8        # the misstep rung 8 is built to catch
"""
from __future__ import annotations

import json
import sys
from datetime import date, timedelta
from pathlib import Path

HERE = Path(__file__).resolve().parent
STATE = HERE / "ladder-state.json"
RUNGS = HERE / "ladder-rungs.json"

# Spacing in days after each consecutive success. Expanding, because a rung
# recalled correctly is worth re-testing later, not sooner. The last value
# repeats for any further successes.
INTERVALS = [1, 3, 7, 16, 35]
# Some rungs are re-tested on a tighter schedule.
#
#   boundary — recognising that a problem is NOT a window is the skill the
#     mission names, and it decays fastest because it is the one never
#     practised by writing code.
#   deque — the only band whose window carries CANDIDATES rather than a
#     summary, so it shares no muscle memory with the other twenty rungs and
#     has nothing to be propped up by.
TIGHT_INTERVALS = [1, 2, 5, 11, 21]
TIGHT_FAMILIES = {"boundary", "deque"}


def load_rungs() -> list[dict]:
    return json.loads(RUNGS.read_text())


def load_state() -> dict:
    if not STATE.exists():
        return {"attempts": {}}
    return json.loads(STATE.read_text())


def save_state(state: dict) -> None:
    STATE.write_text(json.dumps(state, indent=2) + "\n")


def record(state: dict, n: int, passed: bool) -> None:
    entry = state["attempts"].setdefault(str(n), {"streak": 0, "history": []})
    entry["history"].append({"on": date.today().isoformat(), "passed": passed})
    entry["streak"] = entry["streak"] + 1 if passed else 0
    rung = next(r for r in load_rungs() if r["n"] == n)
    table = TIGHT_INTERVALS if rung["family"] in TIGHT_FAMILIES else INTERVALS
    gap = table[min(entry["streak"], len(table) - 1)] if passed else 1
    entry["due"] = (date.today() + timedelta(days=gap)).isoformat()
    entry["last"] = date.today().isoformat()


def status_of(entry: dict | None) -> str:
    if entry is None:
        return "new"
    if entry["streak"] == 0:
        return "missed"
    if entry["streak"] >= 3:
        return "solid"
    return "learning"


def due_today(entry: dict | None) -> bool:
    return entry is not None and entry.get("due", "9999") <= date.today().isoformat()


def next_rung(rungs: list[dict], state: dict) -> tuple[dict, str]:
    """Due review first, then the next unseen rung -- interleaved.

    Reviews come before new material because a rung that has slipped is worth
    more than a rung never seen: the ladder is a progression, and a gap early in
    it makes every later rung harder for the wrong reason.
    """
    attempts = state["attempts"]

    due = [r for r in rungs if due_today(attempts.get(str(r["n"])))]
    if due:
        # Interleave: prefer a family different from the last thing practised.
        last_family = state.get("last_family")
        other = [r for r in due if r["family"] != last_family]
        pick = (other or due)[0]
        return pick, "review"

    unseen = [r for r in rungs if str(r["n"]) not in attempts]
    if unseen:
        return unseen[0], "new"

    # Everything cleared and nothing due: re-test the weakest solid rung.
    weakest = min(rungs, key=lambda r: attempts[str(r["n"])]["streak"])
    return weakest, "overlearn"


def cmd_next(rungs, state):
    rung, why = next_rung(rungs, state)
    entry = state["attempts"].get(str(rung["n"]))
    label = {"review": "DUE FOR REVIEW", "new": "NEXT NEW RUNG",
             "overlearn": "ALL CLEAR — reinforcing the weakest"}[why]
    print(f"\n  {label}\n")
    print(f"  Rung {rung['n']:02d} · {rung['title']}")
    print(f"  family: {rung['family']}   status: {status_of(entry)}")
    print(f"\n  The wrinkle: {rung['wrinkle']}")
    print(f"\n  Practise it:")
    print(f"    open PyLadder → APPLY → {rung['problem_id']}")
    print(f"\n  When you're done:")
    print(f"    python3 lessons/ladder.py pass {rung['n']}   (or: fail {rung['n']})")
    print()


def cmd_status(rungs, state):
    attempts = state["attempts"]
    print()
    print(f"  {'#':>2}  {'rung':<44} {'family':<14} {'status':<9} {'due'}")
    print(f"  {'-'*2}  {'-'*44} {'-'*14} {'-'*9} {'-'*10}")
    for r in rungs:
        e = attempts.get(str(r["n"]))
        due = e.get("due", "") if e else ""
        mark = "!" if due_today(e) else " "
        print(f"  {r['n']:>2}  {r['title'][:44]:<44} {r['family']:<14} "
              f"{status_of(e):<9} {due}{mark}")
    cleared = sum(1 for r in rungs if status_of(attempts.get(str(r['n']))) == "solid")
    seen = sum(1 for r in rungs if str(r['n']) in attempts)
    print(f"\n  {cleared}/{len(rungs)} solid · {seen}/{len(rungs)} attempted\n")


def cmd_why(rungs, n):
    rung = next((r for r in rungs if r["n"] == n), None)
    if rung is None:
        print(f"no rung {n}")
        return 1
    print(f"\n  Rung {rung['n']:02d} · {rung['title']}\n")
    print(f"  Isolates:  {rung['wrinkle']}")
    print(f"\n  Catches:   {rung['catches']}")
    print(f"\n  Problem:   {rung['prompt']}")
    print(f"\n  In APPLY:  {rung['problem_id']}\n")
    return 0


def main(argv: list[str]) -> int:
    rungs = load_rungs()
    state = load_state()
    cmd = argv[1] if len(argv) > 1 else "next"

    if cmd == "status":
        cmd_status(rungs, state)
        return 0
    if cmd == "why":
        return cmd_why(rungs, int(argv[2]))
    if cmd in ("pass", "fail"):
        n = int(argv[2])
        rung = next((r for r in rungs if r["n"] == n), None)
        if rung is None:
            print(f"no rung {n}")
            return 1
        record(state, n, cmd == "pass")
        state["last_family"] = rung["family"]
        save_state(state)
        entry = state["attempts"][str(n)]
        verdict = "cleared" if cmd == "pass" else "missed"
        print(f"\n  rung {n:02d} {verdict} · streak {entry['streak']} · next due {entry['due']}")
        if cmd == "fail":
            print(f"\n  Re-read the misstep before retrying:")
            print(f"    {rung['catches']}")
        print()
        cmd_next(rungs, state)
        return 0
    if cmd == "next":
        cmd_next(rungs, state)
        return 0

    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))
