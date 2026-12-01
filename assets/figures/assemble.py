"""Assemble lesson 01 from the prose template + generated figures + measurements.

Nothing numeric is retyped. Figures are the exact ones verify_draw.py checked;
tables are rendered from measure.py's measured.json. If a number in the lesson
is wrong, the fix is upstream in the generator, never here and never in the
generated HTML.
"""
import pathlib, json

LAB = pathlib.Path(__file__).resolve().parent
body = (LAB / 'lesson_body.html').read_text()

# ---- figures --------------------------------------------------------------
FIG = {k: (LAB / f'fig_{k}.svg.html').read_text().strip()
       for k in ['what_is_a_window', 'narrow', 'reset', 'abba', 'far_jump', 'waste',
                 'linear', 'deque', 'naive_pieces', 'naive_inner']}
for k, v in FIG.items():
    token = '{{FIG:' + k + '}}'
    assert token in body, f"template never uses {token}"
    body = body.replace(token, v)
assert '{{FIG:' not in body, "an unreplaced figure token remains"

# ---- measured tables ------------------------------------------------------
m = json.loads((LAB / 'measured.json').read_text())

def commas(n):
    return f"{n:,}"

def bigo_table():
    """The three symbols, said in plain words. Not measured -- these are
    definitions, and they are stated so the lesson never uses a symbol it has
    not explained."""
    # The NAME column exists because these are Greek letters, and a reader who
    # cannot pronounce a symbol cannot say it in an interview or ask about it.
    # Showing the glyph without its name teaches half the thing.
    rows = [
        ["O(f)", "&ldquo;big oh&rdquo;",
         "at most this fast-growing",
         "an upper limit; the cost never grows faster than f"],
        ["&Omega;(f)", "&ldquo;big omega&rdquo; (omega)",
         "at least this fast-growing",
         "a lower limit; the cost never grows slower than f"],
        ["&Theta;(f)", "&ldquo;big theta&rdquo; (theta)",
         "exactly this fast-growing",
         "both limits at once; the tightest honest claim"],
    ]
    head = ["symbol", "how to say it", "what it means", "what it claims"]
    h = "".join(f'<th class="mono">{c}</th>' for c in head)
    out = [f'<table class="bigo">\n<tr>{h}</tr>']
    for r in rows:
        out.append('<tr><td class="mono">{}</td><td>{}</td><td>{}</td>'
                   '<td class="small">{}</td></tr>'.format(*r))
    return "\n".join(out) + "\n</table>"


def table(head, rows):
    h = "".join(f'<th class="mono">{c}</th>' for c in head)
    out = [f"<table>\n<tr>{h}</tr>"]
    for i, r in enumerate(rows):
        last = i == len(rows) - 1
        cells = "".join(
            f'<td class="mono{" pass" if (last and j == len(r)-1) else ""}">{c}</td>'
            for j, c in enumerate(r))
        out.append(f"<tr>{cells}</tr>")
    return "\n".join(out) + "\n</table>"

TABLES = {
    'moves': table(
        ['letters (n)', 'R moves', 'L moves', 'total ÷ n'],
        [[commas(r['n']), commas(r['r']), commas(r['l']), f"{r['ratio']:.3f}"]
         for r in m['moves']]),
    'linear': table(
        ['letters', 'window', 'per letter'],
        [[commas(r['n']), f"{r['ms']} ms", f"{r['ns_per_letter']} ns"]
         for r in m['linear']]),
    'bigo': bigo_table(),
    'three': table(
        ['letters', 'method 1 (every piece)', 'rescan', 'sliding window'],
        [[commas(r['n']), f"{r['naive_ms']:,.1f} ms", f"{r['rescan_ms']} ms",
          f"{r['window_ms']} ms"] for r in m['three']]),
    # Which of the rescan's two changes removes the n^3. The last two columns
    # agreeing IS the finding, so the table is generated, never typed.
    'split': table(
        ['letters', 'method 1', 'carry the set, no break', 'rescan (set + break)'],
        m['split']),
    'worst': table(
        ['letters', 'rescan (§2)', 'window', 'rescan ÷ window'],
        [[commas(r['n']), f"{r['rescan_ms']} ms", f"{r['window_ms']} ms",
          f"{r['rescan_ms']/r['window_ms']:.0f}×"] for r in m['worst']]),
}
for k, v in TABLES.items():
    token = '{{TABLE:' + k + '}}'
    assert token in body, f"template never uses {token}"
    body = body.replace(token, v)

VALUES = {
    'typical_last': f"{m['typical'][-1]['rescan_ms']} ms",
    'avg_run': f"{m['avg_run']}",
}
for k, v in VALUES.items():
    body = body.replace('{{VALUE:' + k + '}}', str(v))

MEASURED = {
    'moves_input': m['moves_input'],
    'worst_input': m['worst_input'],
}
for k, v in MEASURED.items():
    body = body.replace('{{MEASURED:' + k + '}}', str(v))

for leftover in ('{{TABLE:', '{{VALUE:', '{{MEASURED:'):
    assert leftover not in body, f"unreplaced token {leftover}"

pathlib.Path('/Users/example/pyladder/lessons/0001-two-fingers-on-a-line.html').write_text(body)
print(f"assembled: {len(body)} bytes, {len(FIG)} figures, {len(TABLES)} measured tables")
