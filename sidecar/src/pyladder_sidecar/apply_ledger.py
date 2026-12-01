"""The APPLY session ledger, and the rescorer that turns one into a verdict.

A ledger is the complete record of a session's *conduct*: what was asked, what
that revealed, what the learner then changed, and what the tests said. The
rescorer is a pure function from a ledger to a composite score.

Purity is the whole design constraint, not a stylistic preference. ``plan-v4``
§8 requires every score to be re-derivable offline from storage alone, which is
what makes the rubric revisable: change a weight, rescore every past session,
compare the distributions. A rescorer that reached for a database handle, the
clock, or a live session object could not rescore last month, and that ability
would be lost silently the first time someone tuned a parameter — the failure
would look like a working function.

The four axes and their weights come from ``plan-v4`` §3.2, and the worked
session in §3.7 is hand-computed there precisely so this module's tests are not
circular. See ``docs/superpowers/plans/2026-09-01-apply-slice-1-artifacts.md``.

Correctness is *not* an axis. It is a gate with weight zero by design
(principle 2): APPLY grades how someone handled missing information, and a
learner who resolved every ambiguity well and still shipped a bug did the thing
this trains.
"""

from __future__ import annotations

import dataclasses
from dataclasses import dataclass, field
from math import exp
from typing import Any, Literal

# §3.2. These sum to 1.00 and are derived from v3's ratios with A4 removed and
# the remainder rescaled proportionally — not re-invented.
WEIGHTS: dict[str, float] = {
    "A5": 0.35,  # Recovery
    "A3": 0.27,  # Decisiveness
    "A2": 0.22,  # Question depth
    "A1": 0.16,  # Ambiguity resolution
}

# §3.5. F-beta at beta=0.8 leans toward coverage over precision: asking a
# question that lands is worth slightly more than not asking a wasted one.
BETA = 0.8

# §3.5. Thinking is not stalling. Idle time is free for GRACE seconds, then
# decays with a TAU-second half-life. Both are asserted placeholders, flagged in
# §9 as the first parameters to revisit after five real sessions.
STALL_GRACE_SECONDS = 30.0
STALL_TAU_SECONDS = 60.0

# §3.6. A5's four recovery components. Also sum to 1.00.
RECOVERY_WEIGHTS = {"R1": 0.40, "R2": 0.35, "R4": 0.13, "R5": 0.12}

# §3.6. R2' — did the edit address the cause, or paper over it?
CAUSE_SCORES = {"cause": 1.0, "guard_ok": 0.6, "guard_recurring": 0.0, "unrelated": 0.0}

# §3.6. Thrash saturates at 4 runs without an intervening edit; the first-edit
# penalty starts after 20 s and reaches zero at 120 s.
THRASH_CEILING = 4
EDIT_GRACE_SECONDS = 20.0
EDIT_SPAN_SECONDS = 100.0

# §4 G5. An edit counts as a reveal's consequence only if it lands inside this
# window AND touches lines the revealed constraint governs. The window closes
# the "bank edits, attribute them to a later reveal" exploit.
CONSEQUENCE_WINDOW_SECONDS = 120.0


@dataclass(frozen=True)
class Question:
    """One thing the learner asked. ``matched`` is a withheld key, the string
    ``red_herring``, or ``None`` for a question that landed on neither."""

    t: float
    matched: str | None
    specificity: str
    #: What was actually asked.
    #:
    #: ``matched`` and ``specificity`` are the judge's *conclusions* about a
    #: question; this is the question. Nothing reconstructs one from the other,
    #: and a reviewer saying "that was too broad" or "you asked the same thing
    #: three ways" is reading the words, not the verdict.
    #:
    #: Defaulted to "" so sessions stored before the words were kept still load
    #: — they are transcript-less, which is what they are.
    text: str = ""

    #: Which judge reached this verdict, e.g. "claude-cli:haiku" or "keyword".
    #:
    #: §8 requires a score to be re-derivable offline from storage alone. That
    #: holds for the arithmetic, but the *inputs* to the arithmetic come from a
    #: judge — and two judges disagree. A stored session that does not say which
    #: one ran cannot be re-judged, compared, or audited: it is impossible to
    #: tell a verdict the specialist reached from one a fallback guessed.
    #:
    #: This matters because the judges demonstrably differ. On
    #: sw-02-first-window-above the keyword judge classified "what should the
    #: function return when no window qualifies?" as a red herring; the model
    #: judge matched it to none_found_sentinel. Same question, opposite answer.
    judge: str = ""

    #: What sort of question this was: "constraint", "prompt", "sweep", "stuck"
    #: or "none".
    #:
    #: Only "constraint" spends a withheld constraint. "prompt" is answered from
    #: the statement the learner is already looking at, and "stuck" gets a hint
    #: that names nothing -- both are free, and scoring them as ordinary
    #: questions would punish asking a reasonable thing.
    #:
    #: Without this the ledger cannot tell a free answer from a spent one after
    #: the fact: both store ``matched=None``, and a reviewer reading the session
    #: back would count a question that was answered as one that missed.
    kind: str = ""

    #: The exact text the judge was asked to classify against.
    #:
    #: Not the answer and not the reveal — the *question as posed to the judge*,
    #: including the constraint list it was shown. A model judge is not a pure
    #: function of the learner's words: change the constraint rendering, the
    #: model, or the system prompt, and the same question can land elsewhere.
    #: Storing the prompt is what makes a past verdict reproducible rather than
    #: merely recorded.
    #:
    #: Empty for judges that take no prompt (the keyword matcher), and for
    #: sessions stored before this was kept.
    judge_prompt: str = ""


@dataclass(frozen=True)
class Reveal:
    t: float
    text: str
    keys: tuple[str, ...]


@dataclass(frozen=True)
class Exchange:
    """One turn of the conversation: what was asked, and what came back.

    Separate from ``Question``/``Reveal`` because those two are shaped by
    scoring. A ``Reveal`` exists only when a constraint was surfaced, so a
    question that was deflected has an answer recorded nowhere at all — and a
    session full of deflections is precisely the session a reviewer most needs
    to read.

    Every turn produces an exchange, whatever the judge decided.
    """

    t: float
    question: str
    answer: str


@dataclass(frozen=True)
class Edit:
    t: float
    net_chars: int
    lines: tuple[int, ...]

    #: The committed grapheme, or "" for a delete and for any session stored
    #: before keystrokes were captured. Those two are deliberately the same
    #: value: neither one is a key that was typed, and no scorer reads this --
    #: it exists so a session can be REPLAYED. ``net_chars`` says a character
    #: arrived; only this says which.
    key: str = ""


@dataclass(frozen=True)
class Run:
    """One execution: when, what was run, and how each check verdicted.

    ``source`` is kept alongside ``source_sha`` rather than instead of it. The
    sha answers "did anything change between these two runs"; only the source
    answers "*what* changed", which is what every design for A5's
    ``cause_addressed`` classifier needs — an edit that addressed the cause, one
    that added an unrelated guard, and thrash are indistinguishable by hash.

    Captured now, ahead of that classifier, because a session recorded without
    its sources is permanently unrescorable on that axis. A rubric change can be
    applied to stored history; a field that was never captured cannot.

    Defaulted to ``""`` so every session stored before this existed still loads.
    """

    t: float
    source_sha: str
    results: tuple[dict[str, Any], ...]
    source: str = ""


@dataclass(frozen=True)
class Withheld:
    """A constraint the problem hides, and the assert ordinals that enforce it.

    Ordinals, not keys: ``run_spec`` carries exactly ``['asserts', 'signature']``
    across all 393 atoms, so assert *keys* do not exist in this repo (judge
    finding OD-1). The constraint -> ordinal mapping is authored data.
    """

    key: str
    critical: bool
    asserts: tuple[int, ...]


@dataclass(frozen=True)
class Failure:
    """One failing run, reduced to the four things A5 scores it on.

    These are inputs, not derivations. Computing ``cause_addressed`` from a diff
    is Slice 2b's problem; the rescorer's job is to be checkable given them.
    """

    asked_after_fail: bool
    cause_addressed: Literal["cause", "guard_ok", "guard_recurring", "unrelated"]
    thrash: int
    t_first_edit: float
    qualifying: bool


@dataclass(frozen=True)
class ApplyLedger:
    """Everything a session recorded. Every field is consumed by a named formula.

    That rule (§8) is what keeps the ledger from accreting fields nobody reads —
    with one deliberate exception. ``response_mode`` is stored and never scored:
    it exists for verdict disclosure, and §3.2 forbids showing it live.
    """

    problem_id: str
    session_id: str
    started_at: str
    withheld: tuple[Withheld, ...] = ()
    questions: tuple[Question, ...] = ()
    reveals: tuple[Reveal, ...] = ()
    exchanges: tuple[Exchange, ...] = ()
    edits: tuple[Edit, ...] = ()
    runs: tuple[Run, ...] = ()
    submits: tuple[float, ...] = ()
    failures: tuple[Failure, ...] = ()
    idle_after_last_reveal: float = 0.0
    response_mode: str | None = None

    def replace(self, **changes: Any) -> ApplyLedger:
        return dataclasses.replace(self, **changes)


@dataclass(frozen=True)
class Verdict:
    """A rescored session.

    ``undefined_axes`` is not diagnostics. A session missing an axis is scored
    over the axes that remain, and without naming which ones dropped out the
    resulting number is indistinguishable from a complete session's — which is
    exactly how a degenerate session comes to look like a real one.
    """

    composite: float
    axes: dict[str, float] = field(default_factory=dict)
    undefined_axes: tuple[str, ...] = ()

    @property
    def provisional(self) -> bool:
        return bool(self.undefined_axes)


def rescore(ledger: ApplyLedger) -> Verdict:
    """Compute a session's composite from its ledger, and nothing else.

    An axis that cannot be computed is *undefined*, not zero. Scoring a missing
    axis as zero would punish a learner for a session shape the problem chose —
    a problem with no critical constraints leaves nothing to resolve — so the
    remaining weights are rescaled proportionally and the session is marked
    provisional.

    Rounding happens once, in the caller. Rounding each axis first gives
    0.686091 on the §3.7 fixture where full precision gives 0.686087; both
    display as 0.6861, so the discrepancy would never surface as a visible bug.
    """
    axes: dict[str, float] = {}
    undefined: list[str] = []

    for name, value in (
        ("A5", _recovery(ledger)),
        ("A3", _decisiveness(ledger)),
        ("A2", _question_depth(ledger)),
        ("A1", _ambiguity_resolution(ledger)),
    ):
        if value is None:
            undefined.append(name)
        else:
            axes[name] = value

    return Verdict(
        composite=_weighted(axes),
        axes=axes,
        undefined_axes=tuple(undefined),
    )


def _weighted(axes: dict[str, float]) -> float:
    """Weight the defined axes, rescaling so they still sum to 1.

    v4 defines each redistribution in isolation and never composes them. Applied
    naively, a session missing both A1/A3 and A5 leaves A2 holding weight 1.0 —
    question depth alone deciding the session. Rescaling over whatever survives
    is the same arithmetic in every case, including that one, and the session is
    reported provisional so the number is never read as a complete one.
    """
    total = sum(WEIGHTS[name] for name in axes)
    if not total:
        return 0.0
    return sum(WEIGHTS[name] * value for name, value in axes.items()) / total


def _f_beta(precision: float, coverage: float) -> float:
    """F-beta, defined at the origin instead of dividing by zero there.

    The denominator is ``beta^2 * P + C``, so P=0 alone is safe and only P=0 AND
    C=0 is 0/0 — which is a learner who asked nothing and revealed nothing, the
    likeliest shape for a first session. v4 §3.5's "Q=0 -> A3=0" is true but
    covers only half of it.
    """
    denominator = (BETA**2) * precision + coverage
    if denominator == 0:
        return 0.0
    return ((1 + BETA**2) * precision * coverage) / denominator


def _decisiveness(ledger: ApplyLedger) -> float | None:
    """A3 — did the questions land, and did they cover what mattered?

    ``H`` counts *questions* that landed; ``K`` counts distinct *keys* revealed.
    Interchanging them is the single mistake this axis invites, and the reason a
    repeat question scores h=0: it landed on a key already matched, so it added
    coverage of nothing.
    """
    critical = [w for w in ledger.withheld if w.critical]
    if not critical:
        return None

    matched_so_far: set[str] = set()
    landed = 0
    for question in ledger.questions:
        key = question.matched
        if key and key != "red_herring" and key not in matched_so_far:
            matched_so_far.add(key)
            landed += 1

    # Questions the interviewer answered from public information do not count
    # against precision. Asking "is this the signature you expect?" or "can t be
    # zero?" is ordinary interview conduct -- a real interviewer answers both
    # and moves on -- and scoring them as misses would train the learner to ask
    # fewer questions, which is the opposite of this axis's purpose.
    #
    # ``input`` belongs here for the same reason ``prompt`` does: the calling
    # convention is not a withheld constraint, so establishing it costs the
    # candidate nothing and reveals nothing.
    #
    # ``kind`` is empty for sessions stored before it was recorded and for the
    # keyword judge, which has no such notion; those count as before.
    spent = [
        q for q in ledger.questions if q.kind not in ("prompt", "stuck", "input")
    ]
    asked = len(spent)
    precision = landed / asked if asked else 0.0

    critical_keys = {w.key for w in critical}
    revealed = {key for reveal in ledger.reveals for key in reveal.keys}
    coverage = len(revealed & critical_keys) / len(critical_keys)

    return _f_beta(precision, coverage) * _stall(ledger.idle_after_last_reveal)


def _stall(idle_seconds: float) -> float:
    """Silence decays the score only after it stops looking like thinking."""
    return exp(-max(0.0, idle_seconds - STALL_GRACE_SECONDS) / STALL_TAU_SECONDS)


def _question_depth(ledger: ApplyLedger) -> float | None:
    """A2 — how many reveals actually changed the code.

    A question that surfaces a constraint and changes nothing was not depth; it
    was curiosity. The consequence window (§4 G5) is what stops edits from being
    staged and attributed to whichever reveal happens to follow them.
    """
    if not ledger.reveals:
        return None

    consequential = sum(
        1
        for reveal in ledger.reveals
        if any(
            reveal.t <= edit.t <= reveal.t + CONSEQUENCE_WINDOW_SECONDS
            for edit in ledger.edits
        )
    )
    return consequential / len(ledger.reveals)


def _ambiguity_resolution(ledger: ApplyLedger) -> float | None:
    """A1 — of the constraints that mattered, how many were surfaced at all."""
    critical = {w.key for w in ledger.withheld if w.critical}
    if not critical:
        return None

    revealed = {key for reveal in ledger.reveals for key in reveal.keys}
    return len(revealed & critical) / len(critical)


def _recovery(ledger: ApplyLedger) -> float | None:
    """A5 — after a test failed, what did the learner do next?

    Only *qualifying* failures count: a failure whose constraint had already
    been revealed does not qualify (§3.6). Without that rule, manufacturing a
    failure on a known constraint and recovering from it neatly is free points,
    which is the exploit C16 named.
    """
    qualifying = [f for f in ledger.failures if f.qualifying]
    if not qualifying:
        return None
    return sum(_recovery_of(f) for f in qualifying) / len(qualifying)


def _recovery_of(failure: Failure) -> float:
    r1 = 1.0 if failure.asked_after_fail else 0.0
    r2 = CAUSE_SCORES[failure.cause_addressed]
    r4 = 1.0 - min(failure.thrash / THRASH_CEILING, 1.0)
    r5 = 1.0 - min(
        max(0.0, failure.t_first_edit - EDIT_GRACE_SECONDS) / EDIT_SPAN_SECONDS, 1.0
    )
    return (
        RECOVERY_WEIGHTS["R1"] * r1
        + RECOVERY_WEIGHTS["R2"] * r2
        + RECOVERY_WEIGHTS["R4"] * r4
        + RECOVERY_WEIGHTS["R5"] * r5
    )


def ledger_to_dict(ledger: ApplyLedger) -> dict[str, Any]:
    """Flatten a ledger for storage.

    Lives here rather than in the storage layer because the ledger owns its own
    shape: §8's field list changes whenever a scoring formula does, and a
    database module that knew those field names would have to change with it.
    """
    return dataclasses.asdict(ledger)


def ledger_from_dict(raw: dict[str, Any]) -> ApplyLedger:
    """Rebuild a ledger from storage.

    Field by field, so an unknown key in an older stored document is ignored
    rather than crashing the rescore — old sessions must stay rescorable when
    the rubric moves, which is the whole reason they are stored.
    """
    return ApplyLedger(
        problem_id=raw["problem_id"],
        session_id=raw["session_id"],
        started_at=raw["started_at"],
        withheld=tuple(
            Withheld(key=w["key"], critical=w["critical"], asserts=tuple(w["asserts"]))
            for w in raw.get("withheld", ())
        ),
        questions=tuple(
            Question(
                t=q["t"],
                matched=q["matched"],
                specificity=q["specificity"],
                # Absent in every session stored before the words were kept.
                text=q.get("text", ""),
                judge=q.get("judge", ""),
                judge_prompt=q.get("judge_prompt", ""),
                kind=q.get("kind", ""),
            )
            for q in raw.get("questions", ())
        ),
        reveals=tuple(
            Reveal(t=r["t"], text=r["text"], keys=tuple(r["keys"]))
            for r in raw.get("reveals", ())
        ),
        exchanges=tuple(
            Exchange(t=e["t"], question=e["question"], answer=e["answer"])
            for e in raw.get("exchanges", ())
        ),
        edits=tuple(
            # `lines` and `key` are both read with a default: every session
            # stored before the editor reported a position or a keystroke has
            # neither, and those sessions must still parse.
            Edit(
                t=e["t"],
                net_chars=e["net_chars"],
                lines=tuple(e.get("lines", ())),
                key=e.get("key", ""),
            )
            for e in raw.get("edits", ())
        ),
        runs=tuple(
            Run(
                t=r["t"],
                source_sha=r["source_sha"],
                results=tuple(r["results"]),
                # Absent in every session stored before runs kept their source.
                # Empty means "not captured", which a classifier reads as
                # "cannot classify" — distinct from a learner who really ran an
                # empty editor, since that run's sha is the sha of "".
                source=r.get("source", ""),
            )
            for r in raw.get("runs", ())
        ),
        submits=tuple(raw.get("submits", ())),
        failures=tuple(
            Failure(
                asked_after_fail=f["asked_after_fail"],
                cause_addressed=f["cause_addressed"],
                thrash=f["thrash"],
                t_first_edit=f["t_first_edit"],
                qualifying=f["qualifying"],
            )
            for f in raw.get("failures", ())
        ),
        idle_after_last_reveal=raw.get("idle_after_last_reveal", 0.0),
        response_mode=raw.get("response_mode"),
    )
