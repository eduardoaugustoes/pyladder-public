#!/usr/bin/env python3
"""Adversarial validator for authored RECALL decks.

Cards are written by agents and read by the learner as fact. Nothing here is
executable, so unlike an atom there is no grader to catch a wrong card — the
learner self-rates against a revealed answer. That makes structural defects
the only class a tool can catch, and makes catching them worth more.

The checks are deliberately hostile. Each exists because it is a mistake a
plausible-looking deck can make while reading fine to a skim:

* an answer index out of range, or per-option explanations that do not line up
* option strings of visibly different length — a formatting tell that leaks the
  answer without teaching anything
* a two-option card, where a lucky guess is indistinguishable from knowing
* a cloze whose blank is absent from its back (unanswerable) or present in its
  front (gives itself away)
* a shape missing the fields it needs to render at all
* duplicate ids or duplicate fronts, which double a fact's weight in the queue
* derived or unknown fields, which get silently dropped
* a ``snapshot`` reference (engine item E18) to a vendored file that is not
  pinned, does not exist, or whose line range is outside the file or longer
  than an excerpt; and a cloze whose blank the quoted excerpt gives away

And one corpus-wide check that no per-card rule can make:

* the correct answer clustering at one index. A deck whose answers all sit at
  index 1 is scoreable without reading the options. This is ported from
  validate_concepts.py:128-145, where the comment records it happening before —
  "an agent rebalancing lengths put every answer at index 0 and the batch still
  passed every other check." It happened again authoring the first RECALL deck:
  the first draft was 100% index 1, a later draft 68%. The gate is not
  theoretical.

* the answer index disagreeing with the explanations. Reordering options while
  leaving the index behind produces a card that passes every other gate and
  teaches the wrong option — it happened once while the first deck was authored.
  The corpus already marks the correct explanation with a "Correct." prefix, in
  64 of 64 cards and never on a distractor, so the index is checkable against it
  rather than only by eye.

What this CANNOT check, stated so it is not mistaken for covered:

* whether a card is TRUE. Nothing is executable; the author is the authority,
  and a confidently wrong card passes every gate here.
* whether an explanation ARGUES for its option, as opposed to merely being
  marked as the correct one. `--show-answers` prints each option beside its
  explanation for that reading.

Usage:  validate_decks.py <deck.json> [more.json ...] [--show-answers]
Exit 0 when every deck is safe to merge, 1 otherwise.
"""

from __future__ import annotations

import json
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from pyladder_sidecar.recall import three_way
from pyladder_sidecar.recall.snapshots import (
    SnapshotError,
    excerpt,
    load_snapshots,
    reference_range,
    snapshots_dir,
)

# A correct option longer than the longest distractor is a formatting tell.
# Same threshold as validate_concepts.py:35, for the same reason.
MAX_OPTION_LENGTH_SPREAD = 6

# Below three options a lucky guess is indistinguishable from knowing. Stricter
# than validate_concepts.py:99, which allows two.
MIN_OPTIONS = 3

# No single answer index may hold more than this share of a deck's questions.
MAX_ANSWER_POSITION_SHARE = 0.6

# Opens the explanation of the correct option, and of no other. An authoring
# convention rather than a rendering requirement — it exists so the answer index
# can be checked against the explanations mechanically.
CORRECT_PREFIX = "Correct."

# ``three-way`` (engine item E11): three programs, one typed result each,
# graded by running them (``pyladder_sidecar/recall/three_way.py``).
SHAPES = {"term", "name", "distinction", "cloze", "steer", three_way.SHAPE}

REQUIRED_FIELDS = {"id", "shape", "front", "back"}
OPTIONAL_FIELDS = {
    "options", "answer", "why", "blank", "tags", "source", "note", "twin_of", "concept",
    "snapshot", "runs",
}

# Stamped by the tool or implied by the file; rejected if authored.
DERIVED_FIELDS = ("created", "deck")


def _card_count(path: Path) -> int:
    """How many cards a deck holds, for the summary line. 0 if unreadable."""
    try:
        deck = json.loads(path.read_text())
    except (OSError, json.JSONDecodeError):
        return 0
    cards = deck if isinstance(deck, list) else deck.get("cards") if isinstance(deck, dict) else None
    return len(cards) if isinstance(cards, list) else 0


def _is_reviewable(options: object, why: object, answer: object) -> bool:
    """Whether a card can be printed as an option/explanation pair.

    Review output runs over decks that have already failed, so it indexes only
    what it has proven indexable.
    """
    return (
        isinstance(options, list)
        and isinstance(why, list)
        and isinstance(answer, int)
        and not isinstance(answer, bool)
        and 0 <= answer < len(options)
        and 0 <= answer < len(why)
    )


def check_card(card: object, where: str) -> list[str]:
    """Every structural defect in one card.

    Takes ``object`` rather than ``dict`` because the input is authored JSON:
    a validator that throws on malformed input reports nothing, which is the
    failure it exists to prevent. Every field is treated as untrusted.
    """
    problems: list[str] = []

    if not isinstance(card, dict):
        return [f"{where}: not an object — found {type(card).__name__}"]

    missing = REQUIRED_FIELDS - set(card)
    if missing:
        problems.append(f"{where}: missing required {sorted(missing)}")
    unknown = set(card) - REQUIRED_FIELDS - OPTIONAL_FIELDS
    if unknown:
        problems.append(f"{where}: unknown fields {sorted(unknown)}")
    for field in DERIVED_FIELDS:
        if field in card:
            problems.append(f"{where}: sets derived field '{field}'")

    # A reading twin names the write atom it follows by rule (spec §6 step 4).
    twin_of = card.get("twin_of")
    if "twin_of" in card and (not isinstance(twin_of, str) or not twin_of):
        problems.append(f"{where}: twin_of must be a non-empty atom rule")
    # The concept a card belongs to, which the concept-graph check
    # (tools/concept_graph.py) requires of every twin.
    concept = card.get("concept")
    if "concept" in card and (not isinstance(concept, str) or not concept):
        problems.append(f"{where}: concept must be a non-empty concept id")

    # A quote from a vendored file (E18); resolved against the snapshots in
    # check_deck, which knows where the deck lives.
    if "snapshot" in card and reference_range(card["snapshot"]) is None:
        problems.append(
            f"{where}: snapshot must be {{'id': <snapshot id>, 'lines': [first, last]}}"
        )

    shape = card.get("shape")
    if shape not in SHAPES:
        problems.append(f"{where}: unknown shape {shape!r}")

    # Multiple-choice fields on a shape nothing renders them for is dead weight
    # that still reaches the answer-index gate, producing a confusing complaint
    # about a card that should never have had an answer.
    if shape in ("term", "name", "steer", three_way.SHAPE):
        stray = sorted({"options", "answer", "why"} & set(card))
        if stray:
            problems.append(f"{where}: {shape} card carries {stray}")
    # A three-way card is typed, one result per language; its truth is what
    # each program prints, so the card holds programs and never an answer.
    if shape == three_way.SHAPE and three_way.runs_problem(card.get("runs")):
        problems.append(
            f"{where}: three-way card needs runs: {{python, php, hack}}, each a non-empty program"
        )
    if shape != three_way.SHAPE and "runs" in card:
        problems.append(f"{where}: {shape} card carries ['runs']")
    if shape != "cloze" and "blank" in card:
        problems.append(f"{where}: {shape} card carries ['blank']")

    for field in ("id", "front", "back"):
        if field in card and not isinstance(card[field], str):
            problems.append(f"{where}: {field} is not text")

    raw_front, raw_back = card.get("front"), card.get("back")
    front: str = raw_front if isinstance(raw_front, str) else ""
    back: str = raw_back if isinstance(raw_back, str) else ""

    options = card.get("options")
    if options is not None and not isinstance(options, list):
        problems.append(f"{where}: options is not a list")
        options = None
    elif options and not all(isinstance(o, str) for o in options):
        problems.append(f"{where}: options contains non-text")
        options = None

    if shape == "distinction" and not options:
        problems.append(f"{where}: distinction without options")

    if shape == "cloze":
        blank = card.get("blank")
        if not blank:
            problems.append(f"{where}: cloze without a blank")
        elif not isinstance(blank, str):
            problems.append(f"{where}: cloze blank is not text")
        elif blank not in back:
            problems.append(f"{where}: cloze blank {blank!r} is not in its back")
        elif blank in front:
            problems.append(f"{where}: cloze blank {blank!r} appears in its own front")

    if options:
        answer = card.get("answer")
        why = card.get("why", [])
        if not isinstance(why, list):
            problems.append(f"{where}: why is not a list")
            why = []

        # `isinstance(True, int)` is True, so a JSON `true` would otherwise pass
        # as index 1 — a card silently marking the wrong option correct.
        if isinstance(answer, bool):
            problems.append(f"{where}: answer is a boolean, not an index")
            answer = None

        if len(options) < MIN_OPTIONS:
            problems.append(
                f"{where}: {len(options)} options, minimum is {MIN_OPTIONS} — "
                "fewer makes a lucky guess indistinguishable from knowing"
            )
        if len(set(options)) != len(options):
            problems.append(f"{where}: duplicate options")
        if not isinstance(answer, int) or not 0 <= answer < len(options):
            problems.append(f"{where}: answer index {answer} out of range")
        if len(why) != len(options):
            problems.append(
                f"{where}: {len(why)} explanations for {len(options)} options"
            )

        # The convention that makes the answer index checkable against the
        # explanations: the explanation for the correct option opens "Correct.",
        # and no other does. Without it, reordering options while leaving the
        # answer index behind yields a card that passes every other gate and
        # teaches the wrong option.
        if why and len(why) == len(options) and all(isinstance(w, str) for w in why):
            marked = [i for i, w in enumerate(why) if w.startswith(CORRECT_PREFIX)]
            if marked != [answer]:
                problems.append(
                    f"{where}: answer is index {answer} but {CORRECT_PREFIX!r} "
                    f"marks {marked or 'nothing'} — the index and the "
                    "explanations disagree about which option is right"
                )

        lengths = [len(option) for option in options]
        spread = max(lengths) - min(lengths)
        if spread > MAX_OPTION_LENGTH_SPREAD:
            problems.append(
                f"{where}: option length spread {spread} > {MAX_OPTION_LENGTH_SPREAD} "
                "— length is a tell"
            )

    return problems


def _check_snapshot(card: dict, where: str, path: Path) -> list[str]:
    """The card's snapshot reference, resolved against the pinned files."""
    reference = reference_range(card.get("snapshot"))
    if reference is None:
        return []
    snapshot_id, first, last = reference
    try:
        snapshots = load_snapshots(snapshots_dir(path))
        if snapshot_id not in snapshots:
            return [f"{where}: unknown snapshot {snapshot_id!r}"]
        quoted = excerpt(snapshots[snapshot_id], first, last)
    except SnapshotError as exc:
        return [f"{where}: {exc}"]
    blank = card.get("blank")
    if card.get("shape") == "cloze" and isinstance(blank, str) and blank and blank in quoted:
        return [f"{where}: cloze blank {blank!r} appears in its excerpt"]
    return []


def check_deck(path: Path, show_answers: bool) -> list[str]:
    """Every defect in one deck file, per-card and corpus-wide."""
    try:
        deck = json.loads(path.read_text())
    except (OSError, json.JSONDecodeError) as exc:
        return [f"{path}: unreadable — {exc}"]

    # A bare list of cards is accepted alongside the wrapped form, matching
    # validate_concepts.py:171 — apply-problems.json ships as a bare list, so
    # rejecting the shape would be this tool disagreeing with its own siblings.
    cards = deck if isinstance(deck, list) else deck.get("cards") if isinstance(deck, dict) else None
    if not isinstance(cards, list) or not cards:
        return [f"{path}: no cards"]

    problems: list[str] = []
    seen_ids: set[str] = set()
    seen_fronts: set[str] = set()

    for index, card in enumerate(cards):
        # Positional fallback so a malformed entry is still locatable by a reader.
        raw_id = card.get("id") if isinstance(card, dict) else None
        card_id = raw_id if isinstance(raw_id, str) else None
        where = f"{path.name}: card '{card_id}'" if card_id else f"{path.name}: card #{index}"
        problems.extend(check_card(card, where))

        if not isinstance(card, dict):
            continue

        if card_id is not None:
            if card_id in seen_ids:
                problems.append(f"{where}: duplicate id")
            seen_ids.add(card_id)

        problems.extend(_check_snapshot(card, where, path))

        front = card.get("front")
        if isinstance(front, str) and front:
            if front in seen_fronts:
                problems.append(f"{where}: duplicate front — doubles the fact's weight")
            seen_fronts.add(front)

    positions = [
        c["answer"]
        for c in cards
        if isinstance(c, dict)
        and isinstance(c.get("answer"), int)
        and not isinstance(c["answer"], bool)
    ]
    if len(positions) >= 4:
        commonest, count = Counter(positions).most_common(1)[0]
        share = count / len(positions)
        if share > MAX_ANSWER_POSITION_SHARE:
            problems.append(
                f"{path.name}: answer sits at index {commonest} in {count} of "
                f"{len(positions)} questions ({share:.0%}) — position alone scores the deck"
            )

    if show_answers:
        print(f"\n{path.name}: answer and explanation, paired for review")
        print("(a `why` not about its own option passes every check above)")
        for card in cards:
            if not isinstance(card, dict):
                continue
            options, why = card.get("options"), card.get("why")
            answer = card.get("answer")
            if not _is_reviewable(options, why, answer):
                continue
            assert isinstance(options, list) and isinstance(why, list)
            assert isinstance(answer, int)
            print(f"\n  {card.get('id')}")
            print(f"    [{answer}] {options[answer]}")
            print(f"        {why[answer]}")

    return problems


USAGE = "Usage:  validate_decks.py <deck.json> [more.json ...] [--show-answers]"


def main(argv: list[str]) -> int:
    # Rejected rather than ignored: a silently dropped `--showanswers` reports a
    # clean pass and shows nothing, which reads as the deck being fine.
    flags = [a for a in argv[1:] if a.startswith("--")]
    unknown = [f for f in flags if f != "--show-answers"]
    if unknown:
        print(f"unknown option(s): {' '.join(unknown)}\n{USAGE}", file=sys.stderr)
        return 2

    args = [a for a in argv[1:] if not a.startswith("--")]
    show_answers = "--show-answers" in flags
    if not args:
        print(USAGE, file=sys.stderr)
        return 2

    problems: list[str] = []
    total = 0
    for name in args:
        path = Path(name)
        problems.extend(check_deck(path, show_answers))
        total += _card_count(path)

    if problems:
        print(f"\n{len(problems)} problem(s):", file=sys.stderr)
        for problem in problems:
            print(f"  - {problem}", file=sys.stderr)
        return 1

    print(f"{total} cards across {len(args)} deck(s): every gate passes")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
