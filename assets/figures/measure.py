"""Produce section 5's tables from real measurements.

Nothing here is typed by hand. An earlier draft carried hand-copied timings and
one of them ("near 2,900 ms if it were the slow way") was wrong: it assumed
brute force is quadratic on ordinary text, but on a 26-letter alphabet runs die
after ~10 letters, so brute force is effectively LINEAR there and only ~3x
slower. The honest demonstration needs an input where the slow way really is
quadratic, and it has to say which input that is.
"""
import time, random, string, json, pathlib

def window(s):
    last, left, best = {}, 0, 0
    for i, ch in enumerate(s):
        if ch in last and last[ch] >= left:
            left = last[ch] + 1
        last[ch] = i
        best = max(best, i - left + 1)
    return best

def window_counting_moves(s):
    """Same algorithm, but logs every move of each finger."""
    last, left, best = {}, 0, 0
    r_moves = l_moves = 0
    for i, ch in enumerate(s):
        r_moves += 1
        if ch in last and last[ch] >= left:
            l_moves += last[ch] + 1 - left
            left = last[ch] + 1
        last[ch] = i
        best = max(best, i - left + 1)
    return r_moves, l_moves

def check_every_substring(s):
    """The honest first attempt: look at every substring, test each for repeats.

    This is what people actually write first. It is cubic: there are about n^2/2
    substrings and testing one costs up to n. It is slow on EVERY input, which is
    why it -- not the rescan -- is the right starting point for the lesson.
    """
    best = 0
    for i in range(len(s)):
        for j in range(i, len(s)):
            sub = s[i:j + 1]
            if len(set(sub)) == len(sub):
                best = max(best, len(sub))
    return best


def rescan(s):
    """Section 2's baseline: try every starting position."""
    best = 0
    for i in range(len(s)):
        seen = set()
        for j in range(i, len(s)):
            if s[j] in seen:
                break
            seen.add(s[j])
        best = max(best, len(seen))
    return best

def worst_case(n):
    """All letters distinct: no run ever breaks, so rescan hits its real O(n^2)."""
    return ''.join(chr(0x100 + i) for i in range(n))

def typical(n, seed=1):
    r = random.Random(seed)
    return ''.join(r.choice(string.ascii_lowercase) for _ in range(n))

def bench(fn, s, reps=1):
    t0 = time.perf_counter()
    for _ in range(reps):
        fn(s)
    return (time.perf_counter() - t0) * 1000 / reps


def split_table():
    """Which of the rescan's two changes actually removes the n^3?

    Three versions on input where letters rarely repeat (the worst case, which
    is the case that decides the growth rate):
      method 1  -- rebuild and re-walk each piece
      carried   -- carry the seen-set, but NEVER break
      rescan    -- carry the set AND break at the first repeat

    If `carried` and `rescan` agree, the break contributed nothing, and the
    whole improvement belongs to hoisting the set out of the inner loop.
    """
    import string

    def method1(text):
        ops = 0
        for i in range(len(text)):
            for j in range(i, len(text)):
                ops += j - i + 1        # the third loop: walk the piece
        return ops

    def carried(text):
        ops = 0
        for i in range(len(text)):
            for j in range(i, len(text)):
                ops += 1                # one membership test, no walk
        return ops

    def rescan(text):
        ops = 0
        for i in range(len(text)):
            seen = set()
            for j in range(i, len(text)):
                ops += 1
                if text[j] in seen:
                    break
                seen.add(text[j])
        return ops

    rows = []
    for n in (10, 20, 40, 80):
        # 52 distinct letters before anything repeats: the unlucky input.
        text = ''.join(string.ascii_letters[i % 52] for i in range(n))
        rows.append([str(n), f'{method1(text):,}', f'{carried(text):,}',
                     f'{rescan(text):,}'])
    return rows


if __name__ == "__main__":
    out = {}

    # --- finger moves -----------------------------------------------------
    moves = []
    for n in (100, 10_000, 400_000):
        s = typical(n)
        r, l = window_counting_moves(s)
        moves.append(dict(n=n, r=r, l=l, ratio=round((r + l) / n, 3)))
    out['moves'] = moves
    out['moves_input'] = "random lowercase letters, seed 1"

    # --- window is linear -------------------------------------------------
    lin = []
    for n in (50_000, 800_000):
        s = typical(n)
        ms = bench(window, s)
        lin.append(dict(n=n, ms=round(ms, 1), ns_per_letter=round(ms * 1e6 / n)))
    out['linear'] = lin

    # --- rescan on ordinary text vs its worst case ------------------------
    grow = []
    for n in (1_000, 2_000, 4_000, 8_000):
        s = worst_case(n)
        grow.append(dict(n=n, rescan_ms=round(bench(rescan, s), 1),
                         window_ms=round(bench(window, s), 3)))
    out['worst'] = grow
    out['worst_input'] = "every letter distinct, so no run ever breaks"

    typ = []
    for n in (1_000, 2_000, 4_000, 8_000):
        s = typical(n)
        typ.append(dict(n=n, rescan_ms=round(bench(rescan, s), 2)))
    out['typical'] = typ

    # How long does a repeat-free run actually last on ordinary text? The lesson
    # uses this to explain why the rescan is not catastrophic on real words. It
    # was once guessed as "about a dozen"; measured, it is far shorter.
    r = random.Random(3)
    s = ''.join(r.choice(string.ascii_lowercase) for _ in range(200_000))
    tot = cnt = 0
    for i in range(0, len(s) - 40):
        seen = set()
        for ch in s[i:]:
            if ch in seen:
                break
            seen.add(ch)
        tot += len(seen); cnt += 1
    out['avg_run'] = round(tot / cnt, 1)

    # The three methods on ORDINARY text -- the input an interview actually gives
    # you. This is the comparison that motivates the lesson, and unlike the
    # all-distinct worst case it needs no artificial construction.
    three = []
    for n in (500, 1000, 2000, 4000):
        s = typical(n)
        three.append(dict(
            n=n,
            naive_ms=round(bench(check_every_substring, s), 1),
            rescan_ms=round(bench(rescan, s), 2),
            window_ms=round(bench(window, s), 2),
        ))
    out['three'] = three

    # Growth of the naive method: is it really cubic?
    naive_growth = []
    for n in (200, 400, 800):
        s = worst_case(n)
        naive_growth.append(dict(n=n, ms=round(bench(check_every_substring, s), 1)))
    out['naive_growth'] = naive_growth

    out['split'] = split_table()
    pathlib.Path('measured.json').write_text(json.dumps(out, indent=2))
    print(json.dumps(out, indent=2))

