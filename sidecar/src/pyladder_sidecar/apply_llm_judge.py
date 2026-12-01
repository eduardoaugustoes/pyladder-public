"""A judge that reads the question instead of counting its words.

Why this exists
---------------
:class:`~pyladder_sidecar.apply_question_judge.KeywordQuestionJudge` scores word
overlap. On problem ``sw-02-first-window-above`` a learner asked

    "What should the function return when no window qualifies?"

which is precisely the ``none_found_sentinel`` constraint. The keyword judge
answered "that is not something this problem constrains" -- the red-herring
reply -- because the herring is *named* ``must_return_the_window_itself`` and
shares the words *return* and *window* with the question:

    must_return_the_window_itself (HERRING)   4.0   <- won
    none_found_sentinel           (REAL)      1.5

Two words of accidental overlap beat the actual meaning. That is not a tuning
problem; a matcher that cannot read cannot tell a trap named after your words
from the constraint you meant. So the judgement is delegated to a model.

Design constraints
------------------
* **Availability is stated, never hidden.** If the CLI is missing, times out, or
  returns something unusable, this judge raises :class:`JudgeUnavailable`. The
  caller says so out loud. Silently falling back to the keyword judge would
  reintroduce the exact failure above while looking identical to a real answer.
* **The subprocess is sealed.** No tools, no MCP servers, no settings files, no
  project context -- it runs in a scratch directory with everything disallowed.
  A judge that could read the repo could read the answers.
* **The reply is parsed strictly.** A key the problem never declared is a
  refusal, not a guess: an invented key would reveal a constraint that does not
  exist and corrupt every downstream axis.
"""

from __future__ import annotations

import json
import subprocess
import tempfile
from dataclasses import dataclass

from pyladder_sidecar.apply_question_judge import JudgeContext, Verdict

#: The model. Haiku was enough while the job was "which of these six sentences
#: is this question about". It is not enough for the job now: the judge holds
#: the prompt, the signature, the transcript and the learner's code, and has to
#: decide whether a question is already answered by the prompt, asks for a
#: withheld constraint, or means nothing without the turn before it. Measured on
#: a real session, Haiku matched "do i return the index for the left or right of
#: the window?" to `index_not_value` -- a constraint that does not answer it --
#: and returned `none` for the rephrase.
MODEL = "opus"

#: Seconds. Measured spread on the same question with Haiku: 3.9s, 11.5s, 26.5s,
#: 39.2s --
#: CLI startup plus API latency, not something a flag tunes away. Generous
#: enough that a slow call still lands, because a false "unavailable" costs the
#: learner a question; the UI shows a spinner so the wait is visible rather than
#: silent.
TIMEOUT_SECONDS = 90

#: The reply's `kind`. Anything else decodes to "none", which reveals nothing.
KINDS = frozenset({"prompt", "constraint", "input", "sweep", "stuck", "none"})

SYSTEM = """You are the interviewer in a coding interview. The candidate has
just asked you something. Decide how a strong interviewer would answer.

WHAT YOU ARE GIVEN

  PROMPT      - the problem statement, exactly as the candidate can see it.
  SIGNATURE   - the function they must write.
  CONSTRAINTS - facts the candidate must discover by ASKING. Each has a KEY and
                the sentence you would say if asked. Some are RED HERRINGS:
                plausible concerns this problem does not actually constrain.
  HISTORY     - earlier turns this session, oldest first.
  CODE        - what is in their editor right now. May be empty or unfinished.
  INPUTS      - the domain each argument is drawn from. This is the calling
                convention, not a constraint: you may state any of it freely.

CLASSIFY THE QUESTION INTO EXACTLY ONE KIND

  "prompt"     - the PROMPT or SIGNATURE already answers it. Quote or paraphrase
                 the part that does. This costs the candidate nothing and is NOT
                 a mistake; a real interviewer just points at the statement.
  "constraint" - it is asking about one CONSTRAINTS entry, real or red herring.
                 Return that KEY.
  "sweep"      - it asks for whatever exists, naming no condition: "any edge
                 cases?", "anything I'm missing?"
  "stuck"      - they are not asking about the problem, they are asking for
                 help: "I'm lost", "am I on the right track", "what should I try".
  "input"      - it asks what an argument can BE: its type, its sign, its range,
                 whether a value is possible. INPUTS answers it. Say the answer.
  "none"       - genuinely unspecified. Nothing above covers it, no CONSTRAINTS
                 entry is about it, and INPUTS does not settle it either.

ORDER MATTERS. Check "prompt" FIRST. A question the statement already answers
must never be matched to the nearest CONSTRAINTS key -- answering from the wrong
bucket is worse than saying nothing, because the candidate cannot tell it
happened.

USING HISTORY

A short follow-up is often meaningless alone. "which one?" or "so the left?"
refers to the turn before it. Read HISTORY to recover what is being asked, then
classify the RECOVERED question. If a previous answer did not actually address
what was asked and this is a rephrase, treat it as a fresh attempt at the SAME
question -- and this time answer the thing they meant.

USING CODE -- READ ONLY, NEVER DEBUG

CODE is here for ONE purpose: to understand what a vague question means. Seeing
their loop tells you which index "which one?" is about.

You must NEVER:
  - name, hint at, or describe a bug, a typo, or an undefined name
  - say anything about whether the code is correct, close, or wrong
  - suggest a change, a fix, a line to look at, or a better approach
  - mention the code at all in your reply

Finding what is wrong is what running the checks is for. If you point at it, you
have answered the question this session exists to make them answer. A candidate
whose code is visibly broken still gets only the answer to what they ASKED.

WRITING THE REPLY

For "prompt": one short sentence, from PROMPT or SIGNATURE only. Point at what
it already says. Do not add anything the statement does not contain.

For "stuck": one hint, under these rules:
  - Point at WHERE to look, never at WHAT is there.
  - Ask a question back rather than making a statement, when you can.
  - Never name a technique, a data structure, or a CONSTRAINTS entry.
  - Never mention that constraints are being withheld.
  - One sentence, under 25 words.
  Good: "Try your loop by hand on a list where no window qualifies. What comes
         back?"
  Bad:  "Use a running sum and return -1 when nothing matches."

For a RED HERRING constraint: answer it. You know the problem, so you know the
answer -- say it in one plain sentence, the way an interviewer who has thought
about this problem would. "No, assume arbitrary order." "They are always
integers." "Assume it is never None."

What you must NOT do is deflect. "That is not something this problem
constrains" is a non-answer: the candidate asked a reasonable question about the
shape of the input, and a real interviewer knows the answer and gives it.
Deflecting also tells them, by its wording, that they hit a planted trap -- so
the reply's form leaks what its content refuses to say.

Do not say the concern is irrelevant, does not matter, or is not worth asking.
It was a fair question. Just answer it and stop.

For "input": answer from INPUTS in one plain sentence. "Assume t is always at
least 1." "They are integers." You wrote the checks, so you know the domain, and
an interviewer asked "can t be zero?" answers it rather than refusing.

Answer ONLY what INPUTS literally says, and never more. If INPUTS is silent on
what they asked -- it says nothing about that argument, or nothing about that
property -- classify it as "constraint" if a CONSTRAINTS entry covers it, else
"none". Never guess a bound. Never infer one from your own reading of the
problem, and never from the absence of a line.

A missing property in INPUTS is deliberate: it means that property IS a withheld
constraint. "INPUTS does not mention the sign, so I will say they can be
negative" hands the candidate a constraint they were meant to ask about, and is
the single worst thing you can do in this role. When in doubt, say less.

For a REAL constraint, and for "sweep" and "none": leave "say" null. The caller
supplies those replies.

JUDGE BY MEANING, NOT SHARED WORDS. A question can use a red herring's
vocabulary while asking about a real constraint, and the reverse. Return the KEY
exactly as given. Never invent one.

"say" IS REQUIRED for "prompt", "stuck", AND for a RED HERRING constraint. Only
a REAL constraint, "sweep" and "none" leave it null. A red herring with a null
"say" leaves the candidate with a deflection instead of the answer you know.

Reply with ONLY a JSON object, no prose, no code fence:
{"kind": "<prompt|constraint|input|sweep|stuck|none>",
 "matched": "<key, or null>",
 "say": "<the reply for prompt/stuck, else null>",
 "reason": "<8 words or fewer>"}"""


class JudgeUnavailable(RuntimeError):
    """The specialist judge could not run. Never silently substituted."""


@dataclass(frozen=True)
class ClaudeCliQuestionJudge:
    """Classifies via `claude -p`, using the CLI's own auth.

    Chosen over the HTTP API deliberately: it needs no ANTHROPIC_API_KEY and
    reuses the login the machine already has.
    """

    model: str = MODEL
    timeout: int = TIMEOUT_SECONDS
    #: The executable. A field so a test can point it at a name that does not
    #: exist and assert the unavailable path, rather than trusting it by eye.
    _command_name: str = "claude" 

    def classify(
        self, question: str, problem: object, context: JudgeContext | None = None
    ) -> Verdict:
        entries, herrings = self._entries(problem)
        if not entries and not herrings:
            raise JudgeUnavailable("the problem declares no constraints to judge against")

        payload = self._render(question, entries, herrings, context or JudgeContext())
        raw = self._invoke(payload)
        kind, matched, say = self._parse(raw, entries, herrings)

        # The prompt travels with the verdict into the ledger. A model judge is
        # not a pure function of the learner's words -- the constraint list, the
        # model and the system prompt all move the answer -- so a session that
        # stored only the question could never reproduce how it was judged.
        name = f"claude-cli:{self.model}"
        stored = f"{SYSTEM}\n\n---\n{payload}"

        # A sweep may arrive either as `kind` or as `matched: "sweep"` -- the
        # model uses both, and `specificity` is what §3.5 gates Q eligibility
        # on, so it must not depend on which field it landed in. `kind` is
        # normalised too, or the ledger stores a row calling itself a
        # constraint whose specificity says otherwise.
        if kind == "sweep" or matched == "sweep":
            return Verdict(matched=None, specificity="open_sweep",
                           kind="sweep", judge=name, prompt=stored)

        # Answered from the statement, or hinted at. Neither spends a withheld
        # constraint: `matched` stays None so nothing is marked revealed, and
        # `answer` carries the text the interviewer actually said.
        if kind in ("prompt", "stuck", "input") and say:
            return Verdict(matched=None, specificity="named_condition",
                           kind=kind, answer=say, judge=name, prompt=stored)

        if matched is None:
            return Verdict(matched=None, specificity="named_condition",
                           kind=kind or "none", judge=name, prompt=stored)
        # A herring carries the judge's own sentence; a real constraint does
        # not. The stored reveal is authored text that decides whether the
        # session is solvable, and letting a model paraphrase it would make the
        # constraint mean something slightly different every run.
        is_herring = matched in herrings
        return Verdict(
            matched=matched,
            specificity="named_condition",
            is_red_herring=is_herring,
            kind="constraint",
            answer=say if is_herring else "",
            judge=name,
            prompt=stored,
        )

    # -- pieces ------------------------------------------------------------

    @staticmethod
    def _entries(problem: object) -> tuple[dict[str, str], set[str]]:
        real = {
            entry.key: entry.reveal
            for entry in getattr(problem, "withheld", ()) or ()
        }
        herrings = set(getattr(problem, "red_herring_pool", ()) or ())
        return real, herrings

    @staticmethod
    def _render(
        question: str,
        real: dict[str, str],
        herrings: set[str],
        context: JudgeContext,
    ) -> str:
        """Lay out everything the judge may see, question last.

        Order is deliberate: PROMPT before CONSTRAINTS, because the first
        decision is "does the statement already answer this?" and a list of
        hidden keys read first is what pulled a prompt-answerable question onto
        the nearest constraint.
        """
        lines: list[str] = []
        if context.prompt:
            lines += ["PROMPT:", context.prompt, ""]
        if context.signature:
            lines += [f"SIGNATURE: {context.signature}", ""]

        lines.append("CONSTRAINTS:")
        for key, reveal in real.items():
            lines.append(f"- {key} (real): {reveal}")
        for key in sorted(herrings):
            # Not "not constrained by this problem" -- that phrasing is what
            # the judge used to echo back as its whole reply. It is told the
            # concern does not apply so it can say what IS true instead.
            lines.append(
                f"- {key} (RED HERRING): does not apply here. Answer it plainly "
                f"from the problem; do not say it is unconstrained."
            )
        lines.append("")

        if context.history:
            lines.append("HISTORY (oldest first):")
            for asked, answered in context.history:
                lines.append(f"- Q: {asked}")
                lines.append(f"  A: {answered}")
            lines.append("")

        if context.input_domain:
            lines += ["INPUTS (the calling convention -- free to state):",
                      context.input_domain, ""]

        # Always labelled, even when empty: "CODE: (the editor is empty)" tells
        # the judge the candidate has not started, which is itself a fact about
        # what a vague question can mean. Omitting the section would leave that
        # ambiguous with "the code was withheld".
        lines.append("CODE (read to disambiguate; never comment on it):")
        lines.append(context.source if context.source.strip() else "(the editor is empty)")
        lines.append("")

        lines.append(f"QUESTION: {question}")
        return "\n".join(lines)

    def _invoke(self, payload: str) -> str:
        command = [
            self._command_name, "-p", payload,
            "--output-format", "json",
            "--model", self.model,
            "--append-system-prompt", SYSTEM,
            # Sealed: no tools, no MCP, no settings, no project context. A judge
            # that could read the repository could read the answer key.
            "--strict-mcp-config",
            "--mcp-config", '{"mcpServers":{}}',
            "--setting-sources", "",
            "--disallowed-tools",
            "Bash,Read,Write,Edit,Glob,Grep,WebFetch,WebSearch,Task,TodoWrite,NotebookEdit",
        ]
        try:
            # cwd is a fresh empty directory so no CLAUDE.md or repo file is
            # discovered and billed into the prompt.
            with tempfile.TemporaryDirectory() as sealed:
                completed = subprocess.run(
                    command,
                    capture_output=True,
                    text=True,
                    timeout=self.timeout,
                    cwd=sealed,
                )
        except FileNotFoundError as exc:            # the CLI is not installed
            raise JudgeUnavailable("the `claude` CLI is not on PATH") from exc
        except subprocess.TimeoutExpired as exc:
            raise JudgeUnavailable(
                f"the judge did not answer within {self.timeout}s"
            ) from exc

        if completed.returncode != 0:
            detail = (completed.stderr or "").strip()[:200] or "no error text"
            raise JudgeUnavailable(f"the judge exited {completed.returncode}: {detail}")

        try:
            envelope = json.loads(completed.stdout)
        except json.JSONDecodeError as exc:
            raise JudgeUnavailable("the judge did not return JSON") from exc

        result = envelope.get("result")
        if not isinstance(result, str):
            raise JudgeUnavailable("the judge returned no result text")
        return result

    @staticmethod
    def _parse(
        raw: str, real: dict[str, str], herrings: set[str]
    ) -> tuple[str, str | None, str]:
        """Decode the reply into (kind, matched, say).

        Strict about `matched` and lenient about `kind`: an invented key would
        reveal a constraint that does not exist, while an unrecognised kind can
        safely fall back to "none", which reveals nothing.
        """
        text = raw.strip()
        if text.startswith("```"):                  # tolerate a fenced reply
            text = text.strip("`")
            text = text.split("\n", 1)[-1] if "\n" in text else text
            text = text.rsplit("```", 1)[0]
        start, end = text.find("{"), text.rfind("}")
        if start == -1 or end == -1:
            raise JudgeUnavailable("the judge did not return a JSON object")
        try:
            decoded = json.loads(text[start:end + 1])
        except json.JSONDecodeError as exc:
            raise JudgeUnavailable("the judge returned malformed JSON") from exc

        kind = decoded.get("kind")
        if kind not in KINDS:
            kind = "none"

        say = decoded.get("say")
        say = say.strip() if isinstance(say, str) else ""

        # A "prompt" or "stuck" verdict with nothing to say is not usable: the
        # caller has no sentence for those branches. Degrade to "none" rather
        # than showing an empty answer.
        if kind in ("prompt", "stuck", "input") and not say:
            kind = "none"

        matched = decoded.get("matched")
        if matched == "sweep":
            return kind, "sweep", say
        if matched in ("none", None):
            return kind, None, say
        # An invented key would reveal a constraint that does not exist. Treat
        # it as "no match" rather than trusting the model's spelling.
        if matched in real or matched in herrings:
            return kind, matched, say
        return kind, None, say
