"""Line shapes — the patterns an example teaches, normalised so duplicates merge.

``class Router:`` and ``class Counter:`` are the same lesson wearing two names.
Compared verbatim they are two rows; compared as ASTs with the learner's chosen
identifiers abstracted away they are one. That collapse is the whole point: it
turns 2063 example lines into a few hundred *patterns*, which is a set small
enough to declare per concept and check mechanically.

What is abstracted, and what survives:

* identifiers the learner picks — variables, functions, classes, arguments,
  attributes — become role tokens (``N``, ``F``, ``C``, ``A``, ``ATTR``)
* literals become their type: ``7`` and ``42`` are both ``INT``, so an atom
  drawing a different value from its pool yields the same pattern
* names that ARE the lesson survive verbatim: builtins, stdlib callables,
  dunders, decorators, base classes

That last rule is what keeps the collapse honest. ``defaultdict(int)`` and
``defaultdict(list)`` must stay distinct — choosing the factory is the lesson of
those atoms — while ``sum(items)`` and ``sum(values)`` must merge, because the
name of the sequence is incidental. Abstracting everything would merge the first
pair; abstracting nothing would split the second.

Nested bodies are stripped, so ``class C:`` is one pattern regardless of what is
inside it; the statements within are patterns in their own right.

The vocabulary of *kept* names is closed and explicit, for the same reason
:mod:`pyladder_sidecar.structures` closes its vocabulary: it makes a wrong entry
detectable rather than merely implausible.
"""

from __future__ import annotations

import ast
import builtins

# Names that carry a lesson and must survive normalisation.
#
# NB: inside a module ``__builtins__`` is the builtins *dict*, so ``dir()`` on it
# returns dict methods ('items', 'keys') and misses every actual builtin. Import
# the module explicitly. Getting this wrong silently normalises `sum` and `len`
# into role tokens while preserving `items`, which merges patterns that teach
# different things.
_BUILTINS: frozenset[str] = frozenset(dir(builtins))

_MACHINERY: frozenset[str] = frozenset({
    # containers worth telling apart
    "defaultdict", "Counter", "deque", "namedtuple", "OrderedDict", "ChainMap",
    # records
    "dataclass", "field", "fields", "asdict", "astuple",
    # enums
    "Enum", "IntEnum", "StrEnum", "Flag", "auto", "unique",
    # interfaces
    "Protocol", "runtime_checkable", "ABC", "ABCMeta", "abstractmethod",
    # functional / decorators
    "total_ordering", "lru_cache", "cache", "wraps", "partial", "reduce",
    "contextmanager", "suppress", "closing", "nullcontext",
    # heaps and search
    "heapq", "heappush", "heappop", "heapify", "nlargest", "nsmallest",
    "bisect", "bisect_left", "bisect_right", "insort",
    # itertools
    "product", "permutations", "combinations", "groupby", "chain", "islice",
    # serialisation
    "dumps", "loads", "dump", "load",
    # typing
    "TypeVar", "Generic", "Optional", "Union", "Literal", "Final", "ClassVar",
    "Any", "Callable", "Iterator", "Iterable", "Sequence", "Mapping",
    # binding
    "classmethod", "staticmethod", "property", "super", "self", "cls",
})

VOCABULARY: frozenset[str] = _BUILTINS | _MACHINERY


def is_kept(name: str) -> bool:
    """True when ``name`` carries the lesson and must not be abstracted."""
    return name in VOCABULARY or (name.startswith("__") and name.endswith("__"))


class _Normaliser(ast.NodeTransformer):
    """Rewrite learner-chosen identifiers to roles, literals to their types."""

    def visit_Name(self, node: ast.Name) -> ast.AST:
        if is_kept(node.id):
            return node
        return ast.copy_location(ast.Name(id="N", ctx=node.ctx), node)

    def visit_arg(self, node: ast.arg) -> ast.AST:
        if is_kept(node.arg):
            return node
        return ast.copy_location(ast.arg(arg="A", annotation=None), node)

    def visit_Attribute(self, node: ast.Attribute) -> ast.AST:
        self.generic_visit(node)
        if is_kept(node.attr):
            return node
        return ast.copy_location(
            ast.Attribute(value=node.value, attr="ATTR", ctx=node.ctx), node
        )

    def visit_Constant(self, node: ast.Constant) -> ast.AST:
        return ast.copy_location(
            ast.Name(id=type(node.value).__name__.upper(), ctx=ast.Load()), node
        )

    def visit_Call(self, node: ast.Call) -> ast.AST:
        # A bare builtin passed as an ARGUMENT is the lesson, not an incidental
        # name: `defaultdict(int)` vs `defaultdict(list)` must stay distinct.
        # Decide per argument before visiting, so the callee still normalises.
        node.func = self.visit(node.func)
        node.args = [
            arg if (isinstance(arg, ast.Name) and is_kept(arg.id)) else self.visit(arg)
            for arg in node.args
        ]
        node.keywords = [self.visit(keyword) for keyword in node.keywords]
        return node

    def visit_FunctionDef(self, node: ast.FunctionDef) -> ast.AST:
        self.generic_visit(node)
        if not is_kept(node.name):
            node.name = "F"
        return node

    def visit_ClassDef(self, node: ast.ClassDef) -> ast.AST:
        self.generic_visit(node)
        if not is_kept(node.name):
            node.name = "C"
        return node


def _shape(node: ast.stmt) -> str:
    """One statement as its normalised source, with any nested body stripped."""
    reparsed = ast.parse(ast.unparse(node)).body[0]
    normalised = _Normaliser().visit(reparsed)
    for attr in ("body", "orelse", "finalbody", "handlers"):
        if hasattr(normalised, attr):
            setattr(normalised, attr, [ast.Pass()] if attr == "body" else [])
    ast.fix_missing_locations(normalised)
    return ast.unparse(normalised)


def resolve(source: str, atom: dict) -> str:
    """Fill {name}/{value} so an authored answer parses, as the gate does."""
    name = (atom.get("name_pool") or ["f"])[0]
    values = atom.get("value_pool") or [""]
    value = values[0] if values[0] not in ("", None) else "0"
    return source.replace("{name}", str(name)).replace("{value}", str(value))


def patterns(source: str, atom: dict) -> set[str]:
    """The distinct patterns ``source`` uses.

    Returns an empty set for source that does not parse — a harvest failure must
    never block the caller, exactly as in :mod:`pyladder_sidecar.structures`.
    """
    try:
        tree = ast.parse(resolve(source, atom))
    except SyntaxError:
        return set()

    found: set[str] = set()
    for node in ast.walk(tree):
        if not isinstance(node, ast.stmt):
            continue
        # A bare `pass` teaches nothing, and body-stripping synthesises one into
        # every compound statement — counting it would add a spurious pattern to
        # any atom that defines a class or function.
        if isinstance(node, ast.Pass):
            continue
        try:
            found.add(_shape(node))
        except (SyntaxError, ValueError, AttributeError, RecursionError):
            continue
    return found


def patterns_by_atom(atoms: list[dict]) -> dict[int, set[str]]:
    """Every atom's patterns, harvested from its stored correct example."""
    return {
        atom["id"]: patterns(atom.get("example", {}).get("correct") or "", atom)
        for atom in atoms
    }


def taught_by(atoms: list[dict], by_atom: dict[int, set[str]] | None = None) -> dict[str, int]:
    """Pattern -> the earliest atom that makes the learner write it.

    Earliest by ``ladder_order``, because that is the first point the learner
    could have met it. A pattern's teacher is what a coverage check compares
    against: needing a pattern taught later than the atom that uses it is the
    defect this whole module exists to surface.
    """
    by_atom = by_atom if by_atom is not None else patterns_by_atom(atoms)
    first: dict[str, int] = {}
    for atom in sorted(atoms, key=lambda a: a["ladder_order"]):
        for pattern in by_atom.get(atom["id"], set()):
            first.setdefault(pattern, atom["id"])
    return first
