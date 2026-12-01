"""Vendored file snapshots (engine item E18): pinned public files for capstone cards.

A capstone card quotes a real public file (course design section 5). The owner's
rule for that (decision Q9) is "excerpts only with licence headers, else links".
So a snapshot is shipped byte-for-byte as it sits upstream at one commit, and
every excerpt a card shows opens with the repo URL, the commit and the licence.

Three promises, each with a test that breaks without it:

``read-only``     the manifest stores each file's git blob id; a changed byte, or
                  a file nobody listed, stops the deck from loading
``provenance``    the header names the repo, the full commit (as a permalink to
                  the exact lines) and the licence with its copyright line
``excerpt``       a card shows a bounded line range that exists in the file
"""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest

from pyladder_sidecar.recall.deck import load_deck
from pyladder_sidecar.recall.reveal import card_question
from pyladder_sidecar.recall.snapshots import (
    MAX_EXCERPT_LINES,
    SnapshotError,
    excerpt,
    git_blob_id,
    load_snapshots,
)

REPO = Path(__file__).resolve().parents[2]
PHP_SNAPSHOTS = REPO / "curriculum" / "languages" / "php" / "snapshots"
SEMVER_COMMIT = "e6f8ac797a0cb36d71d8aaf8388798dadb431c97"

_spec = importlib.util.spec_from_file_location(
    "validate_decks", REPO / "sidecar" / "tools" / "validate_decks.py"
)
assert _spec is not None and _spec.loader is not None
validate_decks = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(validate_decks)

SOURCE = "".join(f"line {n}\n" for n in range(1, 21))
LICENCE = "Copyright (c) 2024 Example\n\nPermission is hereby granted.\n"


def an_entry(**overrides: object) -> dict[str, object]:
    entry: dict[str, object] = {
        "id": "example-lib",
        "repo": "https://github.com/example/lib",
        "commit": "a" * 40,
        "dir": "example-lib-aaaaaaa",
        "path": "src/Lib.php",
        "blob": git_blob_id(SOURCE.encode()),
        "licence": "MIT",
        "licence_path": "LICENSE",
        "licence_blob": git_blob_id(LICENCE.encode()),
        "copyright": "Copyright (c) 2024 Example",
    }
    entry.update(overrides)
    return entry


def write_snapshots(root: Path, *entries: dict[str, object]) -> Path:
    """A curriculum root holding one snapshot and an empty decks folder."""
    snapshots = root / "snapshots"
    files = snapshots / "example-lib-aaaaaaa"
    (files / "src").mkdir(parents=True)
    (files / "src" / "Lib.php").write_text(SOURCE, encoding="utf-8")
    (files / "LICENSE").write_text(LICENCE, encoding="utf-8")
    manifest = {"snapshots": list(entries) if entries else [an_entry()]}
    (snapshots / "snapshots.json").write_text(json.dumps(manifest), encoding="utf-8")
    (root / "decks").mkdir()
    return snapshots


def a_card(card_id: str = "c1", **overrides: object) -> dict[str, object]:
    card: dict[str, object] = {
        "id": card_id,
        "shape": "distinction",
        "front": f"What does this return? ({card_id})",
        "back": "The answer, stated plainly.",
        "options": ["Option one here", "Option two here", "Option three er"],
        "answer": 0,
        "why": ["Correct. Because.", "No, because that.", "No, because this."],
        "snapshot": {"id": "example-lib", "lines": [3, 5]},
    }
    card.update(overrides)
    return card


def write_deck(root: Path, *cards: dict[str, object]) -> Path:
    path = root / "decks" / "deck.json"
    deck = {"deck": "d", "title": "T", "cards": list(cards) or [a_card()]}
    path.write_text(json.dumps(deck), encoding="utf-8")
    return path


class DescribeTheBlobId:
    def it_matches_git_hash_object(self):
        """`printf 'hello\\n' | git hash-object --stdin` prints this id."""
        assert git_blob_id(b"hello\n") == "ce013625030ba8dba906f756967f9e9ca394464a"


class DescribeLoadingTheManifest:
    def it_loads_a_clean_snapshot(self, tmp_path):
        snapshots = load_snapshots(write_snapshots(tmp_path))
        assert set(snapshots) == {"example-lib"}
        assert snapshots["example-lib"].lines == tuple(SOURCE.splitlines())

    def it_refuses_a_changed_byte(self, tmp_path):
        directory = write_snapshots(tmp_path)
        target = directory / "example-lib-aaaaaaa" / "src" / "Lib.php"
        target.write_text(SOURCE.replace("line 4", "line four"), encoding="utf-8")
        with pytest.raises(SnapshotError, match="src/Lib.php.*blob"):
            load_snapshots(directory)

    def it_refuses_a_changed_licence(self, tmp_path):
        directory = write_snapshots(tmp_path)
        (directory / "example-lib-aaaaaaa" / "LICENSE").write_text("All rights reserved.\n")
        with pytest.raises(SnapshotError, match="LICENSE.*blob"):
            load_snapshots(directory)

    def it_refuses_a_file_nobody_listed(self, tmp_path):
        directory = write_snapshots(tmp_path)
        (directory / "example-lib-aaaaaaa" / "src" / "Extra.php").write_text("<?php\n")
        with pytest.raises(SnapshotError, match="Extra.php.*not listed"):
            load_snapshots(directory)

    @pytest.mark.parametrize(
        ("field", "value", "words"),
        [
            ("licence", "GPL-3.0-only", "licence"),
            ("repo", "https://gitlab.com/example/lib", "repo"),
            ("commit", "e6f8ac7", "commit"),
            ("path", "../outside.php", "path"),
            ("path", "/etc/passwd", "path"),
            ("dir", "a/b", "dir"),
            ("copyright", "Copyright (c) 1999 Someone Else", "copyright"),
            ("copyright", "", "copyright"),
        ],
    )
    def it_refuses_a_bad_field(self, tmp_path, field, value, words):
        directory = write_snapshots(tmp_path, an_entry(**{field: value}))
        with pytest.raises(SnapshotError, match=words):
            load_snapshots(directory)

    def it_refuses_a_missing_field(self, tmp_path):
        entry = an_entry()
        del entry["licence_blob"]
        with pytest.raises(SnapshotError, match="licence_blob"):
            load_snapshots(write_snapshots(tmp_path, entry))

    def it_refuses_a_duplicate_id(self, tmp_path):
        with pytest.raises(SnapshotError, match="duplicate"):
            load_snapshots(write_snapshots(tmp_path, an_entry(), an_entry()))


class DescribeAnExcerpt:
    def it_opens_with_repo_commit_and_licence(self, tmp_path):
        snapshot = load_snapshots(write_snapshots(tmp_path))["example-lib"]
        header = excerpt(snapshot, 3, 5).splitlines()[:3]
        assert header == [
            "// example/lib, src/Lib.php, lines 3-5",
            f"// https://github.com/example/lib/blob/{'a' * 40}/src/Lib.php#L3-L5",
            "// Copyright (c) 2024 Example. MIT licence.",
        ]

    def it_quotes_the_lines_unchanged(self, tmp_path):
        snapshot = load_snapshots(write_snapshots(tmp_path))["example-lib"]
        assert excerpt(snapshot, 3, 5).splitlines()[3:] == ["line 3", "line 4", "line 5"]

    @pytest.mark.parametrize(
        ("start", "end"),
        [(0, 2), (5, 3), (19, 21), (1, MAX_EXCERPT_LINES + 1)],
    )
    def it_refuses_a_range_outside_the_file_or_too_long(self, tmp_path, start, end):
        snapshot = load_snapshots(write_snapshots(tmp_path))["example-lib"]
        with pytest.raises(SnapshotError):
            excerpt(snapshot, start, end)


class DescribeTheDeckGate:
    def it_accepts_a_card_that_quotes_a_snapshot(self, tmp_path):
        write_snapshots(tmp_path)
        assert validate_decks.check_deck(write_deck(tmp_path), False) == []

    @pytest.mark.parametrize(
        ("snapshot", "words"),
        [
            ({"id": "nope", "lines": [1, 2]}, "unknown snapshot"),
            ({"id": "example-lib", "lines": [18, 25]}, "lines"),
            ({"id": "example-lib", "lines": [5, 3]}, "lines"),
            ({"id": "example-lib", "lines": [1]}, "lines"),
            ({"id": "example-lib", "lines": [True, 2]}, "lines"),
            ({"id": "example-lib"}, "lines"),
            ("example-lib", "snapshot"),
            ({"id": "example-lib", "lines": [1, 2], "extra": 1}, "snapshot"),
        ],
    )
    def it_names_the_card_for_a_bad_reference(self, tmp_path, snapshot, words):
        write_snapshots(tmp_path)
        problems = validate_decks.check_deck(write_deck(tmp_path, a_card(snapshot=snapshot)), False)
        assert problems and all("card 'c1'" in p for p in problems)
        assert any(words in p for p in problems), problems

    def it_reports_a_tampered_snapshot_against_the_deck(self, tmp_path):
        directory = write_snapshots(tmp_path)
        (directory / "example-lib-aaaaaaa" / "src" / "Lib.php").write_text("changed\n")
        problems = validate_decks.check_deck(write_deck(tmp_path), False)
        assert any("blob" in p for p in problems), problems

    def it_refuses_a_cloze_blank_the_excerpt_gives_away(self, tmp_path):
        write_snapshots(tmp_path)
        card = a_card(shape="cloze", blank="line 4", back="It is line 4.")
        for field in ("options", "answer", "why"):
            del card[field]
        problems = validate_decks.check_deck(write_deck(tmp_path, card), False)
        assert any("excerpt" in p for p in problems), problems


class DescribeLoadingACardWithASnapshot:
    def it_shows_the_excerpt_under_the_authored_front(self, tmp_path):
        directory = write_snapshots(tmp_path)
        card = load_deck(write_deck(tmp_path)).cards[0]
        snapshot = load_snapshots(directory)["example-lib"]
        assert card.front == "What does this return? (c1)\n\n" + excerpt(snapshot, 3, 5)
        assert card_question(card)["front"] == card.front

    def it_leaves_a_plain_card_alone(self, tmp_path):
        write_snapshots(tmp_path)
        plain = a_card()
        del plain["snapshot"]
        assert load_deck(write_deck(tmp_path, plain)).cards[0].front == plain["front"]


class DescribeTheShippedPhpSnapshots:
    def it_loads_and_every_file_matches_its_pinned_blob(self):
        snapshots = load_snapshots(PHP_SNAPSHOTS)
        assert "composer-semver-version-parser" in snapshots

    def it_pins_the_c1_file_of_the_course_design(self):
        """Course design section 5, C1: composer/semver @ e6f8ac7,
        `src/VersionParser.php` (607 lines), `normalize()` at line 124."""
        snapshot = load_snapshots(PHP_SNAPSHOTS)["composer-semver-version-parser"]
        assert snapshot.repo == "https://github.com/composer/semver"
        assert snapshot.commit == SEMVER_COMMIT
        assert snapshot.path == "src/VersionParser.php"
        assert snapshot.licence == "MIT"
        assert len(snapshot.lines) == 607
        assert "public function normalize(" in snapshot.lines[124 - 1]

    def it_caps_an_excerpt_even_inside_a_long_file(self):
        snapshot = load_snapshots(PHP_SNAPSHOTS)["composer-semver-version-parser"]
        assert len(excerpt(snapshot, 1, MAX_EXCERPT_LINES).splitlines()) == MAX_EXCERPT_LINES + 3
        with pytest.raises(SnapshotError, match="at most"):
            excerpt(snapshot, 1, MAX_EXCERPT_LINES + 1)

    def it_ships_the_upstream_bytes(self):
        """The blob ids GitHub reports for these paths at the pinned commit
        (contents API, `sha` field), so the manifest cannot drift from upstream
        by editing both the file and its recorded id."""
        snapshot = load_snapshots(PHP_SNAPSHOTS)["composer-semver-version-parser"]
        root = PHP_SNAPSHOTS / snapshot.dir
        assert git_blob_id((root / "src/VersionParser.php").read_bytes()) == (
            "6a7473acc282470552220cf561b6358189c07ec6"
        )
        assert git_blob_id((root / "LICENSE").read_bytes()) == (
            "466975862624c73fa7ba3d55e0e05f7be6d6e0a6"
        )
