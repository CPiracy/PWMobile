"""Verify the cold-start exercise using only operation names, timestamps and status codes."""

import json
import sys
from pathlib import Path


def verify(lines):
    """Require a successful ticket before any resource request on both launches."""
    signed_in = ticket = accepted = None
    versions = []
    for line in lines:
        if line.startswith("{"):
            event = json.loads(line)
            if event.get("event") == "game_login_accepted" and event.get("roles") == 2:
                accepted = ticket
            continue
        if not line.startswith(("REPLY ", "CDN ")):
            continue
        kind, timestamp, path, status = line.split()
        if kind == "CDN":
            if not accepted or int(timestamp) < accepted[1]:
                raise ValueError("Resource request before game admission")
            if path == "ResVersion.txt" and status == "200":
                versions.append(accepted[0])
        elif path == "/session/ticket":
            accepted = None
            ticket = (signed_in, int(timestamp)) if signed_in and status == "201" else None
        else:
            ticket = accepted = None
            signed_in = {("/session/totp", "201"): "totp", ("/session/refresh", "200"): "refresh"}.get((path, status))
    if versions != ["totp", "refresh"]:
        raise ValueError(f"Expected TOTP and refresh, got {versions}")


if __name__ == "__main__":
    verify(Path(sys.argv[1]).read_text(encoding="utf-8-sig").splitlines())
    print("TOTP and refresh preceded both CDN checks")
