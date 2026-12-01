"""Lint every quiz in a course's blocks file for answer give-aways.

Checks: exactly 4 options and exactly 1 correct; the correct option is not the
uniquely longest by more than 3 characters; no '<' or '>' inside a data-why
attribute (it truncates the prefix-audit view); and the correct answer is not
concentrated in one position (a learner can learn "the answer is usually first").

Run: python3 lessons/checks/quiz_lint.py lessons/src/<course>.blocks.html
"""
import html
import re
import sys
from pathlib import Path

path = Path(sys.argv[1])
source = path.read_text()
quizzes = re.findall(r'<div class="quiz" data-quiz>(.*?)</div>', source, re.S)
problems = []
positions = []

for number, quiz in enumerate(quizzes, start=1):
    options = re.findall(r'<button class="opt"([^>]*)>(.*?)</button>', quiz, re.S)
    correct = [i for i, (attrs, _) in enumerate(options) if "data-correct" in attrs]
    if len(options) != 4 or len(correct) != 1:
        problems.append(f"quiz {number}: {len(options)} options, {len(correct)} correct")
        continue
    positions.append(correct[0])
    lengths = [len(html.unescape(re.sub(r"<[^>]+>", "", label))) for _, label in options]
    right = lengths[correct[0]]
    others = sorted(lengths[:correct[0]] + lengths[correct[0] + 1:])
    if right - others[-1] > 3:
        problems.append(f"quiz {number}: correct option is the longest by {right - others[-1]} characters {lengths}")

for match in re.finditer(r'data-why="([^"]*)"', source):
    if "<" in match.group(1) or ">" in match.group(1):
        problems.append(f"unescaped < or > in data-why: {match.group(1)[:50]}")

if quizzes:
    counts = [positions.count(i) for i in range(4)]
    if max(counts) > 0.4 * len(positions):
        problems.append(f"correct answer positions are concentrated: {counts}")
    print(f"{len(quizzes)} quizzes; correct answer at positions 1-4: {counts}")

for problem in problems:
    print("BAD", problem)
print("quizzes clean" if not problems else f"{len(problems)} problem(s)")
sys.exit(1 if problems else 0)
