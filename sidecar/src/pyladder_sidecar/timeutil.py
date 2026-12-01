"""Turning a stored timestamp into an aware-UTC datetime — one decision, one home.

The scheduler persists ``last_review``/``due`` as ISO-8601 strings that may carry a
``Z`` suffix, a numeric offset, or (from older rows) no zone at all. Several
readers — the catalog's due check, the constellation's overdue check, the
per-atom due math, and the request boundary — all need to turn such a string into
a timezone-aware UTC datetime. Expressing that parse independently in each place
is exactly the leak that lets them drift (one patches only a trailing ``Z`` and
mishandles a ``+05:00`` offset; another assumes-naive-is-UTC). So it lives here.
"""

from __future__ import annotations

from datetime import datetime, timezone


def to_aware_utc(value: str | datetime) -> datetime:
    """Parse an ISO-8601 timestamp (or pass a datetime through) as aware UTC.

    A trailing ``Z`` is honored as UTC; a naive value is *assumed* UTC; an aware
    value with any offset is converted to UTC. py-fsrs and every due-comparison
    downstream require aware UTC, so this is the one normalization they share.
    """
    parsed = value if isinstance(value, datetime) else datetime.fromisoformat(
        value.replace("Z", "+00:00")
    )
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)
