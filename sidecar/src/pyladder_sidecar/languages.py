"""The language registry: which languages exist, and where each one lives (spec §5.1).

A language is a curriculum root, a DB and a plug-in that travel together. The
registry, ``curriculum/languages.json``, lists them. Its relative paths resolve
against the registry file's own folder and never against the working directory
(C3): the app launches the sidecar from ``sidecar/`` and a tool may run from
anywhere, so a cwd-relative path would point two callers at two DBs.

:func:`check_mark` is the read-only half of ``ExerciseDB._ensure_language_mark``.
Tools open a DB without ``migrate()``, which is where the mark is enforced, so
they ask here first (C8).
"""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import quote

from pyladder_sidecar import plugins
from pyladder_sidecar.curriculum_root import CurriculumRoot, default_root
from pyladder_sidecar.exercise_db import DEFAULT_LANGUAGE, WrongLanguageDatabase

REGISTRY_FILENAME = "languages.json"


class RegistryError(Exception):
    """The registry is missing, malformed, or does not name the language asked for."""


@dataclass(frozen=True)
class Language:
    id: str
    title: str
    plugin: str
    curriculum: CurriculumRoot
    database: Path
    trusted_hosts: tuple[str, ...]


def default_registry_path() -> Path:
    return default_root().root / REGISTRY_FILENAME


def load_registry(path: Path | None = None) -> dict[str, Language]:
    """Every registered language by id, with absolute paths."""
    registry_path = (path or default_registry_path()).resolve()
    try:
        raw = json.loads(registry_path.read_text(encoding="utf-8"))
    except FileNotFoundError as error:
        raise RegistryError(f"no language registry at {registry_path}") from error
    languages: dict[str, Language] = {}
    for entry in raw.get("languages", []):
        language = _language(entry, registry_path.parent)
        if language.id in languages:
            raise RegistryError(f"{registry_path}: language {language.id!r} is listed twice")
        languages[language.id] = language
    return languages


def resolve(language_id: str = DEFAULT_LANGUAGE, path: Path | None = None) -> Language:
    languages = load_registry(path)
    if language_id not in languages:
        known = ", ".join(sorted(languages)) or "none"
        raise RegistryError(f"unknown language {language_id!r} (registered: {known})")
    return languages[language_id]


def _language(entry: dict[str, Any], base: Path) -> Language:
    language_id = str(entry["id"])
    plugin = str(entry["plugin"])
    if plugin not in plugins.REGISTRY:
        raise RegistryError(f"language {language_id!r} names unknown plug-in {plugin!r}")
    return Language(
        id=language_id,
        title=str(entry["title"]),
        plugin=plugin,
        curriculum=CurriculumRoot(
            root=(base / entry["curriculum_root"]).resolve(),
            subjects=frozenset(entry["subjects"]),
            rungs=entry.get("rungs") is True,
        ),
        database=(base / entry["database"]).resolve(),
        trusted_hosts=tuple(entry.get("trusted_hosts", ())),
    )


def marked_language(database: Path) -> str | None:
    """The language ``database`` belongs to, read without writing anything.

    Mirrors the rule ``migrate()`` applies: a mark wins; an unmarked DB with
    atoms predates the mark and is Python; an unmarked DB without atoms (or no
    file at all) belongs to nobody yet, so ``None``.
    """
    if not database.is_file():
        return None
    connection = sqlite3.connect(f"file:{quote(str(database.resolve()))}?mode=ro", uri=True)
    try:
        tables = {row[0] for row in connection.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table'")}
        if "pyladder_meta" in tables:
            row = connection.execute(
                "SELECT value FROM pyladder_meta WHERE key = 'language'").fetchone()
            if row is not None:
                return str(row[0])
        if "atoms" in tables and connection.execute("SELECT 1 FROM atoms LIMIT 1").fetchone():
            return DEFAULT_LANGUAGE
        return None
    finally:
        connection.close()


def check_mark(database: Path, expected: str) -> None:
    """Raise :class:`WrongLanguageDatabase` if ``database`` belongs to another language."""
    marked = marked_language(database)
    if marked is not None and marked != expected:
        raise WrongLanguageDatabase(database, marked, expected)
