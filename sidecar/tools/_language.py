"""The one ``--language`` resolver every curriculum tool goes through (C8).

``--language ID`` (default ``python``) looks the language up in the registry
(``curriculum/languages.json``, or ``--registry PATH``) and gives its curriculum
root, its DB and its plug-in id. Each tool keeps its module-level Python paths
as defaults, so with neither flag nothing moves; naming a language or a registry
rebinds them (:func:`explicit`).

:func:`checked` refuses a DB marked for another language. Tools never call
``migrate()``, which is the only place the sidecar enforces the mark, so a tool
that skipped this check could write Python atoms into a PHP DB.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from pyladder_sidecar.exercise_db import DEFAULT_LANGUAGE, WrongLanguageDatabase
from pyladder_sidecar.languages import (
    Language,
    RegistryError,
    check_mark,
    load_registry,
    resolve,
)

__all__ = [
    "DEFAULT_LANGUAGE",
    "Language",
    "add_arguments",
    "checked",
    "explicit",
    "from_args",
    "load_registry",
]


def add_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--language", default=DEFAULT_LANGUAGE,
                        help=f"language id from the registry (default {DEFAULT_LANGUAGE})")
    parser.add_argument("--registry", type=Path, default=None,
                        help="language registry file (default curriculum/languages.json)")


def from_args(args: argparse.Namespace) -> Language:
    try:
        return resolve(args.language, args.registry)
    except RegistryError as error:
        raise SystemExit(f"error: {error}") from error


def explicit(args: argparse.Namespace) -> bool:
    """Whether the caller named a language or registry, so the tool's paths must follow it."""
    return args.language != DEFAULT_LANGUAGE or args.registry is not None


def checked(database: Path, language: Language | str) -> Path:
    """``database``, once it is shown not to belong to another language."""
    expected = language if isinstance(language, str) else language.id
    try:
        check_mark(Path(database), expected)
    except WrongLanguageDatabase as error:
        raise SystemExit(f"refusing: {error}") from error
    return Path(database)
