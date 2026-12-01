from pyladder_sidecar.psl.symbols import load_config
from pyladder_sidecar.psl.scheduler import PslScheduler


_GATE_SCHED = PslScheduler(load_config())


def _drill(symbol, ts, wpm=40.0, acc=0.98, passed=None):
    # passed_gate is computed the way the real system computes it (drill_passes),
    # so tests can't accidentally mark a slow/inaccurate drill as passing.
    if passed is None:
        passed = int(_GATE_SCHED.drill_passes(symbol, wpm, acc))
    return {
        "symbol": symbol,
        "ts": ts,
        "adjusted_wpm": wpm,
        "net_accuracy": acc,
        "passed_gate": passed,
    }


class DescribeInSessionProgression:
    def it_advances_after_one_clean_drill_same_session(self):
        # THE FIX: a single clean drill unlocks the next symbol — no need to wait
        # for a second calendar day. (The 2-day rule stays ONLY for retention.)
        sched = PslScheduler(load_config())
        hist = [_drill(".", "2026-07-26T12:58:00", acc=1.0)]  # one clean pass, today
        assert sched.next_target(hist) == ","

    def it_does_not_advance_on_a_failed_drill(self):
        sched = PslScheduler(load_config())
        hist = [_drill(".", "2026-07-26T12:58:00", acc=0.40)]  # fail
        assert sched.next_target(hist) == "."

    def it_keeps_the_two_day_gate_for_retention_only(self):
        # evaluate_gate (retention) still needs 2 distinct days, even though
        # progression no longer does.
        sched = PslScheduler(load_config())
        one_day = [_drill(".", "2026-07-26"), _drill(".", "2026-07-26")]
        assert sched.evaluate_gate(".", one_day) is False
        assert sched.unlocked(".", one_day) is True


class DescribeNextTarget:
    def it_blocks_the_first_unlearned_symbol(self):
        sched = PslScheduler(load_config())
        assert sched.next_target(history=[]) == "."

    def it_remediates_the_weakest_passed_symbol_once_all_seen(self):
        sched = PslScheduler(load_config())
        hist = []
        for s in sched.config.symbols:
            wpm = 20.0 if s.glyph == "," else 60.0
            hist.append(_drill(s.glyph, "2026-07-26", wpm=wpm))
            hist.append(_drill(s.glyph, "2026-07-27", wpm=wpm))
        assert sched.next_target(hist) == ","


class DescribeGate:
    def it_requires_two_passing_days(self):
        sched = PslScheduler(load_config())
        one_day = [_drill(".", "2026-07-26T09:00"), _drill(".", "2026-07-26T10:00")]
        assert sched.evaluate_gate(".", one_day) is False
        two_days = [_drill(".", "2026-07-26"), _drill(".", "2026-07-27")]
        assert sched.evaluate_gate(".", two_days) is True

    def it_fails_when_accuracy_below_floor(self):
        sched = PslScheduler(load_config())
        drills = [_drill(".", "2026-07-26", acc=0.80), _drill(".", "2026-07-27", acc=0.80)]
        assert sched.evaluate_gate(".", drills) is False

    def it_fails_when_too_slow(self):
        sched = PslScheduler(load_config())
        drills = [_drill(".", "2026-07-26", wpm=10.0), _drill(".", "2026-07-27", wpm=10.0)]
        assert sched.evaluate_gate(".", drills) is False


class DescribeAdvance:
    def it_advances_to_the_next_symbol_after_a_gate_pass(self):
        sched = PslScheduler(load_config())
        hist = [_drill(".", "2026-07-26"), _drill(".", "2026-07-27")]
        assert sched.next_target(hist) == ","


class DescribeSpacedResurfacing:
    def _fully_mastered_history(self, sched):
        # Every symbol mastered over exactly the sustain window (2 days), so
        # confirmations=0 → base interval (2 days) for all.
        hist = []
        for s in sched.config.symbols:
            hist.append(_drill(s.glyph, "2026-07-26"))
            hist.append(_drill(s.glyph, "2026-07-27"))
        return hist

    def it_makes_a_symbol_due_exactly_after_the_base_interval(self):
        sched = PslScheduler(load_config())
        hist = [_drill(".", "2026-07-26"), _drill(".", "2026-07-27")]
        # base interval = 2 days from last mastery day (07-27) → due 07-29.
        assert sched.is_due(".", hist, now="2026-07-28T12:00:00") is False
        assert sched.is_due(".", hist, now="2026-07-29T00:00:00") is True

    def it_doubles_the_interval_per_confirmation(self):
        sched = PslScheduler(load_config())
        # 3 mastery days → 1 confirmation → interval 4 days from 07-28 → due 08-01.
        hist = [_drill(".", d) for d in ("2026-07-26", "2026-07-27", "2026-07-28")]
        assert sched.is_due(".", hist, now="2026-07-31T00:00:00") is False
        assert sched.is_due(".", hist, now="2026-08-01T00:00:00") is True

    def it_resurfaces_a_lapsed_symbol_immediately(self):
        sched = PslScheduler(load_config())
        # mastered, then a later FAIL (lapse) → due as of the lapse date.
        hist = [
            _drill(".", "2026-07-26"),
            _drill(".", "2026-07-27"),
            _drill(".", "2026-08-10", acc=0.50),  # lapse (fails the gate)
        ]
        assert sched.is_due(".", hist, now="2026-08-10T00:00:00") is True

    def it_next_target_picks_the_earliest_due_symbol(self):
        sched = PslScheduler(load_config())
        hist = self._fully_mastered_history(sched)
        # Make "," due EARLIER than everyone else by mastering it a day sooner.
        hist = [d for d in hist if d["symbol"] != ","]
        hist += [_drill(",", "2026-07-20"), _drill(",", "2026-07-21")]
        # On a date past all due-dates, the earliest-due (",", due 07-23) wins.
        assert sched.next_target(hist, now="2026-09-01T00:00:00") == ","

    def it_does_not_resurface_when_now_is_omitted(self):
        # Old callers pass no `now` → resurfacing is skipped, weakest-first used;
        # never crashes, never returns a "due" pick.
        sched = PslScheduler(load_config())
        hist = self._fully_mastered_history(sched)
        target = sched.next_target(hist)  # no now
        assert target in {s.glyph for s in sched.config.symbols}


def _mix(symbol, ts, level, partners, wpm=45.0, acc=0.98, rt=180.0, passed=None):
    """A mixed-drill record: focus `symbol` at `level`, mixed with `partners`,
    carrying per-focus-key signals."""
    return {
        "symbol": symbol, "ts": ts, "level": level, "partners": list(partners),
        "adjusted_wpm": wpm, "net_accuracy": acc, "reaction_ms": rt,
        "passed_gate": passed if passed is not None else 1,
    }


class DescribeMixLevelLadder:
    def it_starts_a_key_at_level_1_and_needs_an_isolated_pass_first(self):
        sched = PslScheduler(load_config())
        assert sched.key_level(".", []) == 0                      # untouched
        assert sched.key_level(".", [_drill(".", "d1")]) == 1     # 1 clean isolated → L1

    def it_climbs_to_level_2_only_after_covered_passing_mixes_with_distinct_partners(self):
        sched = PslScheduler(load_config())
        # A full L1 pool (so required coverage is the full _MIX_COVERAGE=3, not
        # capped down): "." plus 3 potential partners each cleanly isolated.
        hist = [_drill(g, "d1") for g in (".", ",", "'", "[")]
        # a SINGLE L2 mix with one partner is NOT enough (coverage rule).
        hist.append(_mix(".", "d1", level=2, partners=[","]))
        assert sched.key_level(".", hist) == 1
        # covering multiple DISTINCT partners at L2, all passing → L2.
        hist.append(_mix(".", "d1", level=2, partners=["'"]))
        hist.append(_mix(".", "d1", level=2, partners=["["]))
        assert sched.key_level(".", hist) == 2

    def it_does_not_climb_when_reaction_time_is_too_slow(self):
        sched = PslScheduler(load_config())
        hist = [_drill(".", "d1")]
        for p in (",", "'", "["):
            hist.append(_mix(".", "d1", level=2, partners=[p], rt=900.0))  # sluggish
        assert sched.key_level(".", hist) == 1  # accurate but not automatic → no climb

    def it_pins_the_reaction_gate_boundary(self):
        # The 280→450ms retune is the whole point of the gate fix: a clean, fast,
        # accurate mix run at ~430ms MUST now count (the real drills that used to
        # be rejected at 280), while a 470ms run must not. Directly pins both
        # sides of _MIX_MAX_REACTION_MS so a silent retune can't pass unnoticed.
        assert PslScheduler._MIX_MAX_REACTION_MS == 450.0
        base = [_drill(g, "d1") for g in (".", ",", "'", "[")]

        just_fast = base + [_mix(".", "d1", level=2, partners=[p], rt=430.0)
                            for p in (",", "'", "[")]
        assert PslScheduler(load_config()).key_level(".", just_fast) == 2

        just_slow = base + [_mix(".", "d1", level=2, partners=[p], rt=470.0)
                            for p in (",", "'", "[")]
        assert PslScheduler(load_config()).key_level(".", just_slow) == 1

    def it_only_mixes_keys_that_reached_the_level_below(self):
        sched = PslScheduler(load_config())
        # "." at L2-eligible, "," only at L1 → a level-2 active set is fine (both
        # reached L1); a level-3 set requires both at L2.
        hist = [_drill(".", "d1"), _drill(",", "d1")]
        elig2 = sched.mix_eligible(hist, level=2)
        assert "." in elig2 and "," in elig2
        elig3 = sched.mix_eligible(hist, level=3)
        assert elig3 == []  # nobody has passed L2 yet


class DescribeNextMixFocus:
    def it_returns_none_when_no_key_is_yet_at_level_1(self):
        sched = PslScheduler(load_config())
        assert sched.next_mix_focus([]) is None

    def it_focuses_an_l1_key_that_can_still_climb(self):
        sched = PslScheduler(load_config())
        # "." and "," at L1 → both can climb to L2 → focus is one of them.
        hist = [_drill(".", "d1"), _drill(",", "d1")]
        assert sched.next_mix_focus(hist) in (".", ",")

    def it_needs_at_least_two_l1_keys_to_mix(self):
        sched = PslScheduler(load_config())
        # only one key at L1 → can't form a 2-way mix → no mix focus yet.
        assert sched.next_mix_focus([_drill(".", "d1")]) is None


class DescribeMixPartners:
    def it_serves_an_uncovered_reach_not_the_already_mastered_one(self):
        # THE REAL-DATA REGRESSION: a partner tried once but FAILED (slow reach)
        # must NOT count as covered — it has to keep coming back until clean. The
        # earlier bug counted ANY appearance as covered, so once every peer had
        # one attempt the rotation collapsed to ladder order and re-served the
        # already-clean first peer forever (72/75 of the user's `]` mixes landed
        # on the mastered `.` while the real walls `]'`/`][` starved at 1 each).
        sched = PslScheduler(load_config())
        hist = [_drill(g, "d1") for g in ("]", ".", ",", "'", "[")]
        # `.` is CLEANLY covered many times; the other reaches were each tried
        # once and FAILED (slow, so not clean).
        for i in range(20):
            hist.append(_mix("]", f"ok{i}", level=2, partners=["."], rt=200.0))
        for p in (",", "'", "["):
            hist.append(_mix("]", f"slow-{p}", level=2, partners=[p], rt=900.0))
        peer = sched.mix_partners("]", hist, level=2, count=1)
        assert peer and peer[0] != ".", (
            f"served the already-mastered '.' instead of an uncovered reach; got {peer}")
        assert peer[0] in (",", "'", "["), f"expected an uncovered reach, got {peer}"

    def it_prefers_the_least_attempted_uncovered_partner(self):
        sched = PslScheduler(load_config())
        hist = [_drill(g, "d1") for g in ("]", ".", ",", "'", "[")]
        # none clean yet; `,` tried 3×, `'` tried 1×, `[` tried 0×, `.` tried 5×.
        for i in range(5):
            hist.append(_mix("]", f"dot{i}", level=2, partners=["."], rt=900.0))
        for i in range(3):
            hist.append(_mix("]", f"com{i}", level=2, partners=[","], rt=900.0))
        hist.append(_mix("]", "apo", level=2, partners=["'"], rt=900.0))
        # `[` has 0 attempts → least-attempted → served first.
        assert sched.mix_partners("]", hist, level=2, count=1) == ["["]


class DescribeMixRow:
    def it_builds_a_row_only_from_the_active_set(self):
        sched = PslScheduler(load_config())
        row = sched.mix_row(active=[".", ","], level=2, seed=1, reps=10)
        assert len(row) == 10
        assert set(row) <= {".", ","}

    def it_is_deterministic_for_a_given_seed(self):
        sched = PslScheduler(load_config())
        a = sched.mix_row(active=[".", ",", "'"], level=3, seed=42, reps=15)
        b = sched.mix_row(active=[".", ",", "'"], level=3, seed=42, reps=15)
        assert a == b

    def it_avoids_trivial_long_runs_of_one_symbol(self):
        sched = PslScheduler(load_config())
        row = sched.mix_row(active=[".", ","], level=2, seed=7, reps=20)
        # no symbol repeated 4+ times in a row (interleave kills autopilot).
        longest = 1
        cur = 1
        for i in range(1, len(row)):
            cur = cur + 1 if row[i] == row[i - 1] else 1
            longest = max(longest, cur)
        assert longest < 4

    def it_does_not_crash_on_a_single_glyph_active_set(self):
        # A degenerate 1-glyph mix must not raise (the due/lapse path can produce
        # it) — it just repeats the glyph.
        sched = PslScheduler(load_config())
        row = sched.mix_row(active=["."], level=2, seed=1, reps=5)
        assert row == ["."] * 5

    def it_does_not_crash_on_zero_reps(self):
        sched = PslScheduler(load_config())
        assert sched.mix_row(active=[".", ","], level=2, seed=1, reps=0) == []

    def it_weights_toward_weak_keys(self):
        sched = PslScheduler(load_config())
        # "," is weak (low accuracy) → should appear MORE than "." over a long row.
        weakness = {".": 1.0, ",": 0.5}  # lower = weaker
        row = sched.mix_row(active=[".", ","], level=2, seed=3, reps=60, strength=weakness)
        assert row.count(",") > row.count(".")


class DescribeBigrams:
    def _all_singles_mastered(self, sched):
        hist = []
        for s in sched.config.symbols:
            hist.append(_drill(s.glyph, "2026-07-26"))
            hist.append(_drill(s.glyph, "2026-07-27"))
        return hist

    def it_stays_on_singles_until_every_single_is_mastered(self):
        sched = PslScheduler(load_config())
        # only "." mastered → bigrams NOT yet unlocked.
        hist = [_drill(".", "2026-07-26"), _drill(".", "2026-07-27")]
        assert sched.bigrams_unlocked(hist) is False

    def it_unlocks_bigrams_once_all_singles_are_mastered(self):
        sched = PslScheduler(load_config())
        assert sched.bigrams_unlocked(self._all_singles_mastered(sched)) is True

    def it_serves_the_first_unpracticed_bigram_when_unlocked(self):
        sched = PslScheduler(load_config())
        hist = self._all_singles_mastered(sched)
        bigram = sched.next_bigram(hist)
        assert bigram in sched.config.bigrams

    def it_returns_none_bigram_before_unlock(self):
        sched = PslScheduler(load_config())
        hist = [_drill(".", "2026-07-26"), _drill(".", "2026-07-27")]
        assert sched.next_bigram(hist) is None

    def it_lets_a_lapsed_single_preempt_the_bigram_layer(self):
        # THE B1 REGRESSION GUARD: all singles mastered (bigrams unlocked), then a
        # single lapses → pending_single must return a SINGLE (not None), so the
        # server serves a due single instead of a bigram. (Which single wins is
        # earliest-due; the guarantee is simply that bigrams don't starve it.)
        sched = PslScheduler(load_config())
        hist = self._all_singles_mastered(sched)
        hist.append(_drill(".", "2026-08-20", acc=0.40))  # lapse on "."
        assert sched.bigrams_unlocked(hist) is True
        pending = sched.pending_single(hist, now="2026-08-20T00:00:00")
        assert pending is not None
        assert pending in {s.glyph for s in sched.config.symbols}
        # and "." itself is genuinely due (the lapse registered).
        assert sched.is_due(".", hist, now="2026-08-20T00:00:00") is True

    def it_has_no_pending_single_when_all_mastered_and_nothing_due(self):
        sched = PslScheduler(load_config())
        hist = self._all_singles_mastered(sched)
        # right after mastery, nothing is due → pending is None → bigrams may run.
        assert sched.pending_single(hist, now="2026-07-27T00:00:00") is None


class DescribeAdaptiveReps:
    def it_gives_a_short_burst_for_a_never_drilled_symbol(self):
        # No history -> a modest confirming burst, not the max grind.
        sched = PslScheduler(load_config())
        reps = sched.recommended_reps(".", [])
        assert 3 <= reps <= 8

    def it_grinds_a_fumbled_symbol_harder_than_a_clean_one(self):
        sched = PslScheduler(load_config())
        clean = [_drill(".", "2026-07-26", acc=1.0) for _ in range(4)]
        fumbled = [_drill(".", "2026-07-26", acc=0.60) for _ in range(4)]
        assert sched.recommended_reps(".", fumbled) > sched.recommended_reps(".", clean)

    def it_caps_reps_within_a_sane_band(self):
        sched = PslScheduler(load_config())
        awful = [_drill(".", "2026-07-26", acc=0.0) for _ in range(4)]
        reps = sched.recommended_reps(".", awful)
        assert 3 <= reps <= 30
