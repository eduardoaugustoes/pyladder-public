"""The session keeps what was actually said, not just what was decided about it.

``Question`` stored ``t``, ``matched`` and ``specificity`` — a timestamp, which
constraint the question hit, and a category label. Not the question. The words
reached the sidecar, were handed to the judge, and were dropped; the app held
them in memory all session and dropped them at the wire. They existed twice at
runtime and survived in neither place.

That is a defect of *purpose*, not of plumbing. The ledger was designed as input
to a scoring formula, so it kept the formula's operands and discarded the
evidence — ``specificity: "named_condition"`` is the judge's verdict about a
question, and nothing can reconstruct the question from it.

What reads this next is not a formula. It is a reviewing agent, after the
session, saying things like *that question was too broad* or *you asked the same
thing three ways*. Every one of those judgements is about the words. A stored
label is the conclusion of an assessment nobody can now check or redo, and a
better reviewer later cannot re-read a session it cannot see.

Same trap as run sources, and the same reason to close it now: a rubric can be
revised against stored history, an uncaptured field cannot.
"""

from __future__ import annotations

import pytest

from pyladder_sidecar.apply_ledger import (
    ApplyLedger,
    Question,
    Reveal,
    ledger_from_dict,
    ledger_to_dict,
)
from pyladder_sidecar.exercise_db import ExerciseDB
from pyladder_sidecar.apply_question_judge import KeywordQuestionJudge
from pyladder_sidecar.server import Server

PROBLEM = "longest-unique-substring"

# One that lands on a withheld constraint, one that hits a planted trap, and one
# that lands on neither. The three branches `_apply_ask` can take — a reviewer
# needs the words on all three, and the branch that returns no reveal is the one
# most likely to drop them.
LANDS = "What if every character is the same?"
HERRING = "Is it case sensitive?"
NEITHER = "What language should I use?"


@pytest.fixture
def server(tmp_path):
    database = ExerciseDB(tmp_path / "transcript.sqlite3")
    database.migrate()
    # The keyword judge here on purpose: these tests are not about
    # judging, and the model judge spawns a `claude` subprocess per
    # question -- real latency and real cost for a verdict never asserted.
    instance = Server(exercise_db=database,
                      question_judge=KeywordQuestionJudge())
    yield instance
    database.close()


def call(server, method, params=None):
    response = server.handle({"id": 1, "method": method, "params": params or {}})
    assert response["ok"], response.get("error")
    return response["result"]


def ask(server, question, session_id="s1", t=10.0):
    return call(server, "apply_ask", {
        "session_id": session_id, "problem_id": PROBLEM, "question": question, "t": t,
    })


def stored(server, session_id="s1"):
    return next(
        entry for entry in server.exercise_db.list_apply_sessions()
        if entry.session_id == session_id
    )


class DescribeTheQuestionsASessionKeeps:
    def it_keeps_the_words_that_were_asked(self, server):
        ask(server, LANDS)
        assert stored(server).questions[0].text == LANDS

    def it_keeps_the_words_of_a_question_that_landed_on_nothing(self, server):
        """The branch a reviewer needs most, and the one that returns no reveal.

        A question that matched nothing is the raw material for "too broad" and
        "you asked the same thing three ways" — precisely the feedback that
        cannot be derived from a match verdict, because there is no match.
        """
        ask(server, NEITHER)
        assert stored(server).questions[0].text == NEITHER

    def it_keeps_the_words_of_a_question_that_hit_a_trap(self, server):
        ask(server, HERRING)
        question = stored(server).questions[0]
        assert question.text == HERRING
        assert question.matched == "red_herring", "the trap verdict must survive too"

    def it_keeps_them_in_the_order_they_were_asked(self, server):
        """A transcript out of order is not a transcript.

        Pace, repetition and "did the answer change the next question" are all
        read from the sequence, not from the set.
        """
        for index, question in enumerate((NEITHER, LANDS, HERRING)):
            ask(server, question, t=float(index * 10))
        assert [q.text for q in stored(server).questions] == [NEITHER, LANDS, HERRING]

    def it_keeps_the_words_alongside_what_the_judge_decided(self, server):
        """Both. The verdict stays useful; it stops being the only record.

        Keeping only the words would trade one lost half for the other — the
        match is what makes a session searchable, and re-deriving it later would
        re-run a judge that has since changed.
        """
        ask(server, LANDS, t=42.0)
        question = stored(server).questions[0]
        assert (question.t, question.matched, question.text) == (
            42.0, "all_same_character", LANDS
        )


class DescribeTheAnswersASessionKeeps:
    def it_keeps_what_the_interviewer_said_back(self, server):
        """Half the exchange, and the half the app never had a chance to forge.

        A reviewer reading "you did not act on what you were told" needs to see
        what the learner was actually told.
        """
        answer = ask(server, LANDS)
        assert stored(server).reveals[0].text == answer["text"]
        assert stored(server).reveals[0].text != ""

    def it_keeps_the_answer_to_a_question_that_revealed_nothing(self, server):
        """A deflection is an exchange.

        Storing reveals only when something was revealed loses every turn where
        the learner asked and got nothing — which is exactly the shape of a
        session that went badly, and the one a reviewer most needs to read.
        """
        answer = ask(server, NEITHER)
        exchange = stored(server).exchanges
        assert [(e.question, e.answer) for e in exchange] == [(NEITHER, answer["text"])]

    def it_keeps_every_turn_of_the_conversation(self, server):
        for index, question in enumerate((NEITHER, LANDS, HERRING)):
            ask(server, question, t=float(index * 10))
        assert [e.question for e in stored(server).exchanges] == [
            NEITHER, LANDS, HERRING
        ]
        assert all(e.answer for e in stored(server).exchanges), (
            "every turn has an answer — the form is uniform by design"
        )


class DescribeStoringAndRereadingATranscript:
    def it_survives_a_round_trip_through_storage(self):
        ledger = ApplyLedger(
            problem_id="p1",
            session_id="s1",
            started_at="2026-09-02T12:00:00Z",
            questions=(Question(t=1.0, matched=None, specificity="broad", text=LANDS),),
            reveals=(Reveal(t=1.0, text="Because it may.", keys=()),),
        )
        again = ledger_from_dict(ledger_to_dict(ledger))
        assert again.questions[0].text == LANDS
        assert again.reveals[0].text == "Because it may."

    def it_reads_a_session_stored_before_the_words_were_kept(self):
        """Every session recorded to date has questions with no ``text`` key.

        They must still load. A reviewer will see them as a session with timings
        and verdicts and no transcript — which is exactly what they are, and far
        better than a crash on the history the ledger exists to preserve.
        """
        old = {
            "problem_id": "p1",
            "session_id": "s1",
            "started_at": "2026-09-02T12:00:00Z",
            "questions": [{"t": 1.0, "matched": "k1", "specificity": "named_condition"}],
        }
        assert ledger_from_dict(old).questions[0].text == ""


class DescribeWhatTheTranscriptMustNotLeak:
    def it_does_not_widen_the_answer_the_learner_receives(self, server):
        """Recording more must not disclose more.

        The reply shape is uniform across all three branches by design (§4): a
        learner who could tell from the reply's *form* whether they hit a real
        constraint would mine the matcher instead of thinking. Storing the words
        server-side changes nothing the learner sees.
        """
        shapes = {frozenset(ask(server, q)) for q in (LANDS, HERRING, NEITHER)}
        assert len(shapes) == 1, f"the reply shape now varies by branch: {shapes}"

    def it_does_not_let_a_client_author_the_transcript(self, server):
        """The words are the evidence, so the server records them, not the app.

        A transcript a client can rewrite is not evidence of anything — and the
        app has already been the source of ledger fields it could not know.
        """
        ask(server, LANDS)
        call(server, "apply_submit", {"ledger": {
            "problem_id": PROBLEM,
            "session_id": "s1",
            "started_at": "2026-09-02T12:00:00Z",
            "questions": [{
                "t": 1.0, "matched": "all_same_character",
                "specificity": "named_condition",
                "text": "something the learner never asked",
            }],
        }})
        assert [q.text for q in stored(server).questions] == [LANDS]

    def it_does_not_let_a_client_author_an_exchange_that_never_happened(self, server):
        """The same rule, on the field that carries the whole conversation.

        Found by mutation: the forgery test above covers `questions` and left
        `exchanges` free, so a client could have supplied a transcript of a
        session it invented while the suite stayed green. A record the client
        can write is not evidence, and this is the field a reviewing agent reads
        most directly.
        """
        ask(server, LANDS)
        call(server, "apply_submit", {"ledger": {
            "problem_id": PROBLEM,
            "session_id": "s1",
            "started_at": "2026-09-02T12:00:00Z",
            "exchanges": [
                {"t": 1.0, "question": "a question never asked",
                 "answer": "an answer never given"},
            ],
        }})
        problem = next(p for p in server.apply_problems if p.id == PROBLEM)
        reveal = next(
            w.reveal for w in problem.withheld if w.key == "all_same_character"
        )
        assert [(e.question, e.answer) for e in stored(server).exchanges] == [
            (LANDS, reveal)
        ]
