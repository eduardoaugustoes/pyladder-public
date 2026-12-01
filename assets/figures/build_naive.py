"""Figures for section 2, method 1 (check every piece).

Every frame is produced by RUNNING the nested loops, so the picture cannot
disagree with the code beside it.
"""
import draw
from draw import strip, figure, CELL, PAD_L, TOP

S = "abac"

# ---- FIG A: the i/j double loop enumerating every piece ------------------
frames = []
for i in range(len(S)):
    for j in range(i, len(S)):
        piece = S[i:j+1]
        unique = len(set(piece)) == len(piece)
        note = f"'{piece}' " + ("no repeat" if unique else "has a repeat")
        # A piece that FAILS the test must not be shaded like a good window.
        # Green means "this is a valid window" everywhere else in the lesson;
        # marking the duplicate cell instead keeps that meaning intact.
        clash = None
        if not unique:
            first = {}
            for k in range(i, j + 1):
                if S[k] in first:
                    clash = k
                    break
                first[S[k]] = k
        frames.append(strip(S, i, j, width=len(S), note=note, clash=clash,
                            note_kind="" if unique else "note-bad"))

fig_a = figure(
    frames,
    "<strong>Method 1 looks at every piece.</strong> The outer loop fixes the left end "
    "<code>i</code>. The inner loop stretches the right end <code>j</code> to the end of the "
    "line. For four letters that is 10 pieces. Green means the piece has no repeated letter; "
    "the longest green piece wins.",
    "Ten steps over the letters a b a c. Each step highlights one piece of the line, from a "
    "single letter up to the whole string, and marks whether that piece repeats a letter.",
    width=300)
open('fig_naive_pieces.svg.html','w').write(fig_a)

# ---- FIG B: the third loop -- why it is n^3, not n^2 --------------------
# Show that checking ONE piece is itself a walk, costing its own length.
sub = "abac"
inner = []
seen = set()
for k, ch in enumerate(sub):
    clash = k if ch in seen else None
    inner.append(strip(sub, 0, k, width=len(sub), clash=clash,
                       note=f"letter {k+1} of {len(sub)} examined",
                       note_kind="note-bad" if clash is not None else ""))
    seen.add(ch)

fig_b = figure(
    inner,
    "<strong>And checking one piece is itself a walk.</strong> This is the third loop, the one "
    "that is easy to forget. Testing a piece of length L costs up to L steps of its own. That is "
    "why the total is n<sup>3</sup> and not n<sup>2</sup>.",
    "Four steps examining the piece a b a c one letter at a time, showing that checking a single "
    "piece costs one step per letter in that piece.",
    width=300)
open('fig_naive_inner.svg.html','w').write(fig_b)

print("wrote fig_naive_pieces, fig_naive_inner")
