"""Pure functions computing PSL drill metrics from a keystroke list.

A keystroke is ``(offset_seconds, token)`` where token is a single typed
character, ``"<bs>"`` (backspace), or ``"<nl>"`` (newline) — mirroring the Swift
``Keystroke.Token`` wire symbols. No I/O; every function is deterministic.

Metric definitions (fixed before building, per the spec):
- net accuracy  = correct chars / total keystrokes-including-corrections
- consistency   = coefficient of variation (stdev/mean) of inter-key intervals
- post-error slowing = mean inter-key interval right after an error minus baseline
- adjusted WPM  = raw WPM x net accuracy (the only headline number)
"""
from __future__ import annotations

import statistics

BACKSPACE = "<bs>"
NEWLINE = "<nl>"

# Shortest span whose implied rate is believable. Mirrors
# ``CaptureEngine.minimumMeasurableSeconds`` on the Swift side — keep in sync.
MIN_MEASURABLE_SPAN_S = 0.05


def _typed_chars(keystrokes: list[tuple[float, str]]) -> list[str]:
    return [t for _, t in keystrokes if t not in (BACKSPACE, NEWLINE)]


def net_accuracy(keystrokes: list[tuple[float, str]], target: str) -> float:
    """Fraction of keystrokes that landed the RIGHT character in the right place.

    ``correct`` counts typed chars that match ``target`` position-by-position;
    the denominator is EVERY keystroke including corrections, so both wrong keys
    and backspace-corrections lower accuracy. A drill of all-wrong keys scores 0,
    not 1 — position-only counting (which ignored whether the char matched) was a
    silent bug that let a random-key drill pass the gate."""
    total = len(keystrokes)
    if total == 0:
        return 1.0
    typed = _typed_chars(keystrokes)
    correct = sum(
        1 for i in range(min(len(typed), len(target))) if typed[i] == target[i]
    )
    return max(0.0, min(1.0, correct / total))


def interkey_intervals_ms(keystrokes: list[tuple[float, str]]) -> list[float]:
    return [
        (keystrokes[i][0] - keystrokes[i - 1][0]) * 1000.0
        for i in range(1, len(keystrokes))
    ]


def consistency_cov(keystrokes: list[tuple[float, str]]) -> float:
    gaps = interkey_intervals_ms(keystrokes)
    if len(gaps) < 2:
        return 0.0
    mean = statistics.fmean(gaps)
    if mean == 0:
        return 0.0
    cov = statistics.pstdev(gaps) / mean
    # Clamp float-noise variance to zero: perfectly even timing can leave a
    # ~1e-16 residue from binary rounding, which is not real stutter.
    return 0.0 if cov < 1e-9 else cov


def post_error_slowing_ms(keystrokes: list[tuple[float, str]], target: str) -> float:
    gaps = interkey_intervals_ms(keystrokes)
    if not gaps:
        return 0.0
    error_gap_indices = {
        idx
        for pos, (_, tok) in enumerate(keystrokes)
        if tok == BACKSPACE
        for idx in (pos, pos + 1)
        if 0 <= idx < len(gaps)
    }
    after = [gaps[i] for i in error_gap_indices]
    baseline = [g for j, g in enumerate(gaps) if j not in error_gap_indices]
    if not after or not baseline:
        return 0.0
    return statistics.fmean(after) - statistics.fmean(baseline)


def adjusted_wpm(keystrokes: list[tuple[float, str]], target: str) -> float:
    if len(keystrokes) < 1:
        return 0.0
    span_s = keystrokes[-1][0] - keystrokes[0][0]
    chars = len(_typed_chars(keystrokes))
    # A span under MIN_MEASURABLE_SPAN_S means the row arrived in one tick — a
    # paste or a synthetic fill, not keying. Dividing by it yields millions of
    # WPM that then survive as an all-time best. Report 0 (unrated) instead.
    measurable = span_s >= MIN_MEASURABLE_SPAN_S
    raw_wpm = (chars / 5.0) / (span_s / 60.0) if measurable else 0.0
    return raw_wpm * net_accuracy(keystrokes, target)


def reaction_times_ms(
    keystrokes: list[tuple[float, str]], target: str
) -> dict[str, list[float]]:
    """Per-character reaction time: for each correctly-typed target position, the
    inter-key interval of the keystroke that LANDED on it (ms). The first char of
    the row has no inbound transition, so it records none. Only correct-in-place
    chars count — a wrong key contributes no reaction for that position.

    Reaction time is a first-class mastery signal: a key is *automatic* when its
    inbound latency is low and steady, not merely when it's eventually correct."""
    typed = [(off, t) for off, t in keystrokes if t not in (BACKSPACE, NEWLINE)]
    out: dict[str, list[float]] = {}
    for i in range(1, min(len(typed), len(target))):
        if typed[i][1] == target[i] and typed[i - 1][1] == target[i - 1]:
            interval = (typed[i][0] - typed[i - 1][0]) * 1000.0
            out.setdefault(target[i], []).append(interval)
    return out


def transition_stats(
    keystrokes: list[tuple[float, str]], target: str
) -> dict[tuple[str, str], list[float]]:
    """Per ORDERED adjacent pair (prev→this), the inter-key interval (ms) for each
    time both were typed correctly in place. Keyed by the (prev, this) tuple. The
    substrate for the hard-transition bias and a future transition-level gate:
    cross-hand / shift-change pairs (e.g. (')','_')) surface as the slow ones."""
    typed = [(off, t) for off, t in keystrokes if t not in (BACKSPACE, NEWLINE)]
    out: dict[tuple[str, str], list[float]] = {}
    for i in range(1, min(len(typed), len(target))):
        if typed[i][1] == target[i] and typed[i - 1][1] == target[i - 1]:
            pair = (target[i - 1], target[i])
            interval = (typed[i][0] - typed[i - 1][0]) * 1000.0
            out.setdefault(pair, []).append(interval)
    return out


def bigram_intervals_ms(keystrokes: list[tuple[float, str]], target: str) -> dict[str, float]:
    """Inter-key interval for each correctly-typed adjacent target pair.

    Measures the transition timing that governs bigram fluency (Stage 5). Aligns
    the backspace-filtered stream positionally against the target and records a
    pair only when BOTH chars are correct in place — so a mistyped-then-corrected
    bigram is not counted. Correction-aware alignment is deferred with the Stage 5
    bigram layer; v1 Practice (single symbols) does not use this on dirty input."""
    typed = [(off, t) for off, t in keystrokes if t not in (BACKSPACE, NEWLINE)]
    out: dict[str, float] = {}
    for i in range(1, min(len(typed), len(target))):
        if typed[i - 1][1] == target[i - 1] and typed[i][1] == target[i]:
            out[target[i - 1 : i + 1]] = (typed[i][0] - typed[i - 1][0]) * 1000.0
    return out
