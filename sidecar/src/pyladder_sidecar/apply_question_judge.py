"""Deciding what a learner's question was about.

Every axis except A5 consumes this module's output, which makes it the component
whose being confidently wrong does the most damage — and v4 §9.4 names LLM-judge
reliability as the plan's largest unresolved risk: anchoring buys +5.8 points at
best, and one study left over 90% of the variance unexplained.

So the shape is a protocol with two conformers rather than one implementation.
:class:`KeywordQuestionJudge` is deterministic, offline and inspectable;
:class:`ScriptedQuestionJudge` is the seam downstream tests drive. An LLM judge
can conform later without any caller learning it exists. That keeps the
unreliable thing swappable instead of load-bearing.

Two decisions inside the keyword judge are worth stating, because both are
places a plausible implementation would be wrong.

**Sweeps are detected before matching, not after.** "Any constraints on the
input?" shares the word *input* with several constraints, so a matcher scoring
keyword overlap alone calls it a direct hit on whichever key shares the most
words. A learner could then farm precision by typing the same broad question
repeatedly. §3.5 gates Q eligibility on ``specificity`` precisely to close that,
which only works if breadth is judged on the question's own form.

**Constraints are matched by their reveal text, not their key.** Keys are
snake_case identifiers nobody types. The reveal sentence is the constraint
stated in English, so it is the surface a real question actually overlaps with.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Literal, Protocol, runtime_checkable

Specificity = Literal["named_condition", "open_sweep"]

# Words that carry no information about *which* constraint is meant. Dropped
# before overlap is measured, or every question matches whatever key happens to
# mention "the input".
STOPWORDS = frozenset(
    """
    a an and any anything are as at be been but by can could do does doing done
    else for from get give had has have here how i if in into is it its just
    know like may me might more much must need needs of on or should so some
    something that the their them then there these they this those to too us
    use used using want was way we what when where which who why will with
    would you your about matter matters happen happens handle
    """.split()  # noqa: SIM905 - a prose block, not a literal worth expanding
)

# A question is a sweep when it asks for *whatever exists* rather than about a
# named condition. Detected on the question's own form, before any key is
# considered — see the module docstring.
SWEEP_PATTERNS = (
    r"\bedge cases?\b",
    r"\bgotchas?\b",
    r"\banything else\b",
    r"\bwhat else\b",
    r"\bam i missing\b",
    r"\bwatch out\b",
    r"\banything (?:special|unusual|weird|odd)\b",
    r"\bany (?:constraints?|assumptions?|requirements?|restrictions?)\b",
    r"\banything (?:i should|to) know\b",
    r"\bmore to this\b",
    r"\banything unusual\b",
)

# Extra vocabulary per constraint, for concepts a reveal sentence states in
# words a learner would not reach for. Authored alongside the problems, not
# learned — this is the honest cost of a keyword judge, and the reason the
# protocol exists so a better one can replace it.
CONSTRAINT_HINTS: dict[str, tuple[str, ...]] = {
    "empty_input": ("empty", "nothing", "blank", "zero-length"),
    "all_same_character": ("same", "repeated", "identical", "aaaa", "all"),
    "repeat_outside_window": (
        "repeat", "repeats", "again", "later", "outside", "window", "backwards", "twice",
    ),
    "case_sensitivity": ("case", "uppercase", "lowercase", "capital"),
    "unicode_normalisation": ("unicode", "normalise", "normalize", "accent", "utf"),
    "whitespace_handling": ("whitespace", "space", "spaces", "tab", "strip", "trim"),
    "input_may_be_none": ("none", "null", "nil", "missing"),
    "very_long_input_performance": (
        "performance", "long", "big", "large", "slow", "fast", "complexity", "huge",
    ),
    "each_item_at_most_once": ("once", "reuse", "reused", "twice", "duplicate", "again"),
    "nothing_fits": ("fits", "fit", "nothing", "none", "too", "heavy"),
    "value_not_weight": ("value", "weight", "maximise", "maximize", "total"),
    "ranked_highest_first": ("order", "ordered", "rank", "ranked", "sorted", "first"),
    "exactly_k_results": ("k", "many", "count", "exactly", "fewer", "results"),
    "cosine_not_euclidean": ("cosine", "euclidean", "distance", "similarity", "magnitude"),
    "answer_is_a_length": ("length", "substring", "return", "int"),
    "vectors_may_have_different_lengths": ("dimension", "length", "size"),
    "k_may_exceed_the_stored_count": ("k", "more", "than", "stored"),
    "duplicate_texts_are_allowed": ("duplicate", "same", "twice"),
    "must_support_deletion": ("delete", "remove", "deletion"),
    "vectors_are_pre_normalised": ("normalised", "normalized", "unit"),
    "search_must_be_thread_safe": ("thread", "concurrent", "parallel", "safe"),
    "weights_may_be_negative": ("negative", "minus"),
    "capacity_is_a_float": ("float", "decimal", "fraction"),
    "items_are_pre_sorted": ("sorted", "order", "presorted"),
    "must_return_the_chosen_items": ("which", "items", "return", "chosen"),
    "ties_broken_by_index": ("tie", "ties", "tied", "equal"),
    "input_lists_may_differ_in_length": ("lengths", "differ", "mismatched"),
}


@dataclass(frozen=True)
class JudgeContext:
    """Everything about the session the judge may see besides the question.

    Every field here is already visible to the learner on their own screen, so
    none of it leaks: the prompt is printed above the editor, the signature is
    the first line of it, the history is the transcript, and the source is what
    they typed. What the judge lacked was not secrecy but *context* -- judged
    against constraint keys alone, "which one?" is not a question anyone could
    answer, and a question the prompt already answers got matched to the nearest
    hidden constraint instead.

    ``source`` is for disambiguation only. The prompt forbids commenting on it:
    finding the bug is what the checks are for, and a judge that debugged would
    answer the question the session exists to make the learner answer.
    """

    #: The problem statement, exactly as shown above the editor.
    prompt: str = ""
    #: e.g. "find_first_run(nums, k, t)". Public: it is in the prompt already.
    signature: str = ""
    #: Earlier turns this session, oldest first, as (question, answer).
    history: tuple[tuple[str, str], ...] = ()
    #: What is in the editor right now. May be empty.
    source: str = ""

    #: The shape of the arguments the checks actually pass, one line per
    #: parameter -- e.g. "t: int, always >= 1 (never zero or negative)".
    #:
    #: NOT the asserts, and never their values or their expected results. An
    #: assert IS a withheld constraint; the *domain* it draws from is the
    #: calling convention, which a real interviewer states freely when asked.
    #: Without this the judge could only say "I cannot tell you" to a fair
    #: question like "can t be zero?" -- a question whose answer it demonstrably
    #: holds, since it wrote the checks.
    input_domain: str = ""


@dataclass(frozen=True)
class Verdict:
    """What one question landed on.

    ``matched`` is a withheld key, a red-herring name, or ``None`` — three
    outcomes, not two. A red herring reported as ``None`` would score as a wasted
    question when the learner in fact asked something specific and was answered,
    and that difference moves A3's precision.
    """

    matched: str | None
    specificity: Specificity
    is_red_herring: bool = False

    #: Which judge produced this, e.g. "keyword" or "claude-cli:haiku". Carried
    #: into the ledger so a stored session says how it was judged; two judges
    #: disagree, and a verdict that cannot name its source cannot be audited.
    judge: str = ""

    #: What sort of question this was: "constraint", "prompt", "sweep", "stuck"
    #: or "none". Only "constraint" spends a withheld constraint; "prompt" and
    #: "stuck" are answered from what the learner can already see, and scoring
    #: them as ordinary questions would punish asking a reasonable thing.
    kind: str = "constraint"

    #: What the interviewer said, when the judge wrote the reply itself rather
    #: than a stored constraint sentence. Empty otherwise.
    answer: str = ""

    #: The exact text a model judge was asked to classify, when there was one.
    #: Empty for judges that take no prompt. Kept so a past verdict can be
    #: reproduced rather than merely believed.
    prompt: str = ""


@runtime_checkable
class QuestionJudge(Protocol):
    """Maps a question to the constraint it was about."""

    def classify(
        self, question: str, problem: object, context: JudgeContext | None = None
    ) -> Verdict: ...


#: Stamped onto every verdict this judge reaches, so a stored session names it.
JUDGE_NAME = "keyword"


class KeywordQuestionJudge:
    """Deterministic, offline, and honest about being a heuristic.

    Good enough to make the rest of APPLY buildable and testable without a
    network call, and structurally replaceable the day a better judge exists.
    """

    def classify(
        self, question: str, problem: object, context: JudgeContext | None = None
    ) -> Verdict:
        # `context` is accepted and ignored: this judge scores word overlap, and
        # feeding it a prompt and a transcript would only add words to overlap
        # against. It stays conformant so the model judge can be swapped in.
        # Breadth first. A sweep asks for whatever exists, so it cannot be a
        # direct hit on anything no matter which words it happens to share.
        if self._is_sweep(question):
            return Verdict(matched=None, specificity="open_sweep", judge=JUDGE_NAME)

        words = self._words(question)

        best_key: str | None = None
        best_score = 0.0
        best_is_herring = False

        for entry in getattr(problem, "withheld", ()):
            score = self._score(words, entry.key, entry.reveal)
            if score > best_score:
                best_key, best_score, best_is_herring = entry.key, score, False

        for herring in getattr(problem, "red_herring_pool", ()):
            score = self._score(words, herring, "")
            if score > best_score:
                best_key, best_score, best_is_herring = herring, score, True

        if best_key is None:
            return Verdict(matched=None, specificity="named_condition", judge=JUDGE_NAME)
        return Verdict(
            matched=best_key,
            specificity="named_condition",
            is_red_herring=best_is_herring,
            judge=JUDGE_NAME,
        )

    @staticmethod
    def _is_sweep(question: str) -> bool:
        lowered = question.lower()
        return any(re.search(pattern, lowered) for pattern in SWEEP_PATTERNS)

    @staticmethod
    def _words(text: str) -> set[str]:
        """Tokenise, keeping apostrophes inside words but not around them.

        Learners quote example inputs — "a string like 'aaaa'" — and a token of
        ``'aaaa'`` never equals the hint ``aaaa``, so the question silently
        matches nothing. Apostrophes are stripped from the edges and kept in the
        middle, where they are part of the word (``doesn't``).
        """
        found = re.findall(r"[a-z0-9][a-z0-9']*", text.lower())
        return {word.strip("'") for word in found} - STOPWORDS

    @classmethod
    def _score(cls, words: set[str], key: str, reveal: str) -> float:
        """How strongly a question points at one constraint.

        Hints outweigh reveal-text overlap because they are the words a learner
        actually reaches for; the reveal is the interviewer's phrasing and
        matches more loosely.
        """
        hints = set(CONSTRAINT_HINTS.get(key, ()))
        hint_hits = len(words & hints)

        key_words = {w for w in key.split("_") if w not in STOPWORDS}
        key_hits = len(words & key_words)

        reveal_words = cls._words(reveal)
        reveal_hits = len(words & reveal_words)

        return 3.0 * hint_hits + 2.0 * key_hits + 0.5 * reveal_hits


class ScriptedQuestionJudge:
    """A judge that answers from a table. The seam downstream tests drive.

    Slice 3's session tests need clarify→code→run to advance without a matcher
    making judgement calls, or a matcher tweak breaks session tests that are not
    about matching.
    """

    def __init__(self, answers: dict[str, Verdict]) -> None:
        self.answers = answers

    def classify(
        self, question: str, problem: object, context: JudgeContext | None = None
    ) -> Verdict:
        return self.answers.get(
            question, Verdict(matched=None, specificity="named_condition")
        )
