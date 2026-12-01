# max course — concept plan

Written before the prose. Each concept may use only concepts above it. The prefix audit
(`lessons/checks/prefix.py`) checks the prose against this order, one paragraph at a time.

Assumed already known (stated in the course's first paragraph, so the audit can hold the course
to it): a Python list, a dict, a tuple, indexing `t[0]`, a `for` loop, `if`, a variable, a
function defined with `def` and called with `f(x)`, `return`, the numbers comparison `>` on
integers, `len`, `None`, and unpacking in a loop: `for k, v in d.items()`. Evidence: he wrote `largest_by_value` by hand using all of these.

| # | Concept | Needs |
|---|---|---|
| 1 | The problem: find the largest of several values | — |
| 2 | The walk-and-keep loop: look at each value once, keep the best so far | 1 |
| 3 | Ties: with strict `>`, the first of equal values stays | 2 |
| 4 | Starting the loop: the "seen nothing yet" state; an empty list has no answer | 2 |
| 5 | `max(list)` is that loop, built in; same tie rule | 2, 3 |
| 6 | `max([])` raises `ValueError`; `default=` gives an answer instead | 4, 5 |
| 7 | `max(a, b)` — separate values instead of one list; no `default` there | 5, 6 |
| 8 | `>` on strings: letter by letter, by code point (`ord`); uppercase before lowercase | 5 |
| 9 | `>` on tuples: position by position; later position only on a tie | 5, 8 |
| 10 | Values `>` cannot compare: `None`, mixed types → `TypeError`; one item → no comparison | 5 |
| 11 | Looping over a dict gives its keys; so `max(d)` compares keys. `d.items()` gives `(key, value)` tuples | 5, 8, 9 |
| 12 | The new need: the thing you want back is not the thing that decides (longest word) | 5, 8 |
| 13 | A function is a value: `len` versus `len(w)`; brackets mean "run it now" | 12 |
| 14 | `key=`: `max` runs `key(item)` once per item, compares the results, returns the item | 2, 13 |
| 15 | Built-in keys by name: `len`, `abs` | 14 |
| 16 | `lambda`: writing a one-input function inside the call | 13, 14 |
| 17 | Tuple items: the key gets the whole tuple; index inside; two parameters fail | 9, 16 |
| 18 | Taking a part of the winner: `max(...)[0]` | 14, 17 |
| 19 | A method through its type: `str.lower`; case-blind comparison | 8, 13, 16 |
| 20 | A method of one object: `d.get`; `max(d, key=d.get)` | 11, 13, 16 |
| 20b | `itemgetter(1)`: brackets that *build* a key function | 13, 17 |
| 21 | Generator expression: build the values that decide AND come back | 5, 13 |
| 22 | A generator drops everything it does not yield (the city example) | 21, 17 |
| 23 | Brackets: a generator beside `key=`/`default=` needs its own brackets | 6, 21 |
| 24 | The two questions (want back / decides) and the four shapes, as a summary of 5, 14, 18, 21 | 5, 14, 18, 21 |
| 25 | Tuple keys: main rule first, tie-breaker second | 9, 17 |
| 26 | A minus sign reverses one numeric position; not strings, not functions | 25 |
| 27 | Index as tie-breaker: the last of a tie; index alone is wrong | 3, 25 |
| 28 | `min`: the same loop with `<`; same key, default, tie rule | 2, 3, 14 |
| 29 | Last smallest: `(value, -i)` with `min` | 26, 27, 28 |
| 30 | `*` unpacks a list into separate values: `max(a, b, *extras)` | 7 |
| 31 | Top n: `heapq.nlargest`/`nsmallest`; returns a list; same key | 14, 28 |
| 32 | Clamp: `max(lo, min(x, hi))` | 7, 28 |
| 33 | Reading error messages: each error maps to one broken concept above | 6, 7, 10, 13, 16, 17, 23, 26 |

Deliberately left out: NaN, `sorted`.
