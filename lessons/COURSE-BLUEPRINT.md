# Course blueprint: how the max course was built

This is the method behind `lessons/0006-max-course.html`. Use it for any new progressive
course. It has three parts: what the reader gets, the pipeline that produces it, and a kickoff
prompt that starts the pipeline.

## 1. What the reader gets

- **One connected story, not a pile of boxes.** Each paragraph follows from the one before
  it, with linking words like "so", "because" and "this means". Each claim comes with its
  reason. A part states its topic in its first sentence.
- **Nothing is used before it is taught.** The course lists what you must already know at the
  top. Everything else is introduced before its first use.
- **A check right after each idea.** This is a quiz or an exercise box, placed directly after
  the paragraph that introduces the idea, not at the end of the part.
- **Every claim is true, and checked by running it.** Every printed output and error message
  comes from real execution.
- **Plain English for a second-language reader.** Sentences are short, there are no idioms,
  and each word keeps one meaning ("key", "item" and "position" were the traps in max).
- **Each part ends with a one-paragraph summary.**

## 2. The pipeline

| Step | What | Artifact | Why |
|---|---|---|---|
| 1 | **Concept plan before any prose.** Number every concept and list what each one needs. Write the assumed-knowledge list, with evidence that he knows it. | `lessons/src/<topic>-course-plan.md` | The order is decided once. The prose cannot drift from it. |
| 2 | **Write the course as blocks.** One paragraph, quiz or exercise per block, separated by `<!-- ¶ -->`. | `lessons/src/<topic>-course.blocks.html` | The audit reads blocks. The page is built from the same file, so the two cannot differ. |
| 3 | **A check after each concept.** Quizzes have 4 options of about equal length, exactly one correct, and feedback on every option. Exercises have a model answer and at least one known-wrong answer (`data-wrong='a \|\| b'`). | inside the blocks | Retrieval right away builds memory. Wrong answers prove that the check can tell right from wrong. |
| 4 | **The claims script.** Every output and error message in the text is run and compared. | `lessons/checks/<topic>.py` (max: `max_and_key.py`) | "Verify by running", not "verify by re-reading". |
| 5 | **The exercise gate.** Each model answer must pass all tests. Each known-wrong answer must fail at least one test. | `lessons/checks/pyrun_models.py` | This caught exercises that accepted wrong answers several times. |
| 6 | **Build the page.** | `lessons/src/build_course.py` | It wraps the blocks with a title, contents list, sources and scripts. |
| 7 | **The prefix audit.** 5 fresh agents in parallel, each on one range of blocks. Each may only run `prefix.py K`, which prints blocks 1..K. They audit block K against blocks 1..K−1, never looking ahead, and run every claim. | `lessons/checks/prefix.py`, `lessons/checks/prefix-audit.workflow.js` | Your rule: "you never see the bottom". The author has read the bottom, so the author cannot do this audit. |
| 8 | **Fix everything, rebuild, and run steps 4–7 again.** | `lessons/checks/audit/roundN-*.md` | Each round, fresh readers find what the last fix broke. |
| 9 | **Stop rule.** Stop when a round finds **no factual error and no concept used before it is taught**. Fix that round's findings, then stop. | — | max: 120 → 71 → 50 → 45 → 31 → 27. Round 5 still found 2 false claims, so round 6 ran. |
| 10 | **Browser check.** In headless Chrome, click every quiz and take a screenshot. | — | This shows the page works in a browser, not only in the source. |
| 11 | **Write-up.** Record the decisions in order, the claims that were overturned, the evidence, and what is open. | `docs/workspace/<date>-<topic>-course.md` | Your CLAUDE.md rule. |

The six audit kinds every reader uses, quoting the exact words each time:
1. **undefined-use**: something used before it is taught.
2. **reasoning-gap**: a claim without its reason, a "so" that does not follow, or a contradiction.
3. **factual**: a wrong claim. The reader runs it to check.
4. **missing-check**: an idea with no check within the next block or two, or a check that
   gives its answer away.
5. **language**: a sentence over about 25 words, an idiom, or one word with two meanings.
6. **exercise**: unclear wording, or tests that accept an answer that does not do the task.

### Failure modes the max course hit (watch for them again)

- **The author's own false claims survive until a fresh reader catches them.** In round 5 the
  course said "no key function can use data outside the item". That is false: `key=d.get`
  does it.
- **A rule stated too broadly contradicts an earlier example.** "Each item must contain what
  decides" was false for `max(d, key=d.get)`.
- **Tools can blind the auditors.** A `>` inside a quiz attribute cut off the text in
  `prefix.py`. Escape `<` and `>` as `&lt;` and `&gt;` inside attributes.
- **A check can repeat the example right above it,** so the reader copies instead of
  recalls. Use new data in every check.
- **Tie tests can be ordered by accident,** so a wrong tie-breaker still passes. Order them
  against the wrong rule.
- **Fixing one round's findings creates new findings** (new checks bring new wording). That
  is why the audit repeats.

### Failure modes the complexity course added

- **The correct answer sat in the same position.** Both courses had it: the complexity
  course put it first in every quiz, the max course leaned hard on one position. Run
  `python3 lessons/checks/quiz_lint.py <blocks>` after every edit. It also flags a correct
  option that is the longest by more than 3 characters, and `<` or `>` inside `data-why`.
- **A definition that is true for the textbook case and false for the course's own example.**
  "The innermost line runs most often" broke on `related_pairs`, where the deepest line sits
  under an `if`. Test each definition against every later example that uses it.
- **A rule taught once, then broken silently.** The worst-case rule of Part 1 is broken by
  dict lookups (O(1) only in the usual case). Name the exception where it first appears.
- **An exercise answered in the block above it.** Exercises 1.1 and 1.2 first asked for the
  count the text had just printed. Change the numbers or the code.
- **Headless Chrome freezes the clock.** With `--virtual-time-budget`, `performance.now`
  barely moves, so timed exercises read 0 ms. Check timed tests with real Pyodide in Node.
- **Exact type in exercise tests.** The runner compares value *and* type, so `n * (n - 1) / 2`
  (a float) fails. Say "use `//`" in the task when a division appears.
- **Name each audit round by course** (`round: "complexity-2"`), so reports from two courses
  do not overwrite each other in `lessons/checks/audit/`.

## 3. The kickoff prompt

Copy this, fill in the `<…>` parts, and send it to start a new course.

```
Build a progressive course on <TOPIC>, using the method in lessons/COURSE-BLUEPRINT.md, exactly
as the max course (lessons/0006-max-course.html) was built.

Why I need it: <the real situation, e.g. "I could not work out the actual time complexity
of code I had written">.

What I already know: <or "find it from my learning records and recent PyLadder sessions, and
show me the assumed-knowledge list before writing prose">.

Scope: <what is in>. Leave out: <what is out>.

Rules (non-negotiable):
1. Concept plan first, with dependencies. Show it to me before writing prose.
2. One connected narrative, with reasons next to claims. Plain English, short sentences, no
   idioms, one meaning per word.
3. A check right after every concept: a quiz (4 options of equal length, feedback on each) or
   an exercise (a model answer plus known-wrong answers). Use new data, never the example
   just above it.
4. Every claim is verified by execution, in a claims script.
5. Prefix audit by 5 fresh agents per round, reading only prefix.py K. Iterate until a round
   finds no factual error and no concept used before it is taught.
6. Finish with: the exercise gate passing, a headless browser check, and a write-up in
   docs/workspace.
```

### Adapting step 4 to topics without printed outputs (for example time complexity)

The max claims were outputs, such as `max([]) → ValueError`. Time-complexity claims are about
growth: "this loop is O(n²)". These need a different kind of check:
- **Count operations instead of timing them.** Instrument the code with a step counter. Run it
  for n = 10, 100 and 1000. Check that the counts grow at the claimed rate, for example ×100
  per ×10 for O(n²).
- **Time only the claims about Python's built-in operations,** such as `x in list` versus
  `x in set`. Use `timeit` over a range of n, and report the trend, not a single number.
- **Exercises ask "what is the complexity of this code?"** as a quiz, or "make it O(n)" as code.
  A test with a large input gives a time limit that rejects the slow version. This is the same
  idea as known-wrong answers that must fail.
