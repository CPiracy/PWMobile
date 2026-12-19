"""Locator: locate and modify Global XOR masks in an APK.

The public entry point is the Typer application in :mod:`locator.cli`; the
``locator`` console script runs it. Core logic lives in
:mod:`locator.il2cpp` (metadata read/write), :mod:`locator.masks`
(classification), and :mod:`locator.patch` (repack + sign).
"""

from locator.cli import app

__all__ = ["app"]
