# Lesson figures — generated, not hand-drawn

The strip traces in lesson 01 are produced by **running the algorithm**, one frame per step.
That is the point: a hand-drawn diagram can silently disagree with the code it illustrates,
and this one cannot.

## Regenerating

```sh
cd assets/figures
python3 verify_draw.py     # every number the figures assert, executed
python3 verify_proof.py    # every number in the Method 1 proof
python3 verify_code.py     # the Python AND Java shown on the page, run
python3 measure.py         # timings -> measured.json  (slow: ~2 min)
python3 build_figs.py      # the four strip traces
python3 build_more.py      # waste / linear / deque
python3 build_naive.py     # the Method 1 traces
python3 assemble.py        # inline everything into lessons/0001-*.html
```

`verify_code.py` extracts the code **from the published HTML**, executes the Python, and
compiles and runs the Java. A snippet hand-copied into a page can drift from the version that
was tested; this closes that gap by testing the page itself. It skips the Java half if `javac`
is not on PATH.

`verify_proof.py` checks the closed forms against the real algorithm: pieces = n(n+1)/2, and
worst-case letters examined = n(n+1)(n+2)/6. The second is not an approximation — an
instrumented run on all-distinct input hits it exactly.

`assemble.py` fills `{{FIG:name}}` tokens in `lesson_body.html` and writes the lesson.
Edit the prose in `lesson_body.html`, never in the generated lesson — a direct edit is lost
on the next assemble.

## Checking how they look

`rsvg-convert` renders a standalone SVG to PNG (the inline ones inherit `lesson.css`, so give
them a `<style>` block first — see the snippet in this session's transcript). Rendering and
*looking* caught two real bugs: a clipped caption, and a frame that shaded a cell as still
inside the window when the whole point was that it had left.

## Why the numbers are what they are

`'abac'` is the example in §3, not `'pwwkew'`. Measured reason: "start over from the repeat"
gets `'pwwkew'` **right** (3) — it is merely wasteful — so it makes a poor contrast. On
`'abac'` it is genuinely wrong: 2 against 3. Exhaustive search over 3-letter alphabets found
312 such strings; `'abac'` is the shortest.

The 06:46 attempt returned 2 for `'pwwkew'` because of a *second* bug (it never cleared its
seen-table), not because of starting over. `draw.original_0646` keeps that distinction honest.

## Section 5's tables are measured, not typed

`measure.py` writes `measured.json`; `assemble.py` renders it into the lesson's tables. An earlier
draft had hand-copied timings, and one was wrong in a way worth remembering: it claimed the slow
rescan would take "near 2,900 ms" where the window takes 180. Measured, on ordinary lowercase text
the rescan takes about **550 ms** — because with only 26 letters a repeat-free run dies after a
dozen or so, so the rescan gives up early and is effectively linear, not quadratic.

The blow-up is real but needs a **large alphabet**. The lesson now shows the all-distinct worst
case (where doubling n really does quadruple the time) and says plainly, in a footnote, that
ordinary text is only a few times slower. Do not restore a quadratic claim without stating the
input it depends on.

## The two `abac` traces must stay the same width

`build_figs.py` passes `width=PAIR_W` to both. A viewBox scales to fill its column, so two figures
with different intrinsic widths render the same letters at different sizes — and the side-by-side
comparison they exist for stops working. Rendering caught this; reading the source did not.
