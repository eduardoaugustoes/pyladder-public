"""Every complexity field in the real curriculum is valid.

Written against the JSON, like the vocabulary test, because the JSON is the
source of truth. While the backfill runs, atoms WITHOUT the field are allowed;
the final backfill task flips ALL_ATOMS_REQUIRED to True, and from then on a
missing field fails here too.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from pyladder_sidecar.complexity import validate_complexity

ATOMS = Path(__file__).resolve().parents[2] / "curriculum" / "atoms-live.json"
ALL_ATOMS_REQUIRED = True


@pytest.fixture(scope="module")
def atoms() -> list[dict]:
    return json.loads(ATOMS.read_text(encoding="utf-8"))


def test_every_present_complexity_is_valid(atoms):
    broken = {a["id"]: validate_complexity(a["complexity"]) for a in atoms if "complexity" in a}
    assert {k: v for k, v in broken.items() if v} == {}


def test_every_atom_has_complexity_once_backfilled(atoms):
    if not ALL_ATOMS_REQUIRED:
        pytest.skip("backfill in progress; see atomctl complexity missing")
    assert [a["id"] for a in atoms if "complexity" not in a] == []
