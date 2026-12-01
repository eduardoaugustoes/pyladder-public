"""Tests for the APPLY rescorer — a ledger in, a composite out, nothing else.

The point of this file is that the oracle is not circular. v4's own done
criterion said "reproduces a known composite", and with no worked example the
only known value is whatever the implementation emits — which proves
determinism, not correctness. Every weight could be wrong and it would stay
green forever.

So the fixture here is the one hand-computed in ``apply-plan-v4.md`` §3.7, and
the mutation test swaps the **adjacent** weights (A5 0.35 <-> A3 0.27). That
pair is the hardest case: it moves the composite by 0.000663 where every other
pair moves it by 0.02-0.06. A mutation test that swapped a distant pair would
stay green against a rescorer with A5 and A3 transposed.

The rescorer takes a ledger and returns a verdict. It opens no database, reads
no clock, and holds no session object — because v4 §8's invariant is that every
score is re-derivable offline, which is what makes the rubric revisable at all.
"""

from __future__ import annotations

import dataclasses

import pytest

from pyladder_sidecar.apply_ledger import (
    ApplyLedger,
    Edit,
    Question,
    Reveal,
    Run,
    Withheld,
    rescore,
)


# The §3.7 session, transcribed field by field from the doc:
#
#   W_critical = 4; Q = 5 questions of which 4 landed on distinct keys (one
#   repeat); two failures, both on constraints not yet revealed; 45 s idle
#   after the last reveal.
#
# Nothing here is chosen for convenience. The doc fixed these numbers by hand
# before any code existed, which is the only reason the assertions below mean
# anything.
def three_seven_ledger():
    withheld = [
        Withheld(key="k1", critical=True, asserts=(0,)),
        Withheld(key="k2", critical=True, asserts=(1,)),
        Withheld(key="k3", critical=True, asserts=(2,)),
        Withheld(key="k4", critical=True, asserts=(3,)),
    ]
    # Five questions, four landing on distinct keys, the fifth repeating k4.
    # A repeat has h_i = 0 because k4 was already matched: h counts questions
    # that matched an *as-yet-unmatched* key, which is what holds P <= 1.
    questions = [
        Question(t=10.0, matched="k1", specificity="named_condition"),
        Question(t=20.0, matched="k2", specificity="named_condition"),
        Question(t=30.0, matched="k3", specificity="named_condition"),
        Question(t=40.0, matched="k4", specificity="named_condition"),
        Question(t=50.0, matched="k4", specificity="named_condition"),
    ]
    reveals = [
        Reveal(t=11.0, text="...", keys=("k1",)),
        Reveal(t=21.0, text="...", keys=("k2",)),
        Reveal(t=31.0, text="...", keys=("k3",)),
        Reveal(t=41.0, text="...", keys=("k4",)),
    ]
    # A2 = 2 of 4 reveals changed code inside the window. Two edits land within
    # 120 s of a reveal and touch lines that reveal's constraint governs; the
    # other two reveals are followed by nothing.
    edits = [
        Edit(t=15.0, net_chars=40, lines=(1,)),
        Edit(t=25.0, net_chars=35, lines=(2,)),
    ]
    return ApplyLedger(
        problem_id="p1",
        session_id="s1",
        started_at="2026-09-01T12:00:00Z",
        withheld=tuple(withheld),
        questions=tuple(questions),
        reveals=tuple(reveals),
        edits=tuple(edits),
        runs=(Run(t=60.0, source_sha="a" * 8, results=()),),
        submits=(120.0,),
        # A5's two failures, transcribed from the doc's per-failure arithmetic
        # rather than derived — deriving them is Slice 2b/3's job, and doing it
        # here would make this fixture depend on code it is meant to check.
        failures=(
            # R1=1, R2'=1.0, R4'=1.0 (thrash 0), R5'=1.0 (edit at 12 s) -> 1.0000
            _failure(asked_after=True, cause="cause", thrash=0, first_edit=12.0),
            # R1=0, R2'=0.6 (guard, not recurring), R4'=0.5 (thrash 2),
            # R5'=0.5 (edit at 70 s) -> 0.3350
            _failure(asked_after=False, cause="guard_ok", thrash=2, first_edit=70.0),
        ),
        # 45 s idle after the last reveal, which is what drives stall.
        idle_after_last_reveal=45.0,
    )


def _failure(*, asked_after, cause, thrash, first_edit):
    from pyladder_sidecar.apply_ledger import Failure

    return Failure(
        asked_after_fail=asked_after,
        cause_addressed=cause,
        thrash=thrash,
        t_first_edit=first_edit,
        qualifying=True,
    )


class DescribeTheWorkedFixture:
    """C1 and C2 — the §3.7 session, and every axis inside it."""

    def it_reproduces_the_hand_computed_composite(self):
        verdict = rescore(three_seven_ledger())
        assert round(verdict.composite, 4) == 0.6861

    def it_reproduces_each_axis_independently(self):
        """C2 — not redundant with C1, and this is the reason.

        Weighting the *rounded* axes gives 0.686091; weighting full-precision
        axes gives 0.686087. Both round to 0.6861, so the composite alone cannot
        distinguish a round-early implementation from a correct one. Pinning
        each axis is where the two visibly disagree.
        """
        verdict = rescore(three_seven_ledger())
        assert round(verdict.axes["A5"], 4) == 0.6675
        assert round(verdict.axes["A3"], 4) == 0.6758
        assert round(verdict.axes["A2"], 4) == 0.5000
        assert round(verdict.axes["A1"], 4) == 1.0000

    def it_carries_full_precision_to_the_end(self):
        """C2's other half — round once, at the end.

        0.686087 is the full-precision composite. An implementation that rounds
        each axis to 4dp before weighting produces 0.686091 instead. Both pass
        the 4dp check above; only this one separates them.
        """
        verdict = rescore(three_seven_ledger())
        assert verdict.composite == pytest.approx(0.686087, abs=1e-6)

    def it_is_not_provisional_when_every_axis_is_defined(self):
        verdict = rescore(three_seven_ledger())
        assert not verdict.provisional
        assert verdict.undefined_axes == ()


class DescribeTheWeightMutation:
    """C3 — the anti-circularity oracle, at the pair where it is hardest.

    This does not swap the weights in the source; it asserts the property that
    makes such a swap detectable. If the composite computed with A5 and A3
    transposed equals the real one at 4dp, the fixture above proves nothing and
    this test says so.
    """

    def it_distinguishes_the_adjacent_weight_pair_at_four_decimals(self):
        ledger = three_seven_ledger()
        verdict = rescore(ledger)

        axes = verdict.axes
        swapped = (
            0.27 * axes["A5"]
            + 0.35 * axes["A3"]
            + 0.22 * axes["A2"]
            + 0.16 * axes["A1"]
        )

        # The delta is 0.000663 — six units in the fourth decimal place. Any
        # tolerance looser than 1e-4, or a 3dp assertion, swallows it.
        assert round(swapped, 4) != round(verdict.composite, 4)
        assert abs(swapped - verdict.composite) == pytest.approx(0.000663, abs=1e-6)

    def it_would_be_blind_to_a_distant_pair(self):
        """Why the adjacent pair specifically, recorded as an assertion.

        A5<->A1 moves the composite by 0.063 — a hundred times the adjacent
        delta. A mutation test built on that pair passes trivially and would
        stay green against a rescorer that had A5 and A3 transposed, which is
        the mistake most likely to actually happen.
        """
        axes = rescore(three_seven_ledger()).axes
        adjacent = abs(
            (0.27 * axes["A5"] + 0.35 * axes["A3"])
            - (0.35 * axes["A5"] + 0.27 * axes["A3"])
        )
        distant = abs(
            (0.16 * axes["A5"] + 0.35 * axes["A1"])
            - (0.35 * axes["A5"] + 0.16 * axes["A1"])
        )
        assert adjacent < distant / 50


class DescribeTheDegenerateSessions:
    """The cases v4 asserts but never computes. Both were found by arithmetic."""

    def it_survives_a_session_with_no_questions_and_no_reveals(self):
        """D-1 — F(0,0) is 0/0, and this is the likeliest first real session.

        v4 §3.5 says "Q=0 -> A3=0", which is true and insufficient: the
        denominator is 0.64*P + C, so P=0 alone is safe and only P=0 AND C=0
        divides by zero. A learner who codes blind without asking hits it.
        """
        ledger = three_seven_ledger().replace(
            questions=(), reveals=(), withheld=(), edits=()
        )
        verdict = rescore(ledger)  # must not raise
        assert verdict.provisional
        assert "A3" in verdict.undefined_axes

    def it_scores_a_session_that_asked_nothing_but_had_constraints(self):
        """The other half of D-1, and the one that actually reaches F(0,0).

        Above, no withheld constraints means A3 is undefined and the formula is
        never entered. Here the constraints exist and the learner asked nothing:
        P=0 from zero questions, C=0 from zero reveals, so the denominator is
        0.64*0 + 0 and a literal implementation raises ZeroDivisionError. This
        is the session shape v4 §3.5 describes as "coding blind is the floor".
        """
        ledger = three_seven_ledger().replace(questions=(), reveals=(), edits=())
        verdict = rescore(ledger)  # must not raise
        assert verdict.axes["A3"] == 0.0

    def it_marks_a_session_provisional_when_no_failure_qualifies(self):
        ledger = three_seven_ledger().replace(failures=())
        verdict = rescore(ledger)
        assert verdict.provisional
        assert "A5" in verdict.undefined_axes

    def it_redistributes_a_missing_axis_instead_of_scoring_it_zero(self):
        """An undefined axis is dropped, not counted as a zero.

        Found by mutation: asserting only ``provisional`` and ``0 <= c <= 1``
        left both behaviours green, so the whole redistribution — the thing v4
        defines twice and never composes — was untested. The two differ by a
        lot, and only in the direction that matters: scoring a missing axis as
        zero punishes a learner for a session shape the *problem* chose.

        Here A5 is undefined and the other three are 1.0. Dropped and rescaled,
        the composite is 1.0. Scored as a zero it would be 0.65.
        """
        ledger = _every_axis_perfect().replace(failures=())
        verdict = rescore(ledger)
        assert "A5" in verdict.undefined_axes
        assert verdict.composite == pytest.approx(1.0)

    def it_keeps_the_surviving_weights_summing_to_one(self):
        """The rescale, asserted directly rather than through a composite.

        Without it the same session scores 0.65 — the weights of whatever
        survived, unnormalised — which reads as a mediocre session rather than
        an incomplete one. Every axis at 1.0 must give 1.0 no matter how many
        axes are defined.
        """
        every_axis = _every_axis_perfect()
        # Only axes that can be dropped in isolation. Removing ``reveals`` would
        # leave A2 undefined but also drive A3 and A1 to zero — they read
        # reveals for coverage — so it tests axis coupling, not the rescale.
        # That coupling gets its own test below.
        for dropped, missing in (
            ({"failures": ()}, "A5"),
            ({"withheld": ()}, "A1"),
        ):
            verdict = rescore(every_axis.replace(**dropped))
            assert missing in verdict.undefined_axes, missing
            assert verdict.composite == pytest.approx(1.0), missing

    def it_scores_zero_for_an_axis_that_is_defined_but_unearned(self):
        """Undefined and zero are different, and the difference is who chose.

        Dropping the reveals leaves A2 *undefined* (no reveal to have a
        consequence) while A3 and A1 stay **defined at 0.0** — the constraints
        existed and went unsurfaced. That is a learner outcome, not a missing
        measurement, so it scores rather than dropping out. This is the
        distinction the whole undefined/zero split rests on, and it only shows
        up where one ledger field feeds three axes.
        """
        verdict = rescore(_every_axis_perfect().replace(reveals=(), edits=()))
        assert verdict.undefined_axes == ("A2",)
        assert verdict.axes["A3"] == 0.0
        assert verdict.axes["A1"] == 0.0
        assert verdict.axes["A5"] == pytest.approx(1.0)
        # A5 alone at 1.0 over the rescaled A5/A3/A1 weights: 0.35/0.78.
        assert verdict.composite == pytest.approx(0.35 / 0.78, abs=1e-6)

    def it_ignores_a_failure_on_an_already_revealed_constraint(self):
        """C16 — deliberate failure farming was free and maximally profitable.

        A failure whose constraint the learner already knows about does not
        qualify (§3.6), so manufacturing one and recovering from it neatly earns
        nothing. Found by mutation: every failure in the worked fixture
        qualifies, so removing the filter entirely changed no result.
        """
        farmed = _failure(
            asked_after=True, cause="cause", thrash=0, first_edit=0.0
        )
        farmed = dataclasses.replace(farmed, qualifying=False)
        genuine = _failure(
            asked_after=False, cause="unrelated", thrash=4, first_edit=120.0
        )

        verdict = rescore(three_seven_ledger().replace(failures=(farmed, genuine)))

        # The genuine failure scores 0.0 on every component. If the farmed one
        # counted, the mean would be 0.5 and the session would look recovered.
        assert verdict.axes["A5"] == pytest.approx(0.0)

    def it_is_provisional_when_only_farmed_failures_exist(self):
        """Farming does not merely score zero — it leaves A5 undefined.

        A session whose only failures were manufactured on known constraints
        demonstrated no recovery at all, so it is excluded from the trend rather
        than recorded as a bad recovery score.
        """
        farmed = dataclasses.replace(
            _failure(asked_after=True, cause="cause", thrash=0, first_edit=0.0),
            qualifying=False,
        )
        verdict = rescore(three_seven_ledger().replace(failures=(farmed,)))
        assert verdict.provisional
        assert "A5" in verdict.undefined_axes

    def it_never_lets_one_axis_alone_decide_a_session(self):
        """D-2 — the composition v4 defines each half of and never checks.

        W_critical=0 frees 0.43 onto A2 and A5; no qualifying failure frees 0.35
        off A5. Applied together and naively, A2 is left carrying weight 1.0 and
        question depth alone decides the session. It stays provisional instead,
        naming every axis it could not compute.
        """
        ledger = three_seven_ledger().replace(
            withheld=(), questions=(), reveals=(), failures=()
        )
        verdict = rescore(ledger)
        assert verdict.provisional
        assert set(verdict.undefined_axes) >= {"A1", "A5"}

    def it_reports_a_perfect_session_as_one(self):
        """The all-ones case v4 §3.3 verifies by hand: 0.35+0.27+0.22+0.16."""
        verdict = rescore(_every_axis_perfect())
        assert round(verdict.composite, 4) == 1.0
        assert not verdict.provisional


def _every_axis_perfect():
    """The §3.7 session with every axis driven to 1.0.

    A shared baseline for the redistribution tests: with all four axes at 1.0,
    the composite is 1.0 for *any* correct subset of them, so a test can drop one
    axis and assert 1.0 without the remaining values confounding the result.
    """
    return three_seven_ledger().replace(
            questions=tuple(
                Question(t=float(i), matched=f"k{i + 1}", specificity="named_condition")
                for i in range(4)
            ),
            # One edit inside each reveal's own window, so all four reveals are
            # consequential. Bunching them after the first reveal would score
            # A2 at 0.25 — the window is per reveal, not per session.
            edits=tuple(
                Edit(t=reveal.t + 1.0, net_chars=40, lines=(index,))
                for index, reveal in enumerate(three_seven_ledger().reveals)
            ),
            failures=(
                _failure(asked_after=True, cause="cause", thrash=0, first_edit=0.0),
            ),
        idle_after_last_reveal=0.0,
    )


class DescribeThePurity:
    """C4 — the rescorer reads a ledger, and nothing else.

    v4 §8's invariant is that every score is re-derivable offline. A rescorer
    that reaches for a database, a clock, or a live session cannot rescore last
    month's sessions after a weight changes, and the invariant is lost silently
    the first time someone tunes a parameter.
    """

    def it_takes_only_a_ledger(self):
        import inspect

        parameters = list(inspect.signature(rescore).parameters)
        assert parameters == ["ledger"]

    def it_computes_without_any_database(self, monkeypatch):
        """Stronger than reading the signature: forbid the module entirely.

        A signature check is satisfied by a rescorer that imports ExerciseDB
        internally. Making the import itself fail proves the dependency is not
        merely absent from the parameters.
        """
        import builtins

        real_import = builtins.__import__

        def forbid(name, *args, **kwargs):
            if "exercise_db" in name or name == "sqlite3":
                raise AssertionError(f"rescore reached for {name}")
            return real_import(name, *args, **kwargs)

        monkeypatch.setattr(builtins, "__import__", forbid)
        assert rescore(three_seven_ledger()).composite > 0
