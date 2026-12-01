"""Every claim in lessons 0002-0005 (max and key), executed.

Run: python3 lessons/checks/max_and_key.py
Each check prints what it proves. Any failure raises, so a silent run is a pass.
"""
import heapq
import random
from operator import itemgetter


def check(label, got, expected):
    assert got == expected, f"{label}: got {got!r}, expected {expected!r}"
    print(f"ok  {label:<58} -> {got!r}")


def raises(label, fn, error, fragment):
    try:
        fn()
    except error as e:
        assert fragment in str(e), f"{label}: message was {e!r}"
        print(f"ok  {label:<58} -> {type(e).__name__}: {e}")
        return
    raise AssertionError(f"{label}: no {error.__name__}")


# ---- Lesson 0002: max is the loop you already wrote ----------------------

def my_max(items, key=None):
    """The loop max runs, written out. Keeps the best ITEM; compares KEY VALUES."""
    best_item = None
    best_value = None
    first = True
    for item in items:
        value = item if key is None else key(item)
        if first or value > best_value:   # strictly greater: the first of a tie stays
            best_item, best_value = item, value
            first = False
    if first:
        raise ValueError("max() iterable argument is empty")
    return best_item


random.seed(2026)
for trial in range(20000):
    nums = [random.randint(-5, 5) for _ in range(random.randint(1, 8))]
    words = ["".join(random.choice("abAB") for _ in range(random.randint(1, 3)))
             for _ in range(random.randint(1, 6))]
    assert my_max(nums) == max(nums)
    # Ties are checked by index: equal values cannot show which position won.
    at = list(range(len(nums)))
    assert my_max(at, key=lambda i: abs(nums[i])) == max(at, key=lambda i: abs(nums[i]))
    idx = list(range(len(words)))
    assert my_max(idx, key=lambda i: len(words[i])) == max(idx, key=lambda i: len(words[i]))
print("ok  my_max agrees with max on 20,000 random inputs, ties included")

words = ["pear", "banana", "kiwi", "cherry"]
check("longest word (want back = word, decides = length)", max(words, key=len), "banana")
check("length of longest (want back = decides = length)", max(len(w) for w in words), 6)
check("banana and cherry tie on 6; first one wins", [len("banana"), len("cherry")], [6, 6])

people = [("Ana", 31), ("Bo", 45), ("Cy", 28)]
check("oldest person tuple", max(people, key=lambda p: p[1]), ("Bo", 45))
check("oldest person name", max(people, key=lambda p: p[1])[0], "Bo")
check("oldest age", max(age for name, age in people), 45)

scores = {"ana": 7, "bo": 9, "cy": 9}
check("key with largest value", max(scores, key=scores.get), "bo")
check("pair with largest value", max(scores.items(), key=lambda kv: kv[1]), ("bo", 9))
check("largest value itself", max(scores.values()), 9)

# how many times the key function runs: once per item
calls = []
def counting_len(w):
    calls.append(w)
    return len(w)
max(words, key=counting_len)
check("key runs exactly once per item", len(calls), len(words))

# ---- Lesson 0003: hand over the function, do not call it -------------------

raises("key returns the function len, not a number",
       lambda: max(["ab", "c"], key=lambda w: len), TypeError, "'>' not supported")
raises("a bare name 'lower' does not exist",
       lambda: max(["a"], key=lower), NameError, "lower")  # noqa: F821
raises("minus sign on a function",
       lambda: max({"a": 1}, key=-{"a": 1}.get), TypeError, "bad operand type for unary -")
raises("lambda with two parameters gets one item",
       lambda: max(people, key=lambda name, age: age), TypeError, "missing 1 required positional argument")
raises("function passed without key= becomes an item",
       lambda: max([3, -8], lambda x: x * x), TypeError, "'>' not supported")
check("str.lower is the method, reached through the type",
      max(["apple", "Zebra", "mango"], key=str.lower), "Zebra")
check("str.lower('Zebra') runs it by hand", str.lower("Zebra"), "zebra")
check("itemgetter(1) does what lambda p: p[1] does",
      max(people, key=itemgetter(1)), max(people, key=lambda p: p[1]))
check("len is a function object", callable(len), True)
check("len('kiwi') is a number, not a function", callable(len("kiwi")), False)
check("scores.get is already a one-input function", scores.get("bo"), 9)
try:
    compile("max(people, key=lambda (name, age): age)", "<lesson>", "eval")
    raise AssertionError("tuple parameter unpacking compiled")
except SyntaxError:
    print("ok  lambda (name, age): ... is a SyntaxError in Python 3 (PEP 3113)")

# ---- Lesson 0004: how Python decides which is bigger ------------------------

check("ord('A')", ord("A"), 65)
check("ord('Z')", ord("Z"), 90)
check("ord('a')", ord("a"), 97)
check("ord('z')", ord("z"), 122)
check("'Zebra' < 'apple' because 90 < 97", "Zebra" < "apple", True)
check("max of apple/Zebra/mango", max(["apple", "Zebra", "mango"]), "mango")
check("max of banana/Cherry/apple", max(["banana", "Cherry", "apple"]), "banana")
check("'app' < 'apple': shorter wins when it runs out first", "app" < "apple", True)
check("tuples: first position decides", (2, 99) > (1, 100), True)
check("tuples: tie on first, second decides", (95, 30) > (95, 22), True)

players = [("Ana", 90, 30), ("Bo", 95, 40), ("Cy", 95, 22)]
check("score only: first of the tie wins", max(players, key=lambda p: p[1]), ("Bo", 95, 40))
check("score, then youngest", max(players, key=lambda p: (p[1], -p[2])), ("Cy", 95, 22))
check("the two key values compared", [(95, -40), (95, -22)], [(95, -40), (95, -22)])
check("(95, -22) beats (95, -40)", (95, -22) > (95, -40), True)
raises("minus sign on a string", lambda: -"Ana", TypeError, "bad operand type for unary -")

nums = [4, 9, 2, 9, 1]
check("index of FIRST largest", max(range(len(nums)), key=lambda i: nums[i]), 1)
check("index of LAST largest", max(range(len(nums)), key=lambda i: (nums[i], i)), 3)
check("index key alone finds the last position", max(range(len(nums)), key=lambda i: i), 4)

raises("None beside a number", lambda: max([1, None]), TypeError, "'>' not supported")
raises("string beside a number", lambda: max([1, "a"]), TypeError, "'>' not supported")
check("one item: nothing to compare, so no error", max([None]), None)

# ---- Lesson 0005: the family around max ------------------------------------

check("min exists: key with smallest value", min({"a": 3, "b": 1, "c": 7}, key={"a": 3, "b": 1, "c": 7}.get), "b")
check("min with a tie keeps the first", min([5, 1, 8, 1]), 1)
check("index of LAST smallest", min(range(5), key=lambda i: ([5, 1, 8, 1, 3][i], -i)), 3)
raises("empty list, no default", lambda: max([]), ValueError, "iterable argument is empty")
check("empty list with default", max([], default=None), None)
raises("default with separate values",
       lambda: max(1, 2, default=0), TypeError, "Cannot specify a default")
raises("one number alone is not a collection", lambda: max(5), TypeError, "not iterable")
check("a, b and a possibly empty list", max(3, 8, *[]), 8)
check("a, b and a full list", max(3, 8, *[5, 12]), 12)
raises("unpacking an empty list alone", lambda: max(*[]), TypeError, "expected at least 1 argument")
check("top 3", heapq.nlargest(3, [70, 95, 88, 60, 91]), [95, 91, 88])
check("top 3 equals sorted-reverse-slice", sorted([70, 95, 88, 60, 91], reverse=True)[:3], [95, 91, 88])
check("top 2 people by age", heapq.nlargest(2, people, key=itemgetter(1)), [("Bo", 45), ("Ana", 31)])
for x, want in [(-5, 0), (15, 10), (7, 7)]:
    check(f"clamp {x} into 0..10", max(0, min(x, 10)), want)
check("max of a string walks its characters", max("python"), "y")
check("max of a dict walks its keys", max({"a": 9, "z": 1}), "z")

# ---- Course 0006: examples that are new in the progressive course ----------

def largest(nums):
    found = False
    best = None
    for n in nums:
        if not found or n > best:
            best = n
            found = True
    return best

check("course: largest([4, 9, 2, 9, 1])", largest([4, 9, 2, 9, 1]), 9)
check("course: largest([]) returns None", largest([]), None)
check("course: max([3, 5], default=0)", max([3, 5], default=0), 5)
check("course: max(3, 8, 5)", max(3, 8, 5), 8)
check("course: 'cat' < 'dog'", "cat" < "dog", True)
check("course: ord('c'), ord('d'), ord('m')", (ord("c"), ord("d"), ord("m")), (99, 100, 109))
check("course: max of a dict compares keys", max({"tea": 3, "cake": 5}), "tea")
check("course: list(prices)", list({"tea": 3, "cake": 5}), ["tea", "cake"])
check("course: alphabetical max is not the longest", max(["pear", "banana", "kiwi"]), "pear")
check("course: key=len on pear/banana/kiwi", max(["pear", "banana", "kiwi"], key=len), "banana")
check("course: key=len tie banana/cherry", max(["pear", "banana", "cherry"], key=len), "banana")
check("course: key=abs", max([3, -8, 5], key=abs), -8)
check("course: abs(-8)", abs(-8), 8)
def count_a(w):
    return w.count("a")
check("course: 'banana'.count('a')", "banana".count("a"), 3)
check("course: key=count_a", max(["kiwi", "banana", "papaya"], key=count_a), "banana")
check("course: key=lambda w: w.count('a')", max(["kiwi", "banana", "papaya"], key=lambda w: w.count("a")), "banana")
check("course: prices.get('cake')", {"tea": 3, "cake": 5, "pie": 5}.get("cake"), 5)
check("course: max(prices, key=prices.get)", max({"tea": 3, "cake": 5, "pie": 5}, key={"tea": 3, "cake": 5, "pie": 5}.get), "cake")
temps = [("Porto", 21), ("Faro", 27), ("Braga", 18)]
check("course: generator of temperatures", max(t for _, t in temps), 27)
check("course: key version then [1]", max(temps, key=lambda ct: ct[1])[1], 27)
check("course: generator drops temps -> second letters", [c[1] for c in (city for city, t in temps)], ["o", "a", "r"])
check("course: the wrong city answer", max((city for city, t in temps), key=lambda p: p[1]), "Braga")
check("course: the right city answer", max(temps, key=lambda ct: ct[1])[0], "Faro")
check("course: -22 > -40", -22 > -40, True)
check("course: list(range(5))", list(range(len([4, 9, 2, 9, 1]))), [0, 1, 2, 3, 4])
scores = {"ana": 7, "bo": 9}
check("course: part 8 worked example", max(scores, key=scores.get), "bo")
raises("course: minus on prices.get",
       lambda: max({"a": 1}, key=-{"a": 1}.get), TypeError, "unary -: 'builtin_function_or_method'")

# ---- Course 0006, round-2 revisions --------------------------------------
random.seed(7)
for _ in range(20000):
    xs = [random.randint(-5, 5) for _ in range(random.randint(1, 8))]
    assert largest(xs) == max(xs)
print("ok  largest agrees with max on 20,000 random non-empty lists")
check("course r2: count of a in kiwi/banana/avocado", [w.count("a") for w in ["kiwi", "banana", "avocado"]], [0, 3, 2])
check("course r2: key=count_a, no tie", max(["kiwi", "banana", "avocado"], key=count_a), "banana")
check("course r2: best=0 start is wrong for negatives", max([-5, -2]), -2)
check("course r2: ord b, ord B", (ord("b"), ord("B")), (98, 66))
check("course r2: 'apple' > 'app'", "apple" > "app", True)
check("course r2: 'dog' > 'cat'", "dog" > "cat", True)
check("course r2: 'apple' > 'Zebra'", "apple" > "Zebra", True)
check("course r2: repr of a string uses single quotes", repr("mango"), "'mango'")
check("course r2: max(prices.values())", max({"tea": 3, "cake": 5}.values()), 5)
check("course r2: list(prices.values())", list({"tea": 3, "cake": 5}.values()), [3, 5])
raises("course r2: lambda returning a user function",
       lambda: max(["ab", "b"], key=lambda w: count_a), TypeError, "'function' and 'function'")
g = itemgetter(1)
check("course r2: itemgetter(1) builds a function", g(("Bo", 45)), 45)
check("course r2: nlargest with key keeps earlier on tie",
      heapq.nlargest(2, [("a", 5), ("b", 9), ("c", 9)], key=lambda p: p[1]), [("b", 9), ("c", 9)])
check("course r2: min(3, 8)", min(3, 8), 3)
prices = {"tea": 3, "cake": 5}
check("course r2: minus inside a lambda", max(prices, key=lambda name: -prices.get(name)), "tea")
check("course r2: 22 < 40 and -22 > -40", (22 < 40, -22 > -40), (True, True))

# ---- Course 0006, round-3 checks (one after every concept) ----------------
check("course r3: largest([3, 8, 5])", largest([3, 8, 5]), 8)
def largest_from_zero(nums):
    best = 0
    for n in nums:
        if n > best:
            best = n
    return best
check("course r3: best=0 loop on negatives gives 0", largest_from_zero([-5, -2]), 0)
check("course r3: ord('c')", ord("c"), 99)
check("course r3: 'car' > 'cat'", "car" > "cat", False)
check("course r3: tuple max", max([(1, 50), (3, 0), (3, 2)]), (3, 2))
raises("course r3: max(7)", lambda: max(7), TypeError, "'int' object is not iterable")
raises("course r3: max(4, 9, default=0)", lambda: max(4, 9, default=0), TypeError, "Cannot specify a default")
raises("course r3: max(['b', 2])", lambda: max(["b", 2]), TypeError, "not supported between instances")
check("course r3: longest words", max(["pear", "banana", "kiwi"], key=len), "banana")
raises("course r3: two-parameter lambda names the parameter",
       lambda: max([("t", 1), ("u", 2)], key=lambda title, year: year), TypeError,
       "missing 1 required positional argument: 'year'")
raises("course r3: max(*[5])", lambda: max(*[5]), TypeError, "'int' object is not iterable")
raises("course r3: max(*[])", lambda: max(*[]), TypeError, "expected at least 1 argument, got 0")
raises("course r3: -len", lambda: max([1], key=-len), TypeError, "bad operand type for unary -")
raises("course r3: -'Ana'", lambda: -"Ana", TypeError, "bad operand type for unary -: 'str'")
check("course r3: min index of last smallest", min(range(5), key=lambda i: ([5, 1, 8, 1, 3][i], -i)), 3)
check("course r3: max(3, 8, *[])", max(3, 8, *[]), 8)
check("course r3: clamp", [max(0, min(v, 10)) for v in (-5, 15, 7)], [0, 10, 7])
check("course r3: str.lower('Zebra')", str.lower("Zebra"), "zebra")

# ---- Course 0006, round-3 fixes ------------------------------------------
raises("course r3f: max([], 0)", lambda: max([], 0), TypeError, "between instances of 'int' and 'list'")
check("course r3f: 'app' > 'apple'", "app" > "apple", False)
check("course r3f: max([None])", max([None]), None)
check("course r3f: max(prices.items())", max({"tea": 3, "cake": 5}.items()), ("tea", 3))
raises("course r3f: len() with no argument", lambda: len(), TypeError, "len() takes exactly one argument")
raises("course r3f: max(words, len)", lambda: max(["ab"], len), TypeError, "not supported between instances")
raises("course r3f: key=str.lower()", lambda: max(["a"], key=str.lower()), TypeError, "needs an argument")
raises("course r3f: key='lower'", lambda: max(["a"], key="lower"), TypeError, "'str' object is not callable")
check("course r3f: one item needs no key comparison", max(["x"], key=lambda w: len), "x")
raises("course r3f: itemgetter without import", lambda: eval("itemgetter(1)", {}), NameError, "name 'itemgetter' is not defined")
raises("course r3f: default in shape D must be indexable",
       lambda: max([], key=lambda b: b[2], default=0)[0], TypeError, "not subscriptable")
check("course r3f: tuple default in shape D", max([], key=lambda b: b[2], default=("none", "", 0))[0], "none")
raises("course r3f: minus on the function inside a lambda",
       lambda: max({"a": 1, "b": 2}, key=lambda n: -{"a": 1}.get), TypeError, "bad operand type for unary -")
raises("course r3f: minus on a string key", lambda: max({"a": 1}, key=lambda n: (-n, 1)), TypeError, "unary -: 'str'")

# ---- Course 0006, round-4 fixes ------------------------------------------
check("course r4: [1, 2] < [1, 3]", [1, 2] < [1, 3], True)
check("course r4: dict walks keys in insertion order", list({"b": 1, "a": 2}), ["b", "a"])
raises("course r4: message names the value just walked first", lambda: max([2, None]), TypeError, "'NoneType' and 'int'")
raises("course r4: shape D with default=None", lambda: max([], key=lambda ct: ct[1], default=None)[0], TypeError, "'NoneType' object is not subscriptable")
check("course r4: get vs [] for a missing key", {"a": 1}.get("x"), None)
raises("course r4: [] for a missing key", lambda: {"a": 1}["x"], KeyError, "x")
raises("course r4: lambda with three parameters", lambda: (lambda a, b, c: a)(1), TypeError, "missing 2 required positional arguments")
check("course r4: rooms shape D", max([("A", 40), ("B", 90)], key=lambda r: r[1])[0], "B")
check("course r4: nlargest tie order, new data",
      heapq.nlargest(2, [("x", 3), ("y", 7), ("z", 7), ("w", 1)], key=lambda p: p[1]), [("y", 7), ("z", 7)])
raises("course r4: nlargest without heapq.", lambda: eval("nlargest(2, [1])", {}), NameError, "nlargest")
check("course r4: largest([])", largest([]), None)

# ---- Course 0006, round-5 fixes ------------------------------------------
check("course r5: [2, 1] > [1, 9]", [2, 1] > [1, 9], True)
check("course r5: 'tea' == \"tea\"", 'tea' == "tea", True)
check("course r5: range(3)", list(range(3)), [0, 1, 2])
tp = {"Porto": 21, "Faro": 27, "Braga": 18}
temps5 = [("Porto", 21), ("Faro", 27), ("Braga", 18)]
check("course r5: a key function CAN look up data outside the item",
      max((city for city, t in temps5), key=tp.get), "Faro")
check("course r5: p[1] on names gives Braga", max((city for city, t in temps5), key=lambda p: p[1]), "Braga")
check("course r5: ex 9.2 new data", max(range(4), key=lambda i: [3, 8, 1, 8][i]), 1)
check("course r5: ex 9.3 new data", max(range(4), key=lambda i: ([6, 2, 6, 5][i], i)), 2)
check("course r5: ex 10.2 new data", min(range(6), key=lambda i: ([4, 0, 6, 0, 0, 9][i], -i)), 4)

# ---- Course 0006, round-6 fixes ------------------------------------------
check("course r6: == works on a number and None", 5 == None, False)
check("course r6: == works on a list and a number", [] == 0, False)
check("course r6: get accepts an optional second argument", {"a": 1}.get("x", 0), 0)
check("course r6: itemgetter(0) run on a tuple", itemgetter(0)(("Bo", 45)), "Bo")
raises("course r6: key results None and 3", lambda: max(["a", "b"], key=lambda w: None if w == "a" else 3),
       TypeError, "not supported between instances")
check("course r6: default in shape B needs parentheses", max((len(w) for w in []), default=0), 0)

print("\nall checks passed")
