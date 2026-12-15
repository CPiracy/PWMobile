"""Read the same local payload examples in protocol and gameplay tests."""

import json
from pathlib import Path


_PACKETS = json.loads(Path(__file__).with_name("global_17990_payloads.json").read_text(encoding="utf-8"))


def example_body(number, name):
    """Return original example bytes before any serialization normalization.

    Args:
        number: Global message number.
        name: Named test scenario in the local corpus.

    Returns:
        Payload bytes without a transport envelope.
    """
    return bytes.fromhex(" ".join(_PACKETS[str(number)]["cases"][name]["body_hex"]))
