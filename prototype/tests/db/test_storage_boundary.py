"""Keep SQL and DBAPI connection management behind the storage layer."""

import ast
import sqlite3
from pathlib import Path

import pytest
from sqlalchemy.exc import ArgumentError

import pwm.db
from pwm.db import errors
from pwm.db.accounts import Accounts
from pwm.db.transaction import transaction


def test_only_storage_adapters_import_sqlite():
    """Confine driver imports to connection, statement, transaction and error adapters."""
    root = Path(pwm.db.__file__).parent.parent
    adapters = {"db/accounts.py", "db/query.py", "db/transaction.py", "db/errors.py"}
    violations = []
    for path in sorted(root.rglob("*.py")):
        relative = path.relative_to(root).as_posix()
        if relative in adapters:
            continue
        for node in ast.walk(ast.parse(path.read_bytes(), filename=str(path))):
            if isinstance(node, ast.Import):
                modules = [name.name for name in node.names]
            elif isinstance(node, ast.ImportFrom):
                modules = [node.module or ""]
            else:
                continue
            if any(name.split(".")[0] == "sqlite3" for name in modules):
                violations.append((relative, node.lineno))
    assert violations == []


@pytest.mark.parametrize("package", ["api", "game", "runtime.py"])
def test_routes_do_not_execute_sql_or_open_sqlite(package):
    """Report any handler that relies on SQL, table names or engine error codes.

    Args:
        package: Application or game modules that must call the storage layer.
    """
    root = Path(pwm.db.__file__).parents[1] / package
    sources = [root] if root.is_file() else sorted(root.rglob("*.py"))
    assert sources
    violations = []
    for path in sources:
        tree = ast.parse(path.read_bytes(), filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.module == "pwm.db.query":
                if any(name.name == "run_ddl" for name in node.names):
                    violations.append((path.name, node.lineno, "run_ddl"))
            if isinstance(node, ast.Attribute) and (
                node.attr in {"__tablename__", "sqlite_errorcode", "engine"} or node.attr.startswith("SQLITE_")
            ):
                violations.append((path.name, node.lineno, node.attr))
            if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Attribute):
                continue
            if node.func.attr in {"execute", "executemany", "executescript", "exec_driver_sql"} or (
                node.func.attr == "connect" and ast.unparse(node.func.value) == "sqlite3"
            ):
                violations.append((path.name, node.lineno, ast.unparse(node.func)))
    assert violations == []


@pytest.mark.parametrize("name", ["Error", "IntegrityError", "OperationalError", "ProgrammingError"])
def test_storage_errors_preserve_driver_exception_identity(name):
    """Keep the established exception contract for callers of the storage layer.

    Args:
        name: Exported storage error class.
    """
    assert getattr(errors, name) is getattr(sqlite3, name)


def test_world_session_requires_an_explicit_statement(tmp_path):
    """Ensure the session rejects a raw string in place of a mapped statement.

    Args:
        tmp_path: Isolated location for an empty database.
    """
    with transaction(Accounts(tmp_path / "world.db").engine) as session:
        with pytest.raises(ArgumentError):
            session.execute("SELECT 1")


def test_repositories_do_not_depend_on_listeners_or_gameplay():
    """Keep storage migrations usable without loading application profiles."""
    hits = []
    for path in Path(pwm.db.__file__).parent.rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_bytes(), filename=str(path))):
            if isinstance(node, ast.ImportFrom):
                names = [f"{node.module}.{item.name}" for item in node.names]
            elif isinstance(node, ast.Import):
                names = [name.name for name in node.names]
            else:
                continue
            for name in names:
                if name.startswith(("pwm.game", "pwm.api", "pwm.protocol")):
                    hits.append((path.name, node.lineno, name))
    assert hits == []
