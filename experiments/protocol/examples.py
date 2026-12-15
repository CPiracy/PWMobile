"""Read the same local payload examples in protocol and gameplay tests."""

import json
from pathlib import Path


def example_body(number, name):
    """Return original example bytes before any serialization normalization.

    Args:
        number: Global message number.
        name: Named test scenario in the local corpus.

    Returns:
        Payload bytes without a transport envelope.
    """
    path = Path(__file__).with_name("global_17990_payloads.json")
    packets = json.loads(path.read_text(encoding="utf-8"))
    return bytes.fromhex(" ".join(packets[str(number)]["cases"][name]["body_hex"]))
