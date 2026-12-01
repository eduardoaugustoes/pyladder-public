"""Language plug-ins, registered by id (spec §5.3).

Kept import-light on purpose: the sandbox child imports
``pyladder_sidecar.plugins.python.sandbox_runner``, which runs this file first,
and every import here would be paid on every graded answer. A plug-in is
imported only when :func:`get` first asks for it.
"""

from __future__ import annotations

from importlib import import_module
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from pyladder_sidecar.plugins.base import AuthoringHooks, LanguagePlugin

#: id -> "module:class" of the plug-in that judges that language.
REGISTRY: dict[str, str] = {
    "python": "pyladder_sidecar.plugins.python.plugin:PythonPlugin",
    "php": "pyladder_sidecar.plugins.php.plugin:PhpPlugin",
}

#: id -> "module:class" of the checks atomctl runs before writing an atom (C9).
#: The same ids as REGISTRY; only tools import these.
AUTHORING: dict[str, str] = {
    "python": "pyladder_sidecar.plugins.python.authoring:PythonAuthoring",
    "php": "pyladder_sidecar.plugins.php.authoring:PhpAuthoring",
}

_LOADED: dict[str, LanguagePlugin] = {}


def get(language_id: str) -> LanguagePlugin:
    """The plug-in for ``language_id``. Raises ``KeyError`` for an unknown id."""
    if language_id not in _LOADED:
        module_name, class_name = REGISTRY[language_id].split(":")
        plugin_class = getattr(import_module(module_name), class_name)
        _LOADED[language_id] = plugin_class()
    return _LOADED[language_id]


def authoring(language_id: str) -> AuthoringHooks:
    """The authoring hooks for ``language_id``. Raises ``KeyError`` for an unknown id."""
    module_name, class_name = AUTHORING[language_id].split(":")
    hooks: AuthoringHooks = getattr(import_module(module_name), class_name)()
    return hooks
