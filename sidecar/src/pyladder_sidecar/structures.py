"""Moved to :mod:`pyladder_sidecar.plugins.python.structures` (plan S1.3).

This path stays so existing imports keep working. It is the same module object,
not a copy, so a monkeypatch through either name reaches the code that runs.
"""

import sys

from pyladder_sidecar.plugins.python import structures as _moved

sys.modules[__name__] = _moved
