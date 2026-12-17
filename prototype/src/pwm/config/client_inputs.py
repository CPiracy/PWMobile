"""Read the client listener's private operator inputs apart from editable world settings."""

import os
import tomllib
from pathlib import Path


def client_inputs(cdn_root):
    """Load an optional public certificate and external account enrollments.

    Args:
        cdn_root: Resource tree served by this process, if selected.

    Returns:
        Public PEM bytes and the local second-factor mapping, when supplied.

    Raises:
        ValueError: A file is malformed or inside the server's public tree.
        OSError: A configured file cannot be read.
    """
    values = {}
    for key, option in (("PWM_CLIENT_CA_FILE", "public_ca"), ("PWM_CLIENT_FACTORS_FILE", "factors")):
        if key not in os.environ:
            continue
        path = Path(os.environ[key]).resolve(strict=True)
        if cdn_root is not None and path.is_relative_to(cdn_root.resolve()):
            raise ValueError(f"Keep {key} outside --cdn-root")
        raw = path.read_bytes()
        if option == "public_ca":
            values[option] = raw
            continue
        try:
            records = tomllib.loads(raw.decode("utf-8"))
        except (ValueError, UnicodeError):
            raise ValueError("Invalid second factor file") from None
        if records.keys() != {"totp"} or not isinstance(records["totp"], dict) or not records["totp"]:
            raise ValueError("A factor file needs a nonempty [totp] table")
        values[option] = records["totp"]
    return values
