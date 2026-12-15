"""Compatibility shim: `python -m freefall.cli` runs the Skywan CLI."""
from skywan.cli import *  # noqa: F401,F403
from skywan.cli import main  # noqa: F401

if __name__ == "__main__":  # pragma: no cover
    main()
