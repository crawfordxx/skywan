"""Compatibility shim: Freefall was renamed to Skywan.

`import freefall` and `python -m freefall.cli` keep working and resolve to
the `skywan` package. New code should import `skywan`.
"""
from skywan import *  # noqa: F401,F403
from skywan import __version__  # noqa: F401
