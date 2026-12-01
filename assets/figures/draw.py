"""Generate the strip-trace SVGs for lesson 01.

The frames are produced by RUNNING the algorithm, not by hand-drawing what I
think it does. A picture that disagrees with the code is worse than no picture,
and hand-authored frames are exactly where that creeps in.
"""

CELL = 30
PAD_L = 14
TOP = 26           # room for the two finger labels above
BOT = 20           # room for index numbers below


def strip(s, left, right, *, clash=None, width=None, note=None, note_kind=""):
    """One frame: the string as boxes, with the window shaded and fingers marked.

    left/right are inclusive bounds of the window. `clash` marks one cell red.
    """
    n = len(s)
    w = (width or n) * CELL + PAD_L * 2
    h = TOP + CELL + BOT
    out = []
    for i, ch in enumerate(s):
        x = PAD_L + i * CELL
        if i == clash:
            cls = "cell-clash"
        elif left is not None and left <= i <= right:
            cls = "cell-in"
        else:
            cls = "cell-out"
        out.append(f'<rect class="cell-box {cls}" x="{x}" y="{TOP}" '
                   f'width="{CELL}" height="{CELL}" rx="3"/>')
        out.append(f'<text class="cell-char" x="{x + CELL/2}" y="{TOP + 20}">{ch}</text>')
        out.append(f'<text class="cell-idx" x="{x + CELL/2}" y="{TOP + CELL + 13}">{i}</text>')

    def finger(idx, label, dy=0):
        x = PAD_L + idx * CELL + CELL / 2
        return (f'<line class="marker-line" x1="{x}" y1="{TOP - 8}" x2="{x}" y2="{TOP - 2}"/>'
                f'<text class="marker" x="{x}" y="{TOP - 12 + dy}">{label}</text>')

    if left is not None:
        if left == right:
            out.append(finger(left, "L R"))
        else:
            out.append(finger(left, "L"))
            out.append(finger(right, "R"))
    if note:
        nx = PAD_L + (width or n) * CELL + 10
        w = nx + 8 * len(note)
        out.append(f'<text class="note {note_kind}" x="{nx}" y="{TOP + 20}">{note}</text>')
    return w, h, "\n".join(out)


def figure(frames, caption, aria, *, gap=8, width=None):
    """Stack frames into one <figure>, aligned on a shared left edge.

    `width` forces the viewBox width. Two figures shown side by side MUST pass
    the same value: a viewBox is scaled to fill its column, so figures with
    different intrinsic widths render the same letters at different sizes and
    the comparison they exist to support falls apart.
    """
    widths = [f[0] for f in frames]
    heights = [f[1] for f in frames]
    W = width or max(widths)
    H = sum(heights) + gap * (len(frames) - 1)
    parts, y = [], 0
    for w, h, body in frames:
        parts.append(f'<g transform="translate(0,{y})">{body}</g>')
        y += h + gap
    svg = (f'<svg viewBox="0 0 {W} {H}" role="img" aria-label="{aria}">\n'
           + "\n".join(parts) + "\n</svg>")
    return f'<figure>\n{svg}\n<figcaption>{caption}</figcaption>\n</figure>'


# ---------------------------------------------------------------- traces

def trace_narrow(s):
    """Run the real algorithm, emit one frame per step."""
    last, left = {}, 0
    frames = []
    for i, ch in enumerate(s):
        clash = None
        if ch in last and last[ch] >= left:
            clash = last[ch]
            frames.append(strip(s, left, i, clash=clash,
                                note=f"'{ch}' again", note_kind="note-bad"))
            left = last[ch] + 1
        last[ch] = i
        frames.append(strip(s, left, i, note=f"len {i-left+1}"))
    return frames


def trace_reset(s):
    """The same walk, but STARTING OVER on a repeat instead of narrowing.

    "RESET": when a repeat arrives, throw the run away and begin again from the
    repeat itself. This is FAST and WRONG -- and the reason it deserves a whole
    section is that it is wrong so rarely that testing does not catch it.

    Measured: it returns the correct answer on 6 of the 7 strings the lesson
    publishes as its verdict line, including 'pwwkew' (3, correct). It fails on
    'dvdf' and on 'abac' -- and 'abac' is the SHORTEST string that catches it,
    which is why the figures use 'abac' and not 'pwwkew'.

    Do not confuse this with the correct-but-slow baseline in section 2, which
    restarts from the NEXT INDEX rather than from the repeat. That one is never
    wrong; it is only wasteful. The two were both called "start over" in an
    earlier draft of the lesson, which is exactly the collision that made the
    section unreadable.

    (The 2026-09-02 06:46 attempt was reset plus a second bug -- it never
    cleared its seen-table -- which capped it at 2 on 'pwwkew'. The picture
    shows reset, not that extra bug; the lesson names the difference. Both
    numbers are asserted in verify_draw.py.)
    """
    seen, left, best = set(), 0, 0
    frames = []
    for i, ch in enumerate(s):
        if ch in seen:
            # R sits ON the offending letter, exactly as trace_narrow draws it.
            # Drawing it one cell behind made the two figures disagree about
            # where R is at the same moment, which read as "these are different
            # walks" rather than "same walk, different response".
            frames.append(strip(s, left, i, clash=i,
                                note=f"'{ch}' again \u2192 restart here",
                                note_kind="note-bad"))
            best = max(best, i - left)
            seen, left = {ch}, i
            frames.append(strip(s, left, i, note="len 1"))
        else:
            seen.add(ch)
            frames.append(strip(s, left, i, note=f"len {i - left + 1}"))
        best = max(best, i - left + 1)
    return frames, best


def best_reset(s):
    return trace_reset(s)[1]


def original_0646(s):
    """The learner's actual 2026-09-02 06:46 code, for the one number the lesson quotes."""
    alphabet = [0] * 26
    longest = current = 0
    for c in s:
        pos = ord(c) - ord('a')
        if alphabet[pos] == 1:
            if current > longest:
                longest = current
                current = 0
        else:
            alphabet[pos] = 1
            current += 1
    return longest


def best_narrow(s):
    last, left, best = {}, 0, 0
    for i, ch in enumerate(s):
        if ch in last and last[ch] >= left:
            left = last[ch] + 1
        last[ch] = i
        best = max(best, i - left + 1)
    return best
