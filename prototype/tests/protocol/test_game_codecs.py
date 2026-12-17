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
            if isinstance(node, ast.ImportFrom):
                if node.module and node.module.split(".")[-1] == "global_wire":
                    found.extend(
                        (source.name, node.lineno, alias.name) for alias in node.names if alias.name in helpers | {"*"}
                    )
                elif any(alias.name == "global_wire" for alias in node.names):
                    found.append((source.name, node.lineno, "global_wire"))
            elif isinstance(node, ast.Import) and any(alias.name.endswith(".global_wire") for alias in node.names):
                found.append((source.name, node.lineno, "global_wire"))
    assert found == []
