from pyladder_sidecar.psl import metrics as m


class DescribeNetAccuracy:
    def it_counts_corrections_against_accuracy(self):
        ks = [(0.0, "("), (0.2, "<bs>"), (0.4, "(")]
        assert abs(m.net_accuracy(ks, "(") - (1 / 3)) < 1e-9

    def it_is_one_for_a_clean_pass(self):
        ks = [(0.0, "d"), (0.1, "e"), (0.2, "f")]
        assert m.net_accuracy(ks, "def") == 1.0

    def it_is_one_for_no_keystrokes(self):
        assert m.net_accuracy([], "x") == 1.0

    def it_scores_zero_when_every_key_is_wrong(self):
        # 8 wrong keys against an 8-dot target must be 0.0, not 1.0 — the metric
        # compares the actual char, not just the position count.
        wrong = [(i * 0.1, "x") for i in range(8)]
        assert m.net_accuracy(wrong, "." * 8) == 0.0

    def it_scores_partial_for_a_mix_of_right_and_wrong(self):
        mixed = [(i * 0.1, "." if i % 2 == 0 else "x") for i in range(8)]
        assert m.net_accuracy(mixed, "." * 8) == 0.5


class DescribeConsistency:
    def it_is_zero_for_perfectly_even_timing(self):
        ks = [(0.0, "a"), (0.1, "b"), (0.2, "c"), (0.3, "d")]
        assert m.consistency_cov(ks) == 0.0

    def it_rises_with_stutter(self):
        even = [(0.0, "a"), (0.1, "b"), (0.2, "c")]
        stutter = [(0.0, "a"), (0.1, "b"), (0.9, "c")]
        assert m.consistency_cov(stutter) > m.consistency_cov(even)

    def it_is_zero_with_fewer_than_two_gaps(self):
        assert m.consistency_cov([(0.0, "a")]) == 0.0


class DescribeBigramIntervals:
    def it_measures_the_transition_between_two_target_chars(self):
        ks = [(0.0, "-"), (0.15, ">")]
        out = m.bigram_intervals_ms(ks, "->")
        assert abs(out["->"] - 150.0) < 1e-6


class DescribeAdjustedWpm:
    def it_scales_raw_wpm_by_accuracy(self):
        clean = [(0.0, "("), (0.2, "(")]
        corrected = [(0.0, "("), (0.2, "<bs>"), (0.4, "(")]
        assert m.adjusted_wpm(corrected, "(") < m.adjusted_wpm(clean, "(")

    def it_reports_no_rate_for_a_span_too_short_to_be_typed(self):
        # A whole row landing inside one event-loop tick is a paste, not keying.
        # Dividing by that span used to yield millions of WPM, which then won
        # MAX(wpm) forever and showed up as the all-time best.
        pasted = [(0.0, "_"), (0.000001, "_")]
        assert m.adjusted_wpm(pasted, "__") == 0.0

    def it_still_rates_a_genuinely_fast_but_human_run(self):
        # ~5 chars in 0.4s ≈ 150 WPM — fast, but real; must survive the guard.
        fast = [(i * 0.1, "_") for i in range(5)]
        assert m.adjusted_wpm(fast, "_____") > 0.0


class DescribePostErrorSlowing:
    def it_is_zero_without_errors(self):
        ks = [(0.0, "a"), (0.1, "b"), (0.2, "c")]
        assert m.post_error_slowing_ms(ks, "abc") == 0.0


class DescribeReactionTimes:
    def it_measures_interkey_latency_landing_on_each_correct_char(self):
        # target "ab": 'a' at 0.0, 'b' at 0.15 → the reaction onto 'b' is 150ms.
        # The first char has no preceding key, so no reaction is recorded for it.
        ks = [(0.0, "a"), (0.15, "b")]
        rt = m.reaction_times_ms(ks, "ab")
        assert rt["b"] == [150.0]
        assert "a" not in rt  # first key has no inbound transition

    def it_only_credits_correct_in_position_chars(self):
        # 'a' correct, then 'x' (wrong, target wanted 'b') → no reaction for 'b'.
        ks = [(0.0, "a"), (0.15, "x")]
        rt = m.reaction_times_ms(ks, "ab")
        assert rt == {}

    def it_aggregates_multiple_hits_of_the_same_char(self):
        # target "aba": reactions onto 'b'(pos1) and 'a'(pos2).
        ks = [(0.0, "a"), (0.1, "b"), (0.3, "a")]
        rt = m.reaction_times_ms(ks, "aba")
        assert abs(rt["b"][0] - 100.0) < 1e-6
        assert abs(rt["a"][0] - 200.0) < 1e-6


class DescribeTransitionStats:
    def it_records_the_interval_for_each_correct_ordered_pair(self):
        ks = [(0.0, "-"), (0.15, ">")]
        ts = m.transition_stats(ks, "->")
        assert ts[("-", ">")] == [150.0]

    def it_skips_a_transition_whose_second_key_is_wrong(self):
        ks = [(0.0, "-"), (0.15, "x")]
        ts = m.transition_stats(ks, "->")
        assert ts == {}
