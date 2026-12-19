"""Keep hand-written SQL out of feature repositories."""

import ast
import re
from pathlib import Path

import pwm.db


def test_repositories_leave_sql_to_schema_migrations():
    """Catch SQL literals in feature repositories, excluding documentation."""
    statement = re.compile(
        r"^\s*(?:(?:ALTER|CREATE|DROP)\s+(?:TEMP\s+)?(?:TABLE|INDEX|TRIGGER)\b"
        r"|OR\s+(?:REPLACE|IGNORE)\b|SELECT\s|INSERT\s+INTO\b|DELETE\s+FROM\b|UPDATE\s+\w+\s+SET\b)",
        re.IGNORECASE,
    )
    violations = []
    for path in sorted(Path(pwm.db.__file__).parent.glob("*.py")):
        tree = ast.parse(path.read_bytes(), filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant):
                continue
            for child in ast.iter_child_nodes(node):
                if isinstance(child, ast.Constant) and isinstance(child.value, str) and statement.match(child.value):
                    violations.append((path.name, child.lineno))
    assert violations == []
