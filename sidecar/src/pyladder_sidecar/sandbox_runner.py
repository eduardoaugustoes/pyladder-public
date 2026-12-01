"""Moved to :mod:`pyladder_sidecar.plugins.python.sandbox_runner` (plan S1.3).

This path stays working both ways it was used: imported (the same module object
is returned, so private helpers and monkeypatches still reach the real code) and
spawned as ``python -m pyladder_sidecar.sandbox_runner``.
"""

import sys

from pyladder_sidecar.plugins.python import sandbox_runner as _moved

if __name__ == "__main__":
    _moved.main()
else:
    sys.modules[__name__] = _moved
