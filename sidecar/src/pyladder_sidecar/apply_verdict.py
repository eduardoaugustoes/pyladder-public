"""What is said about a session once it is over.

Slice 1's rescorer produces the number; this decides what is reported. The split
matters because the number is the stable thing — bands and trend rules are
placeholders due for revision after real sessions, and rescoring past sessions
under revised rules is the whole point of storing ledgers.

Two rules shape the trend, and both are about *not* plotting things:

**Provisional sessions are excluded** (§3.6). A session where an axis could not
be computed demonstrated little of the conduct APPLY trains, so it is not
evidence about the trend in either direction. Plotting it would measure the
session's shape rather than the learner's conduct.

**Repeat attempts are plotted separately** (C19). The verdict fully discloses at
the end, so a second attempt at the same problem has a known withheld set. Its
score is not comparable to a first attempt's, and averaging them would quietly
reward re-running a problem whose constraints are already known.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime

from pyladder_sidecar.apply_ledger import ApplyLedger, rescore

# §3.4, ordered high to low so the first floor a score clears wins.
#
# These cutoffs are **asserted, not derived** — v4 flags them alongside GRACE
# and TAU as the first parameters to revisit after five real sessions. They are
# honest placeholders, which is exactly why they are pinned by tests: a
# placeholder that drifts silently is worse than one that is wrong on purpose.
BANDS: tuple[tuple[str, float], ...] = (
    ("Strong", 0.75),
    ("Solid", 0.55),
    ("Developing", 0.35),
    ("Below bar", 0.0),
)


@dataclass(frozen=True)
class Verdict:
    composite: float
    band: str
    provisional: bool
    undefined_axes: tuple[str, ...]
    #: Each defined axis's score. Computed by ``rescore`` and, until this field
    #: existed, discarded here -- so a learner was told "Below bar" with no way
    #: to see which of the four axes produced it, while every reason sat one
    #: layer down. An undefined axis is absent, not zero: it is named in
    #: ``undefined_axes`` instead.
    axes: dict[str, float] = field(default_factory=dict)


@dataclass(frozen=True)
class TrendPoint:
    session_id: str
    problem_id: str
    started_at: str
    composite: float
    band: str
    is_repeat: bool


def band_for(composite: float) -> str:
    """Name the band a composite falls in.

    Raises outside [0,1] rather than clamping: every axis is bounded and the
    weights sum to 1, so an out-of-range composite means the arithmetic is
    broken upstream, and silently reporting "Strong" for 1.5 would hide it.
    """
    if not 0.0 <= composite <= 1.0:
        raise ValueError(f"composite {composite} is outside [0, 1]")
    for name, floor in BANDS:
        if composite >= floor:
            return name
    raise ValueError(f"no band for {composite}")  # pragma: no cover - BANDS ends at 0.0


def build_verdict(ledger: ApplyLedger) -> Verdict:
    """Score one session and say what band it landed in.

    Rounding happens here and only here. The rescorer carries full precision
    throughout — on the §3.7 fixture, rounding each axis first gives 0.686091
    where full precision gives 0.686087, and both display as 0.6861, so an
    early-rounding bug would never surface as a visible discrepancy.
    """
    scored = rescore(ledger)
    composite = round(scored.composite, 4)
    return Verdict(
        composite=composite,
        band=band_for(composite),
        provisional=scored.provisional,
        undefined_axes=scored.undefined_axes,
        # Rounded here for the same reason the composite is: the rescorer keeps
        # full precision throughout, and every display of these is 2dp.
        axes={name: round(value, 4) for name, value in scored.axes.items()},
    )


@dataclass(frozen=True)
class TimelineEvent:
    """One thing that happened, in the order it happened.

    The session already stored every field this reads; nothing here is new
    measurement. What was missing was a way to see them together -- a verdict
    with no timeline says WHAT you scored and never WHEN you did anything, and
    the ordering is the part worth reading back. Asking before writing code and
    asking after four failed runs are opposite conduct with identical totals.
    """

    #: Elapsed seconds from the session's start.
    t: float
    #: "question" or "run".
    kind: str
    #: The question's words, or "" for a run.
    text: str = ""
    #: What the question landed on: a constraint key, "red_herring", or "".
    matched: str = ""
    #: For a question, the judge's category: "constraint", "prompt", "sweep",
    #: "stuck", "none". Empty for a run and for older sessions.
    detail: str = ""
    #: For a run: how many checks passed, and how many there were.
    passed: int = 0
    total: int = 0
    #: A run that never reached the checks.
    blocked: bool = False


def timeline(ledger: ApplyLedger) -> list[TimelineEvent]:
    """Every question and run, oldest first.

    Sorted by ``t`` across both kinds rather than concatenated: they are
    interleaved in reality, and a list showing all questions then all runs would
    destroy exactly the ordering this exists to show.
    """
    events: list[TimelineEvent] = []

    for question in ledger.questions:
        events.append(
            TimelineEvent(
                t=question.t,
                kind="question",
                text=question.text,
                matched=question.matched or "",
                detail=question.kind,
            )
        )

    for run in ledger.runs:
        results = run.results or ()
        # No results is not zero failures. A run that never compiled reached no
        # check at all, and showing it as 0/0 would read as a clean sweep -- the
        # same confusion that once displayed "every check passed" for a
        # SyntaxError.
        events.append(
            TimelineEvent(
                t=run.t,
                kind="run",
                # ``results`` are plain dicts on a Run, not AssertResult objects.
                passed=sum(1 for entry in results if entry.get("passed")),
                total=len(results),
                blocked=not results,
            )
        )

    return sorted(events, key=lambda event: event.t)


@dataclass(frozen=True)
class Disclosure:
    """One withheld constraint, and whether the learner found it.

    The full disclosure at the end is what makes a session teach anything (C19).
    A verdict that says "Below bar" without naming what was hidden tells a
    learner they did badly and not what they missed -- and the two critical
    constraints they never asked about are the entire lesson of the session.

    Disclosed only after submit, never during: naming a constraint mid-session
    would answer the question the session exists to make them ask.
    """

    key: str
    #: The sentence the interviewer would have said, if asked.
    reveal: str
    critical: bool
    #: True when a question landed on it during the session.
    found: bool


def disclosure(ledger: ApplyLedger, reveals: dict[str, str]) -> list[Disclosure]:
    """Every withheld constraint, found ones first-class, missed ones named.

    ``reveals`` maps key -> sentence, supplied by the caller because the ledger
    stores which constraints existed and not what they said: the text lives on
    the authored problem, and a ledger that duplicated it would drift.

    Critical constraints sort first. They are the ones that decide whether the
    session was solvable by reasoning, and burying them under optional ones
    would hide the finding that matters.
    """
    found = {
        question.matched
        for question in ledger.questions
        if question.matched and question.matched != "red_herring"
    }
    entries = [
        Disclosure(
            key=item.key,
            reveal=reveals.get(item.key, ""),
            critical=item.critical,
            found=item.key in found,
        )
        for item in ledger.withheld
    ]
    return sorted(entries, key=lambda entry: (not entry.critical, entry.found))


def axis_notes(ledger: ApplyLedger, verdict: Verdict) -> dict[str, str]:
    """One plain sentence per axis saying WHY it scored what it did.

    A bare 0.00 is indistinguishable from a bug -- as is "not scored", which
    reads as something broken rather than as a session that gave the axis
    nothing to measure. Both are answerable from the ledger, so the page should
    answer them rather than leaving a learner to guess.
    """
    asked = len(ledger.questions)
    landed = len({
        question.matched
        for question in ledger.questions
        if question.matched and question.matched != "red_herring"
    })
    spent = len([q for q in ledger.questions if q.kind not in ("prompt", "stuck")])
    critical = [w for w in ledger.withheld if w.critical]
    revealed = {key for reveal in ledger.reveals for key in reveal.keys}
    covered = len(revealed & {w.key for w in critical})
    failed_runs = sum(
        1 for run in ledger.runs
        if run.results and any(not entry.get("passed") for entry in run.results)
    )

    notes: dict[str, str] = {}

    if "A1" in verdict.undefined_axes:
        notes["A1"] = "this problem withheld nothing critical"
    elif asked == 0:
        notes["A1"] = "no questions asked, so nothing was resolved"
    else:
        notes["A1"] = f"{covered} of {len(critical)} critical constraints resolved"

    if "A2" in verdict.undefined_axes:
        notes["A2"] = "no question landed, so there was no depth to measure"
    elif asked == 0:
        notes["A2"] = "no questions asked"
    else:
        notes["A2"] = f"measured across {landed} landed question(s)"

    if "A3" in verdict.undefined_axes:
        notes["A3"] = "this problem withheld nothing critical"
    elif asked == 0:
        notes["A3"] = "no questions asked, so nothing landed"
    else:
        notes["A3"] = f"{landed} of {spent} spent question(s) landed"

    if "A5" in verdict.undefined_axes:
        notes["A5"] = (
            "no failing run to recover from" if failed_runs == 0
            else "not enough after a failure to measure recovery"
        )
    else:
        notes["A5"] = f"measured after {failed_runs} failing run(s)"

    return notes


def trend_points(ledgers: list[ApplyLedger]) -> list[TrendPoint]:
    """The plottable history, oldest first.

    Repeat-ness is decided by chronological order, not list position: storage
    returns sessions newest-first, so reading position would mark the *earlier*
    attempt as the repeat.

    A provisional session is excluded from the output but still counts toward
    that ordering — it disclosed the problem's constraints at its own verdict,
    so whatever follows it is a repeat whether or not it was plotted.
    """
    ordered = sorted(ledgers, key=lambda ledger: _started(ledger))

    seen: set[str] = set()
    points = []
    for ledger in ordered:
        is_repeat = ledger.problem_id in seen
        seen.add(ledger.problem_id)

        verdict = build_verdict(ledger)
        if verdict.provisional:
            continue

        points.append(
            TrendPoint(
                session_id=ledger.session_id,
                problem_id=ledger.problem_id,
                started_at=ledger.started_at,
                composite=verdict.composite,
                band=verdict.band,
                is_repeat=is_repeat,
            )
        )
    return points


def _started(ledger: ApplyLedger) -> datetime:
    """Parse a stored timestamp for ordering.

    ``fromisoformat`` handles a trailing ``Z`` directly on 3.11+, so the old
    ``.replace("Z", "+00:00")`` dance is unnecessary — and would corrupt a
    timestamp that happened to contain a ``Z`` anywhere else.
    """
    return datetime.fromisoformat(ledger.started_at)
