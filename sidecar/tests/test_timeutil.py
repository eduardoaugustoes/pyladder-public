"""The shared ISO-timestamp → aware-UTC parse. One home for a decision that used
to be duplicated (and inconsistent) across the builders and the request boundary.
"""

from datetime import datetime, timezone

from pyladder_sidecar.timeutil import to_aware_utc


class DescribeToAwareUTC:
    def it_honors_a_trailing_z_as_utc(self):
        assert to_aware_utc("2026-07-15T20:00:00Z") == datetime(
            2026, 7, 15, 20, 0, tzinfo=timezone.utc
        )

    def it_converts_a_numeric_offset_to_utc(self):
        # The latent bug the review flagged: a +05:00 offset must be *converted*,
        # not merely tolerated. 20:00+05:00 is 15:00 UTC.
        assert to_aware_utc("2026-07-15T20:00:00+05:00") == datetime(
            2026, 7, 15, 15, 0, tzinfo=timezone.utc
        )

    def it_assumes_a_naive_string_is_utc(self):
        assert to_aware_utc("2026-07-15T20:00:00") == datetime(
            2026, 7, 15, 20, 0, tzinfo=timezone.utc
        )

    def it_passes_an_aware_datetime_through_as_utc(self):
        aware = datetime(2026, 7, 15, 15, 0, tzinfo=timezone.utc)
        assert to_aware_utc(aware) == aware

    def it_makes_a_naive_datetime_aware(self):
        naive = datetime(2026, 7, 15, 20, 0)
        assert to_aware_utc(naive) == datetime(2026, 7, 15, 20, 0, tzinfo=timezone.utc)
