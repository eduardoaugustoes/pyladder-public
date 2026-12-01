"""Gate for every pyrun exercise in lessons/: the model answer must pass every
test, and each plausible wrong answer listed below must fail at least one.

Mirrors assets/pyrun.js: setup lines split on ';', expected is evaluated in the
same namespace, and a pass needs equal value AND identical type.

Run: python3 lessons/checks/pyrun_models.py
"""
import heapq
import time
import html
import re
import sys
from operator import itemgetter
from pathlib import Path

LESSONS = Path(__file__).resolve().parent.parent

# (lesson file, exercise number) -> answers a learner could plausibly write,
# which must NOT pass. Most are the round 1 and round 2 mistakes, moved to the
# new data.
WRONG = {
    ("0002-max-is-a-loop.html", 1): ["max(prices)", "max(prices.values())"],
    ("0002-max-is-a-loop.html", 2): ["max(temps)", "max(temps, key=lambda ct: ct[1])"],
    ("0002-max-is-a-loop.html", 3): ["max(t for city, t in temps)", "max(temps, key=lambda ct: ct[1])",
                                     "max(temps, key=lambda city, t: t)[0]"],
    ("0002-max-is-a-loop.html", 4): ['max(words, key=lambda w: "a")', "max(words, key=len)"],
    ("0003-hand-over-the-function.html", 1): ["max(words)", "max(words, key=lower)"],
    ("0003-hand-over-the-function.html", 2): ["max(nums)", "max(abs(n) for n in nums)"],
    ("0003-hand-over-the-function.html", 3): ["max(stock)", "max(stock, key=-stock.get)"],
    ("0003-hand-over-the-function.html", 4): ["max(people, key=lambda name, age, city: age)",
                                              "max(p[1] for p in people)"],
    ("0003-hand-over-the-function.html", 5): ["max(d.items(), key=lambda i: i[0])", "max(d, key=len)"],
    ("0004-how-python-compares.html", 1): ["max(students, key=lambda s: s[1])",
                                           "max(students, key=lambda s: (s[1], s[2]))"],
    ("0004-how-python-compares.html", 2): ["max(range(len(nums)), key=lambda i: nums[i])",
                                           "max(i for i, n in enumerate(nums))"],
    ("0004-how-python-compares.html", 3): ["max(words, key=len)", "max(words)"],
    ("0004-how-python-compares.html", 4): ["max(tasks, key=lambda t: t[1])[0]",
                                           "max(tasks, key=lambda t: (t[1], -t[2]))"],
    ("0005-the-max-family.html", 1): ["max(prices, key=prices.get)", "min(prices)"],
    ("0005-the-max-family.html", 2): ["max(words, key=len)", "max(len(w) for w in words)"],
    ("0005-the-max-family.html", 3): ["min(times)", "heapq.nlargest(2, times)"],
    ("0005-the-max-family.html", 4): ["min(0, max(volume, 100))", "max(volume, 100)"],
    ("0005-the-max-family.html", 5): ["min(range(len(nums)), key=lambda i: nums[i])",
                                      "min(range(len(nums)), key=lambda i: (nums[i], i))"],
    ("0005-the-max-family.html", 6): ["max(names)", "max(names, key=lambda n: n.lower)"],
}

BLOCK = re.compile(
    r'<div class="pyrun" data-pyrun data-answer=(["\'])(.*?)\1( data-wrong=\'(.*?)\')?>.*?'
    r'<script type="text/plain" data-tests>(.*?)</script>', re.S)


def run(expr, tests):
    """Return per-test pass/fail, like pyrun.js. A SyntaxError fails all."""
    try:
        code = compile(expr.strip(), "<answer>", "eval")
    except SyntaxError:
        return [False] * len(tests)
    results = []
    for setup, expected, limit in tests:
        ns = {"heapq": heapq, "itemgetter": itemgetter}
        exec(setup, ns)
        want = eval(expected, ns)
        try:
            start = time.perf_counter()
            got = eval(code, ns)
            ms = (time.perf_counter() - start) * 1000
            ok = got == want and type(got) is type(want)
            if limit:
                ok = ok and ms <= float(limit)
            results.append(ok)
        except Exception:
            results.append(False)
    return results


failures = 0
seen = set()
for path in sorted(LESSONS.glob("0*.html")):
    for number, match in enumerate(BLOCK.finditer(path.read_text()), start=1):
        answer = html.unescape(match.group(2))
        tests = []
        for line in match.group(5).splitlines():
            if "|||" in line:
                parts = [part.strip() for part in line.split("|||")]
                setup, expected = parts[0], parts[1]
                limit = parts[2] if len(parts) > 2 else ""
                tests.append((re.sub(r";\s*", "\n", setup), expected, limit))
        key = (path.name, number)
        inline = [w.strip() for w in html.unescape(match.group(4)).split("||")] if match.group(4) else None
        if inline is not None:
            WRONG[key] = inline
        seen.add(key)
        if not all(run(answer, tests)):
            failures += 1
            print(f"FAIL model   {path.name} #{number}: {answer}")
        else:
            print(f"ok   model   {path.name} #{number}: {answer}")
        for wrong in WRONG.get(key, []):
            if all(run(wrong, tests)):
                failures += 1
                print(f"FAIL wrong passed  {path.name} #{number}: {wrong}")
            else:
                print(f"ok   rejects         #{number}: {wrong}")

missing = set(WRONG) - seen
for key in sorted(missing):
    failures += 1
    print(f"FAIL no such exercise: {key}")
unguarded = seen - set(WRONG)
for key in sorted(unguarded):
    failures += 1
    print(f"FAIL exercise has no known-wrong answer: {key}")

print("\nall exercises discriminate" if not failures else f"\n{failures} problem(s)")
sys.exit(1 if failures else 0)
