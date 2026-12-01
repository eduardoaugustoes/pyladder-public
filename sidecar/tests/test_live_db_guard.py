"""The suite can never open the learner's live DB for writing (constraint C4).

The guard lives in ``conftest.py`` as an autouse fixture, so every test here runs
under it exactly as every other test in the suite does.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path
from urllib.parse import quote, unquote

import pytest

from pyladder_sidecar.exercise_db import ExerciseDB

REPO = Path(__file__).resolve().parents[2]
LIVE = REPO / "sidecar" / "pyladder-exercises.sqlite3"
REPO_ROOT_COPY = REPO / "pyladder-exercises.sqlite3"
# Captured at import, before any fixture patches the module attribute.
UNGUARDED_CONNECT = sqlite3.connect


@pytest.fixture(autouse=True)
def tripwire(monkeypatch):
    """Keep these tests safe even when the guard is broken on purpose.

    The tests below aim at the live DB. If the guard is missing, a test must fail
    without the real file ever being opened, so a red proof costs nothing.
    """
    beneath = sqlite3.connect
    if beneath is not UNGUARDED_CONNECT:
        return

    def refuse(database, *args, **kwargs):
        text = str(database)
        target = Path(unquote(text.removeprefix("file:").split("?")[0])).resolve()
        if target in {LIVE.resolve(), REPO_ROOT_COPY.resolve()} and "mode=ro" not in text:
            pytest.fail("no guard installed: a test reached the live DB")
        return beneath(database, *args, **kwargs)

    monkeypatch.setattr(sqlite3, "connect", refuse)


class DescribeLiveDatabaseGuard:
    def test_refuses_the_live_path(self):
        with pytest.raises(AssertionError, match="live DB"):
            sqlite3.connect(LIVE)

    def test_refuses_the_live_path_as_the_app_launches_it(self, monkeypatch):
        monkeypatch.chdir(REPO / "sidecar")
        with pytest.raises(AssertionError, match="live DB"):
            sqlite3.connect("pyladder-exercises.sqlite3")

    def test_refuses_the_repo_root_copy(self):
        with pytest.raises(AssertionError, match="live DB"):
            sqlite3.connect(str(REPO_ROOT_COPY))

    def test_refuses_exercise_db_on_the_live_path(self):
        with pytest.raises(AssertionError, match="live DB"):
            ExerciseDB(LIVE)

    def test_refuses_a_writable_uri(self):
        with pytest.raises(AssertionError, match="live DB"):
            sqlite3.connect(f"file:{quote(str(LIVE))}?mode=rw", uri=True)

    def test_allows_a_read_only_uri(self):
        if not LIVE.is_file():
            pytest.skip("no live DB on this machine")
        connection = sqlite3.connect(f"file:{quote(str(LIVE))}?mode=ro", uri=True)
        try:
            assert connection.execute("PRAGMA user_version").fetchone() is not None
        finally:
            connection.close()

    def test_allows_any_other_path(self, tmp_path):
        connection = sqlite3.connect(tmp_path / "scratch.sqlite3")
        connection.close()
