"""Which concepts an atom's lines belong to, and which of them the learner is owed.

Every atom carries a verified example, so the lines it demands are known. Every
concept now declares the patterns its own atoms first teach. Joining the two
answers the question the briefing trigger cannot ask today:

    for THIS atom, which concepts teach the lines it requires, and which of
    those has the learner not been briefed on yet?

The runtime currently fires a briefing on static membership — is this the first
atom served from a concept's ``atoms`` list — which is why A165 showed nothing:
its concept was briefed weeks earlier, on a different atom, and the four lines
A165 actually introduces had no lesson behind them.

This module computes the answer. It deliberately does not change what the app
serves; wiring it into the serving path is a separate decision, and until the
known ordering gaps are fixed it would fire a great many briefings.

``required_concepts`` is the join. ``owed_concepts`` subtracts what has already
been shown. ``self_taught`` is the residue that matters most: lines this atom is
the first to demand, which therefore no concept can have introduced beforehand.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from pyladder_sidecar.plugins.python.patterns import patterns_by_atom, taught_by


@dataclass(frozen=True)
class AtomCoverage:
    """What one atom needs, resolved to the concepts accountable for it."""

    atom_id: int
    required: dict[str, list[str]] = field(default_factory=dict)
    self_taught: list[str] = field(default_factory=list)
    unattributed: list[str] = field(default_factory=list)

    @property
    def concepts(self) -> list[str]:
        return sorted(self.required)


class CoverageIndex:
    """Joins atom patterns to the concepts that declare them.

    Built once from the curriculum; every lookup is a dict hit, so this is cheap
    enough to consult on the serving path if that wiring is ever done.
    """

    def __init__(self, atoms: list[dict], concepts: list[dict]) -> None:
        self._by_atom = patterns_by_atom(atoms)
        self._teacher = taught_by(atoms, self._by_atom)

        # pattern -> the concept that DECLARES teaching it. Declared, not
        # inferred: a concept is accountable for what it claims, and the claim
        # is checkable against the atoms by audit_patterns.
        self._declared_by: dict[str, str] = {}
        for concept in concepts:
            for pattern in concept.get("patterns", []):
                self._declared_by.setdefault(pattern, concept["key"])

        self._concept_of: dict[int, str] = {}
        for concept in concepts:
            for atom_id in concept.get("atoms", []):
                self._concept_of[atom_id] = concept["key"]

    def coverage(self, atom_id: int) -> AtomCoverage:
        """Resolve one atom's lines to the concepts responsible for them."""
        required: dict[str, list[str]] = {}
        self_taught: list[str] = []
        unattributed: list[str] = []

        for pattern in sorted(self._by_atom.get(atom_id, set())):
            teacher = self._teacher.get(pattern)
            if teacher == atom_id:
                # This atom is the first to demand the line, so no earlier
                # concept could have introduced it. Its own concept declares it.
                self_taught.append(pattern)
                continue
            key = self._declared_by.get(pattern)
            if key is None:
                unattributed.append(pattern)
            else:
                required.setdefault(key, []).append(pattern)

        return AtomCoverage(
            atom_id=atom_id,
            required=required,
            self_taught=self_taught,
            unattributed=unattributed,
        )

    def owed_concepts(self, atom_id: int, briefed: set[str]) -> dict[str, list[str]]:
        """Concepts this atom needs that the learner has not been briefed on.

        The concept owning the atom is excluded when already briefed, matching
        the once-ever rule; what remains is the set the current trigger misses.
        """
        coverage = self.coverage(atom_id)
        return {
            key: lines
            for key, lines in coverage.required.items()
            if key not in briefed
        }
