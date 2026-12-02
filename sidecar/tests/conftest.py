"""Suite-wide guard: no test may open the learner's live DB (constraint C4).

The live DB holds the learner's real FSRS progress, and nothing can rebuild it. Every
``sqlite3.connect`` made in a test process passes through this guard. It refuses
the live file and the stale repo-root copy, whether they are named by an absolute
path, a cwd-relative path (the app launches the sidecar from ``sidecar/``) or a
URI. A ``mode=ro`` URI is the one exception: it is how a test reads the live DB
as a backup source, and SQLite itself enforces that nothing is written.

Out of reach: subprocesses (``pyladderd``, the ``sqlite3`` CLI). Tests that spawn
them must pass a temp ``--db`` themselves.
"""

from __future__ import annotations

import functools
import importlib.util
import sqlite3
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, unquote

import pytest

REPO = Path(__file__).resolve().parents[2]
LIVE_DATABASES = frozenset(
    path.resolve()
    for path in (REPO / "sidecar" / "pyladder-exercises.sqlite3", REPO / "pyladder-exercises.sqlite3")
)


def _is_read_only_uri(text: str, uri: bool) -> bool:
    if not (uri and text.startswith("file:")):
        return False
    return parse_qs(text.partition("?")[2]).get("mode") == ["ro"]


def _target(text: str, uri: bool) -> Path | None:
    if uri and text.startswith("file:"):
        text = unquote(text.removeprefix("file:").partition("?")[0])
    if text in ("", ":memory:"):
        return None
    return Path(text).resolve()


def refuse_live_database(database: Any, uri: bool = False) -> None:
    """Raise if ``database`` names the live DB in a mode that could write to it."""
    text = database.decode() if isinstance(database, bytes) else str(database)
    if _is_read_only_uri(text, uri):
        return
    if _target(text, uri) in LIVE_DATABASES:
        raise AssertionError(
            f"a test tried to open the live DB {text!r}; point it at a tmp_path DB "
            "(read-only access needs a 'file:...?mode=ro' URI with uri=True)"
        )


def pytest_addoption(parser: pytest.Parser) -> None:
    parser.addoption(
        "--regen-goldens",
        action="store_true",
        help="rewrite tests/goldens/ from the current code. FORBIDDEN during Phases 1-2 of "
        "the multi-language plan: there a changed golden is a regression, not a re-record.",
    )


@pytest.fixture(autouse=True)
def live_database_guard(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    unguarded = sqlite3.connect

    def guarded(database: Any, *args: Any, **kwargs: Any) -> sqlite3.Connection:
        refuse_live_database(database, bool(kwargs.get("uri", False)))
        return unguarded(database, *args, **kwargs)

    monkeypatch.setattr(sqlite3, "connect", guarded)
    yield


def _verify_briefings(language: str) -> dict[str, Any]:
    """Load a fresh ``tools/verify_briefings.py`` for ``language`` and run it."""
    from pyladder_sidecar.languages import resolve

    spec = importlib.util.spec_from_file_location(
        f"verify_briefings_session_{language}", REPO / "sidecar" / "tools" / "verify_briefings.py"
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    if language != "python":
        module._use(resolve(language))
    report: dict[str, Any] = module.verify()
    return report


@pytest.fixture(scope="session")
def verified_briefings() -> Callable[[str], dict[str, Any]]:
    """The real curriculum's briefing report per language, verified once a session.

    Running every PHP block takes over a minute, and two modules assert on the
    same report (``test_briefing_code``, ``test_concept_tools_per_language``).
    """
    return functools.cache(_verify_briefings)
