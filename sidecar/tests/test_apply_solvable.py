"""An APPLY problem can actually be solved.

Found by probe, not by any test: every check in every APPLY problem failed for
every submission, including provably correct ones. Atoms are *templates* — their
``run_spec`` reads ``def {name}(s):`` with the name drawn from a ``name_pool`` —
and ``_apply_run`` graded with ``bindings={}``, so ``{name}`` never bound and the
sandbox looked for a symbol nobody could have written.

Two halves, and both are needed. The **grader** must be told which symbol it is
looking for, and the **learner** must be told which symbol to write. APPLY's
prompts say "Write a function that returns…" and name nothing, so even a correct
solver was guessing from a pool of six.

The consequence was not merely "runs fail". Every run was a failure, so failure
was the only event APPLY could record — which is why A5's inputs never looked
reachable, and why an honest session could not clear any band.

"Symbol" and not "function": one of the three shipped problems is a class
(atom 194). A wire field called ``function_name`` would be wrong for a third of
the curriculum on the day it shipped.
"""

from __future__ import annotations

import dataclasses

import pytest

from pyladder_sidecar.apply_problems import ProblemValidationError, symbol_name_for
from pyladder_sidecar.exercise_db import ExerciseDB
from pyladder_sidecar.apply_question_judge import KeywordQuestionJudge
from pyladder_sidecar.server import Server

PROBLEM = "longest-unique-substring"


@pytest.fixture
def server(tmp_path):
    database = ExerciseDB(tmp_path / "solvable.sqlite3")
    database.migrate()
    # The keyword judge here on purpose: these tests are not about
    # judging, and the model judge spawns a `claude` subprocess per
    # question -- real latency and real cost for a verdict never asserted.
    instance = Server(exercise_db=database,
                      question_judge=KeywordQuestionJudge())
    yield instance
    database.close()


def call(server, method, params=None):
    response = server.handle({"id": 1, "method": method, "params": params or {}})
    assert response["ok"], response.get("error")
    return response["result"]


def solution(name: str) -> str:
    """A correct sliding-window solution, written under the given name."""
    return (
        f"def {name}(s):\n"
        "    seen = {}\n"
        "    best = left = 0\n"
        "    for i, ch in enumerate(s):\n"
        "        if ch in seen and seen[ch] >= left:\n"
        "            left = seen[ch] + 1\n"
        "        seen[ch] = i\n"
        "        best = max(best, i - left + 1)\n"
        "    return best\n"
    )


def knapsack_solution(name: str) -> str:
    """0/1 knapsack — each item taken at most once."""
    return (
        f"def {name}(weights, values, capacity):\n"
        "    best = [0] * (capacity + 1)\n"
        "    for w, v in zip(weights, values):\n"
        "        for c in range(capacity, w - 1, -1):\n"
        "            best[c] = max(best[c], best[c - w] + v)\n"
        "    return best[capacity]\n"
    )


def vector_store_solution(name: str) -> str:
    """A store whose search ranks by dot product against the query."""
    return (
        f"class {name}:\n"
        "    def __init__(self):\n"
        "        self.docs = []\n"
        "    def add(self, key, vector):\n"
        "        self.docs.append((key, vector))\n"
        "    def search(self, query, k):\n"
        "        def score(item):\n"
        "            return sum(a * b for a, b in zip(item[1], query))\n"
        "        ranked = sorted(self.docs, key=score, reverse=True)\n"
        "        return [key for key, _ in ranked[:k]]\n"
    )


# One correct solution per shipped problem. The agreement oracle is exactly as
# wide as this table, so `it_covers_every_shipped_problem_with_a_solution`
# fails when a problem is added without one.

# ---- the sliding-window ladder (lesson 0001) ---------------------------
# One verified reference solution per rung. Each was executed against an
# independent brute-force oracle and passed atomctl's adversarial
# gradeability gate before the atom was written.

def _sw(body):
    """Build a writer that renders a solution under the drawn symbol name."""
    return lambda name: body.replace('{name}', name)

SLIDING_WINDOW_SOLUTIONS = {
    'sw-01-fixed-window-sum': _sw(
        'def {name}(nums, k):\n    if k <= 0 or k > len(nums):\n        return 0\n    total = sum(nums[:k])\n    best = total\n    for i in range(k, len(nums)):\n        total += nums[i] - nums[i - k]\n        best = max(best, total)\n    return best\n'
    ),
    'sw-02-first-window-above': _sw(
        'def {name}(nums, k, t):\n    if k <= 0 or k > len(nums):\n        return -1\n    total = sum(nums[:k])\n    if total >= t * k:\n        return 0\n    for i in range(k, len(nums)):\n        total += nums[i] - nums[i - k]\n        if total >= t * k:\n            return i - k + 1\n    return -1\n'
    ),
    'sw-03-distinct-per-window': _sw(
        'def {name}(nums, k):\n    if k <= 0 or k > len(nums):\n        return []\n    counts = {}\n    out = []\n    for i, x in enumerate(nums):\n        counts[x] = counts.get(x, 0) + 1\n        if i >= k:\n            left = nums[i - k]\n            counts[left] -= 1\n            if counts[left] == 0:\n                del counts[left]\n        if i >= k - 1:\n            out.append(len(counts))\n    return out\n'
    ),
    'sw-04-longest-with-k-zeros': _sw(
        'def {name}(nums, k):\n    left = 0\n    zeros = 0\n    best = 0\n    for right, x in enumerate(nums):\n        if x == 0:\n            zeros += 1\n        while zeros > k:\n            if nums[left] == 0:\n                zeros -= 1\n            left += 1\n        best = max(best, right - left + 1)\n    return best\n'
    ),
    'sw-05-count-sum-at-most': _sw(
        'def {name}(nums, t):\n    left = 0\n    total = 0\n    count = 0\n    for right, x in enumerate(nums):\n        total += x\n        while total > t and left <= right:\n            total -= nums[left]\n            left += 1\n        count += right - left + 1\n    return count\n'
    ),
    'sw-06-longest-k-distinct': _sw(
        'def {name}(s, k):\n    if k <= 0:\n        return 0\n    counts = {}\n    left = 0\n    best = 0\n    for right, ch in enumerate(s):\n        counts[ch] = counts.get(ch, 0) + 1\n        while len(counts) > k:\n            leftc = s[left]\n            counts[leftc] -= 1\n            if counts[leftc] == 0:\n                del counts[leftc]\n            left += 1\n        best = max(best, right - left + 1)\n    return best\n'
    ),
    'sw-07-longest-unique-step': _sw(
        'def {name}(s):\n    counts = {}\n    left = 0\n    best = 0\n    for right, ch in enumerate(s):\n        counts[ch] = counts.get(ch, 0) + 1\n        while counts[ch] > 1:\n            counts[s[left]] -= 1\n            left += 1\n        best = max(best, right - left + 1)\n    return best\n'
    ),
    'sw-08-longest-unique-jump': _sw(
        'def {name}(s):\n    last = {}\n    left = 0\n    best = 0\n    for i, ch in enumerate(s):\n        if ch in last and last[ch] >= left:\n            left = last[ch] + 1\n        last[ch] = i\n        best = max(best, i - left + 1)\n    return best\n'
    ),
    'sw-09-longest-after-replace': _sw(
        'def {name}(s, k):\n    counts = {}\n    left = 0\n    best = 0\n    most = 0\n    for right, ch in enumerate(s):\n        counts[ch] = counts.get(ch, 0) + 1\n        most = max(most, counts[ch])\n        while (right - left + 1) - most > k:\n            counts[s[left]] -= 1\n            left += 1\n            most = max(counts.values()) if counts else 0\n        best = max(best, right - left + 1)\n    return best\n'
    ),
    'sw-10-shortest-sum-at-least': _sw(
        "def {name}(nums, t):\n    left = 0\n    total = 0\n    best = float('inf')\n    for right, x in enumerate(nums):\n        total += x\n        while total >= t:\n            best = min(best, right - left + 1)\n            total -= nums[left]\n            left += 1\n    return 0 if best == float('inf') else best\n"
    ),
    'sw-11-shortest-covering': _sw(
        "def {name}(s, t):\n    if not t or not s:\n        return 0\n    need = {}\n    for ch in t:\n        need[ch] = need.get(ch, 0) + 1\n    missing = len(need)\n    window = {}\n    left = 0\n    best = float('inf')\n    for right, ch in enumerate(s):\n        window[ch] = window.get(ch, 0) + 1\n        if ch in need and window[ch] == need[ch]:\n            missing -= 1\n        while missing == 0:\n            best = min(best, right - left + 1)\n            leftc = s[left]\n            window[leftc] -= 1\n            if leftc in need and window[leftc] < need[leftc]:\n                missing += 1\n            left += 1\n    return 0 if best == float('inf') else best\n"
    ),
    'sw-12-longest-distinct-run': _sw(
        'def {name}(nums):\n    seen = set()\n    left = 0\n    best = 0\n    for right, x in enumerate(nums):\n        while x in seen:\n            seen.discard(nums[left])\n            left += 1\n        seen.add(x)\n        best = max(best, right - left + 1)\n    return best\n'
    ),
    'sw-13-longest-at-most-twice': _sw(
        'def {name}(nums):\n    counts = {}\n    left = 0\n    best = 0\n    for right, x in enumerate(nums):\n        counts[x] = counts.get(x, 0) + 1\n        while counts[x] > 2:\n            counts[nums[left]] -= 1\n            left += 1\n        best = max(best, right - left + 1)\n    return best\n'
    ),
    'sw-14-longest-distinct-jump': _sw(
        'def {name}(nums):\n    last = {}\n    left = 0\n    best = 0\n    for i, x in enumerate(nums):\n        if x in last and last[x] >= left:\n            left = last[x] + 1\n        last[x] = i\n        best = max(best, i - left + 1)\n    return best\n'
    ),
    'sw-15-count-at-most-k': _sw(
        'def {name}(nums, k):\n    if k <= 0:\n        return 0\n    counts = {}\n    left = 0\n    total = 0\n    for right, x in enumerate(nums):\n        counts[x] = counts.get(x, 0) + 1\n        while len(counts) > k:\n            counts[nums[left]] -= 1\n            if counts[nums[left]] == 0:\n                del counts[nums[left]]\n            left += 1\n        total += right - left + 1\n    return total\n'
    ),
    'sw-16-count-exactly-k': _sw(
        'def {name}(nums, k):\n    def at_most(m):\n        if m <= 0:\n            return 0\n        counts = {}\n        left = 0\n        total = 0\n        for right, x in enumerate(nums):\n            counts[x] = counts.get(x, 0) + 1\n            while len(counts) > m:\n                counts[nums[left]] -= 1\n                if counts[nums[left]] == 0:\n                    del counts[nums[left]]\n                left += 1\n            total += right - left + 1\n        return total\n    return at_most(k) - at_most(k - 1)\n'
    ),
    'sw-17-longest-increasing-subsequence': _sw(
        'def {name}(nums):\n    import bisect\n    tails = []\n    for x in nums:\n        i = bisect.bisect_left(tails, x)\n        if i == len(tails):\n            tails.append(x)\n        else:\n            tails[i] = x\n    return len(tails)\n'
    ),
    'sw-18-has-pair-with-sum': _sw(
        'def {name}(nums, t):\n    seen = set()\n    for x in nums:\n        if t - x in seen:\n            return True\n        seen.add(x)\n    return False\n'
    ),
    'sw-19-count-subarrays-with-sum': _sw(
        'def {name}(nums, t):\n    prefix = {0: 1}\n    running = 0\n    total = 0\n    for x in nums:\n        running += x\n        total += prefix.get(running - t, 0)\n        prefix[running] = prefix.get(running, 0) + 1\n    return total\n'
    ),
    'sw-20-recognise-the-shape': _sw(
        "def {name}(problem):\n    if not problem['contiguous']:\n        return 'not-a-window'\n    if not problem['monotone']:\n        return 'not-a-window'\n    if problem['goal'] == 'exact':\n        return 'window-difference'\n    return 'sliding-window'\n"
    ),
    'sw-21-find-anagrams': _sw(
        'def {name}(s, p):\n    if len(p) > len(s):\n        return []\n    need = {}\n    for ch in p:\n        need[ch] = need.get(ch, 0) + 1\n    missing = len(need)\n    window = {}\n    out = []\n    for i, ch in enumerate(s):\n        window[ch] = window.get(ch, 0) + 1\n        if ch in need and window[ch] == need[ch]:\n            missing -= 1\n        if i >= len(p):\n            left = s[i - len(p)]\n            if left in need and window[left] == need[left]:\n                missing += 1\n            window[left] -= 1\n            if window[left] == 0:\n                del window[left]\n        if missing == 0:\n            out.append(i - len(p) + 1)\n    return out\n'
    ),
    'sw-22-window-maximums': _sw(
        'def {name}(nums, k):\n    if k <= 0 or k > len(nums):\n        return []\n    from collections import deque\n    candidates = deque()\n    out = []\n    for i, x in enumerate(nums):\n        while candidates and nums[candidates[-1]] <= x:\n            candidates.pop()\n        candidates.append(i)\n        if candidates[0] <= i - k:\n            candidates.popleft()\n        if i >= k - 1:\n            out.append(nums[candidates[0]])\n    return out\n'
    ),
    'sw-23-bounded-difference': _sw(
        'def {name}(nums, limit):\n    from collections import deque\n    maxq = deque()\n    minq = deque()\n    left = 0\n    best = 0\n    for right, x in enumerate(nums):\n        while maxq and nums[maxq[-1]] <= x:\n            maxq.pop()\n        maxq.append(right)\n        while minq and nums[minq[-1]] >= x:\n            minq.pop()\n        minq.append(right)\n        while nums[maxq[0]] - nums[minq[0]] > limit:\n            if maxq[0] == left:\n                maxq.popleft()\n            if minq[0] == left:\n                minq.popleft()\n            left += 1\n        best = max(best, right - left + 1)\n    return best\n'
    ),
}




def second_largest_solution(name):
    """One pass, two slots, and a distinctness guard on the runner-up.

    No max/min/sorted/set: the exercise this mirrors forbids them, and the
    guard `n != first` is what makes [5, 5, 3] answer 3 instead of 5.
    """
    return 'def {name}(nums):\n    first = second = None\n    for n in nums:\n        if first is None or n > first:\n            first, second = n, first\n        elif n != first and (second is None or n > second):\n            second = n\n    return second\n'.replace('{name}', name)


def almost_palindrome_solution(name):
    """Verify BOTH deletions at the first mismatch, never guess one.

    The greedy version -- commit to skipping left whenever s[left+1] == s[right]
    -- passes 'aba', 'abca' and 'deeee' and fails 'abbab': the boundary matches
    but that branch dies deeper in, while deleting the right character works.
    No fixed-depth look-ahead rescues it; each extra character of peeking just
    moves the counterexample two longer.
    """
    return (
        'def {name}(s):\n'
        '    def pal(i, j):\n'
        '        while i < j:\n'
        '            if s[i] != s[j]:\n'
        '                return False\n'
        '            i += 1\n'
        '            j -= 1\n'
        '        return True\n'
        '    left, right = 0, len(s) - 1\n'
        '    while left < right:\n'
        '        if s[left] != s[right]:\n'
        '            return pal(left + 1, right) or pal(left, right - 1)\n'
        '        left += 1\n'
        '        right -= 1\n'
        '    return True\n'
    ).replace('{name}', name)


SOLUTIONS = {
    "longest-unique-substring": solution,
    "bounded-knapsack": knapsack_solution,
    "vector-store-topk": vector_store_solution,
    **SLIDING_WINDOW_SOLUTIONS,
    "second-largest-distinct": second_largest_solution,
    "vp-01-almost-palindrome": almost_palindrome_solution,
}


class DescribeTheProblemStatement:
    """The learner is told what to write."""

    def it_names_the_symbol_the_checks_will_call(self, server):
        """Otherwise the problem is unsolvable however well it is reasoned.

        APPLY withholds *constraints* on purpose. The calling convention is not
        one of them — hiding it tests guessing from a name pool, not the conduct
        APPLY trains.
        """
        result = call(server, "apply_problem", {"id": PROBLEM})
        assert result["symbol_name"]
        assert result["symbol_name"] in result["prompt"], (
            "the prompt does not tell the learner the name the checks will call"
        )

    def it_names_the_same_symbol_the_grader_expects(self, server):
        """The two halves must agree, or the fix is only half made.

        The oracle that matters most: stating a name in the prompt and binding
        a different one in the grader is the original bug wearing a disguise,
        and each half alone passes its own test.

        Asserted for **every** problem with a written solution, and that is not
        padding. The mutation "bind ``name_pool[0]`` instead of the derived
        name" survived a version of this test that used only
        ``longest-unique-substring``, because that problem's hash happens to
        land on index 0. The other two land on index 2, so a grader reading the
        pool's first entry grades them against a name the learner was never
        given — and no single-problem oracle can see it.
        """
        for problem_id, write in SOLUTIONS.items():
            stated = call(server, "apply_problem", {"id": problem_id})["symbol_name"]
            result = call(server, "apply_run", {
                "session_id": "s1", "problem_id": problem_id, "source": write(stated),
            })
            assert all(entry["passed"] for entry in result["results"]), (
                f"{problem_id}: a correct solution named {stated!r} — the name "
                f"the prompt stated — still failed a check, so the grader is "
                f"looking for a different symbol"
            )

    def it_covers_every_shipped_problem_with_a_solution(self, server):
        """The agreement oracle is only as wide as this table.

        A fourth problem added without a solution here would be graded against
        an unverified name, and the suite would stay green. This fails instead.
        """
        assert {p.id for p in server.apply_problems} == set(SOLUTIONS)

    def it_names_a_symbol_for_every_problem_that_ships(self, server):
        """All three, not just the one the other tests use.

        One of them is a class. A per-problem check is what catches a fix that
        assumed every atom declares a function.
        """
        for problem in server.apply_problems:
            result = call(server, "apply_problem", {"id": problem.id})
            assert result["symbol_name"], f"{problem.id} names nothing"
            assert result["symbol_name"] in result["prompt"], (
                f"{problem.id} does not state its symbol in the prompt"
            )

    def it_draws_the_name_from_the_atom_the_problem_points_at(self, server):
        """Not an invented name — the one the atom's own template offers.

        Binding a name outside ``name_pool`` would grade against a symbol the
        curriculum never declared, and would silently diverge the moment the
        atom is re-authored.
        """
        for problem in server.apply_problems:
            stated = call(server, "apply_problem", {"id": problem.id})["symbol_name"]
            atom = server._require_atom(problem.atom_id)
            assert stated in atom.name_pool, (
                f"{problem.id} states {stated!r}, absent from atom "
                f"{problem.atom_id}'s name pool"
            )

    def it_keeps_the_name_stable_across_a_session(self, server):
        """A name that changed between the prompt and the run is worse than none.

        Red herrings rotate per attempt (G6) and must; the calling convention
        must not, or a learner rereading the prompt on their second attempt
        would be told something different from what their code is graded
        against — and their working solution would start failing.
        """
        first = call(server, "apply_problem", {"id": PROBLEM, "attempt": 0})
        later = call(server, "apply_problem", {"id": PROBLEM, "attempt": 7})
        assert first["symbol_name"] == later["symbol_name"]
        assert first["red_herrings"] != later["red_herrings"], (
            "the herrings must still rotate — a test that pinned both would "
            "pass on a build that froze everything"
        )

    def it_derives_the_name_from_the_problem_id_and_nothing_else(self, server):
        """Asserted against the derivation, not against repeated calls.

        Two calls agree under any deterministic rule, including rules that key
        on things that will change: a mutation folding the pool's *length* into
        the digest survived the repeated-call oracle completely, because length
        is constant for one problem — and would silently rename the symbol the
        day an atom gains a name.

        So this pins the pure function instead: same id, different pool, same
        index. It is the property the wire depends on and the only one a stored
        session could be rescored under.
        """
        problem = next(p for p in server.apply_problems if p.id == PROBLEM)
        pool = list(server._require_atom(problem.atom_id).name_pool)
        chosen = symbol_name_for(problem, pool)

        grown = [*pool, "an_alias_added_later"]
        assert symbol_name_for(problem, grown) == chosen, (
            "the symbol moved when the atom's name pool grew"
        )

    def it_does_not_state_a_name_that_gives_a_withheld_constraint_away(self, server):
        """The name is disclosure, so it obeys the same rule as everything else.

        Found by reading the output, not by any oracle: ``bounded-knapsack``
        drew ``zero_one_knapsack`` from atom 92's pool — and "0/1 knapsack" is
        the standard term for exactly the constraint that problem withholds as
        critical, ``each_item_at_most_once``. The calling convention handed the
        learner the answer, and ``knapsack_01`` in the same pool does too.

        The overlap is **semantic**, not lexical: "0/1" and "at most once"
        share no substring. A generic word-overlap rule would pass this leak,
        which is why the disqualification is authored per problem rather than
        computed — the author knows which technique name spells out their
        withheld constraint, and no rule reliably infers it.

        Atoms author their name pools for normal drills, where nothing is
        withheld and naming the technique is a *help*. APPLY inverts that, so
        the pool is filtered rather than trusted.
        """
        for problem in server.apply_problems:
            stated = call(server, "apply_problem", {"id": problem.id})["symbol_name"]
            assert stated not in problem.telling_names, (
                f"{problem.id} states {stated!r}, which its author marked as "
                f"giving a withheld constraint away"
            )

    def it_disqualifies_the_names_that_actually_leak_this_problem(self, server):
        """The specific finding, pinned so it cannot come back.

        Named rather than left implicit: a future re-authoring of atom 92, or a
        change to the derivation, could reselect one of these, and the generic
        oracle above only proves the *declared* list is honoured.
        """
        problem = next(p for p in server.apply_problems if p.id == "bounded-knapsack")
        assert {"zero_one_knapsack", "knapsack_01"} <= set(problem.telling_names)

    def it_still_finds_a_name_when_the_telling_ones_are_disqualified(self, server):
        """Filtering must not empty the pool.

        A declaration that disqualified every candidate would turn a leak into
        a crash at session start. Checked per problem because the pools differ
        in size — atom 194's holds four names, not six.
        """
        for problem in server.apply_problems:
            assert call(server, "apply_problem", {"id": problem.id})["symbol_name"]

    def it_rejects_a_problem_that_disqualifies_its_whole_pool(self, server):
        """Loudly, at load, rather than at a learner's session start."""
        problem = next(p for p in server.apply_problems if p.id == PROBLEM)
        pool = list(server._require_atom(problem.atom_id).name_pool)
        with pytest.raises(ProblemValidationError):
            symbol_name_for(dataclasses.replace(problem, telling_names=tuple(pool)), pool)

    def it_refuses_a_problem_whose_atom_offers_no_name(self, server):
        """Raising beats returning a default.

        A silent fallback would bind some invented symbol, and the failure would
        surface as "all your checks fail" — exactly the shape of the bug this
        work exists to remove, and just as hard to attribute.
        """
        problem = next(p for p in server.apply_problems if p.id == PROBLEM)
        with pytest.raises(ProblemValidationError):
            symbol_name_for(problem, [])


class DescribeGradingASolution:
    """The checks run against what the learner was actually asked for."""

    def it_passes_every_check_for_a_correct_solution(self, server):
        name = call(server, "apply_problem", {"id": PROBLEM})["symbol_name"]
        result = call(server, "apply_run", {
            "session_id": "s1", "problem_id": PROBLEM, "source": solution(name),
        })
        assert [entry["passed"] for entry in result["results"]] == [True] * 4

    def it_still_fails_the_checks_a_wrong_solution_should_fail(self, server):
        """The fix must not make everything pass — that is the same bug inverted.

        The solution below is the exact defect the atom's fourth assert was
        authored to catch — it moves the window's left edge *backwards* to a
        stale index instead of never retreating. It scores 3 of 4: right on
        'abcabcbb', 'bbbbb' and 'pwwkew', and 3 rather than 2 on 'abba'.

        That the failing check is the one enforcing the withheld constraint is
        the whole point of APPLY. A learner who asked about repeated characters
        would have been told; one who did not gets a failing run and no name.
        """
        name = call(server, "apply_problem", {"id": PROBLEM})["symbol_name"]
        left_moves_backwards = (
            f"def {name}(s):\n"
            "    last = {}\n"
            "    best = left = 0\n"
            "    for i, ch in enumerate(s):\n"
            "        if ch in last:\n"
            "            left = last[ch] + 1\n"
            "        last[ch] = i\n"
            "        best = max(best, i - left + 1)\n"
            "    return best\n"
        )
        result = call(server, "apply_run", {
            "session_id": "s1", "problem_id": PROBLEM, "source": left_moves_backwards,
        })
        passed = [entry["passed"] for entry in result["results"]]
        assert passed == [True, True, True, False], (
            "the withheld constraint's check is the one that must fail, and "
            "the other three must pass"
        )

    def it_binds_the_setup_lines_a_class_problem_runs_before_its_checks(self, server):
        """Atom 194's preamble constructs the class: ``s = {name}()``.

        ``build_run_payload`` substitutes bindings into the preamble as well as
        the asserts, so an unbound name breaks setup before a single check runs
        — every ordinal fails for a reason that has nothing to do with the
        learner's code.
        """
        problem = next(p for p in server.apply_problems if p.id == "vector-store-topk")
        name = call(server, "apply_problem", {"id": problem.id})["symbol_name"]
        source = (
            f"class {name}:\n"
            "    def __init__(self):\n"
            "        self.docs = []\n"
            "    def add(self, key, vector):\n"
            "        self.docs.append((key, vector))\n"
            "    def search(self, query, k):\n"
            "        def score(item):\n"
            "            return sum(a * b for a, b in zip(item[1], query))\n"
            "        ranked = sorted(self.docs, key=score, reverse=True)\n"
            "        return [key for key, _ in ranked[:k]]\n"
        )
        result = call(server, "apply_run", {
            "session_id": "s1", "problem_id": problem.id, "source": source,
        })
        assert all(entry["passed"] for entry in result["results"]), (
            "the class problem's preamble did not bind its symbol"
        )

    def it_reports_which_positions_failed_without_naming_the_constraint(self, server):
        """The anti-leak invariant, re-asserted where the binding now flows.

        Bindings put authored text through the grader that was never
        substituted before. This is the boundary that has to keep holding.
        """
        name = call(server, "apply_problem", {"id": PROBLEM})["symbol_name"]
        result = call(server, "apply_run", {
            "session_id": "s1", "problem_id": PROBLEM,
            "source": f"def {name}(s):\n    return 0\n",
        })
        assert all(set(e) == {"ordinal", "passed"} for e in result["results"])
