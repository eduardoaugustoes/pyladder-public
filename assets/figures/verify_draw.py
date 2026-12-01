"""Every number the diagrams assert, executed."""
# Import draw.py from THIS directory, explicitly. An earlier version inserted a
# scratchpad path first, which meant the check could silently validate a stale
# copy of the code instead of the one that generates the shipped figures.
import sys, pathlib
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import draw


def unguarded(s):
    """The bug section 4 warns about: no "is it still inside?" test.

    Kept here rather than in draw.py because it exists only to be WRONG, and
    the lesson quotes the exact number it gets wrong. A claim about a bug is
    still a claim, so it is executed like every other one.
    """
    last, left, best = {}, 0, 0
    for i, ch in enumerate(s):
        if ch in last:
            left = last[ch] + 1
        last[ch] = i
        best = max(best, i - left + 1)
    return best


def invariant_breaks(guarded):
    """How many strings does the window itself go INVALID on?

    Section 4 claims the missing guard does not merely return a wrong number --
    it lets the window hold a repeated letter while the code believes it is
    valid. That is a claim about the invariant, not about the answer, so it is
    checked separately from the return value.
    """
    import itertools
    bad = 0
    for length in range(9):
        for letters in itertools.product('abc', repeat=length):
            text = ''.join(letters)
            last, left, broken = {}, 0, False
            for i, ch in enumerate(text):
                if ch in last and (last[ch] >= left if guarded else True):
                    left = last[ch] + 1
                last[ch] = i
                window = text[left:i + 1]
                if len(set(window)) != len(window):
                    broken = True
                    break
            bad += broken
    return bad


def max_left_jump(s):
    """The largest single move the left finger makes."""
    last, left, biggest = {}, 0, 0
    for i, ch in enumerate(s):
        if ch in last and last[ch] >= left:
            biggest = max(biggest, last[ch] + 1 - left)
            left = last[ch] + 1
        last[ch] = i
    return biggest


checks = [
  ("narrow('pwwkew')",      draw.best_narrow('pwwkew'),   3),
  ("reset('pwwkew')",  draw.best_reset('pwwkew'),    3),
  ("narrow('abac')",        draw.best_narrow('abac'),     3),
  ("reset('abac')",    draw.best_reset('abac'),      2),
  ("06:46 code('pwwkew')",  draw.original_0646('pwwkew'), 2),
  ("narrow('abba')",        draw.best_narrow('abba'),     2),
  ("narrow('abcabcbb')",    draw.best_narrow('abcabcbb'), 3),
  # Section 4's far-jump figure. The prose claims L moves TWO places at step 3,
  # that the guard holds L still at step 4, and that dropping the guard yields
  # 4 instead of 3 -- all three are asserted here.
  ("narrow('bacabad')",     draw.best_narrow('bacabad'),  3),
  ("unguarded('bacabad')",  unguarded('bacabad'),         4),
  ("max L jump 'bacabad'",  max_left_jump('bacabad'),     2),
  ("max L jump 'abac'",     max_left_jump('abac'),        1),
  ("unguarded('abba')",     unguarded('abba'),            3),
  ("invariant holds (guard)",   invariant_breaks(True),   0),
  ("invariant broken (no guard)", invariant_breaks(False), 7044),
  ("narrow('')",            draw.best_narrow(''),         0),
]
# Figure captions state concrete values ("L is at 2, R is at 4, so the window
# is 'cab'"). A caption is a claim like any other, and one that drifts from the
# figure it sits under is worse than no caption. So the claim is re-derived from
# the same string the figure is drawn from.
import re
_fig = pathlib.Path(__file__).resolve().parent / 'fig_what_is_a_window.svg.html'
_cap = re.search(r'<figcaption>(.*?)</figcaption>', _fig.read_text(), re.S).group(1)
_m = re.search(r'L is at position (\d+) and R is at position (\d+), '
               r'so the window is <code>(\w+)</code>', _cap)
checks.append(("caption window == s[L:R+1]",
               'abcabcbb'[int(_m.group(1)):int(_m.group(2)) + 1] if _m else None,
               _m.group(3) if _m else "CAPTION FORMAT CHANGED"))

ok=True
for name,got,want in checks:
    flag = "OK " if got==want else "MISMATCH"
    if got!=want: ok=False
    print(f"  {flag} {name:26} = {got}   (lesson claims {want})")
sys.exit(0 if ok else 1)
