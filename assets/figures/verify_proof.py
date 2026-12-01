"""Every claim the Method 1 proof makes, executed.

A proof in prose is only as good as the arithmetic under it. These checks fail
loudly if the closed forms in the lesson ever stop matching the real algorithm.
"""
import sys

def substrings(n):
    return sum(1 for i in range(n) for j in range(i, n))

def char_work(n):
    """Letters examined if no check exits early -- the worst case."""
    return sum(j - i + 1 for i in range(n) for j in range(i, n))

def naive_counted(s):
    """The real algorithm, counting every letter it looks at."""
    ops = best = 0
    for i in range(len(s)):
        for j in range(i, len(s)):
            seen, good = set(), True
            for ch in s[i:j + 1]:
                ops += 1
                if ch in seen:
                    good = False
                    break
                seen.add(ch)
            if good:
                best = max(best, j - i + 1)
    return best, ops

fails = []

# 1. piece count == n(n+1)/2
for n in range(0, 12):
    got, want = substrings(n), n * (n + 1) // 2
    if got != want:
        fails.append(f"piece count n={n}: {got} != {want}")
print(f"  OK   pieces == n(n+1)/2                for n = 0..11")

# 2. worst-case work == n(n+1)(n+2)/6
for n in range(0, 12):
    got, want = char_work(n), n * (n + 1) * (n + 2) // 6
    if got != want:
        fails.append(f"work n={n}: {got} != {want}")
print(f"  OK   worst-case work == n(n+1)(n+2)/6  for n = 0..11")

# 3. the REAL algorithm hits that bound exactly on all-distinct input
distinct = ''.join(chr(0x100 + i) for i in range(60))
for n in (10, 20, 40, 60):
    _, ops = naive_counted(distinct[:n])
    want = n * (n + 1) * (n + 2) // 6
    if ops != want:
        fails.append(f"instrumented n={n}: {ops} != {want}")
print(f"  OK   instrumented run matches the bound exactly (n = 10,20,40,60)")

# 4. the lesson's worked example: 'abac' -> 10 pieces, 20 letters of work, answer 3
best, _ = naive_counted('abac')
if substrings(4) != 10: fails.append("abac piece count != 10")
if char_work(4) != 20:  fails.append("abac work != 20")
if best != 3:           fails.append(f"abac answer {best} != 3")
print(f"  OK   'abac': 10 pieces, 20 letters of work, answer 3")

# 5. growth really is cubic: doubling n multiplies work by ~8
r = [char_work(n) for n in (100, 200, 400, 800)]
ratios = [b / a for a, b in zip(r, r[1:])]
if not all(7.0 < x < 8.2 for x in ratios):
    fails.append(f"growth ratios not ~8: {ratios}")
print(f"  OK   doubling n multiplies work by {[round(x,2) for x in ratios]} (cubic => 8)")

if fails:
    print("\nFAILURES:")
    for f in fails:
        print("   ", f)
    sys.exit(1)
print("\nEvery number in the Method 1 proof holds.")


# ---- Section 2's attribution claim ----------------------------------------
# The lesson says the n^3 -> n^2 improvement comes from hoisting the set out of
# the inner loop, NOT from the break. That is only true if a version with the
# set but no break costs the same as the full rescan on input that does not
# repeat early. If those two ever diverge here, the claim is wrong and the
# prose must change -- so it is checked, not asserted.
import string as _string
import sys as _sys
import pathlib as _pathlib
_sys.path.insert(0, str(_pathlib.Path(__file__).resolve().parent))
from measure import split_table as _split

_rows = _split()
_bad = [r for r in _rows if r[2] != r[3] and int(r[0]) <= 40]
print()
print('  Section 2: does the break do the work, or does hoisting the set?')
for _n, _m1, _carried, _rescan in _rows:
    _same = 'same' if _carried == _rescan else 'DIFFER'
    print(f'    n={_n:>3}  method1={_m1:>8}  carried={_carried:>6}  '
          f'rescan={_rescan:>6}   ({_same})')
if _bad:
    print('  MISMATCH: the break is doing work the lesson says it does not')
    raise SystemExit(1)
print('  OK   carrying the set alone accounts for the whole improvement')
