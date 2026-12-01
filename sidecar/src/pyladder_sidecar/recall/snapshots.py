"""Vendored file snapshots (engine item E18): pinned public files for capstone cards.

A capstone card quotes a real public file (course design section 5). The owner's
rule (decision Q9) is "excerpts only with licence headers, else links", so:

* each file is shipped exactly as it sits upstream at one commit, beside its
  licence file, under ``<curriculum root>/snapshots/<dir>/``;
* ``snapshots.json`` records the repo, the full commit, and the git blob id of
  both files. A blob id is what ``git hash-object`` prints and what GitHub
  reports for that path at that commit, so anyone can check the pin upstream,
  and a changed byte stops the snapshot from loading. That is what makes the
  files read-only: an edit is refused, never quietly shipped;
* a file under ``snapshots/`` that no entry lists is refused too, so nothing
  unpinned can ride along;
* only licences that allow redistribution of excerpts are accepted; anything
  else must be a link in the card, not a snapshot;
* every excerpt a card shows opens with a header naming the repo, a permalink
  to the exact lines at the pinned commit, and the copyright line and licence.
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

MANIFEST = "snapshots.json"

# The cap on what a card may quote, so a card shows an excerpt, never a file.
MAX_EXCERPT_LINES = 60

# Licences whose terms allow shipping an excerpt with its notice (Q9).
REDISTRIBUTABLE = frozenset({"MIT", "BSD-2-Clause", "BSD-3-Clause", "Apache-2.0"})

FIELDS = (
    "id", "repo", "commit", "dir", "path", "blob",
    "licence", "licence_path", "licence_blob", "copyright",
)
OPTIONAL_FIELDS = frozenset({"used_by"})

_ID = re.compile(r"^[a-z0-9][a-z0-9-]*$")
_DIR = re.compile(r"^[a-z0-9][a-z0-9.-]*$")
_REPO = re.compile(r"^https://github\.com/([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+)$")
_SHA1 = re.compile(r"^[0-9a-f]{40}$")


class SnapshotError(Exception):
    """A snapshot that cannot be shown as pinned. Names the entry and the rule."""


@dataclass(frozen=True)
class Snapshot:
    id: str
    repo: str
    commit: str
    dir: str
    path: str
    licence: str
    copyright: str
    lines: tuple[str, ...]

    @property
    def slug(self) -> str:
        """``owner/name`` of the repo."""
        return self.repo.removeprefix("https://github.com/")


def git_blob_id(data: bytes) -> str:
    """The id ``git hash-object`` gives these bytes."""
    return hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()


def _relative(value: object, where: str, field: str) -> PurePosixPath:
    if not isinstance(value, str) or not value:
        raise SnapshotError(f"{where}: {field} must be a non-empty relative path")
    path = PurePosixPath(value)
    if path.is_absolute() or ".." in path.parts or "\\" in value:
        raise SnapshotError(f"{where}: {field} {value!r} must stay inside the snapshot")
    return path


def _verified(file: Path, blob: object, where: str, field: str) -> bytes:
    if not file.is_file():
        raise SnapshotError(f"{where}: {field} {file.name} is missing")
    data = file.read_bytes()
    if not isinstance(blob, str) or not _SHA1.match(blob):
        raise SnapshotError(f"{where}: the blob id for {field} must be 40 hex digits")
    if git_blob_id(data) != blob:
        raise SnapshotError(
            f"{where}: {file.as_posix()} does not match its pinned blob {blob}; "
            "a snapshot is read-only, so re-vendor it from upstream instead of editing it"
        )
    return data


def _entry(raw: object, directory: Path, listed: set[Path]) -> Snapshot:
    if not isinstance(raw, dict):
        raise SnapshotError(f"{MANIFEST}: every entry must be an object")
    where = f"{MANIFEST}: snapshot {raw.get('id')!r}"
    missing = [field for field in FIELDS if field not in raw]
    if missing:
        raise SnapshotError(f"{where}: missing {missing}")
    unknown = set(raw) - set(FIELDS) - OPTIONAL_FIELDS
    if unknown:
        raise SnapshotError(f"{where}: unknown fields {sorted(unknown)}")
    if not isinstance(raw["id"], str) or not _ID.match(raw["id"]):
        raise SnapshotError(f"{where}: id must be lowercase words joined by '-'")
    repo = raw["repo"]
    if not isinstance(repo, str) or not _REPO.match(repo):
        raise SnapshotError(f"{where}: repo must be https://github.com/<owner>/<name>")
    if not isinstance(raw["commit"], str) or not _SHA1.match(raw["commit"]):
        raise SnapshotError(f"{where}: commit must be the full 40-digit hash")
    if not isinstance(raw["dir"], str) or not _DIR.match(raw["dir"]):
        raise SnapshotError(f"{where}: dir must be one lowercase folder name")
    if raw["licence"] not in REDISTRIBUTABLE:
        raise SnapshotError(
            f"{where}: licence {raw['licence']!r} is not one that allows excerpts "
            f"({sorted(REDISTRIBUTABLE)}); link to the file instead"
        )

    root = directory / raw["dir"]
    path = _relative(raw["path"], where, "path")
    licence_path = _relative(raw["licence_path"], where, "licence_path")
    data = _verified(root / path, raw["blob"], where, "path")
    licence_text = _verified(root / licence_path, raw["licence_blob"], where, "licence_path")
    listed.update({(root / path).resolve(), (root / licence_path).resolve()})

    copyright = raw["copyright"]
    if (
        not isinstance(copyright, str)
        or not copyright.strip()
        or copyright not in licence_text.decode("utf-8")
    ):
        raise SnapshotError(f"{where}: copyright must be a line of its licence file")

    return Snapshot(
        id=raw["id"],
        repo=repo,
        commit=raw["commit"],
        dir=raw["dir"],
        path=path.as_posix(),
        licence=raw["licence"],
        copyright=copyright,
        lines=tuple(data.decode("utf-8").splitlines()),
    )


def load_snapshots(directory: Path) -> dict[str, Snapshot]:
    """Every snapshot under ``directory``, each verified against its pin."""
    manifest = directory / MANIFEST
    try:
        raw = json.loads(manifest.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise SnapshotError(f"{manifest}: unreadable — {exc}") from exc
    entries = raw.get("snapshots") if isinstance(raw, dict) else None
    if not isinstance(entries, list):
        raise SnapshotError(f"{manifest}: needs a 'snapshots' list")

    listed: set[Path] = {manifest.resolve()}
    snapshots: dict[str, Snapshot] = {}
    for entry in entries:
        snapshot = _entry(entry, directory, listed)
        if snapshot.id in snapshots:
            raise SnapshotError(f"{MANIFEST}: duplicate snapshot id {snapshot.id!r}")
        snapshots[snapshot.id] = snapshot

    for file in sorted(directory.rglob("*")):
        if file.is_file() and file.resolve() not in listed:
            raise SnapshotError(
                f"{file.relative_to(directory).as_posix()} is not listed in {MANIFEST}; "
                "every shipped file must be pinned"
            )
    return snapshots


def excerpt(snapshot: Snapshot, start: int, end: int) -> str:
    """Lines ``start``..``end`` (1-based, inclusive) under their licence header."""
    count = end - start + 1
    if not 1 <= start <= end <= len(snapshot.lines):
        raise SnapshotError(
            f"snapshot {snapshot.id!r}: lines {start}-{end} are outside its "
            f"{len(snapshot.lines)} lines"
        )
    if count > MAX_EXCERPT_LINES:
        raise SnapshotError(
            f"snapshot {snapshot.id!r}: lines {start}-{end} quote {count} lines; "
            f"an excerpt is at most {MAX_EXCERPT_LINES}"
        )
    header = [
        f"// {snapshot.slug}, {snapshot.path}, lines {start}-{end}",
        f"// {snapshot.repo}/blob/{snapshot.commit}/{snapshot.path}#L{start}-L{end}",
        f"// {snapshot.copyright}. {snapshot.licence} licence.",
    ]
    return "\n".join(header + list(snapshot.lines[start - 1 : end]))


def snapshots_dir(deck_path: Path) -> Path:
    """The snapshots folder of the curriculum root a deck file belongs to."""
    return deck_path.parent.parent / "snapshots"


def reference_range(reference: object) -> tuple[str, int, int] | None:
    """``(id, first, last)`` from a card's ``snapshot`` field, or None if malformed.

    The field is ``{"id": <snapshot id>, "lines": [first, last]}``, nothing else.
    """
    if not isinstance(reference, dict) or set(reference) != {"id", "lines"}:
        return None
    snapshot_id, lines = reference["id"], reference["lines"]
    if not isinstance(snapshot_id, str) or not isinstance(lines, list) or len(lines) != 2:
        return None
    if not all(isinstance(n, int) and not isinstance(n, bool) for n in lines):
        return None
    return snapshot_id, lines[0], lines[1]
