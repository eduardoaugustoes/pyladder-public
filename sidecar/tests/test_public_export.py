"""``scripts/export-public.sh`` must pass on the tree under test, not only on publish day.

The export's final check (forbidden terms, and a company name outside its
allow-list) used to run only when someone published, so course slices added
three hits that nobody saw until the next publish. Running it here makes the slice that
adds a hit fail its own gate.

The export reads a git tree-ish. The test writes the working tree, new
untracked files included, into a throwaway index (``GIT_INDEX_FILE``) and
exports that tree, so an uncommitted edit and a file not yet added are both
checked, and the real index is never touched.
"""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
SCRIPT = REPO / "scripts" / "export-public.sh"


def _tree_ref(index: Path) -> str:
    env = {**os.environ, "GIT_INDEX_FILE": str(index)}

    def git(*args: str) -> str:
        return subprocess.run(
            ["git", "-C", str(REPO), *args], capture_output=True, text=True, check=True, env=env
        ).stdout.strip()

    git("read-tree", "HEAD")
    git("add", "-A")
    return git("write-tree")


@pytest.mark.skipif(shutil.which("git") is None or not (REPO / ".git").exists(), reason="needs a git checkout")
def test_public_export_finds_no_forbidden_term(tmp_path: Path) -> None:
    result = subprocess.run(
        ["bash", str(SCRIPT), str(tmp_path / "export")],
        capture_output=True,
        text=True,
        env={**os.environ, "EXPORT_REF": _tree_ref(tmp_path / "index")},
        timeout=300,
        check=False,
    )
    assert result.returncode == 0, result.stderr[-4000:]
