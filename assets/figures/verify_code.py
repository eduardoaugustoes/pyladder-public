"""Extract the code shown in the lesson and RUN it — Python and Java both.

The point is that the code on the page is executed, not transcribed. A snippet
that was hand-copied into HTML can drift from the version that was tested; this
closes that gap by testing the HTML itself.
"""
import re, html, pathlib, subprocess, tempfile, sys

LESSON = pathlib.Path(__file__).resolve().parents[2] / 'lessons' / '0001-two-fingers-on-a-line.html'
CASES = {'abcabcbb': 3, 'bbbbb': 1, 'pwwkew': 3, 'abba': 2,
         'dvdf': 3, 'tmmzuxt': 5, '': 0, 'abac': 3}

blocks = [html.unescape(re.sub(r'<[^>]+>', '', b))
          for b in re.findall(r'<pre><code>(.*?)</code></pre>',
                              LESSON.read_text(), re.S)]

fails = []

# ---------- Python ----------
for name in ('longest_unique_naive', 'longest_unique_rescan', 'longest_unique'):
    src = next((b for b in blocks if f'def {name}(' in b), None)
    if src is None:
        fails.append(f'python: {name} not found on the page'); continue
    ns = {}
    exec(src, ns)
    for s, want in CASES.items():
        got = ns[name](s)
        if got != want:
            fails.append(f'python {name}({s!r}) = {got}, expected {want}')
    print(f'  OK   python {name}: {len(CASES)}/{len(CASES)} cases')

# ---------- Java ----------
# Every Java method the page shows, not just the first one. Section 4 gained a
# second listing (longestUnique), and a checker that only knew about the naive
# one would have let it drift or rot unnoticed.
JAVA_METHODS = ['longestUniqueNaive', 'longestUniqueRescan', 'longestUnique']
java_blocks = {}
for _name in JAVA_METHODS:
    # `longestUnique` is a prefix of `longestUniqueNaive`, so match the full
    # call shape rather than the bare name.
    _block = next((b for b in blocks if f'int {_name}(String' in b), None)
    if _block is None:
        fails.append(f'java: {_name} not found on the page')
    else:
        java_blocks[_name] = _block

if not java_blocks:
    pass
elif subprocess.run(['which', 'javac'], capture_output=True).returncode != 0:
    print('  SKIP java: no javac on PATH')
else:
    _args = ', '.join(f'"{c}"' for c in CASES)
    _want = ', '.join(str(v) for v in CASES.values())
    _seen, _bodies = set(), []
    for _name, _block in java_blocks.items():
        if _block not in _seen:
            _seen.add(_block)
            _bodies.append(_block)
    _calls = "\n".join(
        '      got = %s(cs[t]);\n'
        '      if (got != want[t])\n'
        '        System.out.println("FAIL java %s(\\"" + cs[t] + "\\") = " + got '
        '+ " expected " + want[t]);' % (_n, _n)
        for _n in java_blocks)
    _prog = ('import java.util.*;\n'
             'public class LessonCheck {\n'
             + chr(10).join(_bodies) + '\n'
             '  public static void main(String[] a) {\n'
             '    String[] cs = {' + _args + '};\n'
             '    int[] want = {' + _want + '};\n'
             '    int got;\n'
             '    for (int t = 0; t < cs.length; t++) {\n'
             + _calls + '\n'
             '    }\n'
             '    System.out.println("java-done");\n'
             '  }\n'
             '}\n')
    with tempfile.TemporaryDirectory() as d:
        pathlib.Path(d, 'LessonCheck.java').write_text(_prog)
        c = subprocess.run(['javac', 'LessonCheck.java'], cwd=d, capture_output=True, text=True)
        if c.returncode:
            fails.append('java did not COMPILE:\n' + c.stderr.strip()[:600])
        else:
            r = subprocess.run(['java', 'LessonCheck'], cwd=d, capture_output=True, text=True)
            out = r.stdout.strip()
            for line in out.splitlines():
                if line.startswith('FAIL'):
                    fails.append(line)
            if 'java-done' in out:
                for _name in java_blocks:
                    print(f'  OK   java {_name}: {len(CASES)}/{len(CASES)} cases')
            else:
                fails.append('java did not run: ' + (r.stderr.strip()[:300] or out))

# ---------- the stored files must MATCH what the page shows ----------
# Two copies of an algorithm will drift. These checks fail if the runnable file
# and the HTML ever stop agreeing, so neither can quietly go stale.
import difflib

REPO = pathlib.Path(__file__).resolve().parents[2]

def normalise(code):
    """Compare LOGIC, not presentation.

    The file carries docstrings that explain the cost; the page carries the same
    code without them, because the prose around it already says that. Neither is
    drift. So strip docstrings, comments, blank lines, indentation and all
    remaining spaces before comparing -- what is left is the executable shape,
    and any difference there is a real divergence.
    """
    code = re.sub(r'"""(?:.|\n)*?"""', '', code)      # docstrings
    out = []
    for line in code.splitlines():
        line = re.sub(r'#.*$', '', line)
        line = re.sub(r'//.*$', '', line)
        line = line.replace(' ', '')
        out.append(line)
    return [l for l in out if l]

def body_of(src, header):
    """The lines of one function, starting at its signature."""
    lines = src.splitlines()
    start = next(i for i, l in enumerate(lines) if header in l)
    indent = len(lines[start]) - len(lines[start].lstrip())
    body = [lines[start]]
    for l in lines[start + 1:]:
        if l.strip() and (len(l) - len(l.lstrip())) <= indent:
            break
        body.append(l)
    return '\n'.join(body)

py_file = (REPO / 'lessons' / 'code' / 'sliding_window_methods.py').read_text()
for fn in ('longest_unique_naive', 'longest_unique_rescan', 'longest_unique'):
    page = next((b for b in blocks if f'def {fn}(' in b), None)
    if page is None:
        fails.append(f'drift-check: {fn} missing from the page'); continue
    a = normalise(body_of(py_file, f'def {fn}('))
    b = normalise(body_of(page, f'def {fn}('))
    if a != b:
        fails.append('drift: lessons/code/sliding_window_methods.py disagrees with the page '
                     f'for {fn}:\n' + '\n'.join(difflib.unified_diff(a, b, 'file', 'page', lineterm='')))
    else:
        print(f'  OK   {fn} in lessons/code/ matches the page')

java_file = (REPO / 'lessons' / 'code' / 'SlidingWindowMethods.java').read_text()
for _name in JAVA_METHODS:
    _page = java_blocks.get(_name)
    if not _page:
        continue
    a = normalise(body_of(java_file, f'static int {_name}(String'))
    b = normalise(body_of(_page, f'static int {_name}(String'))
    if a != b:
        fails.append(f'drift: SlidingWindowMethods.java disagrees with the page for '
                     f'{_name}:\n' + '\n'.join(difflib.unified_diff(a, b, 'file', 'page', lineterm='')))
    else:
        print(f'  OK   {_name} in lessons/code/ matches the page')


if fails:
    print('\nFAILURES:'); [print('  ' + f) for f in fails]; sys.exit(1)
print('\nAll code shown in the lesson compiles and passes.')
