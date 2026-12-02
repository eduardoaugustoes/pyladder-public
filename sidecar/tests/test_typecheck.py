"""The type check catches what a correctness-only grader structurally cannot.

A Protocol whose method omits ``self`` passes every runtime assert — a
``runtime_checkable`` Protocol compares method NAMES and never inspects
signatures — while declaring a contract no class can satisfy, because the
declaration takes two arguments and every real method binds ``self`` first.
That is the case this module exists for.

It is advisory by design. ``ok=False`` never becomes ``passed=False``: two live
atoms carry unannotated collections because their own prompts dictate the code,
and failing them would be wrong about the exercise rather than right about the
types.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from pyladder_sidecar import parallel
from pyladder_sidecar.typecheck import assemble, check, worth_checking

REPO = Path(__file__).resolve().parents[2]

PROTOCOL_MISSING_SELF = """from typing import Protocol


class Store(Protocol):
    def put(key: str, val: str) -> bool: ...


class Uploader:
    def __init__(self, store: Store) -> None:
        self.store = store
"""
PROTOCOL_CORRECT = PROTOCOL_MISSING_SELF.replace("def put(key:", "def put(self, key:")


class DescribeCatchingWhatTheRunGraderCannot:
    def it_rejects_a_protocol_method_missing_self(self):
        verdict = check(PROTOCOL_MISSING_SELF)
        assert verdict.ran and not verdict.ok
        assert any("self" in error.message for error in verdict.errors)

    def it_accepts_the_same_protocol_with_self(self):
        verdict = check(PROTOCOL_CORRECT)
        assert verdict.ran and verdict.ok, verdict.summary

    def it_reports_the_error_code_so_a_caller_can_triage(self):
        verdict = check("x: int = 'not an int'\n")
        assert verdict.errors and verdict.errors[0].code == "assignment"


class DescribeAssemblyOrder:
    def it_puts_the_source_before_what_exercises_it(self):
        """The grader runs preamble-first in one namespace; a static checker
        reads top to bottom, so source-first is what avoids false positives."""
        program = assemble("def f(): return 1", "assert f() == 1", [])
        assert program.index("def f") < program.index("assert")

    def it_drops_empty_parts_rather_than_leaving_blank_lines(self):
        assert assemble("x = 1", "", []) == "x = 1"

    def it_type_checks_a_preamble_that_calls_the_source(self):
        # This is the shape that produced 96 used-before-def false positives
        # when the preamble came first.
        verdict = check(assemble("def f() -> int:\n    return 1", "assert f() == 1", []))
        assert verdict.ok, verdict.summary


class DescribeDegradingHonestly:
    def it_reports_a_clean_verdict_when_the_program_is_empty(self):
        assert check("").ok

    def it_never_claims_an_error_it_cannot_attribute(self):
        """A mypy crash must not be reported as the learner's mistake."""
        verdict = check("def f(:\n")          # a syntax error, not a type error
        assert verdict.ran
        assert not verdict.ok
        assert verdict.errors


@pytest.fixture(scope="module")
def corpus():
    data = json.loads((REPO / "curriculum" / "atoms-live.json").read_text())
    return data if isinstance(data, list) else data["atoms"]


class DescribeTheLiveCurriculum:
    # A196 and A201 bind bare collections (`h = []`, `defaultdict(int)`) because
    # their prompts dictate that exact code. They are the reason this is
    # advisory. Recorded so the number cannot grow unnoticed.
    KNOWN_UNANNOTATED = {196, 201}

    def it_only_checks_answers_that_make_a_type_claim(self, corpus):
        """~0.5s a submission is worth paying for a Protocol, not for `n = 0`."""
        checked = [
            a for a in corpus
            if a.get("grader_type") == "run"
            and (a.get("example") or {}).get("correct")
            and worth_checking(a["example"]["correct"])
        ]
        assert checked, "nothing is type-checked — the gate is too tight"
        assert any(a["id"] == 166 for a in checked), "A166 defines a Protocol"
        assert not worth_checking("total = 0\ntotal += 1\n")

    def it_type_checks_every_known_correct_run_answer(self, corpus):
        from pyladder_sidecar.grader import build_run_payload

        claims = []
        for atom in corpus:
            if atom.get("grader_type") != "run" or not atom.get("run_spec"):
                continue
            example = (atom.get("example") or {}).get("correct")
            if not example:
                continue
            bindings = {
                "name": atom["name_pool"][0],
                "value": (atom.get("value_pool") or [""])[0],
            }
            source = example.replace("{name}", str(bindings["name"])).replace(
                "{value}", str(bindings["value"])
            )
            if not worth_checking(source):
                continue
            payload = build_run_payload(atom["run_spec"], source, bindings)
            claims.append((atom, assemble(payload["source"], payload["preamble"],
                                          payload["asserts"])))

        # Each check is a mypy process: run them on parallel threads, report in order.
        verdicts = parallel.ordered_map(check, [program for _, program in claims])
        failures = [
            f"A{atom['id']} {atom['rule']}: {verdict.summary[:60]}"
            for (atom, _), verdict in zip(claims, verdicts)
            if verdict.ran and not verdict.ok and atom["id"] not in self.KNOWN_UNANNOTATED
        ]

        assert not failures, (
            f"{len(failures)} known-correct answers fail the type check. Either the "
            f"atom needs fixing or the diagnostic is a false positive worth a "
            f"targeted ignore:\n  " + "\n  ".join(failures[:12])
        )
