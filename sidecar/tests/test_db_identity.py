"""A DB knows its language, and only one sidecar serves it at a time (C3, C6).

The mark lives in ``pyladder_meta``, outside the SCHEMA_VERSION gate. The lock is
an ``flock`` on ``<db>.lock`` that the kernel releases when the process dies, so
the app's relaunch of a dead child is never refused.
"""

from __future__ import annotations

import signal
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest

from pyladder_sidecar.exercise_db import (
    SCHEMA_VERSION,
    ExerciseDB,
    WrongLanguageDatabase,
)

SIDECAR = Path(__file__).resolve().parents[1]


def migrated(path: Path, expected_language: str = "python") -> ExerciseDB:
    database = ExerciseDB(path, expected_language=expected_language)
    database.migrate()
    return database


def drop_mark(path: Path) -> None:
    """Make a DB look like one written before the mark existed."""
    connection = sqlite3.connect(path)
    with connection:
        connection.execute("DROP TABLE pyladder_meta")
    connection.close()


def spawn(db: Path) -> subprocess.Popen[str]:
    return subprocess.Popen(
        [sys.executable, "-m", "pyladder_sidecar.server", "--db", str(db)],
        cwd=SIDECAR,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )


def wait_ready(process: subprocess.Popen[str]) -> None:
    assert process.stdout is not None
    line = process.stdout.readline()
    assert '"ready"' in line, f"no handshake; stderr: {process.stderr.read() if process.stderr else ''}"


def stop(process: subprocess.Popen[str]) -> None:
    if process.stdin is not None:
        process.stdin.close()
    process.wait(timeout=15)


class DescribeTheLanguageMark:
    def it_marks_a_new_db_with_the_language_being_served(self, tmp_path):
        database = migrated(tmp_path / "new.sqlite3", expected_language="php")
        try:
            assert database.language() == "php"
        finally:
            database.close()

    def it_marks_an_unmarked_db_with_atoms_as_python(self, tmp_path):
        path = tmp_path / "old.sqlite3"
        migrated(path).close()
        drop_mark(path)

        database = migrated(path)
        try:
            assert database.language() == "python"
            assert database.schema_version() == SCHEMA_VERSION
        finally:
            database.close()

    def it_treats_an_unmarked_db_with_atoms_as_python_even_when_serving_another(self, tmp_path):
        path = tmp_path / "old.sqlite3"
        migrated(path).close()
        drop_mark(path)

        database = ExerciseDB(path, expected_language="php")
        with pytest.raises(WrongLanguageDatabase) as raised:
            database.migrate()
        database.close()
        assert (raised.value.marked, raised.value.expected) == ("python", "php")

    def it_refuses_a_db_marked_for_another_language_before_writing_to_it(self, tmp_path):
        path = tmp_path / "php.sqlite3"
        connection = sqlite3.connect(path)
        with connection:
            connection.execute("CREATE TABLE pyladder_meta (key TEXT PRIMARY KEY, value TEXT)")
            connection.execute("INSERT INTO pyladder_meta VALUES ('language', 'php')")
        connection.close()

        database = ExerciseDB(path)
        with pytest.raises(WrongLanguageDatabase):
            database.migrate()
        tables = {row[0] for row in database.connection.execute("SELECT name FROM sqlite_master")}
        database.close()
        assert tables == {"pyladder_meta", "sqlite_autoindex_pyladder_meta_1"}

    def it_keeps_the_mark_across_reopens(self, tmp_path):
        path = tmp_path / "db.sqlite3"
        migrated(path).close()
        database = migrated(path)
        try:
            rows = database.connection.execute("SELECT key, value FROM pyladder_meta").fetchall()
        finally:
            database.close()
        assert rows == [("language", "python")]


class DescribeTheSidecarProcess:
    def it_exits_with_a_message_not_a_traceback_on_a_wrong_language_db(self, tmp_path):
        path = tmp_path / "php.sqlite3"
        migrated(path, expected_language="php").close()

        process = spawn(path)
        stdout, stderr = process.communicate(timeout=60)

        assert process.returncode == 4
        assert stdout == ""
        assert "belongs to language 'php', not 'python'" in stderr
        assert "Traceback" not in stderr

    def it_refuses_a_second_sidecar_on_the_same_db(self, tmp_path):
        path = tmp_path / "db.sqlite3"
        first = spawn(path)
        try:
            wait_ready(first)
            second = spawn(path)
            stdout, stderr = second.communicate(timeout=60)
            assert second.returncode == 3
            assert stdout == ""
            assert "another pyladderd already serves" in stderr
        finally:
            stop(first)

    def it_lets_a_relaunch_in_after_the_holder_is_killed(self, tmp_path):
        path = tmp_path / "db.sqlite3"
        first = spawn(path)
        wait_ready(first)
        first.send_signal(signal.SIGKILL)
        first.wait(timeout=15)

        relaunched = spawn(path)
        try:
            wait_ready(relaunched)
        finally:
            stop(relaunched)

    def it_serves_two_dbs_side_by_side(self, tmp_path):
        python = spawn(tmp_path / "python.sqlite3")
        other = spawn(tmp_path / "other.sqlite3")
        try:
            wait_ready(python)
            wait_ready(other)
        finally:
            stop(python)
            stop(other)
