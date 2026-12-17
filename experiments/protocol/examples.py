"""Read the same local payload examples in protocol and gameplay tests."""

import json
from pathlib import Path

PACKETS = json.loads(Path(__file__).with_name("global_17990_payloads.json").read_text(encoding="utf-8"))
PROFILES = json.loads(Path(__file__).with_name("route_profiles.json").read_text(encoding="utf-8"))


def example_body(number, name):
    """Return original example bytes before any serialization normalization.

    Args:
        number: Global message number.
        name: Named test scenario in the local corpus.

    Returns:
        Payload bytes without a transport envelope.
    """
    return bytes.fromhex(" ".join(PACKETS[str(number)]["cases"][name]["body_hex"]))


def fingerprint(message):
    """Collect numeric field paths without retaining identifiers, text or repeated values.

    Args:
        message: Decoded local message, possibly containing nested records.

    Returns:
        One tuple per present path, from the top-level field to each child.
    """
    paths = set()
    for field, value in message.ListFields():
        paths.add((field.number,))
        if field.message_type is not None:
            for child in value if field.is_repeated else (value,):
                paths.update((field.number, *path) for path in fingerprint(child))
    return paths
