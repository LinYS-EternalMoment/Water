"""Standalone executable entry point (used by PyInstaller)."""

from water.cli import main

if __name__ == "__main__":
    raise SystemExit(main())
