"""The remaining figures: wasted re-reading, the O(n) count, and the deque."""
import sys; sys.path.insert(0,'.')
from draw import strip, figure, CELL, PAD_L, TOP

# --- FIG: the slow way re-reads what it already knows ---------------------
# Draw the naive restarts as stacked bars over the same row.
s="abcdef"
n=len(s); W=PAD_L*2+n*CELL+150; rowh=22
parts=[]
for i,ch in enumerate(s):
    x=PAD_L+i*CELL
    parts.append(f'<rect class="cell-box cell-out" x="{x}" y="6" width="{CELL}" height="{CELL}" rx="3"/>')
    parts.append(f'<text class="cell-char" x="{x+CELL/2}" y="26">{ch}</text>')
y=44
for start in range(4):
    x=PAD_L+start*CELL
    w=(n-start)*CELL
    parts.append(f'<rect x="{x}" y="{y}" width="{w}" height="12" rx="2" '
                 f'fill="currentColor" opacity="0.13"/>')
    if start:
        # The part it has ALREADY looked at, being re-read. Deliberately NOT red:
        # red means "this broke the rule" everywhere else in the lesson, and the
        # rescan breaks no rule. It is correct; it is just doing the work twice.
        parts.append(f'<rect class="cell-redo" x="{x}" y="{y}" '
                     f'width="{(4-start)*CELL}" height="12" rx="2"/>')
    parts.append(f'<text class="cell-idx" x="{PAD_L+n*CELL+8}" y="{y+10}" text-anchor="start">'
                 f'start at {start}</text>')
    y+=rowh
H=y+18
parts.append(f'<text class="note note-redo" x="{PAD_L}" y="{H-4}">hatched = letters it already checked, checked again</text>')
svg=f'<svg viewBox="0 0 {W} {H}" role="img" aria-label="Six letters with four horizontal bars beneath, one per restart. Each later bar re-covers letters the earlier bars already checked, shown hatched.">\n'+"\n".join(parts)+"\n</svg>"
open('fig_waste.svg.html','w').write(
 '<figure>\n'+svg+'\n<figcaption><strong>The slow way throws away what it learned.</strong> '
 'Start again at 1 and you re-check letters you already know are fine. '
 'The sliding window never does this. That single difference is where all of its speed comes from.</figcaption>\n</figure>')

# --- FIG: each letter enters once, leaves once ---------------------------
s2="abcabc"; n2=len(s2)
W2=PAD_L*2+n2*CELL+120; H2=110
p2=[]
for i,ch in enumerate(s2):
    x=PAD_L+i*CELL
    p2.append(f'<rect class="cell-box cell-out" x="{x}" y="40" width="{CELL}" height="{CELL}" rx="3"/>')
    p2.append(f'<text class="cell-char" x="{x+CELL/2}" y="60">{ch}</text>')
p2.append('<defs><marker id="ar" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="5" '
          'markerHeight="5" orient="auto-start-reverse">'
          '<path d="M0,0 L10,5 L0,10 z" fill="currentColor"/></marker></defs>')
midy=25
p2.append(f'<line x1="{PAD_L+CELL/2}" y1="{midy}" x2="{PAD_L+(n2-1)*CELL+CELL/2}" y2="{midy}" '
          f'stroke="currentColor" stroke-width="1.2" marker-end="url(#ar)"/>')
p2.append(f'<text class="note" x="{PAD_L+n2*CELL+8}" y="{midy+4}">R: n steps in</text>')
lowy=95
p2.append(f'<line x1="{PAD_L+CELL/2}" y1="{lowy}" x2="{PAD_L+(n2-1)*CELL+CELL/2}" y2="{lowy}" '
          f'stroke="currentColor" stroke-width="1.2" marker-end="url(#ar)"/>')
p2.append(f'<text class="note" x="{PAD_L+n2*CELL+8}" y="{lowy+4}">L: n steps out</text>')
svg2=f'<svg viewBox="0 0 {W2} {H2}" role="img" aria-label="A row of six letters with one arrow above running left to right labelled R n steps in, and one arrow below also left to right labelled L n steps out.">\n'+"\n".join(p2)+"\n</svg>"
open('fig_linear.svg.html','w').write(
 '<figure>\n'+svg2+'\n<figcaption><strong>Both fingers only ever move right.</strong> '
 'Each letter is stepped over once by R and at most once by L. That is 2n moves for the whole '
 'scan — measured below at exactly 2.000 &times; n.</figcaption>\n</figure>')

# --- FIG: why a running maximum fails when the max leaves ----------------
s3=[5,1,9,2,2]; n3=len(s3)
W3=PAD_L*2+n3*CELL+180; H3=140
p3=[]
def row(vals, lo, hi, y, note, bad=False):
    out=[]
    for i,v in enumerate(vals):
        x=PAD_L+i*CELL
        cls="cell-in" if lo<=i<=hi else "cell-out"
        out.append(f'<rect class="cell-box {cls}" x="{x}" y="{y}" width="{CELL}" height="{CELL}" rx="3"/>')
        out.append(f'<text class="cell-char" x="{x+CELL/2}" y="{y+20}">{v}</text>')
    k="note-bad" if bad else ""
    out.append(f'<text class="note {k}" x="{PAD_L+n3*CELL+10}" y="{y+20}">{note}</text>')
    return out
p3+=row(s3,0,2,14,"window = 5 1 9  &#8594;  max 9")
p3+=row(s3,3,4,62,"9 has gone. max is now&#8230;?",bad=True)
p3.append(f'<text class="note note-bad" x="{PAD_L}" y="{122}">one stored number cannot answer this</text>')
svg3=f'<svg viewBox="0 0 {W3} {H3}" role="img" aria-label="Two rows of the numbers 5 1 9 2 2. In the first the window covers 5 1 9 and the maximum is 9. In the second the window has moved past the 9, and no single stored maximum can say what the new one is.">\n'+"\n".join(p3)+"\n</svg>"
open('fig_deque.svg.html','w').write(
 '<figure>\n'+svg3+'\n<figcaption><strong>Some questions cannot be kept as one number.</strong> '
 'When a letter leaves the window, you can lower its count by one. But when the biggest number '
 'leaves, nothing you stored tells you what the new biggest is. So the window must keep the other '
 'candidates too.</figcaption>\n</figure>')
print("wrote fig_waste, fig_linear, fig_deque")
