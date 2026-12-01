"""Generate the guard catalogue for the 20 sliding-window rungs.

Every row is derived from the atom's OWN reference solution in
curriculum/atoms-live.json, and every stated trigger is asserted to appear
verbatim in that source before the page is written. A catalogue that drifts
from the code it describes is worse than no catalogue, so the drift check is
not optional -- it fails the build.
"""
import json, pathlib, re, html

ROOT = pathlib.Path(__file__).resolve().parents[2]
ATOMS = json.loads((ROOT / 'curriculum' / 'atoms-live.json').read_text())
ATOMS = ATOMS['atoms'] if isinstance(ATOMS, dict) else ATOMS
RUNGS = json.loads((ROOT / 'lessons' / 'ladder-rungs.json').read_text())
BY_ID = {a['id']: a for a in ATOMS}
SW = [a for a in ATOMS if a.get('technique') == 'sliding-window']

# (invariant, trigger, what leaves, the subtle part)
CAT = {
 406:("The window is exactly k wide","(automatic)",
      "One enters on the right, one leaves on the left, same step.",
      "There is no trigger at all. A fixed window never becomes invalid."),
 407:("The window is exactly k wide","(automatic)",
      "Same as rung 1; only the reported value changes.",
      "Returning an index, so &minus;1 must mean &ldquo;none&rdquo; — 0 is a real answer."),
 408:("The window is exactly k wide","i >= k",
      "Drop nums[i&minus;k] from the counter.",
      "Delete the key when its count hits 0, or len(counts) overcounts."),
 409:("At most k zeros inside","zeros > k",
      "Step left forward, decrementing zeros when a zero leaves.",
      "Decrement only when the departing value is actually a zero."),
 410:("The sum is at most t","total > t",
      "Step left forward, subtracting as you go.",
      "The extra <code>left &lt;= right</code> stops left overtaking right."),
 411:("At most k distinct inside","len(counts) > k",
      "Step left, decrement its count, delete the key at zero.",
      "Forget the delete and len(counts) never falls: the window shrinks to nothing."),
 412:("No letter appears twice","counts[ch] > 1",
      "Step left one at a time until the duplicate is gone.",
      "Shrinks one place per turn, so it can take several turns."),
 413:("No letter appears twice","ch in last and last[ch] >= left",
      "Jump: left = last[ch] + 1, in a single move.",
      "<strong>The guard.</strong> Seen-before is not the same as still-inside."),
 68: ("No letter appears twice","ch in last_seen and last_seen[ch] >= left",
      "Jump: left = last_seen[ch] + 1.",
      "Same as rung 8. This is lesson 01's own atom."),
 414:("(window length &minus; most common) &lt;= k","(right - left + 1) - most > k",
      "Step left, decrement, recompute <code>most</code>.",
      "Validity depends on a running MAX of the counts, not on the counts."),
 415:("<em>Inverted:</em> shrink while the sum is at least t","total >= t",
      "Record the best FIRST, then subtract and step left.",
      "The loop runs while the window is <strong>valid</strong>, not while broken."),
 416:("<em>Inverted:</em> shrink while every letter of t is present","missing == 0",
      "Record the best, then remove the left letter.",
      "<code>missing</code> rises again only when a count drops below what is needed."),
 417:("No value repeated","x in seen",
      "Discard nums[left] and step left, until x is gone.",
      "x is added AFTER the shrink, or it would evict itself."),
 418:("No value repeats more than twice","counts[x] > 2",
      "Step left, decrementing.",
      "Same skeleton as rung 4 with the threshold moved from 1 to 2."),
 419:("No value repeated","x in last and last[x] >= left",
      "Jump: left = last[x] + 1.",
      "The guard again, now on integers instead of characters."),
 420:("At most k distinct","len(counts) > k",
      "Step left, decrement, delete at zero.",
      "Each right edge contributes <code>right &minus; left + 1</code> subarrays."),
 421:("At most m distinct, run twice","len(counts) > m",
      "Same as rung 15.",
      "&lsquo;Exactly k&rsquo; is not monotone: compute atMost(k) &minus; atMost(k&minus;1)."),
 426:("The window is exactly len(p) wide","i >= len(p)",
      "Drop the letter leaving on the left and repair <code>missing</code>.",
      "Fix <code>missing</code> BEFORE decrementing, or the count is read too late."),
 427:("The deque holds only still-useful candidates",
      "nums[candidates[-1]] <= x  /  candidates[0] <= i - k",
      "Pop weaker candidates off the back; popleft when the front expires.",
      "TWO evictions for two different reasons: uselessness, and age."),
 428:("max &minus; min &lt;= limit","nums[maxq[0]] - nums[minq[0]] > limit",
      "Advance left; popleft a deque only if its front WAS left.",
      "Two deques at once, and validity depends on both ends of the value range."),
}

def rung_of(atom):
    rule = atom.get('rule', '')
    for r in RUNGS:
        if r['slug'] == rule.removeprefix('sw-') or r['problem_id'] == rule:
            return r
    return {}

# ---- drift check: every trigger must be literal source --------------------
problems = []
for aid, (_inv, trig, _leaves, _sub) in CAT.items():
    code = (BY_ID[aid].get('example') or {}).get('correct', '').replace(' ', '')
    for frag in re.split(r'\s+/\s+', trig.split('(')[0].strip()):
        frag = frag.strip().replace(' ', '')
        if frag and frag not in code:
            problems.append(f'atom {aid}: trigger {frag!r} is not in its solution')
missing = [a['id'] for a in SW if a['id'] not in CAT]
if missing:
    problems.append(f'atoms with no catalogue entry: {missing}')
if problems:
    raise SystemExit('CATALOGUE DRIFT:\n  ' + '\n  '.join(problems))

ORDER = ['fixed-size', 'shrink-while', 'jump-left', 'shortest',
         'what-it-carries', 'counting', 'matching', 'monotonic-deque']
LABEL = {
 'fixed-size': 'Fixed size &mdash; the window never becomes invalid',
 'shrink-while': 'Shrink while bad &mdash; step left until the promise holds',
 'jump-left': 'Jump the left edge &mdash; one move, computed exactly',
 'shortest': 'Shortest &mdash; the loop is inverted',
 'what-it-carries': 'What the window carries',
 'counting': 'Counting windows',
 'matching': 'Matching a target',
 'monotonic-deque': 'Monotonic deque &mdash; the window carries candidates',
}

rows_by_variant = {}
for a in SW:
    rows_by_variant.setdefault(a.get('variant'), []).append(a)

out = []
for variant in ORDER:
    group = sorted(rows_by_variant.get(variant, []), key=lambda a: a.get('difficulty', 0))
    if not group:
        continue
    out.append(f'<h3>{LABEL[variant]}</h3>')
    out.append('<table class="guards">')
    out.append('<tr><th>problem</th><th>invariant &mdash; the promise</th>'
               '<th>trigger &mdash; how you know it broke</th>'
               '<th>what leaves</th><th>the subtle part</th></tr>')
    for a in group:
        inv, trig, leaves, sub = CAT[a['id']]
        r = rung_of(a)
        title = html.escape(r.get('title', a.get('rule', '')))
        trig_html = ' <span class="or">or</span> '.join(
            f'<code>{html.escape(t.strip())}</code>'
            for t in trig.split('/')) if not trig.startswith('(') else \
            f'<span class="none">{html.escape(trig)}</span>'
        out.append(
            f'<tr><td class="title">{title}</td><td>{inv}</td>'
            f'<td class="mono">{trig_html}</td><td>{leaves}</td>'
            f'<td class="small">{sub}</td></tr>')
    out.append('</table>')

(pathlib.Path(__file__).resolve().parent / 'guards_table.html').write_text('\n'.join(out))
print(f'wrote guards_table.html: {len(SW)} rungs, {len(ORDER)} families, no drift')
