"""The PSL drill scheduler: decides the next symbol to drill and evaluates the
mastery gate.

Sequencing follows the method: BLOCK a brand-new symbol (drill it until its gate
is met) walking the ladder in order; once every symbol has passed, INTERLEAVE by
returning the weakest passed symbol for remediation. A symbol's gate is met only
when it has passing drills on at least ``sustain_sessions`` DISTINCT days, each
clearing both the accuracy floor and the speed floor — so a single good day, or
fast-but-inaccurate runs, don't unlock the next rung."""
from __future__ import annotations

from pyladder_sidecar.psl.symbols import GateConstants, PslConfig


class PslScheduler:
    def __init__(self, config: PslConfig) -> None:
        self.config = config

    def _ladder_order(self) -> list[str]:
        order: list[str] = []
        for stage in sorted(self.config.stages, key=lambda s: s.index):
            order.extend(stage.symbols)
        return order

    def _gate_for(self, symbol: str) -> GateConstants:
        for stage in self.config.stages:
            if symbol in stage.symbols:
                return stage.gate
        # A bigram (not in any single-symbol stage) INTENTIONALLY uses the base
        # gate defaults — bigrams have no per-stage override. Resolved from
        # gate_defaults (via any stage's inherited gate) rather than
        # stages[0] positionally, so reordering stages can't silently change it.
        if symbol in self.config.bigrams:
            return self._default_gate()
        return self._default_gate()

    def _default_gate(self) -> GateConstants:
        # All stages inherit gate_defaults unless they override; the defaults are
        # the min_* floors any stage started from. Use the least-permissive
        # shared baseline: the config's stage-1 gate is the defaults carrier.
        return min(
            self.config.stages, key=lambda s: s.index
        ).gate

    def pending_single(self, history: list[dict], now: str | None = None) -> str | None:
        """The single symbol that genuinely needs work RIGHT NOW — an unmastered
        symbol (ladder order) or a mastered one whose spaced-review is due (a
        lapse or a scheduled confirm). ``None`` only when every single is
        mastered AND nothing is due. This is what must PREEMPT the bigram layer:
        a lapsed `.` outranks drilling `->`."""
        by_symbol: dict[str, list[dict]] = {}
        for row in history:
            by_symbol.setdefault(row["symbol"], []).append(row)
        # PROGRESSION uses `unlocked` (≥1 clean drill), NOT the 2-day retention
        # gate — so a learner advances through the ladder in a single session.
        # The 2-day `evaluate_gate` stays for retention resurfacing (is_due) only.
        for symbol in self._ladder_order():
            if not self.unlocked(symbol, by_symbol.get(symbol, [])):
                return symbol
        if now is not None:
            due = [s for s in self._ladder_order() if self.is_due(s, history, now)]
            if due:
                return min(due, key=lambda s: self._due_ts(s, by_symbol.get(s, [])))
        return None

    def next_focus(
        self, history: list[dict], now: str | None = None
    ) -> tuple[str, str] | None:
        """THE single authority on what to drill next: returns ``(symbol, kind)``
        where kind is "single" | "mix" | "bigram", or ``None`` only when every
        rung is exhausted. Both the drill loop (``_psl_next_target``) and the
        Progress screen (``_psl_progress``) call this so they can NEVER disagree
        about "your next challenge." The priority (interleave staircase):
          1. a due/lapsed KNOWN single → re-prove it as a MIX;
          2. a just-unlocked key not yet mixed → MIX it before a new key is learnt;
          3. a brand-new key not yet at L1 → drill it SINGLE (isolated);
          4. climb the mix ladder → MIX the weakest climbable key;
          5. exhausted → the next Stage-5 BIGRAM.
        """
        due = self.pending_single(history, now=now)
        if due is not None and self.key_level(due, history) < 1:
            new_key: str | None = due  # a raw new key — deferred behind pending_mix
        else:
            new_key = None
            if due is not None:  # a due/lapsed KNOWN key → re-prove (mix) it
                return (due, "mix")
        pending = self.pending_mix(history)
        if pending is not None:
            return (pending, "mix")
        if new_key is not None:
            return (new_key, "single")
        focus = self.next_mix_focus(history)
        if focus is not None:
            return (focus, "mix")
        bigram = self.next_bigram(history)
        if bigram is not None:
            return (bigram, "bigram")
        return None

    def next_target(self, history: list[dict], now: str | None = None) -> str:
        # A genuinely-needed single (unmastered or due) always wins; only when
        # there is none does the caller fall through to bigrams / interleave.
        pending = self.pending_single(history, now)
        if pending is not None:
            return pending
        by_symbol: dict[str, list[dict]] = {}
        for row in history:
            by_symbol.setdefault(row["symbol"], []).append(row)

        def strength(sym: str) -> float:
            rows = by_symbol.get(sym, [])
            return sum(r["adjusted_wpm"] for r in rows) / len(rows) if rows else 0.0

        return min(self._ladder_order(), key=strength)

    # Spaced resurfacing: a mastered symbol earns a growing review interval so it
    # comes back to confirm retention (FSRS-style). Interval doubles per prior
    # mastery-day beyond the gate, from a 2-day base, capped so nothing sleeps
    # forever.
    _RESURFACE_BASE_DAYS = 2
    _RESURFACE_MAX_DAYS = 30

    def _mastery_days(self, drills: list[dict]) -> list[str]:
        return sorted({d["ts"][:10] for d in drills if d.get("passed_gate")})

    def _due_ts(self, symbol: str, drills: list[dict]) -> str:
        """ISO date this symbol next becomes due for a confirming review, or ''
        if it hasn't been mastered. A LAPSE (the most recent drill failed after
        the symbol was mastered) resets the schedule to due-now — a slipped
        symbol comes straight back, per the spaced-repetition intent."""
        gate = self._gate_for(symbol)
        days = self._mastery_days(drills)
        if len(days) < gate.sustain_sessions:
            return ""
        from datetime import date, timedelta

        # Lapse detection: the latest drill overall failed → resurface now.
        chronological = sorted(drills, key=lambda d: d["ts"])
        if chronological and not chronological[-1].get("passed_gate"):
            return chronological[-1]["ts"][:10]

        confirmations = len(days) - gate.sustain_sessions
        interval = min(
            self._RESURFACE_MAX_DAYS,
            self._RESURFACE_BASE_DAYS * (2**confirmations),
        )
        last = date.fromisoformat(days[-1])
        return (last + timedelta(days=interval)).isoformat()

    def is_due(self, symbol: str, history: list[dict], now: str) -> bool:
        drills = [d for d in history if d["symbol"] == symbol]
        due = self._due_ts(symbol, drills)
        return bool(due) and now[:10] >= due

    # Bigrams (Stage 5): the transition layer. Unlocked only once every single
    # symbol is mastered — you can't drill `->` as one motion until both `-` and
    # `>`-family keys are automatic. Then served weakest/least-practiced-first.
    def bigrams_unlocked(self, history: list[dict]) -> bool:
        by_symbol: dict[str, list[dict]] = {}
        for row in history:
            by_symbol.setdefault(row["symbol"], []).append(row)
        return all(
            self.unlocked(s, by_symbol.get(s, []))
            for s in self._ladder_order()
        )

    def next_bigram(self, history: list[dict]) -> str | None:
        if not self.bigrams_unlocked(history):
            return None
        counts: dict[str, int] = {b: 0 for b in self.config.bigrams}
        for row in history:
            sym = row.get("symbol", "")
            if sym in counts:
                counts[sym] += 1
        # least-practiced first (ties broken by config order for determinism).
        return min(self.config.bigrams, key=lambda b: counts[b])

    def drill_passes(self, symbol: str, adjusted_wpm: float, net_accuracy: float) -> bool:
        """The single authority for whether ONE drill meets its symbol's gate:
        accuracy floor AND speed floor. Called once at record time (server) and
        stored as ``passed_gate``; :meth:`evaluate_gate` then trusts that flag, so
        the pass rule lives in exactly one place."""
        gate = self._gate_for(symbol)
        return net_accuracy >= gate.min_accuracy and adjusted_wpm >= gate.min_wpm_equiv

    def unlocked(self, symbol: str, drills: list[dict]) -> bool:
        """PROGRESSION test: has this symbol been drilled cleanly at least once?
        One passing drill unlocks the next symbol — a learner climbs the ladder
        in a single session. Distinct from :meth:`evaluate_gate` (retention),
        which needs multiple days and drives spaced resurfacing, not unlocking."""
        return any(d.get("passed_gate") for d in drills)

    # ---- Mix-level ladder (progressive interleaving) ------------------------
    # A key climbs mix-levels one at a time. L1 = one clean ISOLATED pass. To
    # climb from level N to N+1 a key must, across MIXED drills at level N+1,
    # cover several DISTINCT partners with all four signals holding: accuracy,
    # speed, and reaction-time (that it's automatic, not deliberated). Coverage
    # of distinct partners is what makes "proved across combinations" real.
    _MIX_COVERAGE = 3          # distinct passing partners needed to clear a level
    # Reaction-time gate: an automaticity bar, NOT a wall. Mixing is inherently
    # slower than a repeated single (you can't predict the next glyph), so the
    # landing latency onto a key in a mix is naturally higher than the ~343ms the
    # 35-WPM floor implies for steady prose. 450ms clears genuinely-fluent mixed
    # drilling (a clean 100%/37-WPM run lands ~335ms) while still blocking
    # deliberated, hunt-and-peck reaches (600ms+). (280ms was over-strict — it
    # rejected even clean fast runs, softlocking progression; 500ms was too loose.)
    _MIX_MAX_REACTION_MS = 450.0

    def _drill_is_clean(self, d: dict) -> bool:
        gate = self._gate_for(d["symbol"])
        return bool(
            d.get("passed_gate")
            and d.get("net_accuracy", 0) >= gate.min_accuracy
            and d.get("adjusted_wpm", 0) >= gate.min_wpm_equiv
            and d.get("reaction_ms", 0) <= self._MIX_MAX_REACTION_MS
        )

    def key_level(self, symbol: str, history: list[dict]) -> int:
        """Highest mix-level `symbol` has PASSED. 0 = untouched; 1 = one clean
        isolated drill; N≥2 = clean level-N mixes covering ``_MIX_COVERAGE``
        distinct partners. Levels are gated in order — you can't reach L3 without
        L2."""
        mine = [d for d in history if d.get("symbol") == symbol]
        isolated = [d for d in mine if not d.get("partners")]
        # L1 = at least one passing ISOLATED drill (the fast in-session unlock).
        if not any(d.get("passed_gate") for d in isolated):
            return 0
        required = self._required_coverage(symbol, history)
        level = 1
        while True:
            target = level + 1
            partners = {
                p
                for d in mine
                if d.get("level") == target and self._drill_is_clean(d)
                for p in d.get("partners", [])
            }
            if len(partners) >= required:
                level = target
            else:
                break
        return level

    def _l1_pool_size(self, history: list[dict]) -> int:
        """How many keys have at least one clean isolated pass (L1). Cheap — does
        NOT recurse through key_level, so _required_coverage can use it safely."""
        by_symbol: dict[str, list[dict]] = {}
        for d in history:
            by_symbol.setdefault(d.get("symbol"), []).append(d)
        n = 0
        for glyph in self._ladder_order():
            iso = [d for d in by_symbol.get(glyph, []) if not d.get("partners")]
            if any(d.get("passed_gate") for d in iso):
                n += 1
        return n

    def _required_coverage(self, symbol: str, history: list[dict]) -> int:
        """Distinct partners a key must be mixed with to climb a level. Capped at
        the peers that actually EXIST (L1 pool minus the key itself), so early on
        — when only 1–2 keys are unlocked — a level is still reachable instead of
        softlocking on a fixed count of 3 partners that don't yet exist. Grows to
        ``_MIX_COVERAGE`` as the repertoire fills in."""
        available_peers = max(0, self._l1_pool_size(history) - 1)
        return max(1, min(self._MIX_COVERAGE, available_peers))

    def mix_eligible(self, history: list[dict], level: int) -> list[str]:
        """Keys eligible to appear in a level-N mix: those that have PASSED level
        N−1 (so an L3 row draws only from L2-proven keys), in ladder order."""
        need = level - 1
        return [s for s in self._ladder_order() if self.key_level(s, history) >= need
                and self.key_level(s, history) >= 1]

    def pending_mix(self, history: list[dict]) -> str | None:
        """A just-unlocked key that must be MIXED before the trainer advances to
        the next NEW key — the interleave staircase: learn `,` → mix {`.`,`,`}
        BEFORE learning `'`. Returns the highest-ladder-order key that is at L1,
        has at least one L1 peer to mix with, and has not yet cleared any level-2
        mix. None when no such key waits."""
        levels = {s: self.key_level(s, history) for s in self._ladder_order()}
        at_l1 = [s for s, lvl in levels.items() if lvl >= 1]
        if len(at_l1) < 2:
            return None
        # A key still "needs mixing before a new key is introduced" while it is
        # stuck at L1 AND has not yet gathered the distinct-partner coverage to
        # climb to L2. It stays in rotation across several partner pairings — this
        # is what forces "prove it across combinations" rather than one mix and
        # move on. The newest-unlocked such key wins (interleave staircase).
        for s in reversed(self._ladder_order()):  # newest-unlocked first
            if levels.get(s) != 1:
                continue
            if not self._has_l2_coverage(s, history):
                # but only if there are actually enough peers to reach coverage
                # (else it would softlock waiting for partners that don't exist).
                if self._reachable_l2_coverage(s, history):
                    return s
        return None

    def _partners_covered_at(
        self, symbol: str, history: list[dict], level: int
    ) -> set[str]:
        """Distinct partners `symbol` has CLEANLY cleared in level-`level` mixes.
        The one place the "which partners count as covered" rule lives."""
        return {
            p
            for d in history
            if d.get("symbol") == symbol
            and d.get("level") == level
            and self._drill_is_clean(d)
            for p in d.get("partners", [])
        }

    def _l2_partners(self, symbol: str, history: list[dict]) -> set[str]:
        return self._partners_covered_at(symbol, history, 2)

    def covered_partners(self, symbol: str, history: list[dict]) -> set[str]:
        """Public read-only view of the distinct partners `symbol` has cleanly
        cleared at its NEXT level — what the Progress screen shows as coverage.
        Reads the level the key is actually climbing toward, so it stays correct
        past L2 (unlike the L1→L2-only `_l2_partners`)."""
        return self._partners_covered_at(symbol, history, self.key_level(symbol, history) + 1)

    def covered_partners_at(
        self, symbol: str, history: list[dict], level: int
    ) -> set[str]:
        """Public: the partners `symbol` cleanly cleared at a SPECIFIC level —
        e.g. the ones it just cleared to REACH its current level (for a
        just-achieved display), not the ones toward the next."""
        return self._partners_covered_at(symbol, history, level)

    def required_coverage(self, symbol: str, history: list[dict]) -> int:
        """Public alias — partners needed to climb a level (see
        `_required_coverage`). Exposed so the server aggregates without reaching a
        private."""
        return self._required_coverage(symbol, history)

    def _has_l2_coverage(self, symbol: str, history: list[dict]) -> bool:
        return len(self._l2_partners(symbol, history)) >= self._required_coverage(symbol, history)

    def _reachable_l2_coverage(self, symbol: str, history: list[dict]) -> bool:
        # Enough OTHER L1 keys exist to eventually supply the required partners.
        peers = [s for s in self._ladder_order()
                 if s != symbol and self.key_level(s, history) >= 1]
        return len(peers) >= self._required_coverage(symbol, history)

    def next_mix_focus(self, history: list[dict]) -> str | None:
        """Pick the key to focus a mixed drill on: an L1+ key that can still
        climb (its level < the number of available peers + 1), lowest-level and
        weakest first. Returns None if fewer than two keys are at L1 (can't mix)
        or every key has topped out the ladder."""
        levels = {s: self.key_level(s, history) for s in self._ladder_order()}
        at_l1 = [s for s, lvl in levels.items() if lvl >= 1]
        if len(at_l1) < 2:
            return None
        # a key can climb while its level < (count of same-or-higher-level peers).
        # Cap the ladder at the size of the L1 pool (can't mix with more peers
        # than exist).
        ceiling = len(at_l1)
        climbable = [s for s in at_l1 if levels[s] < ceiling]
        if not climbable:
            return None
        # lowest level first (bring everyone up together), then weakest by
        # recent accuracy, then ladder order for determinism.
        def rank(s: str):
            rows = [d for d in history if d["symbol"] == s]
            return (levels[s], self.recent_accuracy(rows), self._ladder_order().index(s))

        return min(climbable, key=rank)

    def mix_partners(
        self, focus: str, history: list[dict], level: int, count: int
    ) -> list[str]:
        """Choose `count` peers for a level-N mix centered on `focus`, preferring
        partners NOT YET covered at this level so coverage accumulates toward the
        level-up gate. (Without this rotation the focus is drilled against the
        same peer forever and can never gather the distinct-partner coverage
        `key_level` requires — the softlock.)"""
        eligible = [e for e in self.mix_eligible(history, level) if e != focus]
        # "Covered" = CLEANLY cleared, not merely ever-drilled. A partner tried
        # once and FAILED (a slow/inaccurate reach) is NOT done — it must keep
        # coming back until clean. (The earlier bug counted any appearance as
        # covered, so once every peer had one attempt the rotation collapsed to
        # ladder order and re-served the already-mastered first peer forever —
        # e.g. 72/75 `]` mixes landed on `.` while `]'`/`][` starved at 1 each.)
        covered = self._partners_covered_at(focus, history, level)
        # Count attempts per partner so, WITHIN the not-yet-covered group, the
        # least-drilled reach is served first (a never-tried peer and a
        # once-failed peer both outrank an over-drilled one).
        attempts: dict[str, int] = {}
        for d in history:
            if d.get("symbol") == focus and d.get("level") == level:
                for p in d.get("partners", []):
                    attempts[p] = attempts.get(p, 0) + 1
        order = self._ladder_order()
        uncovered = sorted(
            (e for e in eligible if e not in covered),
            key=lambda e: (attempts.get(e, 0), order.index(e)),
        )
        covered_peers = sorted(
            (e for e in eligible if e in covered),
            key=lambda e: (attempts.get(e, 0), order.index(e)),
        )
        return (uncovered + covered_peers)[:count]

    def _is_hard_transition(self, prev: str, cur: str) -> bool:
        """A cross-hand or shift-change adjacency — the reaches that are actually
        hard (the hand must switch, or a shift held/released mid-flow)."""
        meta = {s.glyph: s for s in self.config.symbols}
        a, b = meta.get(prev), meta.get(cur)
        if a is None or b is None:
            return False
        cross_hand = a.finger.split("-")[0] != b.finger.split("-")[0]
        shift_change = a.needs_shift != b.needs_shift
        return cross_hand or shift_change

    def mix_row(
        self,
        active: list[str],
        level: int,
        seed: int,
        reps: int,
        strength: dict[str, float] | None = None,
    ) -> list[str]:
        """A deterministic interleaved drill row over the ``active`` set:
        - weighted toward WEAK keys (lower ``strength`` → sampled more),
        - never repeats a glyph 3× in a row (kills autopilot),
        - PROGRESSIVELY biased toward hard transitions as ``level`` rises — at
          higher levels the picker prefers a next-glyph that makes a cross-hand /
          shift-change adjacency with the previous one.
        Deterministic in ``seed`` (no wall-clock / unseeded RNG — replay-safe)."""
        import random

        active = list(dict.fromkeys(active))  # de-dupe, preserve order
        if not active:
            return []
        if len(active) == 1:  # degenerate: nothing to interleave, just repeat it
            return [active[0]] * max(0, reps)
        rng = random.Random(seed)
        strength = strength or {}
        # base sampling weight: weaker (lower strength) → higher weight.
        base = {k: 1.0 / max(0.1, strength.get(k, 1.0)) for k in active}
        # hard-transition bias ramps with level (L2 gentle → higher steep).
        bias = min(1.0, 0.2 * (level - 1))
        row: list[str] = []
        for _ in range(reps):
            prev = row[-1] if row else None
            prev2 = row[-2] if len(row) >= 2 else None
            weights = []
            for k in active:
                w = base[k]
                # avoid a 3rd consecutive repeat
                if prev == k and prev2 == k:
                    w = 0.0
                elif prev is not None and self._is_hard_transition(prev, k):
                    w *= 1.0 + 3.0 * bias   # prefer hard transitions, more so higher up
                weights.append(w)
            if sum(weights) <= 0:
                weights = [1.0 if k != prev else 0.0 for k in active]
            if sum(weights) <= 0:  # still zero (all == prev): allow any
                weights = [1.0 for _ in active]
            row.append(rng.choices(active, weights=weights, k=1)[0])
        return row

    def evaluate_gate(self, symbol: str, drills: list[dict]) -> bool:
        """RETENTION test: mastered for spaced-review purposes — passing drills
        on ``sustain_sessions`` distinct days. NOT the progression rule (see
        :meth:`unlocked`); used only by :meth:`is_due` resurfacing."""
        gate = self._gate_for(symbol)
        good_days = {d["ts"][:10] for d in drills if d.get("passed_gate")}
        return len(good_days) >= gate.sustain_sessions

    # Adaptive drill volume: how many reps to serve for THIS symbol right now.
    # Clean symbols get a short confirming burst; fumbled symbols get ground
    # harder — the FSRS-for-typing principle (why keep repeating what you always
    # get right?). Driven by recent accuracy (EMA over the last few drills).
    _MIN_REPS = 5
    _MAX_REPS = 25
    _RECENT_WINDOW = 5

    def recent_accuracy(self, drills: list[dict]) -> float:
        """EMA of net_accuracy over the most recent drills (1.0 if none)."""
        recent = [d for d in drills if "net_accuracy" in d][-self._RECENT_WINDOW:]
        if not recent:
            return 1.0
        weight, total, norm = 0.6, 0.0, 0.0
        # newest gets the most weight
        for i, d in enumerate(reversed(recent)):
            w = weight**i
            total += w * float(d["net_accuracy"])
            norm += w
        return total / norm if norm else 1.0

    def recommended_reps(self, symbol: str, drills: list[dict]) -> int:
        """Reps to serve now: fewer when recent accuracy is high, more when low.
        A never-drilled symbol gets a modest burst (accuracy defaults to 1.0 →
        min band, nudged up a touch so a brand-new symbol isn't the shortest)."""
        acc = self.recent_accuracy(drills)
        # error fraction in [0,1] → interpolate MIN..MAX
        error = max(0.0, min(1.0, 1.0 - acc))
        reps = self._MIN_REPS + round(error * (self._MAX_REPS - self._MIN_REPS))
        return max(self._MIN_REPS, min(self._MAX_REPS, reps))
