"""Print the first K blocks of a course, as a reader sees them. Nothing below block K.

This is the `head` view for the prefix audit: the auditor reads block 1, then 1-2, then 1-3,
and never sees what comes later, so a later explanation cannot hide an early gap.

Run: python3 lessons/checks/prefix.py K [blocks-file]
     python3 lessons/checks/prefix.py count [blocks-file]   -> number of blocks
"""
import html
import re
import sys
from pathlib import Path

DEFAULT = Path(__file__).resolve().parent.parent / "src" / "max-course.blocks.html"
SEPARATOR = "<!-- ¶ -->"


_SUPERSCRIPT = {"L": "ᴸ", "V": "ⱽ", "k": "ᵏ", "n": "ⁿ", "p": "ᵖ"}


def _power(m):
    """Show s<sup>L</sup> as sᴸ, as the page shows it, so a reader never sees s ^ L."""
    return "".join(_SUPERSCRIPT.get(ch, ch) for ch in m.group(1))


def blocks(path):
    return [b.strip() for b in Path(path).read_text().split(SEPARATOR) if b.strip()]


def quiz_text(block):
    """A quiz as the learner meets it: question, options, then (after a click) the feedback."""
    question = re.search(r'<p class="q">(.*?)</p>', block, re.S).group(1)
    lines = ["CHECK: " + strip(question)]
    for code in re.findall(r"<pre><code>(.*?)</code></pre>", block, re.S):
        lines.append("    " + html.unescape(code).replace("\n", "\n    "))
    for m in re.finditer(r'<button class="opt"([^>]*)>(.*?)</button>', block, re.S):
        attrs, label = m.group(1), m.group(2)
        why = re.search(r'data-why="(.*?)"', attrs, re.S)
        mark = "  [correct]" if "data-correct" in attrs else ""
        lines.append(f"  - {strip(label)}{mark}")
        if why:
            lines.append(f"      feedback after click: {html.unescape(why.group(1))}")
    return "\n".join(lines)


def strip(fragment):
    fragment = re.sub(r"</?code>", "`", fragment)
    fragment = re.sub(r"<sup>([^<]+)</sup>", _power, fragment)
    return html.unescape(re.sub(r"<[^>]+>", "", fragment)).strip()


def as_text(block):
    """Render one block as plain text: code kept verbatim, tags removed."""
    if 'data-quiz' in block:
        return quiz_text(block)
    exercise = re.search(r'data-answer=(["\'])(.*?)\1', block, re.S)
    tests = re.search(r"data-tests>(.*?)</script>", block, re.S)
    text = re.sub(r"<script.*?</script>", "", block, flags=re.S)
    text = re.sub(r"<pre><code>(.*?)</code></pre>",
                  lambda m: "\n    " + m.group(1).replace("\n", "\n    ") + "\n", text, flags=re.S)
    text = re.sub(r"</?code>", "`", text)
    text = re.sub(r"<h2[^>]*>(.*?)</h2>", r"## \1", text, flags=re.S)
    text = re.sub(r"</t[dh]>", " | ", text)
    text = re.sub(r"</tr>", "\n", text)
    text = re.sub(r"<sup>(\d+)</sup>", r"[\1]", text)
    text = re.sub(r"<sup>([^<]+)</sup>", _power, text)  # a power, such as s<sup>L</sup>
    text = re.sub(r"<[^>]+>", "", text)
    text = html.unescape(text)
    text = re.sub(r"[ \t]+\n", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text).strip()
    if exercise:
        lines = [l.strip() for l in (tests.group(1) if tests else "").splitlines() if "|||" in l]
        text += "\n    [inputs → expected: " + "; ".join(lines) + "]"
        text += "\n    [model answer, shown only after an attempt: " + html.unescape(exercise.group(2)) + "]"
    return text


def main():
    arg = sys.argv[1]
    path = sys.argv[2] if len(sys.argv) > 2 else DEFAULT
    all_blocks = blocks(path)
    if arg == "count":
        print(len(all_blocks))
        return
    k = int(arg)
    for number, block in enumerate(all_blocks[:k], start=1):
        print(f"[¶ {number}]")
        print(as_text(block))
        print()


if __name__ == "__main__":
    main()
