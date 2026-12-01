"""The three methods from lesson 01, in one runnable file.

Lesson: lessons/0001-two-fingers-on-a-line.html

This file exists so the code in the lesson is not only HTML. Run it directly and
it checks all three methods against a brute-force oracle and against each other:

    python3 lessons/code/sliding_window_methods.py

NOTE ON WHY THIS IS NOT IN trainer/cards/
Every .py file in trainer/cards/ becomes a card that drill.py asks you to type
from memory. Only `narrow` below is worth memorising. The other two are here to
be *understood and rejected*, not rehearsed, so they must stay out of that
directory.
"""

# ---------------------------------------------------------------------------
# METHOD 1 — check every piece.            Theta(n^3)
# ---------------------------------------------------------------------------

def longest_unique_naive(s):
    """Look at every piece of the line; keep the longest with no repeat.

    Correct, and the slowest thing in the lesson. Cost, proved in section 2:

        pieces               = n(n+1)/2
        letters examined     = n(n+1)(n+2)/6   (worst case, exact)
                             = Theta(n^3), leading constant 1/6

    The third loop is the one people miss: `set(piece)` walks the piece, so
    testing a piece of length L costs L. Two visible loops, three real ones.
    """
    best = 0
    for i in range(len(s)):              # left end
        for j in range(i, len(s)):       # right end
            piece = s[i:j + 1]
            if len(set(piece)) == len(piece):   # the hidden 3rd loop
                best = max(best, j - i + 1)
    return best


# ---------------------------------------------------------------------------
# METHOD 2 — rescan: stop early at a repeat.   O(n^2), fast on ordinary text
# ---------------------------------------------------------------------------

def longest_unique_rescan(s):
    """Try every starting letter, but stop the moment a letter repeats.

    Correct. Much faster than method 1 because most walks die quickly -- on
    26-letter text a repeat arrives after about 6 letters. But that is luck,
    not a guarantee: on input where letters rarely repeat, every walk runs to
    the end and the cost is Theta(n^2).
    """
    best = 0
    for i in range(len(s)):
        seen = set()
        for j in range(i, len(s)):
            if s[j] in seen:
                break
            seen.add(s[j])
        best = max(best, len(seen))
    return best


# ---------------------------------------------------------------------------
# THE TRAP — reset: restart AT the repeat.     O(n) and WRONG
# ---------------------------------------------------------------------------

def longest_unique_reset(s):
    """Throw the run away and start again at the repeated letter.

    Included on purpose, because it is the mistake worth being able to name.
    It is fast, it looks like a sliding window, and it is wrong: it jumps past
    letters instead of stepping back to them, so it misses answers.

    Measured: correct on 6 of the 7 strings the lesson publishes, including
    'pwwkew'. It fails on 'dvdf' and 'abac'. That is exactly why testing does
    not catch it -- see learning-records/0004-two-names-for-one-idea.md.
    """
    seen, left, best = set(), 0, 0
    for i, ch in enumerate(s):
        if ch in seen:
            best = max(best, i - left)
            seen, left = {ch}, i
        else:
            seen.add(ch)
        best = max(best, i - left + 1)
    return best


# ---------------------------------------------------------------------------
# METHOD 3 — narrow: the sliding window.       Theta(n)
# ---------------------------------------------------------------------------

def longest_unique(s):
    """Move the left finger just past the older copy. Correct and linear.

    The guard `last[ch] >= left` is the whole lesson: having seen a letter
    before does not mean it is still inside the window. Without it, the left
    finger moves backwards and the answer comes out too large.
    """
    last = {}                    # letter -> where I last saw it
    best = left = 0
    for right, ch in enumerate(s):
        if ch in last and last[ch] >= left:    # seen it AND still inside
            left = last[ch] + 1                # move L just past the twin
        last[ch] = right
        best = max(best, right - left + 1)
    return best


# ---------------------------------------------------------------------------
# Self-check
# ---------------------------------------------------------------------------

CASES = {
    "abcabcbb": 3, "bbbbb": 1, "pwwkew": 3, "abba": 2,
    "dvdf": 3, "tmmzuxt": 5, "": 0, "abac": 3,
}

CORRECT = (longest_unique_naive, longest_unique_rescan, longest_unique)


def _exhaustive(alphabet="abc", max_len=8):
    """Every correct method must agree with method 1 on every short string."""
    from itertools import product
    disagreements = {f.__name__: 0 for f in CORRECT}
    reset_wrong = 0
    total = 0
    for n in range(max_len + 1):
        for tup in product(alphabet, repeat=n):
            s = "".join(tup)
            total += 1
            truth = longest_unique_naive(s)
            for f in CORRECT:
                if f(s) != truth:
                    disagreements[f.__name__] += 1
            if longest_unique_reset(s) != truth:
                reset_wrong += 1
    return total, disagreements, reset_wrong


if __name__ == "__main__":
    ok = True

    for s, want in CASES.items():
        for f in CORRECT:
            got = f(s)
            if got != want:
                ok = False
                print(f"  FAIL {f.__name__}({s!r}) = {got}, expected {want}")
    print(f"  OK   all {len(CORRECT)} correct methods pass {len(CASES)} published cases")

    total, dis, reset_wrong = _exhaustive()
    for name, n in dis.items():
        if n:
            ok = False
            print(f"  FAIL {name} disagrees on {n} strings")
    print(f"  OK   all correct methods agree on every one of {total:,} strings (len 0-8, abc)")

    if reset_wrong != 990:
        ok = False
        print(f"  FAIL reset wrong on {reset_wrong}, lesson claims 990")
    else:
        print(f"  OK   reset -- the trap -- is wrong on {reset_wrong} of those {total:,}")

    n = 4
    pieces = sum(1 for i in range(n) for j in range(i, n))
    work = sum(j - i + 1 for i in range(n) for j in range(i, n))
    if (pieces, work) != (n * (n + 1) // 2, n * (n + 1) * (n + 2) // 6):
        ok = False
        print("  FAIL closed forms do not match for n=4")
    else:
        print(f"  OK   'abac': {pieces} pieces, {work} letters of work -- matches the proof")

    print("\nAll checks pass." if ok else "\nFAILURES ABOVE.")
    raise SystemExit(0 if ok else 1)
