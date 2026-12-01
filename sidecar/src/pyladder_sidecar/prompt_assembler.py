"""Deterministic prompt assembly: an atom plus a seed become one concrete drill.

An :class:`~pyladder_sidecar.exercise_db.Atom` is a *template* — a rule plus a
pool of candidate names and a pool of candidate values. The
:class:`PromptAssembler` turns that template into a concrete exercise by picking
one name and one value from the pools, then rendering a human-readable prompt
string around them. It also surfaces those chosen concretes as *expected
values* so the Grader can judge the typed answer against the exact name and
value the drill asked for.

Selection is a pure function of ``(atom, seed)`` and nothing else. The same seed
always yields the same name, value, and prompt — across assembler instances and
across processes — because the per-selection randomness is derived from a stable
hash of the atom identity, the seed, and the field being drawn, never from
global random state or the salted builtin ``hash``. Different seeds spread the
selection across the whole pool.
"""

from __future__ import annotations

import hashlib
import random
from dataclasses import dataclass
from typing import Any

from pyladder_sidecar.exercise_db import Atom


@dataclass(frozen=True)
class AssembledPrompt:
    """A concrete drill rendered from an atom template and a seed.

    ``name`` and ``value`` are the concretes the Grader checks the typed answer
    against; ``prompt`` is the text shown to the user.
    """

    atom_id: int
    seed: int
    name: str
    value: Any
    prompt: str


_FALLBACK_TEMPLATE = "Practice `{name}` with `{value}` for: {rule}."


class PromptAssembler:
    """Turns an atom template plus a seed into one concrete, reproducible drill.

    Pure and stateless: no globals, no I/O, no AI. Every call is a total function
    of its arguments.
    """

    def assemble(self, atom: Atom, seed: int) -> AssembledPrompt:
        """Render ``atom`` into a concrete prompt using ``seed`` to pick concretes.

        Raises :class:`ValueError` when either pool is empty — a template with no
        candidates cannot yield a drill.

        When the atom marks its pools as *paired*
        (``ast_matcher_spec.get("paired")``), the name and value are drawn at the
        SAME index so they stay a matched pair. This is required for drills whose
        two concretes are not independent — e.g. a "(module, name)" import drill,
        where crossing ``datetime`` with ``sqrt`` would ask for an impossible
        import. Paired pools must be equal length or the pairing is undefined.
        """
        if atom.ast_matcher_spec.get("paired"):
            name, value = self._select_pair(atom, seed=seed)
        else:
            name = self._select(
                atom.name_pool, atom_id=atom.id, seed=seed, field="name"
            )
            value = self._select(
                atom.value_pool, atom_id=atom.id, seed=seed, field="value"
            )
        prompt = self._render(
            atom.prompt_template, rule=atom.rule, name=name, value=value
        )
        return AssembledPrompt(
            atom_id=atom.id,
            seed=seed,
            name=name,
            value=value,
            prompt=prompt,
        )

    def _select(
        self, pool: list[Any], *, atom_id: int, seed: int, field: str
    ) -> Any:
        if not pool:
            raise ValueError(f"cannot assemble atom {atom_id}: empty {field} pool")
        index = self._derive_index(
            length=len(pool), atom_id=atom_id, seed=seed, field=field
        )
        return pool[index]

    def _select_pair(self, atom: Atom, *, seed: int) -> tuple[Any, Any]:
        """Draw ``name_pool[i]`` and ``value_pool[i]`` at one shared index.

        The single ``field="pair"`` draw keeps the two concretes aligned, so a
        paired atom only ever emits combinations its author declared valid.
        """
        if not atom.name_pool:
            raise ValueError(f"cannot assemble atom {atom.id}: empty name pool")
        if len(atom.name_pool) != len(atom.value_pool):
            raise ValueError(
                f"cannot assemble atom {atom.id}: paired pools differ in length "
                f"({len(atom.name_pool)} names, {len(atom.value_pool)} values)"
            )
        index = self._derive_index(
            length=len(atom.name_pool), atom_id=atom.id, seed=seed, field="pair"
        )
        return atom.name_pool[index], atom.value_pool[index]

    @staticmethod
    def _derive_index(*, length: int, atom_id: int, seed: int, field: str) -> int:
        digest = hashlib.sha256(
            f"{atom_id}:{seed}:{field}".encode()
        ).digest()
        stream = random.Random(digest)
        return stream.randrange(length)

    @staticmethod
    def _render(prompt_template: str, *, rule: str, name: str, value: Any) -> str:
        # Substitute only the known placeholders by literal replacement rather
        # than ``str.format``: a curriculum prompt may itself contain braces
        # (e.g. teaching the ``()[]{}`` bracket set), which ``format`` would
        # misread as anonymous replacement fields and reject.
        template = prompt_template if prompt_template.strip() else _FALLBACK_TEMPLATE
        return (
            template.replace("{name}", str(name))
            .replace("{value}", str(value))
            .replace("{rule}", rule)
        )
