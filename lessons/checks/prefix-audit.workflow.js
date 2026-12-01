export const meta = {
  name: 'prefix-audit',
  description: 'Prefix audit of a course: 5 fresh readers, each sees only blocks 1..K',
  phases: [{ title: 'Audit' }],
}
// args: { round: 7, ranges: [[1, 36], [37, 80], ...], blocks: 'lessons/src/max-course.blocks.html' }
// Recompute the ranges from the h2 positions before every round (blocks move as checks are added).
const ROUND = args.round
const RANGES = args.ranges
const BLOCKS = args.blocks
const pad = n => String(n).padStart(3, '0')
const prompt = ([a, b]) => `You are auditing a programming course for a learner, one block at a time, as a reader who has NOT seen anything below the current block.

Working directory: /Users/example/pyladder. Your range: blocks ${a} to ${b}.

STRICT RULES:
- The ONLY way you may read the course is: python3 lessons/checks/prefix.py K ${BLOCKS}   (prints blocks 1..K as text). Do NOT read any other file in lessons/, assets/, reference/, docs/ or anywhere else. Do not grep the course. Do not run prefix.py with K > ${b}.
- First run prefix.py ${a - 1 > 0 ? a - 1 : 1} ${BLOCKS} once to build a ledger of concepts introduced before your range${a === 1 ? ' (for block 1, start empty)' : ''}. Then for each K from ${a} to ${b}, run prefix.py K ${BLOCKS} and audit ONLY block K against blocks 1..K-1. Never look ahead.
- You may run python3 -c to verify any claim or output that the course makes. Do that for every printed result and error message in your range.

For each block, ask:
1. undefined-use: does it use a concept, word, function, syntax or error name that blocks 1..K-1 did not introduce (and that is not in the course's assumed-knowledge list)?
2. reasoning-gap: does it state a claim without the reason, or does "so/therefore" not follow, or does it contradict an earlier block?
3. factual: is any Python claim or output wrong? (verify by running it)
4. missing-check: The learner asked that every concept gets its own check (a CHECK quiz, or an exercise box) directly after the block that introduces it, not only at the end of a part. If block K introduces a concept the learner must be able to use or recognise, and no check on that concept appears within the next block or two (before the next new concept), report it. Only judge this when you reach the block after; you may run prefix.py K+1 ONLY for this purpose, and only up to ${b}. Also report a check that tests something not yet taught, or whose options differ noticeably in length or give the answer away, or whose feedback is wrong.
5. language: the learner reads English as a second language. Flag sentences over ~25 words, idioms, and one word used with two meanings.
6. exercise: is the task wording unambiguous? Could a correct answer to the stated task fail the listed tests, or could the listed tests accept an answer that does not do what the task says?

Be strict but do not invent problems: every finding must quote the exact words. Do not report style preferences.

Write your report to lessons/checks/audit/round${ROUND}-blocks-${pad(a)}-${pad(b)}.md with this format:
# Prefix audit round ${ROUND}, blocks ${a}–${b}
Method line.
## Findings
| Block | Kind | Finding (quote the exact words) | Suggested fix |
(one row per finding; if none, say "No findings.")
## Concept ledger at block ${b}
| Concept | Block | Checked at block |

Return a short summary: the number of findings by kind, and the 3 most serious findings.`
const results = await parallel(RANGES.map(r => () => agent(prompt(r), { label: `audit:${r[0]}-${r[1]}`, phase: 'Audit' })))
return results
