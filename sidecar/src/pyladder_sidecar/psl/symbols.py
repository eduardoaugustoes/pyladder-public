"""Loads the PSL symbol/ladder config — the single source of truth for the
Proprioceptive Symbol Ladder typing curriculum. Kept as a versioned JSON file
(``curriculum/psl-symbols.json``) read at runtime, mirroring the atoms-live.json
doctrine: content lives in git, never hardcoded twice, never DB-only."""
from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

from pyladder_sidecar.curriculum_root import default_root


@dataclass(frozen=True)
class Symbol:
    glyph: str
    finger: str
    tier: int
    needs_shift: bool
    py_frequency: float


@dataclass(frozen=True)
class GateConstants:
    min_wpm_equiv: float
    max_interkey_ms: float
    min_accuracy: float
    sustain_sessions: int


@dataclass(frozen=True)
class LadderStage:
    index: int
    name: str
    symbols: list[str]
    gate: GateConstants


@dataclass(frozen=True)
class PslConfig:
    symbols: list[Symbol]
    stages: list[LadderStage]
    bigrams: list[str]


def load_config(path: Path | None = None) -> PslConfig:
    raw = json.loads((path or default_root().psl_symbols_path()).read_text())
    defaults = raw["gate_defaults"]
    symbols = [Symbol(**s) for s in raw["symbols"]]
    stages = [
        LadderStage(
            index=s["index"],
            name=s["name"],
            symbols=list(s["symbols"]),
            gate=GateConstants(**{**defaults, **s.get("gate", {})}),
        )
        for s in raw["stages"]
    ]
    return PslConfig(symbols=symbols, stages=stages, bigrams=list(raw["bigrams"]))
