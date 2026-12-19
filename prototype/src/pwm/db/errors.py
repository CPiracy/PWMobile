"""Expose the storage errors used by callers, preserving their original identity."""

from sqlite3 import Error, IntegrityError, OperationalError, ProgrammingError

__all__ = ["Error", "IntegrityError", "OperationalError", "ProgrammingError"]
