#!/usr/bin/env python3
"""Deck names are unique across every registered language (spec §5.1).

RECALL is shared: the app shows every language's decks in one list and routes
each call to a deck's home by its name alone (``card_key`` is
``"<deck>/<id>"``). Two languages holding a deck of the same name would make
that routing ambiguous, so the app refuses to merge, and this tool says which
files clash before the app has to.

Usage: ``validate_deck_names.py [--registry PATH]``. Exit 0 when every name is
unique, 1 on a clash.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from pyladder_sidecar.languages import RegistryError, load_registry


def deck_homes(registry: Path | None = None) -> dict[str, list[tuple[str, Path]]]:
    """Every deck name, with each (language, file) that declares it."""
    homes: dict[str, list[tuple[str, Path]]] = {}
    for language in load_registry(registry).values():
        decks_dir = language.curriculum.decks_dir()
        for path in sorted(decks_dir.glob("*.json")) if decks_dir.is_dir() else []:
            name = json.loads(path.read_text(encoding="utf-8")).get("deck")
            homes.setdefault(str(name), []).append((language.id, path))
    return homes


def clashes(registry: Path | None = None) -> dict[str, list[tuple[str, Path]]]:
    """The deck names declared more than once, across or within languages."""
    return {name: owners for name, owners in deck_homes(registry).items() if len(owners) > 1}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--registry", type=Path, default=None,
                        help="language registry file (default curriculum/languages.json)")
    args = parser.parse_args(argv)
    try:
        found = clashes(args.registry)
        total = len(deck_homes(args.registry))
    except RegistryError as error:
        print(f"error: {error}", file=sys.stderr)
        return 2
    if found:
        for name, owners in sorted(found.items()):
            where = ", ".join(f"{language}: {path}" for language, path in owners)
            print(f"deck {name!r} is declared {len(owners)} times: {where}", file=sys.stderr)
        return 1
    print(f"{total} deck name(s): all unique across the registry")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
