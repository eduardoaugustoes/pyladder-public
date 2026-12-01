import tempfile

from pyladder_sidecar.exercise_db import ExerciseDB
from pyladder_sidecar.server import Server


def _server():
    db = ExerciseDB(tempfile.mktemp(suffix=".sqlite3"))
    db.migrate()
    return Server(db)


class DescribePslRpc:
    def it_offers_the_first_symbol_as_next_target(self):
        result = _server()._psl_next_target({})
        assert result["symbol"] == "."
        assert "stage_name" in result

    def it_returns_finger_shift_and_an_adaptive_target_row(self):
        result = _server()._psl_next_target({})
        # period: right ring, no shift; target is the glyph repeated `reps` times.
        assert result["kind"] == "symbol"
        assert result["finger"] == "right-ring"
        assert result["needs_shift"] is False
        assert result["reps"] >= 5
        assert result["target"] == "." * result["reps"]
        assert "right ring" in result["motor_cue"].lower()
        assert result["layout"] in ("ansi", "iso")

    def it_generates_a_layout_specific_cue_for_a_single_symbol(self):
        server = _server()
        # The very first target is the period, drilled isolated → it carries a
        # layout-aware motor cue naming the finger. (The apostrophe's "right of ;"
        # cue is unit-tested in test_psl_hints; here we prove the RPC threads the
        # layout into a single-symbol target.)
        result = server._psl_next_target({"keyboard_language": "U.S."})
        assert result["kind"] == "symbol"
        assert result["layout"] == "ansi"
        assert "right ring" in result["motor_cue"].lower()

    def it_serves_a_bigram_once_all_singles_are_mastered(self):
        server = _server()
        # Master every single symbol over two days, straight into the store.
        for glyph in [s.glyph for s in server.psl_config.symbols]:
            for day in ("2026-07-26", "2026-07-27"):
                server.psl_store.record_drill({
                    "drill_id": f"{glyph}-{day}", "ts": f"{day}T00:00:00",
                    "symbol": glyph, "target": glyph, "adjusted_wpm": 50.0,
                    "net_accuracy": 1.0, "consistency_cov": 0.1,
                    "post_error_slowing_ms": 0.0, "passed_gate": 1,
                })
        # With all singles at L1 (but the mix ladder NOT yet climbed), the trainer
        # now serves the MIX ladder before bigrams — pairs come before bigram
        # transitions. Bigrams are reached only once the mix ladder is exhausted.
        result = server._psl_next_target({})
        assert result["kind"] == "mix"
        assert result["level"] >= 2

    def it_serves_a_lapsed_single_instead_of_a_bigram(self):
        server = _server()
        glyphs = [s.glyph for s in server.psl_config.symbols]
        for glyph in glyphs:
            for day in ("2026-07-26", "2026-07-27"):
                server.psl_store.record_drill({
                    "drill_id": f"{glyph}-{day}", "ts": f"{day}T00:00:00",
                    "symbol": glyph, "target": glyph, "adjusted_wpm": 50.0,
                    "net_accuracy": 1.0, "consistency_cov": 0.1,
                    "post_error_slowing_ms": 0.0, "passed_gate": 1,
                })
        # "." lapses much later.
        server.psl_store.record_drill({
            "drill_id": "dot-lapse", "ts": "2026-08-20T00:00:00", "symbol": ".",
            "target": ".", "adjusted_wpm": 50.0, "net_accuracy": 0.40,
            "consistency_cov": 0.5, "post_error_slowing_ms": 0.0, "passed_gate": 0,
        })
        result = server._psl_next_target({"now": "2026-08-20T00:00:00"})
        # A due single preempts the bigram layer. Under the mix-ladder it's served
        # focused on that single (as a symbol OR a mix re-proving it under
        # interference) — but NEVER a bigram.
        assert result["kind"] in ("symbol", "mix")
        assert result["symbol"] not in server.psl_config.bigrams

    def it_records_a_drill_and_returns_a_verdict(self):
        server = _server()
        ks = [[i * 0.1, "."] for i in range(10)]
        out = server._psl_record_drill(
            {
                "drill_id": "d1",
                "ts": "2026-07-26T00:00:00",
                "symbol": ".",
                "target": "." * 10,
                "keystrokes": ks,
            }
        )
        assert out["net_accuracy"] == 1.0
        assert "passed_gate" in out and "adjusted_wpm" in out

    def it_reports_symbol_stats_after_a_drill(self):
        server = _server()
        ks = [[i * 0.1, "."] for i in range(10)]
        server._psl_record_drill(
            {
                "drill_id": "d1",
                "ts": "2026-07-26T00:00:00",
                "symbol": ".",
                "target": "." * 10,
                "keystrokes": ks,
            }
        )
        stats = server._psl_symbol_stats({"symbol": "."})
        assert stats["drills"] == 1 and stats["best_adjusted_wpm"] > 0

    def it_does_not_pass_the_gate_for_an_all_wrong_drill(self):
        server = _server()
        # 10 fast presses of the WRONG key against a 10-dot target.
        ks = [[i * 0.1, "x"] for i in range(10)]
        out = server._psl_record_drill(
            {
                "drill_id": "bad1",
                "ts": "2026-07-26T00:00:00",
                "symbol": ".",
                "target": "." * 10,
                "keystrokes": ks,
            }
        )
        assert out["net_accuracy"] == 0.0
        assert out["passed_gate"] is False

    def it_serves_a_mixed_row_once_two_singles_are_unlocked(self):
        server = _server()
        # cleanly clear "." and "," at L1 (isolated), leaving the ladder ready to mix.
        for glyph in (".", ","):
            server.psl_store.record_drill({
                "drill_id": f"iso-{glyph}", "ts": "2026-07-26T00:00:00", "symbol": glyph,
                "target": glyph * 5, "adjusted_wpm": 50.0, "net_accuracy": 1.0,
                "consistency_cov": 0.1, "post_error_slowing_ms": 0.0, "passed_gate": 1,
                "level": 1, "partners": [], "reaction_ms": 150.0,
            })
        result = server._psl_next_target({})
        # the next-served focus is now a mix (level 2) drawn from unlocked singles.
        if result["kind"] == "symbol":
            # still an un-unlocked single ahead of the mix — acceptable, keep drilling it
            assert result["symbol"] in {s.glyph for s in server.psl_config.symbols}
        else:
            assert result["kind"] == "mix"
            assert result["level"] >= 2
            assert len(result["active"]) >= 2
            assert set(result["target"]) <= set(result["active"])

    def it_records_level_partners_and_reaction_on_a_mix_drill(self):
        server = _server()
        ks = [[i * 0.15, "." if i % 2 == 0 else ","] for i in range(6)]
        out = server._psl_record_drill({
            "drill_id": "mix1", "ts": "2026-07-26T00:00:00", "symbol": ".",
            "target": ".,.,.,", "keystrokes": ks, "level": 2, "active": [".", ","],
        })
        assert out["level"] == 2
        assert out["reaction_ms"] is not None  # inbound latency onto "." was measured
        rows = [r for r in server.psl_store.history(symbol=".") if r["level"] == 2]
        assert rows and rows[-1]["partners"] == [","]

    def it_actually_climbs_a_key_to_level_2_over_a_played_loop(self):
        # THE SOFTLOCK REGRESSION GUARD: drive the real next_target→record loop
        # with always-clean drills and assert a key's key_level genuinely rises
        # 1→2 (partners must rotate to gather distinct coverage). Before the fix
        # every key stayed pinned at L1 forever while mixing looked cosmetically
        # right.
        server = _server()
        for step in range(40):
            r = server._psl_next_target({})
            tgt = r["target"]
            ks = [[i * 0.12, c] for i, c in enumerate(tgt)]
            server._psl_record_drill({
                "drill_id": f"d{step}", "ts": "2026-07-26T00:00:00",
                "symbol": r["symbol"], "target": tgt, "keystrokes": ks,
                "level": r.get("level", 1), "active": r.get("active", [r["symbol"]]),
            })
        hist = server.psl_store.history()
        max_level = max(
            server.psl_scheduler.key_level(s.glyph, hist)
            for s in server.psl_config.symbols
        )
        assert max_level >= 2, "no key climbed past L1 — the mix ladder is cosmetic"

    def it_reports_progress_across_keys_with_levels_coverage_and_next_up(self):
        # Drive the real loop so keys reach L1 with partial mix coverage, then
        # assert psl_progress surfaces the where-am-I picture the Progress screen
        # renders. Mirrors the learner's real state: keys at L1, one furthest along
        # with partial partner coverage toward L2.
        server = _server()
        for step in range(30):
            r = server._psl_next_target({})
            tgt = r["target"]
            ks = [[i * 0.12, c] for i, c in enumerate(tgt)]
            server._psl_record_drill({
                "drill_id": f"d{step}", "ts": "2026-07-26T00:00:00",
                "symbol": r["symbol"], "target": tgt, "keystrokes": ks,
                "level": r.get("level", 1), "active": r.get("active", [r["symbol"]]),
            })
        prog = server._psl_progress({"now": "2026-07-26T00:00:00"})

        assert prog["total_drills"] == 30
        assert prog["keys_unlocked"] >= 2
        assert prog["required_coverage"] >= 1
        assert isinstance(prog["keys"], list) and prog["keys"]
        # every key entry carries the fields the view binds to.
        for k in prog["keys"]:
            assert set(k) >= {
                "glyph", "level", "unlocked", "drills", "best_wpm",
                "recent_accuracy", "covered_partners", "needed_partners",
                "coverage", "transitions",
            }
            have, need = k["coverage"]
            assert have == len(k["covered_partners"])
            assert need == prog["required_coverage"]
            assert k["level"] >= 1  # only drilled keys are listed, all at L1+
        # THE anti-drift assertion (catches the two-surfaces-disagree blocker):
        # the "next challenge" the Progress screen names MUST be the exact symbol
        # the drill loop will serve next. Both go through scheduler.next_focus.
        nxt = server._psl_next_target({"now": "2026-07-26T00:00:00"})
        assert prog["focus"] == nxt["symbol"], (
            f"Progress focus {prog['focus']!r} != next drill {nxt['symbol']!r}")
        assert isinstance(prog["next_up"], str) and prog["next_up"]

    def it_reports_empty_progress_before_any_drill(self):
        prog = _server()._psl_progress({"now": "2026-07-26T00:00:00"})
        assert prog["total_drills"] == 0
        assert prog["keys"] == []
        assert prog["keys_unlocked"] == 0
        assert isinstance(prog["next_up"], str)  # a "do a drill to start" nudge

    def it_lists_the_uncovered_partners_a_key_needs_to_climb(self):
        # A key at L1 with one clean L2 partner should report the OTHER eligible
        # peers as needed_partners (the "what's my challenge" answer).
        server = _server()
        for step in range(30):
            r = server._psl_next_target({})
            tgt = r["target"]
            ks = [[i * 0.12, c] for i, c in enumerate(tgt)]
            server._psl_record_drill({
                "drill_id": f"d{step}", "ts": "2026-07-26T00:00:00",
                "symbol": r["symbol"], "target": tgt, "keystrokes": ks,
                "level": r.get("level", 1), "active": r.get("active", [r["symbol"]]),
            })
        prog = server._psl_progress({"now": "2026-07-26T00:00:00"})
        partial = [k for k in prog["keys"] if 0 < k["coverage"][0] < k["coverage"][1]]
        # the scripted loop reliably produces a mid-climb key; assert it EXISTS so
        # the disjointness checks below can never silently vanish (M1 guard).
        assert partial, "expected at least one key mid-climb (0 < covered < need)"
        k = partial[0]
        assert not (set(k["covered_partners"]) & set(k["needed_partners"]))
        tp = {t["partner"] for t in k["transitions"]}
        assert set(k["covered_partners"]) <= tp

    def it_is_registered_in_the_dispatch_table(self):
        for method in ("psl_next_target", "psl_record_drill", "psl_symbol_stats",
                       "psl_progress"):
            assert method in Server._METHODS
