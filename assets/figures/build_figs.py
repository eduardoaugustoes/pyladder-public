"""Emit the lesson's figures. Frames come from running the algorithm."""
import sys, importlib
sys.path.insert(0,'.')
import draw; importlib.reload(draw)
from draw import strip, figure

figs = {}

# --- FIG 1: what a window IS -- two fingers on a row of letters -----------
w,h,body = strip("abcabcbb", 2, 4)
figs['what_is_a_window'] = (
 f'<figure>\n<svg viewBox="0 0 {w} {h}" role="img" '
 f'aria-label="The letters a b c a b c b b. Positions two, three and four are shaded: '
 f'the left finger L is under the c at position two and the right finger R is under the b '
 f'at position four, so the window holds the letters c a b.">\n{body}\n</svg>\n'
 '<figcaption><strong>The window is just the part between your two fingers.</strong> '
 'Here L is at position 2 and R is at position 4, so the window is <code>cab</code>. '
 'Those two numbers are the whole window \u2014 that is all you ever have to store.'
 '</figcaption>\n</figure>')

# --- FIG 2: narrow vs start over, on 'abac' -------------------------------
def label_frames(frames, labels):
    out=[]
    for (w,h,body),lab in zip(frames,labels):
        out.append((w,h,f'<text class="cell-idx" x="0" y="10" text-anchor="start">{lab}</text>'+body))
    return out

narrow = draw.trace_narrow('abac')
reset,_ = draw.trace_reset('abac')
PAIR_W = 340   # shared by the two abac traces so they render at one scale
figs['narrow'] = figure(narrow,
  "<strong>C — narrowing.</strong> At the second <code>a</code>, L moves just past the first "
  "<code>a</code> — and the <code>b</code> <em>stays</em>. The window becomes <code>bac</code>. "
  "Answer: <strong>3</strong>, which is correct.",
  "Four steps on the letters a b a c. When the repeated a arrives the left finger moves right by "
  "one, keeping b inside, and the window grows to three letters b a c.", width=PAIR_W)
figs['reset'] = figure(reset,
  "<strong>B — starting fresh at the repeat.</strong> Same letters. At the second <code>a</code> "
  "the run is thrown away and restarted <em>there</em>, at index 2 — so the <code>b</code> is "
  "left behind and never revisited. Answer: <strong>2</strong>. The real answer is 3. "
  "(Option A would have stepped back to the <code>b</code> and found it.)",
  "The same four steps, but when the repeated a arrives the whole window is discarded and "
  "restarted at that a, skipping past the b, so the best run only ever reaches two.", width=PAIR_W)

# --- FIG 3: 'abba' -- why the left finger cannot go back ------------------
s='abba'
fr=[]
last,left={},0
notes=["", "", "second b: move L past the first b", "second a: its old spot is BEHIND L"]
for i,ch in enumerate(s):
    clash=None
    if ch in last and last[ch]>=left:
        clash=last[ch]; left=last[ch]+1
    last[ch]=i
    fr.append(strip(s,left,i,note=notes[i]))
figs['abba'] = figure(fr,
  "<strong>Why the left finger never goes back.</strong> At the last <code>a</code>, its earlier "
  "position (0) is already to the left of the left finger (2). That earlier copy is outside the "
  "window, so it is not a problem. Moving L back to 1 would put the <code>b</code> back inside "
  "the window after you had already removed it. The answer would then be 3, and the correct "
  "answer is <strong>2</strong>.",
  "Four steps on a b b a. By the final step the left finger sits at index two, so the earlier a "
  "at index zero lies outside the window and is not a conflict.")

# --- FIG 3b: 'bacabad' -- L jumps FAR, and the guard fires mid-walk -------
# 'abba' shows the guard firing on the very last letter, which makes it read
# as an edge case. And every earlier figure moves L by exactly one, so nothing
# so far distinguishes "step L forward one" from "jump L past the older copy".
# This string does both, in the middle of the walk:
#   R=3  'a' repeats at 1  -> L jumps 0 => 2   (TWO places, not one)
#   R=4  'b' was seen at 0 -> 0 is behind L    (guard fires, L holds still)
# and the walk continues afterwards, so neither looks like a special ending.
s = 'bacabad'
fr = []
last, left = {}, 0
notes = [
    "", "", "",
    "'a' again at 1 \u2192 L jumps two places, to 2",
    "'b' was at 0 \u2014 behind L, so it is already out. L stays.",
    "'a' again at 3 \u2192 L jumps two places, to 4",
    "",
]
for i, ch in enumerate(s):
    clash = None
    if ch in last and last[ch] >= left:
        clash = last[ch]
        left = last[ch] + 1
    last[ch] = i
    kind = "note-bad" if clash is not None else ""
    fr.append(strip(s, left, i, note=notes[i], note_kind=kind))
figs['far_jump'] = figure(fr,
  "<strong>The left finger jumps, and sometimes it stays put.</strong> At step 3 the repeated "
  "<code>a</code> sits at position 1, so L moves to 2 \u2014 <em>two</em> places, not one. At "
  "step 4 the letter <code>b</code> has been seen before, at position 0 \u2014 but 0 is behind "
  "L, so that copy is already outside the window and L does not move at all. Without that check "
  "the answer comes out as 4; the correct answer is <strong>3</strong>.",
  "Seven steps on the letters b a c a b a d. At the fourth step the left finger jumps forward "
  "two places at once. At the fifth step a repeated letter is found whose earlier position is "
  "behind the left finger, so the left finger does not move.",
  width=7*30+28)


for k,v in figs.items():
    open(f'fig_{k}.svg.html','w').write(v)
print("wrote", ", ".join(f'fig_{k}' for k in figs))
