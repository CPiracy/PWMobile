"""Keep SQL and DBAPI connection management behind the storage layer."""

import ast
from pathlib import Path

import pytest
from sqlalchemy.exc import ArgumentError

import pwm.db
from pwm.db.accounts import Accounts
from pwm.db.transaction import transaction


@pytest.mark.parametrize("package", ["api", "game"])
def test_routes_do_not_execute_sql_or_open_sqlite(package):
    """Report the exact module and line when handlers bypass a mapped operation."""
    root = Path(pwm.db.__file__).parents[1] / package
    sources = sorted(root.rglob("*.py"))
    assert sources
    violations = []
    for path in sources:
        tree = ast.parse(path.read_bytes(), filename=str(path))
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Attribute):
                continue
            if node.func.attr in {"execute", "executemany", "executescript", "exec_driver_sql"} or (
                node.func.attr == "connect" and ast.unparse(node.func.value) == "sqlite3"
            ):
                violations.append((path.name, node.lineno, ast.unparse(node.func)))
    assert violations == []


def test_world_session_requires_an_explicit_statement(tmp_path):
    """A plain string must not silently bypass SQLAlchemy execution semantics."""
    with transaction(Accounts(tmp_path / "world.db").engine) as session:
        with pytest.raises(ArgumentError):
            session.execute("SELECT 1")
