"""The APPLY problem file — withheld constraints, their asserts, and red herrings.

A problem is an atom plus the constraints its prompt deliberately does not
state. Each withheld key owns the assert ordinals that enforce it, which is what
lets a failing run say "a constraint you have not asked about is being tested"
without naming it.

Two validation rules carry real weight and both are new here — ``atomctl`` has
zero red-herring enforcement today (verified: no ``red_herring`` references in
``sidecar/tools/atomctl.py``).

**Ordinal coverage.** A withheld key with no asserts is a constraint the tests
never enforce, so asking about it changes nothing and the problem silently
teaches that questions do not matter.

**Red herrings (§4, G6).** At least 2 shown per attempt, drawn from a pool of at
least 5, rotated per attempt. One learner attempts the same problem repeatedly
and the verdict fully discloses at the end (C19), so a fixed set is memorised
after one sitting and every later session scores precision against questions the
learner already knows are traps.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from pyladder_sidecar.apply_problems import (
    ApplyProblem,
    ProblemValidationError,
    assert_count_of,
    load_problems,
    red_herrings_for_attempt,
    validate_problem,
)

LIVE_PROBLEMS = Path(__file__).resolve().parents[2] / "curriculum" / "apply-problems.json"


def a_problem(**over):
    base = {
        "id": "median-of-stream",
        "atom_id": 1,
        "prompt": "Return the median of a stream of numbers.",
        "withheld": [
            {
                "key": "empty_input",
                "critical": True,
                "asserts": [0, 1],
                "reveal": "The stream can be empty.",
            },
            {
                "key": "even_length",
                "critical": True,
                "asserts": [2],
                "reveal": "An even-length stream averages the middle two.",
            },
        ],
        "red_herring_pool": [
            "thread_safety",
            "unicode_input",
            "negative_zero",
            "file_encoding",
            "timezone",
        ],
        "red_herrings_per_attempt": 2,
    }
    base.update(over)
    return base


class DescribeOrdinalCoverage:
    """Every withheld key owns at least one assert, and no ordinal is orphaned."""

    def it_accepts_a_problem_where_every_key_owns_asserts(self):
        validate_problem(a_problem())  # must not raise

    def it_rejects_a_key_that_owns_no_asserts(self):
        """A constraint no test enforces teaches that asking does not matter.

        The learner asks, the constraint is revealed, they handle it — and the
        run passes exactly as it would have without the question. The problem
        has quietly taught the opposite of what APPLY trains.
        """
        problem = a_problem(
            withheld=[
                {"key": "empty_input", "critical": True, "asserts": [], "reveal": "..."}
            ]
        )
        with pytest.raises(ProblemValidationError, match="empty_input"):
            validate_problem(problem)

    def it_rejects_two_keys_claiming_the_same_ordinal(self):
        """Shared ownership makes A5's qualifying rule ambiguous.

        A failure's ``failed_keys`` decides whether it qualifies for recovery
        scoring (§3.6). If one ordinal maps to two keys, a failure is both
        already-revealed and not, and the anti-farming rule stops being decidable.
        """
        problem = a_problem(
            withheld=[
                {"key": "a", "critical": True, "asserts": [0], "reveal": "..."},
                {"key": "b", "critical": True, "asserts": [0], "reveal": "..."},
            ]
        )
        with pytest.raises(ProblemValidationError, match="0"):
            validate_problem(problem)

    def it_rejects_a_negative_ordinal(self):
        """Ordinals index a list; -1 would silently address the last assert."""
        problem = a_problem(
            withheld=[
                {"key": "a", "critical": True, "asserts": [-1], "reveal": "..."}
            ]
        )
        with pytest.raises(ProblemValidationError):
            validate_problem(problem)


class DescribeRedHerrings:
    """§4 G6 — the rule that survives a learner who has seen the answer."""

    def it_rejects_a_pool_smaller_than_five(self):
        problem = a_problem(red_herring_pool=["a", "b", "c", "d"])
        with pytest.raises(ProblemValidationError, match="pool"):
            validate_problem(problem)

    def it_rejects_showing_fewer_than_two_per_attempt(self):
        problem = a_problem(red_herrings_per_attempt=1)
        with pytest.raises(ProblemValidationError, match="2"):
            validate_problem(problem)

    def it_rejects_showing_more_than_the_pool_holds(self):
        problem = a_problem(red_herrings_per_attempt=6)
        with pytest.raises(ProblemValidationError):
            validate_problem(problem)

    def it_rejects_a_red_herring_that_is_also_a_withheld_key(self):
        """A trap that is secretly real inverts the whole exercise.

        The learner asks about it, is told it is a distraction, ignores it — and
        the tests then enforce it. That does not train tolerance for ambiguity;
        it trains distrust of the answers.
        """
        problem = a_problem(
            red_herring_pool=["empty_input", "b", "c", "d", "e"]
        )
        with pytest.raises(ProblemValidationError, match="empty_input"):
            validate_problem(problem)


class DescribeRotation:
    """The selection must vary across attempts and be reproducible for any one.

    Both halves matter and they pull against each other. Varying stops
    memorisation; reproducible is what lets a stored session be rescored offline
    (§8) — a random draw at display time could never be recovered from the
    ledger afterwards.
    """

    def it_draws_the_configured_number(self):
        problem = ApplyProblem.from_dict(a_problem())
        assert len(red_herrings_for_attempt(problem, attempt=1)) == 2

    def it_draws_only_from_the_pool(self):
        problem = ApplyProblem.from_dict(a_problem())
        for attempt in range(20):
            drawn = red_herrings_for_attempt(problem, attempt=attempt)
            assert set(drawn) <= set(problem.red_herring_pool)

    def it_never_repeats_within_one_attempt(self):
        problem = ApplyProblem.from_dict(a_problem())
        for attempt in range(20):
            drawn = red_herrings_for_attempt(problem, attempt=attempt)
            assert len(set(drawn)) == len(drawn)

    def it_is_reproducible_for_the_same_attempt(self):
        """Offline rescoring depends on this.

        A ledger stores the attempt number, not the herrings drawn. If the draw
        could not be recomputed, a stored session's precision score could never
        be re-derived — and §8's offline invariant is exactly what makes the
        rubric revisable.
        """
        problem = ApplyProblem.from_dict(a_problem())
        assert red_herrings_for_attempt(problem, attempt=7) == red_herrings_for_attempt(
            problem, attempt=7
        )

    def it_rotates_across_consecutive_attempts(self):
        """The anti-memorisation property, asserted as a property not a sample.

        Over the first ten attempts the draws must not all be identical — a
        deterministic function that ignores ``attempt`` satisfies every other
        test in this class.
        """
        problem = ApplyProblem.from_dict(a_problem())
        draws = {
            tuple(red_herrings_for_attempt(problem, attempt=n)) for n in range(10)
        }
        assert len(draws) > 1

    def it_covers_the_whole_pool_over_enough_attempts(self):
        """A rotation that cycles two of five is barely a rotation.

        Every entry in the pool must be reachable, or the effective pool is
        smaller than the validator enforces and G6's threshold is cosmetic.
        """
        problem = ApplyProblem.from_dict(a_problem())
        seen = {
            herring
            for n in range(50)
            for herring in red_herrings_for_attempt(problem, attempt=n)
        }
        assert seen == set(problem.red_herring_pool)

    def it_gives_different_problems_different_rotations(self):
        """Seeded by problem as well as attempt.

        Otherwise every problem shows its pool in the same order, and attempt 3
        of any problem is predictable from attempt 3 of another.
        """
        one = ApplyProblem.from_dict(a_problem())
        two = ApplyProblem.from_dict(a_problem(id="other-problem"))
        rotations = [
            (
                tuple(red_herrings_for_attempt(one, attempt=n)),
                tuple(red_herrings_for_attempt(two, attempt=n)),
            )
            for n in range(10)
        ]
        assert any(a != b for a, b in rotations)


class DescribeTheLoader:
    """Round-trip, and the file that actually ships."""

    def it_round_trips_a_problem(self):
        problem = ApplyProblem.from_dict(a_problem())
        assert ApplyProblem.from_dict(problem.to_dict()) == problem

    def it_loads_the_live_problem_file(self):
        problems = load_problems(LIVE_PROBLEMS)
        assert problems, "curriculum/apply-problems.json is empty"

    def it_validates_every_shipped_problem(self):
        """The curriculum gate.

        A malformed problem is not a crash — it is a session that trains the
        wrong thing, discovered only by a learner mid-attempt.
        """
        for problem in load_problems(LIVE_PROBLEMS):
            validate_problem(problem.to_dict())

    def it_rejects_a_duplicate_problem_id(self, tmp_path):
        with pytest.raises(ProblemValidationError, match="duplicate"):
            load_problems(_written(tmp_path, [a_problem(), a_problem()]))

    def it_names_the_offending_problem_when_one_is_invalid(self, tmp_path):
        """A validator that says only "invalid" is a validator you stop running."""
        broken = a_problem(id="broken-one", red_herring_pool=["a"])
        with pytest.raises(ProblemValidationError, match="broken-one"):
            load_problems(_written(tmp_path, [a_problem(), broken]))


def _written(tmp_path, problems):
    """Write problems to a scratch file and return its path."""
    path = tmp_path / "problems.json"
    path.write_text(json.dumps(problems), encoding="utf-8")
    return path


class DescribeTheAssertsExist:
    """Ordinals must address asserts the atom actually has.

    The mapping is authored by hand against an atom's ``run_spec``, and the two
    files can drift: an atom gains a setup line, every ordinal after it shifts,
    and a constraint silently points at the wrong check. Nothing else in the
    repo would notice.
    """

    def it_rejects_an_ordinal_past_the_end_of_the_atoms_asserts(self):
        with pytest.raises(ProblemValidationError, match="ordinal"):
            validate_problem(
                a_problem(
                    withheld=[
                        {
                            "key": "a",
                            "critical": True,
                            "asserts": [99],
                            "reveal": "...",
                        }
                    ]
                ),
                assert_count=3,
            )

    def it_counts_asserts_after_the_split_not_before(self):
        """Ordinals index the POST-split assert list.

        ``build_run_payload`` routes every entry not starting with ``assert``
        into the preamble, and 196 of the 334 live run atoms carry at least one
        such line. Validating against the raw authored spec would be wrong for
        most of the curriculum.
        """
        raw_spec = [
            "BASE = 10",
            "def helper(v):\n    return v",
            "assert f(1) == 1",
            "assert f(2) == 2",
        ]
        assert assert_count_of(raw_spec) == 2


class DescribeTheProblemsAgainstTheLiveAtoms:
    """The drift nothing else in the repo would notice.

    Ordinals are authored by hand against an atom's ``run_spec``, and the two
    files live apart. An atom gains a setup line, every ordinal after it shifts,
    and a withheld constraint silently points at the wrong check — the tests
    still pass, the session still runs, and the learner is told a question about
    empty inputs revealed something about ordering.

    These tests are the join between the two files, and the reason the ordinal
    bounds check exists at all.
    """

    @staticmethod
    def live_atoms():
        path = Path(__file__).resolve().parents[2] / "curriculum" / "atoms-live.json"
        return {atom["id"]: atom for atom in json.loads(path.read_text())}

    def it_points_every_problem_at_an_atom_that_exists(self):
        atoms = self.live_atoms()
        for problem in load_problems(LIVE_PROBLEMS):
            assert problem.atom_id in atoms, f"{problem.id} -> missing atom"

    def it_points_only_at_run_graded_atoms(self):
        """Ordinals index asserts, and a parse atom has none.

        59 of the 393 live atoms are parse-graded. Attaching a problem to one
        would give every withheld key an ordinal that can never fail.
        """
        atoms = self.live_atoms()
        for problem in load_problems(LIVE_PROBLEMS):
            assert atoms[problem.atom_id]["grader_type"] == "run", problem.id

    def it_keeps_every_ordinal_inside_its_atoms_assert_list(self):
        atoms = self.live_atoms()
        for problem in load_problems(LIVE_PROBLEMS):
            count = assert_count_of(atoms[problem.atom_id]["run_spec"]["asserts"])
            validate_problem(problem.to_dict(), assert_count=count)

    def it_leaves_no_assert_unowned(self):
        """Stronger than the per-key check, and the one that catches drift.

        Every key owning *an* assert still permits an atom's last check to
        belong to no constraint at all — so a run can fail for a reason no
        question could ever have surfaced, which reads to the learner as the
        tests being arbitrary.
        """
        atoms = self.live_atoms()
        for problem in load_problems(LIVE_PROBLEMS):
            count = assert_count_of(atoms[problem.atom_id]["run_spec"]["asserts"])
            owned = {
                ordinal
                for entry in problem.withheld
                for ordinal in entry.asserts
            }
            assert owned == set(range(count)), (
                f"{problem.id}: asserts {sorted(set(range(count)) - owned)} "
                "belong to no withheld constraint"
            )

    def it_gives_every_problem_at_least_one_critical_constraint(self):
        """W_critical = 0 makes A1 and A3 undefined and the session provisional.

        A problem shipped that way can never produce a full score, which is a
        curriculum bug rather than a learner outcome.
        """
        for problem in load_problems(LIVE_PROBLEMS):
            assert any(entry.critical for entry in problem.withheld), problem.id


def test_problem_picker_lists_every_problem_and_leaks_nothing():
    """The picker must show ALL problems, and only what a chooser needs.

    Two regressions in one test. The app used to hardcode a three-entry
    catalogue, so problems added to the curriculum could never appear -- a
    silent failure, because nothing errored. And the picker sits in front of
    APPLY's whole point: the prompt underspecifies, and the learner must ask.
    A row that carried a withheld key, its reveal text, or a red herring would
    hand over the answer before the session began.
    """
    from pyladder_sidecar.apply_problems import (
        apply_problem_blurb,
        apply_problem_title,
        difficulty_band,
        load_problems,
        problem_technique,
        problem_variant,
    )

    problems = load_problems()
    assert len(problems) >= 26, "picker must offer every problem in the file"

    atoms = {a["id"]: a for a in json.loads(
        (Path(__file__).resolve().parents[2] / "curriculum" / "atoms-live.json").read_text()
    )}
    rows = []
    for p in problems:
        atom = atoms[p.atom_id]
        patterns = atom.get("patterns", [])
        group_key, group = problem_technique(patterns)
        rows.append(
            {
                "id": p.id,
                "title": apply_problem_title(p),
                "blurb": apply_problem_blurb(p),
                "group_key": group_key,
                "group": group,
                "variant": problem_variant(patterns),
                "window_like": "window-like" in patterns,
                "difficulty": difficulty_band(atom.get("difficulty", 5)),
                "difficulty_rank": int(atom.get("difficulty", 5)),
                "attempts": 0,
                "solved": False,
            }
        )

    assert {k for row in rows for k in row} == {
        "id", "title", "blurb", "group_key", "group", "variant", "window_like",
        "difficulty", "difficulty_rank", "attempts", "solved",
    }
    assert {row["difficulty"] for row in rows} <= {"easy", "medium", "hard", "advanced"}

    # No problem may fall into the fallback. "Other problems" is not a category,
    # it is an admission that nobody answered "what kind of thing is this?" --
    # and it is exactly how 23 problems once vanished into one undifferentiated
    # heap without anything erroring.
    for row in rows:
        assert row["group"] != "Other problems", (
            f"{row['id']} has no technique tag, so the picker cannot group it"
        )

    # The point of the boundary rungs is that they are NOT sliding-window
    # problems. If one is ever filed under "Sliding window", the navigation is
    # teaching the opposite of the lesson, so fail loudly.
    for row in rows:
        if row["window_like"]:
            assert row["group"] != "Sliding window", (
                f"{row['id']} is flagged window-like but grouped under Sliding "
                "window -- the picker would teach the wrong answer"
            )
    assert sum(row["window_like"] for row in rows) == 4, (
        "four boundary problems look like windows and are not"
    )
    assert len({row["id"] for row in rows}) == len(rows)
    for row in rows:
        assert row["title"] and not row["title"][0].isdigit()
        assert row["blurb"].endswith(".")

    blob = json.dumps(rows)
    for problem in problems:
        for constraint in problem.withheld:
            assert constraint.key not in blob, (
                f"{problem.id}: withheld key {constraint.key!r} reached the picker"
            )
            if constraint.reveal:
                assert constraint.reveal[:40] not in blob, (
                    f"{problem.id}: reveal text reached the picker"
                )
        for herring in problem.red_herring_pool:
            assert herring not in blob, (
                f"{problem.id}: red herring {herring!r} reached the picker"
            )


def test_every_technique_tag_in_the_corpus_has_a_label():
    """A new APPLY problem must group correctly the day it is authored.

    The picker groups by technique. If an atom carries a technique tag that
    TECHNIQUE_LABELS does not name, any problem written on that atom silently
    falls into "Other problems" -- and "Other" is not a category, it is an
    admission that nobody answered "what kind of thing is this?".

    So the fallback is a tripwire, not a bucket: this asserts every technique
    tag present in atoms-live.json is labelled, which makes the fallback
    unreachable for current data and turns a future untagged technique into a
    failing test rather than a quietly mis-filed problem.
    """
    from pyladder_sidecar.apply_problems import TECHNIQUE_LABELS, VARIANT_LABELS

    atoms = json.loads(
        (Path(__file__).resolve().parents[2] / "curriculum" / "atoms-live.json").read_text()
    )
    tags = {p for a in atoms for p in (a.get("patterns") or [])}
    techniques = {t for t in tags if "/" not in t and t != "window-like"}
    variants = {t for t in tags if "/" in t}

    unlabelled = techniques - {tag for tag, _ in TECHNIQUE_LABELS}
    assert not unlabelled, f"technique tags with no label: {sorted(unlabelled)}"

    # A variant must hang off a technique that exists, or the two-level
    # hierarchy has a dangling branch.
    for variant in variants:
        parent = variant.split("/", 1)[0]
        assert parent in techniques, f"{variant} has no parent technique"
        assert variant in VARIANT_LABELS, f"{variant} has no label"


def test_no_problem_prompt_carries_an_unfilled_placeholder():
    """The learner reads a problem prompt verbatim.

    An atom's ``prompt_template`` is filled with the drawn ``{name}``; a
    problem's ``prompt`` is not -- the server appends "Name it ..." instead. So a
    template copied into a problem shows the learner a literal ``{name}``, and
    every other check still passes, because the grader binds the name itself.
    wp-00-brute-force shipped that way for one run of the suite.
    """
    for problem in load_problems():
        assert "{name}" not in problem.prompt, f"{problem.id} prompt shows a literal {{name}}"
        assert "{value}" not in problem.prompt, f"{problem.id} prompt shows a literal {{value}}"
