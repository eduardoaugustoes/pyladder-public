"""The ladder's closed vocabularies: category, track, tier.

These three fields group atoms, and `atomctl`'s gate says nothing about them --
it proves an atom is gradeable, not that it is filed correctly. So
`category: "algorithms"` once shipped beside the existing `"Algorithms & DSA"`,
splitting 145 atoms from 3.

**A near-duplicate is worse than a plainly wrong value.** Both look right in
isolation; only a grouped count reveals the fork, and by then the atoms are
committed and synced. These tests are the grouped count, run on every commit.

They are deliberately written against the JSON rather than the database, because
the JSON is the source of truth and the DB is a cache rebuilt from it.
"""

from __future__ import annotations

import json
from collections import Counter
from pathlib import Path

import pytest

from pyladder_sidecar.languages import resolve

ATOMS = Path(__file__).resolve().parents[2] / "curriculum" / "atoms-live.json"

#: The values in use, stated explicitly rather than derived from the file.
#:
#: Deriving them would make the test vacuous: any new value would simply join
#: the set it is checked against, which is precisely the failure being guarded.
#: Adding a genuinely new category means editing this list, and that edit is the
#: deliberate decision the check exists to force.
PYTHON_CATEGORIES = {
    "Agentic & Reliability",
    "Algorithms & DSA",
    "Control Flow & Functions",
    "Correctness & Testing",
    "Data Analysis",
    "Data Structures",
    "Decorators & Patterns",
    "HTTP & API Integration",
    "Object-Oriented Python",
    "Standard Library",
    "Strings",
    "Syntax & Literals",
    "Typing",
}

PYTHON_TRACKS = {"general-purpose", "data-analyst", "http-resilience", "interview"}

#: Per language (C14). Each language owns its vocabulary, because a category
#: names a domain of THAT language. PHP reuses Python's names where the domain
#: is the same (spec §5.6); `Object-Oriented Programming` and `Async &
#: Concurrency` join only when an atom needs them. Tiers are a difficulty scale,
#: not a domain, so PHP shares Python's three.
PHP_CATEGORIES = {
    "Syntax & Literals",
    "Correctness & Testing",
    "Control Flow & Functions",
    "Data Structures",
}
PHP_TRACKS = {"general-purpose"}
CATEGORIES = {"python": PYTHON_CATEGORIES, "php": PHP_CATEGORIES}
TRACKS = {"python": PYTHON_TRACKS, "php": PHP_TRACKS}
TIERS = {
    "python": {"beginner", "intermediate", "advanced"},
    "php": {"beginner", "intermediate", "advanced"},
}

LANGUAGES = ["python", "php"]


@pytest.fixture(scope="module", params=LANGUAGES)
def language(request) -> str:
    return request.param


@pytest.fixture(scope="module")
def atoms(language) -> list[dict]:
    path = ATOMS if language == "python" else resolve(language).curriculum.atoms_path()
    return json.loads(path.read_text(encoding="utf-8"))


class DescribeTheClosedVocabularies:
    @pytest.mark.parametrize(
        ("field", "vocabulary"),
        [("category", CATEGORIES), ("track", TRACKS), ("tier", TIERS)],
    )
    def it_uses_only_values_already_agreed(self, atoms, language, field, vocabulary):
        """Names every offending atom, not just the first.

        An author who invented three values should see all three, rather than
        discover them one failed run at a time -- which is how atoms 497-499
        shipped with `algorithms`, `code` AND a numeric tier.
        """
        allowed = vocabulary[language]
        offenders = [
            f"{atom['id']} {atom['rule']}: {field}={atom.get(field)!r}"
            for atom in atoms
            if atom.get(field) not in allowed
        ]

        assert not offenders, (
            f"{len(offenders)} atom(s) use a {field} outside the agreed set.\n"
            + "\n".join(offenders)
            + f"\n\nIn use: {sorted(allowed)}\n"
            "If the value is genuinely new, add it to this test's set as well."
        )

    @pytest.mark.parametrize("field", ["category", "track", "tier"])
    def it_has_no_value_differing_only_in_case_or_punctuation(self, atoms, field):
        """The specific shape of the bug: `algorithms` beside `Algorithms & DSA`.

        Normalising away case, spaces, ampersands and hyphens collapses a
        near-duplicate onto the real value, so two distinct raw values sharing
        one normal form is the fork this guards against. Catches a variant even
        if somebody also adds it to the sets above.
        """
        seen: dict[str, set] = {}
        for atom in atoms:
            raw = atom.get(field)
            normal = str(raw).lower().replace(" ", "").replace("&", "").replace("-", "")
            seen.setdefault(normal, set()).add(raw)

        collisions = {k: sorted(map(str, v)) for k, v in seen.items() if len(v) > 1}

        assert not collisions, f"{field} values differing only in case/punctuation: {collisions}"

    def it_files_every_atom(self, atoms):
        """A missing field is the same fork by another route: an atom nothing
        groups is an atom that silently drops out of every grouped view."""
        unfiled = [
            f"{atom['id']} {atom['rule']} (missing {field})"
            for atom in atoms
            for field in ("category", "track", "tier")
            if not atom.get(field)
        ]

        assert not unfiled, f"{len(unfiled)} atom(s) are not fully filed: {unfiled}"


class DescribeWhatTheVocabulariesLookLike:
    def it_reports_the_distribution(self, atoms, language, capsys):
        """Not an assertion so much as the grouped view itself, printed with
        `-s`. A human scanning this output is what caught the original fork."""
        for field in ("category", "track", "tier"):
            counts = Counter(atom.get(field) for atom in atoms)
            print(f"\n{field}:")
            for value, count in counts.most_common():
                print(f"  {count:>5}  {value!r}")

        assert len(Counter(a.get("category") for a in atoms)) == len(CATEGORIES[language])
