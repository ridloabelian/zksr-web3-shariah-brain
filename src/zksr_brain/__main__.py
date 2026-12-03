"""Module entrypoint for `python3 -m zksr_brain`."""

import sys

from zksr_brain.cli import main

if __name__ == "__main__":
    sys.exit(main())
