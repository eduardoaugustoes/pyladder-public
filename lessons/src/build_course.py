"""Build lessons/0006-max-course.html from the audited blocks.

The blocks file is the source of truth: it is what the prefix audit reads. This script only
wraps it in a page (title, contents, sources), so the page cannot drift from what was audited.

Run: python3 lessons/src/build_course.py
"""
import re
from pathlib import Path

HERE = Path(__file__).resolve().parent
BLOCKS = HERE / "max-course.blocks.html"
OUT = HERE.parent / "0006-max-course.html"

HEAD = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>max, step by step</title>
<link rel="stylesheet" href="../assets/lesson.css">
<link rel="stylesheet" href="../assets/story.css">
<link rel="stylesheet" href="../assets/pyrun.css">
</head>
<body>
<div class="wrap">

<p class="eyebrow">Lesson 06 · Python fluency · a progressive course</p>
<h1>max, step by step</h1>
<p class="standfirst">One tool, from the first idea to the last detail. Every part uses only what
the parts before it explained.</p>
"""

FOOT = """
<div class="next-step">
  <p><strong>After the course.</strong> Keep the <a href="../reference/max-and-key.html">reference
  sheet</a> open for a day or two. Then say that you are ready, and we will do the next blind
  assessment on questions and data that you have not seen.</p>
</div>

<div class="foot">

<h3>Read this first</h3>
<p>The official entry for <code>max</code> is short. After Part 2, read it once, slowly: <a
href="https://docs.python.org/3/library/functions.html#max">docs.python.org — max()</a>.</p>

<h3>Sources</h3>
<ol class="src">
<li id="src1"><strong>Built-in functions: max() and min().</strong>
<a href="https://docs.python.org/3/library/functions.html#max">docs.python.org/3/library/functions.html#max</a>.
Both call forms, <code>key</code>, <code>default</code>, and the tie rule.</li>
<li id="src2"><strong>Sorting Techniques — Key Functions.</strong>
<a href="https://docs.python.org/3/howto/sorting.html#key-functions">docs.python.org/3/howto/sorting.html</a>.
The key is "a function (or other callable) that takes a single argument", called "exactly once for
each input record". Further reading for Parts 4 to 6.</li>
<li id="src3"><strong>Language reference 6.10.1 — Value comparisons.</strong>
<a href="https://docs.python.org/3/reference/expressions.html#value-comparisons">docs.python.org/3/reference/expressions.html#value-comparisons</a>.
Strings by code point, collections by their first unequal elements.</li>
<li id="src4"><strong>Language reference 6.14 — Lambdas.</strong>
<a href="https://docs.python.org/3/reference/expressions.html#lambda">docs.python.org/3/reference/expressions.html#lambda</a>.</li>
<li id="src5"><strong>PEP 3113 — Removal of Tuple Parameter Unpacking.</strong>
<a href="https://peps.python.org/pep-3113/">peps.python.org/pep-3113</a>.</li>
<li id="src6"><strong>heapq — nlargest and nsmallest.</strong>
<a href="https://docs.python.org/3/library/heapq.html#heapq.nlargest">docs.python.org/3/library/heapq.html#heapq.nlargest</a>.</li>
<li><strong>Every output in this course was produced by running it</strong>
(<code>lessons/checks/max_and_key.py</code>). Every exercise accepts its model answer and rejects
known wrong answers (<code>lessons/checks/pyrun_models.py</code>). Every paragraph was audited top
to bottom by a reader who could not see the paragraphs below it
(<code>lessons/checks/prefix.py</code>).</li>
</ol>

<div class="ask">
<strong>I am your teacher here. Ask me anything.</strong> If a paragraph uses an idea you do not
recognise, tell me the part and the paragraph. That is a defect in the course, and I will fix it.
</div>

</div>
</div>
<script src="../assets/quiz.js"></script>
<script src="../assets/pyrun.js"></script>
</body>
</html>
"""


def main():
    source = BLOCKS.read_text()
    body = "\n".join(b.strip() for b in source.split("<!-- ¶ -->") if b.strip())
    parts = re.findall(r'<h2 id="(p\d+)">(.*?)</h2>', body)
    toc = "\n".join(f'    <li><a href="#{anchor}">{title}</a></li>' for anchor, title in parts)
    nav = f"""
<nav class="toc">
  <strong>The course, in {len(parts)} steps</strong>
  <ul>
{toc}
  </ul>
</nav>
"""
    OUT.write_text(HEAD + nav + "\n" + body + "\n" + FOOT)
    print(f"wrote {OUT.relative_to(HERE.parent.parent)} ({len(parts)} sections)")


if __name__ == "__main__":
    main()
