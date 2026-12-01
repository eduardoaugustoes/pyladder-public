"""Loading word lists from the data directory."""

from pathlib import Path
from typing import List

DATA = Path(__file__).resolve().parent.parent / "data"


def load_words(filename: str) -> List[str]:
    """Read one word per line from data/<filename>."""
    path = DATA / filename
    with open(path, "r", encoding="utf-8") as handle:
        return [line.strip() for line in handle if line.strip()]
