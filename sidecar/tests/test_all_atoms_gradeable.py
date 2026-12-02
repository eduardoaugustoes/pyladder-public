"""Adversarial end-to-end gradeability check for every seeded atom.

For each atom in the freshly-migrated DB that has an in-test reference pair this
test:

1. Assembles a concrete prompt via :class:`PromptAssembler` with a fixed seed.
2. Feeds a KNOWN-CORRECT answer to the real :class:`Grader` and asserts PASS.
3. Feeds a KNOWN-WRONG answer to the real :class:`Grader` and asserts FAIL.

Parse atoms are graded through their ``ast_matcher_spec``; run atoms through the
sandboxed run-grader. The correct/wrong answers are genuine Python constructed
per rule — nothing is stubbed to force a verdict. An atom that has a reference
pair but cannot be graded end-to-end is reported by name, never hidden.

Atoms authored through ``atomctl`` (the bulk of the ladder) carry no in-test
reference pair — their correct-passes/wrong-fails gate is enforced at authoring
time by atomctl's gradeability gate. This test counts and reports those (see
:func:`test_reports_atoms_without_an_in_test_reference_answer`) rather than
failing on them.

Every other registered language (PHP today) is swept too, through its own
plug-in: each atom's stored ``example`` pair is replayed over the same seed
sweep plus the authoring seed, so a PHP atom that stops discriminating fails
here, not only at ``atomctl add`` time. Python's checks are unchanged.
"""

from __future__ import annotations

import json
import tempfile
from pathlib import Path
from typing import Any, Callable

import pytest

from pyladder_sidecar import answer_gate, parallel, plugins
from pyladder_sidecar.exercise_db import DEFAULT_LANGUAGE, ExerciseDB
from pyladder_sidecar.grader import GradeRequest, Grader
from pyladder_sidecar.languages import load_registry, resolve
from pyladder_sidecar.plugins.php.sandbox import find_php
from pyladder_sidecar.prompt_assembler import PromptAssembler

SEED = 12345


@pytest.fixture(scope="module")
def atoms_by_rule() -> dict[str, Any]:
    directory = tempfile.mkdtemp()
    db = ExerciseDB(Path(directory) / "verify.sqlite3")
    db.migrate()
    atoms = {atom.rule: atom for atom in db.list_atoms()}
    db.close()
    return atoms


# ---------------------------------------------------------------------------
# Run-atom reference implementations, keyed by rule.
# Each returns (correct_body, wrong_body) as the *body* of the callable the
# run_spec's signature declares. The signature line is prepended by the caller,
# with {name}/{value} substituted from the concrete bindings.
# ---------------------------------------------------------------------------


def _run_answers(name: str, value: str) -> dict[str, tuple[str, str]]:
    """Map rule -> (correct source, wrong source) for run atoms.

    ``name``/``value`` are the concrete function name and first parameter drawn
    for atoms whose signature is templated with ``{name}``/``{value}``. Atoms
    with a fixed signature ignore them.
    """
    n, v = name, value
    return {
        "counter-most-common": (
            f"from collections import Counter\n"
            f"def {n}({v}):\n    return Counter({v}).most_common(1)[0][0]",
            f"def {n}({v}):\n    return None",
        ),
        "defaultdict-grouping": (
            f"from collections import defaultdict\n"
            f"def {n}({v}):\n"
            f"    out = defaultdict(list)\n"
            f"    for w in {v}:\n        out[w[0]].append(w)\n"
            f"    return dict(out)",
            f"def {n}({v}):\n    return {{}}",
        ),
        "deque-sliding-window-max-len": (
            f"from collections import deque\n"
            f"def {n}({v}):\n    return list(deque({v}, maxlen=3))",
            f"def {n}({v}):\n    return list({v})",
        ),
        "hash-contains-duplicate": (
            f"def {n}(nums):\n    return len(set(nums)) != len(nums)",
            f"def {n}(nums):\n    return False",
        ),
        "hash-two-sum-indices": (
            f"def {n}(nums, target):\n"
            "    seen = {}\n"
            "    for i, x in enumerate(nums):\n"
            "        if target - x in seen:\n            return [seen[target - x], i]\n"
            "        seen[x] = i\n    return []",
            f"def {n}(nums, target):\n    return []",
        ),
        "hash-valid-anagram": (
            "from collections import Counter\n"
            f"def {n}(s, t):\n    return Counter(s) == Counter(t)",
            f"def {n}(s, t):\n    return True",
        ),
        "two-pointers-valid-palindrome": (
            f"def {n}(s):\n"
            "    cleaned = [c.lower() for c in s if c.isalnum()]\n"
            "    return cleaned == cleaned[::-1]",
            f"def {n}(s):\n    return True",
        ),
        "two-pointers-two-sum-sorted": (
            f"def {n}(numbers, target):\n"
            "    i, j = 0, len(numbers) - 1\n"
            "    while i < j:\n"
            "        total = numbers[i] + numbers[j]\n"
            "        if total == target: return [i + 1, j + 1]\n"
            "        if total < target: i += 1\n        else: j -= 1\n    return []",
            f"def {n}(numbers, target):\n    return []",
        ),
        "two-pointers-move-zeroes": (
            f"def {n}(nums):\n"
            "    nonzero = [x for x in nums if x != 0]\n"
            "    return nonzero + [0] * (len(nums) - len(nonzero))",
            f"def {n}(nums):\n    return nums",
        ),
        "sliding-window-max-profit": (
            f"def {n}(prices):\n"
            "    lo = float('inf'); best = 0\n"
            "    for p in prices:\n"
            "        lo = min(lo, p); best = max(best, p - lo)\n    return best",
            f"def {n}(prices):\n    return 0",
        ),
        "sliding-window-max-fixed-window": (
            f"def {n}(nums, k):\n"
            "    cur = sum(nums[:k]); best = cur\n"
            "    for i in range(k, len(nums)):\n"
            "        cur += nums[i] - nums[i - k]; best = max(best, cur)\n    return best",
            f"def {n}(nums, k):\n    return 0",
        ),
        "sliding-window-longest-unique": (
            f"def {n}(s):\n"
            "    seen = {}; start = 0; best = 0\n"
            "    for i, c in enumerate(s):\n"
            "        if c in seen and seen[c] >= start: start = seen[c] + 1\n"
            "        seen[c] = i; best = max(best, i - start + 1)\n    return best",
            f"def {n}(s):\n    return 0",
        ),
        "binary-search-classic": (
            f"def {n}(nums, target):\n"
            "    lo, hi = 0, len(nums) - 1\n"
            "    while lo <= hi:\n"
            "        mid = (lo + hi) // 2\n"
            "        if nums[mid] == target: return mid\n"
            "        if nums[mid] < target: lo = mid + 1\n        else: hi = mid - 1\n"
            "    return -1",
            f"def {n}(nums, target):\n    return -1",
        ),
        "binary-search-insert-position": (
            "import bisect\n"
            f"def {n}(nums, target):\n    return bisect.bisect_left(nums, target)",
            f"def {n}(nums, target):\n    return 0",
        ),
        "binary-search-integer-sqrt": (
            f"def {n}(x):\n"
            "    lo, hi, ans = 0, x, 0\n"
            "    while lo <= hi:\n"
            "        mid = (lo + hi) // 2\n"
            "        if mid * mid <= x: ans = mid; lo = mid + 1\n        else: hi = mid - 1\n"
            "    return ans",
            f"def {n}(x):\n    return x",
        ),
        "stack-valid-parentheses": (
            f"def {n}(s):\n"
            "    pairs = {')': '(', ']': '[', '}': '{'}\n    stack = []\n"
            "    for c in s:\n"
            "        if c in '([{': stack.append(c)\n"
            "        elif not stack or stack.pop() != pairs[c]: return False\n"
            "    return not stack",
            f"def {n}(s):\n    return True",
        ),
        "stack-eval-rpn": (
            f"def {n}(tokens):\n"
            "    stack = []\n"
            "    for t in tokens:\n"
            "        if t in '+-*/':\n"
            "            b = stack.pop(); a = stack.pop()\n"
            "            if t == '+': stack.append(a + b)\n"
            "            elif t == '-': stack.append(a - b)\n"
            "            elif t == '*': stack.append(a * b)\n"
            "            else: stack.append(int(a / b))\n"
            "        else: stack.append(int(t))\n    return stack[0]",
            f"def {n}(tokens):\n    return 0",
        ),
        "stack-daily-temperatures": (
            f"def {n}(temperatures):\n"
            "    out = [0] * len(temperatures); stack = []\n"
            "    for i, t in enumerate(temperatures):\n"
            "        while stack and temperatures[stack[-1]] < t:\n"
            "            j = stack.pop(); out[j] = i - j\n        stack.append(i)\n"
            "    return out",
            f"def {n}(temperatures):\n    return [0] * len(temperatures)",
        ),
        "linked-list-reverse": (
            f"def {n}(head):\n"
            "    prev = None\n"
            "    while head:\n"
            "        head.next, prev, head = prev, head, head.next\n    return prev",
            f"def {n}(head):\n    return head",
        ),
        "linked-list-middle-fast-slow": (
            f"def {n}(head):\n"
            "    slow = fast = head\n"
            "    while fast and fast.next:\n        slow = slow.next; fast = fast.next.next\n"
            "    return slow.val",
            f"def {n}(head):\n    return head.val",
        ),
        "tree-max-depth-dfs": (
            f"def {n}(root):\n"
            "    if root is None: return 0\n"
            f"    return 1 + max({n}(root.left), {n}(root.right))",
            f"def {n}(root):\n    return 0",
        ),
        "heap-top-k-frequent": (
            "from collections import Counter\n"
            f"def {n}(nums, k):\n"
            "    return [x for x, _ in Counter(nums).most_common(k)]",
            f"def {n}(nums, k):\n    return []",
        ),
        "adv-kth-largest-heap": (
            f"import heapq\n"
            f"def {n}(nums, k):\n    return heapq.nlargest(k, nums)[-1]",
            f"def {n}(nums, k):\n    return nums[0]",
        ),
        "intervals-merge": (
            f"def {n}(intervals):\n"
            "    intervals = sorted(intervals)\n    out = []\n"
            "    for a, b in intervals:\n"
            "        if out and a <= out[-1][1]: out[-1][1] = max(out[-1][1], b)\n"
            "        else: out.append([a, b])\n    return out",
            f"def {n}(intervals):\n    return intervals",
        ),
        "adv-single-number-xor": (
            f"from functools import reduce\nimport operator\n"
            f"def {n}(nums):\n    return reduce(operator.xor, nums, 0)",
            f"def {n}(nums):\n    return 0",
        ),
        "adv-hamming-weight-kernighan": (
            f"def {n}(nx):\n"
            f"    count = 0\n"
            f"    while nx:\n        nx &= nx - 1; count += 1\n    return count",
            f"def {n}(nx):\n    return 0",
        ),
        "adv-generator-running-max": (
            f"def {n}(iterable):\n"
            f"    m = None\n"
            f"    for x in iterable:\n"
            f"        m = x if m is None else max(m, x)\n        yield m",
            f"def {n}(iterable):\n    return list(iterable)",
        ),
        "adv-decorator-memoize": (
            f"import functools\n"
            f"def {n}(fn):\n    return functools.lru_cache(maxsize=None)(fn)",
            f"def {n}(fn):\n    return fn",
        ),
        "adv-subsets-powerset": (
            f"from itertools import chain, combinations\n"
            f"def {n}(nums):\n"
            f"    return [list(c) for r in range(len(nums) + 1) "
            f"for c in combinations(nums, r)]",
            f"def {n}(nums):\n    return []",
        ),
        "adv-permutations": (
            f"from itertools import permutations\n"
            f"def {n}(nums):\n    return [list(p) for p in permutations(nums)]",
            f"def {n}(nums):\n    return [nums]",
        ),
        "adv-combination-sum": (
            f"def {n}(candidates, target):\n"
            f"    out = []\n"
            f"    def go(start, remain, path):\n"
            f"        if remain == 0: out.append(list(path)); return\n"
            f"        if remain < 0: return\n"
            f"        for i in range(start, len(candidates)):\n"
            f"            path.append(candidates[i])\n"
            f"            go(i, remain - candidates[i], path)\n            path.pop()\n"
            f"    go(0, target, [])\n    return out",
            f"def {n}(candidates, target):\n    return []",
        ),
        "adv-n-queens-count": (
            f"def {n}(nq):\n"
            f"    def solve(row, cols, d1, d2):\n"
            f"        if row == nq: return 1\n        total = 0\n"
            f"        for c in range(nq):\n"
            f"            if c in cols or (row - c) in d1 or (row + c) in d2: continue\n"
            f"            total += solve(row + 1, cols | {{c}}, d1 | {{row - c}}, "
            f"d2 | {{row + c}})\n        return total\n"
            f"    return solve(0, set(), set(), set())",
            f"def {n}(nq):\n    return 0",
        ),
        "adv-coin-change-min": (
            f"def {n}(coins, amount):\n"
            f"    INF = float('inf')\n    dp = [0] + [INF] * amount\n"
            f"    for a in range(1, amount + 1):\n"
            f"        for c in coins:\n"
            f"            if c <= a: dp[a] = min(dp[a], dp[a - c] + 1)\n"
            f"    return dp[amount] if dp[amount] != INF else -1",
            f"def {n}(coins, amount):\n    return -1",
        ),
        "adv-longest-increasing-subsequence": (
            f"import bisect\n"
            f"def {n}(nums):\n"
            f"    tails = []\n"
            f"    for x in nums:\n"
            f"        i = bisect.bisect_left(tails, x)\n"
            f"        if i == len(tails): tails.append(x)\n        else: tails[i] = x\n"
            f"    return len(tails)",
            f"def {n}(nums):\n    return 0",
        ),
        "adv-edit-distance": (
            f"def {n}(a, b):\n"
            f"    m, k = len(a), len(b)\n"
            f"    dp = [[0] * (k + 1) for _ in range(m + 1)]\n"
            f"    for i in range(m + 1): dp[i][0] = i\n"
            f"    for j in range(k + 1): dp[0][j] = j\n"
            f"    for i in range(1, m + 1):\n"
            f"        for j in range(1, k + 1):\n"
            f"            if a[i-1] == b[j-1]: dp[i][j] = dp[i-1][j-1]\n"
            f"            else: dp[i][j] = 1 + min(dp[i-1][j], dp[i][j-1], dp[i-1][j-1])\n"
            f"    return dp[m][k]",
            f"def {n}(a, b):\n    return 0",
        ),
        "adv-knapsack-01": (
            f"def {n}(weights, values, capacity):\n"
            f"    dp = [0] * (capacity + 1)\n"
            f"    for w, val in zip(weights, values):\n"
            f"        for c in range(capacity, w - 1, -1):\n"
            f"            dp[c] = max(dp[c], dp[c - w] + val)\n    return dp[capacity]",
            f"def {n}(weights, values, capacity):\n    return 0",
        ),
        "adv-word-break-dp": (
            f"def {n}(s, words):\n"
            f"    wordset = set(words)\n    dp = [True] + [False] * len(s)\n"
            f"    for i in range(1, len(s) + 1):\n"
            f"        for j in range(i):\n"
            f"            if dp[j] and s[j:i] in wordset: dp[i] = True; break\n"
            f"    return dp[len(s)]",
            f"def {n}(s, words):\n    return False",
        ),
        "adv-longest-palindromic-substring": (
            f"def {n}(s):\n"
            f"    if not s: return ''\n    best = s[0]\n"
            f"    def expand(l, r):\n"
            f"        while l >= 0 and r < len(s) and s[l] == s[r]: l -= 1; r += 1\n"
            f"        return s[l+1:r]\n"
            f"    for i in range(len(s)):\n"
            f"        for cand in (expand(i, i), expand(i, i + 1)):\n"
            f"            if len(cand) > len(best): best = cand\n    return best",
            f"def {n}(s):\n    return ''",
        ),
        "adv-trapping-rain-water": (
            f"def {n}(height):\n"
            f"    l, r = 0, len(height) - 1\n    lm = rm = total = 0\n"
            f"    while l < r:\n"
            f"        if height[l] < height[r]:\n"
            f"            lm = max(lm, height[l]); total += lm - height[l]; l += 1\n"
            f"        else:\n"
            f"            rm = max(rm, height[r]); total += rm - height[r]; r -= 1\n"
            f"    return total",
            f"def {n}(height):\n    return 0",
        ),
        "adv-median-two-sorted-arrays": (
            f"def {n}(a, b):\n"
            f"    merged = sorted(a + b)\n    m = len(merged)\n"
            f"    if m % 2: return float(merged[m // 2])\n"
            f"    return (merged[m // 2 - 1] + merged[m // 2]) / 2",
            f"def {n}(a, b):\n    return 0.0",
        ),
        "adv-topological-sort": (
            f"from collections import deque\n"
            f"def {n}(nn, edges):\n"
            f"    indeg = [0] * nn\n    adj = [[] for _ in range(nn)]\n"
            f"    for u, w in edges: adj[u].append(w); indeg[w] += 1\n"
            f"    q = deque(i for i in range(nn) if indeg[i] == 0)\n    order = []\n"
            f"    while q:\n"
            f"        u = q.popleft(); order.append(u)\n"
            f"        for w in adj[u]:\n"
            f"            indeg[w] -= 1\n            if indeg[w] == 0: q.append(w)\n"
            f"    return order if len(order) == nn else []",
            f"def {n}(nn, edges):\n    return list(range(nn))",
        ),
        "adv-union-find-components": (
            f"def {n}(nn, edges):\n"
            f"    parent = list(range(nn))\n"
            f"    def find(x):\n"
            f"        while parent[x] != x: parent[x] = parent[parent[x]]; x = parent[x]\n"
            f"        return x\n"
            f"    for u, w in edges: parent[find(u)] = find(w)\n"
            f"    return len({{find(i) for i in range(nn)}})",
            f"def {n}(nn, edges):\n    return nn",
        ),
        "adv-dijkstra-shortest-path": (
            f"import heapq\n"
            f"def {n}(nn, edges, src, dst):\n"
            f"    adj = [[] for _ in range(nn)]\n"
            f"    for u, w, cost in edges: adj[u].append((w, cost))\n"
            f"    dist = [float('inf')] * nn\n    dist[src] = 0\n    pq = [(0, src)]\n"
            f"    while pq:\n"
            f"        d, u = heapq.heappop(pq)\n        if d > dist[u]: continue\n"
            f"        for w, cost in adj[u]:\n"
            f"            if d + cost < dist[w]: dist[w] = d + cost; "
            f"heapq.heappush(pq, (dist[w], w))\n"
            f"    return dist[dst]",
            f"def {n}(nn, edges, src, dst):\n    return 0",
        ),
        "adv-trie-insert-search": (
            f"def {n}(words, queries):\n"
            f"    root = {{}}\n"
            f"    for w in words:\n"
            f"        node = root\n"
            f"        for ch in w: node = node.setdefault(ch, {{}})\n"
            f"        node['$'] = True\n"
            f"    def has(q):\n"
            f"        node = root\n"
            f"        for ch in q:\n"
            f"            if ch not in node: return False\n            node = node[ch]\n"
            f"        return '$' in node\n"
            f"    return [has(q) for q in queries]",
            f"def {n}(words, queries):\n    return [False] * len(queries)",
        ),
    }


# ---------------------------------------------------------------------------
# Parse-atom correct/wrong answers, keyed by rule. Each is a function of the
# concrete (name, value) bindings so the answer targets the exact generated
# prompt. Wrong answers are syntactically valid but violate the atom's rule.
# ---------------------------------------------------------------------------


def _parse_answers(name: str, value: Any) -> dict[str, tuple[str, str]]:
    n = name
    v = value
    return {
        "assign-int-literal": (f"{n} = {v}", f"{n} = 'x'"),
        "comment-line": (f"# {v}", f"# wrong text here"),
        "assign-float-literal": (f"{n} = {v}", f"{n} = 5"),
        "assign-str-literal": (f"{n} = {v!r}", f"{n} = 5"),
        "assign-bool-literal": (f"{n} = {v}", f"{n} = 5"),
        "assign-none-literal": (f"{n} = {v}", f"{n} = 5"),
        "valid-identifier-naming": (f"{n} = {v}", f"x = {v}"),
        "constant-upper-snake": (f"{n} = {v}", f"lower = {v}"),
        "print-string": (f"print({v!r})", "x = 1"),
        "print-variable": (f"print({n})", "x = 1"),
        "import-module": (f"import {n}", "x = 1"),
        "import-from-module": (f"from {n} import {v}", "x = 1"),
        # The prompt assigns to {name} and embeds {value}, so the f-string must
        # interpolate the OTHER variable — interpolating the assignment target
        # was the atom's own bug, mirrored here.
        "fstring-interpolation": (f'{n} = f"hi {{{v}}}"', f'{n} = "hi {v}"'),
        "arithmetic-addition": (f"{n} = 1 + 2", f"{n} = 1 * 2"),
        "arithmetic-multiplication": (f"{n} = 3 * 4", f"{n} = 3 + 4"),
        "integer-floor-division": (f"{n} = 7 // 2", f"{n} = 7 / 2"),
        "exponent-power": (f"{n} = 2 ** 3", f"{n} = 2 * 3"),
        "augmented-add-assign": (f"{n} += 1", f"{n} = {n} + 1"),
        "tuple-unpacking": ("first, second = (1, 2)", "first = 1"),
        "tuple-swap": ("first, second = second, first", "first = second"),
        "list-literal": (f"{n} = [1, 2, 3]", f"{n} = (1, 2, 3)"),
        "dict-literal": (f"{n} = {{'a': 1}}", f"{n} = [1]"),
        "set-literal": (f"{n} = {{1, 2, 3}}", f"{n} = [1, 2, 3]"),
        "index-access": (f"{n} = data[0]", f"{n} = data"),
        "slice-access": (f"{n} = data[1:3]", f"{n} = data[0]"),
        "membership-in": (f"present = 1 in {n}", f"present = 1 == {n}"),
        "comparison-operator": (f"check = {n} < 10", f"check = {n} + 10"),
        "boolean-and-or-not": (f"{n} = True and False", f"{n} = 1 + 2"),
        "ternary-expression": (f"result = {v} if {n} else 0", f"result = {v}"),
        "if-statement": ("if True:\n    x = 1", "x = 1"),
        "if-else": ("if True:\n    x = 1\nelse:\n    x = 2", "if True:\n    x = 1"),
        "if-elif-else": (
            "if a:\n    x = 1\nelif b:\n    x = 2\nelse:\n    x = 3",
            "if a:\n    x = 1\nelse:\n    x = 2",
        ),
        "for-loop-range": (
            "for i in range(5):\n    print(i)",
            "for i in data:\n    print(i)",
        ),
        "for-loop-collection": (
            "for i in data:\n    print(i)",
            "for i in range(5):\n    print(i)",
        ),
        "while-loop": ("while True:\n    break", "for i in data:\n    pass"),
        "function-def-params": (
            f"def {n}(a, b):\n    return a",
            f"def {n}():\n    return 1",
        ),
        "return-value": (f"def {n}():\n    return 1", f"def {n}():\n    pass"),
        "function-default-param": (
            f"def {n}(a, b=1):\n    return a",
            f"def {n}(a, b):\n    return a",
        ),
        "function-args-kwargs": (
            f"def {n}(*args, **kwargs):\n    return args",
            f"def {n}(a):\n    return a",
        ),
        "function-keyword-only": (
            f"def {n}(a, *, b):\n    return b",
            f"def {n}(a, b):\n    return b",
        ),
        "guard-clause-early-return": (
            f"def {n}(x):\n    if x < 0:\n        return None\n    return x",
            f"def {n}(x):\n    return x",
        ),
        "fstring-interpolate-variable": (
            # assign to the target name `n` an f-string interpolating the
            # existing variable `v` — matches the atom's fstring_interpolates_name
            # check against {value}. Wrong answer: a plain string, no interpolation.
            f'{n} = f"value is {{{v}}}"',
            f'{n} = "value is plain"',
        ),
        "list-comprehension-transform": (
            f"{n} = [x * 2 for x in data]",
            f"{n} = [x for x in data]",
        ),
        "list-comprehension-filter": (
            f"{n} = [x for x in data if x > 0]",
            f"{n} = [x for x in data]",
        ),
        "dict-comprehension-from-zip": (
            f"{n} = {{k: val for k, val in zip(keys, values)}}",
            f"{n} = dict(zip(keys, values))",
        ),
        "set-comprehension-dedupe": (
            f"{n} = {{x for x in data}}",
            f"{n} = [x for x in data]",
        ),
        "enumerate-loop": (
            "for i, x in enumerate(data):\n    print(i, x)",
            "for x in data:\n    print(x)",
        ),
        "zip-parallel-loop": (
            "for a, b in zip(xs, ys):\n    print(a, b)",
            "for a in xs:\n    print(a)",
        ),
        "starred-unpacking": (
            f"{n}, *rest = data",
            f"{n} = data[0]",
        ),
        "dict-get-default": (
            f"{n} = data.get('k', 0)",
            f"{n} = data['k']",
        ),
        "sorted-key-lambda": (
            f"{n} = sorted(data, key=lambda x: x)",
            f"{n} = sorted(data)",
        ),
        "max-key-lambda": (
            f"{n} = max(data, key=lambda x: x)",
            f"{n} = max(data)",
        ),
        "any-generator-predicate": (
            f"{n} = any(x > 0 for x in data)",
            f"{n} = all(x > 0 for x in data)",
        ),
        "all-generator-predicate": (
            f"{n} = all(x > 0 for x in data)",
            f"{n} = any(x > 0 for x in data)",
        ),
        "map-vs-comprehension-comment": (
            f"# {n}\n{n} = [x for x in data]",
            f"{n} = [x for x in data]",
        ),
        "with-context-manager-open": (
            "with open('f') as fh:\n    data = fh.read()",
            "fh = open('f')\ndata = fh.read()",
        ),
    }


def _grade(atom: Any, source: str, bindings: dict[str, Any]) -> Any:
    return Grader().grade(
        GradeRequest(atom=atom, source=source, bindings=bindings)
    )


def _correct_and_wrong(atom: Any, name: str, value: Any) -> tuple[str, str]:
    if atom.grader_type == "run":
        table = _run_answers(name, str(value))
    else:
        table = _parse_answers(name, value)
    if atom.rule not in table:
        raise KeyError(f"no reference answer for rule {atom.rule!r}")
    return table[atom.rule]


# Test every atom across a range of seeds, not one fixed seed. A single seed
# draws only one (name, value) pair, so a pool value that breaks grading (e.g. a
# negative literal that parses as UnaryOp, not Constant) can hide. Sweeping seeds
# exercises the whole pool.
SEED_SWEEP = range(30)


def _verify(atom: Any) -> tuple[str, str | None]:
    """One atom across the seed sweep: ("passing"|"failing"|"unverified", why)."""
    assembler = PromptAssembler()
    for seed in SEED_SWEEP:
        prompt = assembler.assemble(atom, seed)
        bindings = {"name": prompt.name, "value": prompt.value}
        try:
            correct, wrong = _correct_and_wrong(atom, prompt.name, prompt.value)
        except KeyError:
            # Atoms authored through `atomctl` carry no reference pair in this
            # in-test table; their correct-passes/wrong-fails gate is enforced at
            # authoring time (atomctl's gradeability gate refuses to write an
            # ungradeable atom). Recorded and counted here, never silently passed.
            return "unverified", None
        correct_result = _grade(atom, correct, bindings)
        wrong_result = _grade(atom, wrong, bindings)
        if not (correct_result.passed and not wrong_result.passed):
            return "failing", (
                f"seed={seed} value={prompt.value!r}: "
                f"correct_passed={correct_result.passed} "
                f"({correct_result.reason!r}) "
                f"wrong_failed={not wrong_result.passed} "
                f"({wrong_result.reason!r})"
            )
    return "passing", None


@pytest.fixture(scope="module")
def verification_report(atoms_by_rule) -> dict[str, Any]:
    # Atoms are judged on parallel threads; the buckets are then filled in the
    # atoms' own order, so the report is the same as a serial run's.
    outcomes = parallel.ordered_map(_verify, atoms_by_rule.values())
    passing: list[str] = []
    failing: dict[str, str] = {}
    unverified: list[str] = []
    for rule, (bucket, why) in zip(atoms_by_rule, outcomes):
        if bucket == "unverified":
            unverified.append(rule)
        elif bucket == "passing":
            passing.append(rule)
        else:
            assert why is not None
            failing[rule] = why
    return {
        "total": len(atoms_by_rule),
        "passing": passing,
        "failing": failing,
        "unverified": unverified,
    }


def test_every_atom_grades_correct_pass_and_wrong_fail(verification_report):
    failing = verification_report["failing"]
    detail = "\n".join(f"  {rule}: {why}" for rule, why in sorted(failing.items()))
    assert not failing, (
        f"{len(failing)}/{verification_report['total']} atoms with an in-test "
        f"reference answer failed the correct-passes-AND-wrong-fails check:\n{detail}"
    )


#: Every registered language but Python. Their atoms are all authored through
#: ``atomctl --language ID add``, so the reference pair is the example its gate
#: stored, replayed through the language's own plug-in.
OTHER_LANGUAGES = sorted(set(load_registry()) - {DEFAULT_LANGUAGE})

#: The seed atomctl's gate grades with, swept too, so the very draw that
#: verified each stored example is replayed as well.
AUTHORING_SEED = answer_gate.AUTHORING_SEED


@pytest.mark.parametrize("language_id", OTHER_LANGUAGES)
def test_every_stored_example_discriminates_across_the_seed_sweep(language_id, tmp_path):
    language = resolve(language_id)
    if language.plugin == "php" and find_php() is None:
        pytest.skip("php is not installed")
    database = ExerciseDB(tmp_path / f"{language.id}.sqlite3",
                          curriculum=language.curriculum, expected_language=language.id)
    database.migrate()
    seeded = {atom.rule: atom for atom in database.list_atoms()}
    database.close()
    records = json.loads(language.curriculum.atoms_path().read_text(encoding="utf-8"))
    assert records and len(seeded) == len(records)

    grader = Grader(plugins.get(language.plugin))
    missing: list[str] = []
    paired: list[tuple[Any, dict[str, Any]]] = []
    for record in records:
        atom = seeded[record["rule"]]
        example = record.get("example") or {}
        if not (example.get("correct") and example.get("wrong")):
            missing.append(f"A{atom.id} {atom.rule}")
            continue
        paired.append((atom, example))

    def replay(pair: tuple[Any, dict[str, Any]]) -> str | None:
        # The wrong-answer gate (E24): the pair is checked, the reference must
        # pass and the wrong answer fail its route on every draw.
        atom, example = pair
        return answer_gate.replay(grader, atom, example, (*SEED_SWEEP, AUTHORING_SEED))

    failing: dict[str, str] = {}
    for (atom, _), problem in zip(paired, parallel.ordered_map(replay, paired)):
        if problem is not None:
            failing[f"A{atom.id} {atom.rule}"] = problem
    assert not missing, f"{language.id} atoms with no stored example: {missing}"
    detail = "\n".join(f"  {rule}: {why}" for rule, why in sorted(failing.items()))
    assert not failing, (
        f"{len(failing)}/{len(records)} {language.id} atoms failed the wrong-answer gate "
        f"(correct passes, wrong fails its route) on some seed:\n{detail}"
    )


def test_reports_atoms_without_an_in_test_reference_answer(verification_report):
    # Surfaces (does not hide) how many seeded atoms rely on atomctl's
    # authoring-time gate rather than an in-test reference pair — and guards the
    # accounting so no atom is silently dropped from all three buckets.
    passing = verification_report["passing"]
    failing = verification_report["failing"]
    unverified = verification_report["unverified"]
    total = verification_report["total"]
    print(
        f"\n{len(unverified)}/{total} atoms have no in-test reference pair "
        f"(gate-verified at authoring via atomctl)."
    )
    assert len(passing) + len(failing) + len(unverified) == total
