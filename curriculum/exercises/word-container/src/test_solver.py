import time

from solver import Solver
from word_list import WordList
from words import load_words


def test_finds_simple_containers():
    wl = WordList(["apple", "app", "banana", "nana"])
    assert Solver(wl).find_containers() == ["apple", "banana"]


def test_no_containers():
    wl = WordList(["cat", "dog", "bird"])
    assert Solver(wl).find_containers() == []


# Uncomment when find_containers works.
#
# def test_small_wordlist():
#     wl = WordList(load_words("words_small.txt"))
#     assert len(Solver(wl).find_containers()) == ????
#
#
# def test_huge_wordlist_is_fast_enough():
#     """Correct is not enough here. This one is a deadline.
#
#     The budget is asserted, not waited out: a solution that compares every
#     pair of words takes about 26 seconds on this input, and a test that only
#     checked the answer would sit there looking like a hang rather than
#     telling you what is wrong.
#     """
#     wl = WordList(load_words("words_huge.txt"))
#
#     started = time.perf_counter()
#     found = Solver(wl).find_containers()
#     elapsed = time.perf_counter() - started
#
#     assert len(found) == 26230
#     assert elapsed < 0.5, f"took {elapsed:.2f}s; the budget is 0.5s"
