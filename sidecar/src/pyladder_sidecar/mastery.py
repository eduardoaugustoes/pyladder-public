"""The single definition of when an atom is *mastered*.

"Mastered" is one decision, so it lives in one place. A passed atom whose FSRS
stability has climbed to this many days is durable enough that its recall stays
above target for roughly three weeks — Anki's "mature" threshold. Everything that
depends on the notion (the constellation's green star, the all-time mastered
count, and the streak-freeze durability bonus) reads it here, so the app can
never disagree with itself about what mastery means.
"""

from __future__ import annotations

# Anki's "mature" boundary: stability ≥ 21 days. Beyond it the forgetting curve
# is nearly flat — a missed day costs a fraction of a percent of recall — which is
# exactly why mature atoms, and only mature atoms, earn streak-freeze grace.
MATURE_STABILITY_DAYS = 21.0


def is_mastered(stability: float | None) -> bool:
    """True when a stability (days) marks durable, mature memory."""
    return stability is not None and stability >= MATURE_STABILITY_DAYS
