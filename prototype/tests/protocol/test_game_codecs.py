"""Keep low-level scalar helpers out of application packages."""

import ast
from pathlib import Path

import pytest

import pwm.protocol


@pytest.mark.parametrize("package", ["game", "api", "protocol"])
def test_application_uses_model_codecs_for_packet_fields(package):
    """Guard against importing scalar wire helpers into application code.

    Args:
        package: Server package whose Python import statements are inspected.
    """
    helpers = {"integer", "blob", "real", "scalar_fields", "varint", "read_varint", "creation_result"}
    root = Path(pwm.protocol.__file__).parents[1] / package
    sources = sorted(root.rglob("*.py"))
    assert sources
    found = []
    for source in sources:
        tree = ast.parse(source.read_bytes(), filename=str(source))
        for node in ast.walk(tree):
            if not isinstance(node, (ast.ImportFrom, ast.Import)):
                continue
            module = (node.module or "").split(".")[-1] if isinstance(node, ast.ImportFrom) else ""
            for alias in node.names:
                name = alias.name.split(".")[-1]
                if module == "fixture_fields" or name in {"global_wire", "fixture_fields"}:
                    found.append((source.name, node.lineno, alias.name))
                elif module == "global_wire" and name in helpers | {"*"}:
                    found.append((source.name, node.lineno, alias.name))
    assert found == []
