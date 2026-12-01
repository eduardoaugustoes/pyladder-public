# Word Container

Someone built a word analysis system but left some bugs and unfinished work.
The `WordList` class manages a collection of words and can check substring
relationships. The `Solver` class should find all words that contain other
words from the list as substrings.

For example, given the words `[apple, app, banana, nana]`, the answer is
`[apple, banana]` — apple contains app, and banana contains nana.

## Your tasks

1. **Explore the code.** Figure out how the existing code works.
2. **Run it.** Use the Run button to execute `main.py`.
3. **Run the tests.** Use the dropdown to pick a different target. Some test
   files have commented-out tests; uncomment them.
4. **Fix the bugs.** `WordList` has two. Commented-out tests use `????` as the
   expected value — work out what it should be and make the tests pass.

   Do this *before* step 5, and not because the order is tidy. One of the two
   bugs decides what the right answer even is: leave it in place and every word
   in the list qualifies, so a perfectly good solver returns all 40,000 and you
   will not be able to tell whether your algorithm or your rule was wrong.

5. **Implement the Solver.** Complete `find_containers()` so it returns every
   word containing at least one other word as a substring.

6. **Make it fast.** Uncomment `test_huge_wordlist_is_fast_enough`.

   That test asserts a deadline as well as an answer, so "too slow" arrives as
   a failure with a number on it rather than as a wait. The budget is 0.5
   seconds against 40,000 words.

   Comparing every word against every other is 1.6 billion comparisons, and
   takes about 26 seconds. But look at the words themselves: something about
   them is small, and fixed, and does not grow as the list does. Find it and
   the work stops depending on how many words there are.
