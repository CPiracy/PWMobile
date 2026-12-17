"""Check approval before the first HTTPS request on an isolated local lesson."""

import argparse
import hashlib
import ssl
from pathlib import Path

from launcher import Launcher


def fingerprint_labels(device, digest):
    """Derive both UI representations from the independently issued public certificate.

    Args:
        device: Checked lesson launcher.
        digest: SHA-256 digest over the complete DER certificate.

    Raises:
        ValueError: Digest size differs from SHA-256.
    """
    if len(digest) != 32:
        raise ValueError("Expected 32 bytes")
    preview = digest[:4].hex() + "…" + digest[-4:].hex()
    device.labels["preview"] = {f"{label} {preview}" for label in device.labels["fingerprint"]}
    device.labels["digest"] = {"\n".join(digest[i : i + 8].hex(" ") for i in range(0, 32, 8))}


def check_replies(lines, wanted):
    """Check all public route receipts in order, even during the cancelled attempt.

    Args:
        lines: Output of a fresh local server.
        wanted: Expected path and status pairs so far.

    Raises:
        RuntimeError: An expected response was missing, unexpected or malformed.
    """
    actual = []
    for line in lines:
        parts = line.split()
        if parts[:1] == ["REPLY"]:
            if len(parts) != 4 or not parts[1].isdigit() or not parts[3].isdigit():
                raise RuntimeError("Unexpected lesson receipt")
            actual.append((parts[2], int(parts[3])))
    if actual != wanted:
        raise RuntimeError(f"Unexpected reply sequence after {len(wanted)} expected responses")


def exercise(device, replies):
    """Cancel, restart, confirm, enter the world and reopen without a second prompt.

    Args:
        device: Checked launcher with the expected fingerprint in both formats.
        replies: File holding this exercise's server responses only.
    """
    origin = "127.0.0.1:19545"
    device.labels["origin"] = {origin}
    device.labels["server_line"] = {"offline lab · " + origin}
    wanted = []

    def checkpoint(stage, *extra):
        """Verify all replies seen up to the named UI step."""
        wanted.extend(extra)
        check_replies(replies.read_text(encoding="utf-8").splitlines(), wanted)
        print("CHECK", stage, len(wanted), flush=True)

    device.route(True)
    for attempt in ("cancel", "interrupted", "approve"):
        device.launch()
        device.find("remember_server", checked=False, tap=True)
        device.find("connect", tap=True)
        device.find("first")
        device.find("origin")
        device.find("preview", tap=True)
        device.find("digest")
        device.find("back", tap=True)
        device.find("trust")
        checkpoint(attempt)
        if attempt == "cancel":
            device.find("back", tap=True)
            device.find("connect")
        if attempt == "interrupted":
            device.route(False)
            device.find("trust", tap=True)
            device.find("offline")
            checkpoint("offline")
            device.route(True)
    device.find("trust", tap=True)
    device.find("server_line")
    device.find("remember_lesson", checked=False, tap=True)
    checkpoint("server", ("/server", 200))
    device.find("enter", tap=True)
    device.find("confirm")
    checkpoint("challenge", ("/session", 202))
    device.find("confirm", tap=True)
    device.find("play")
    checkpoint("signed-in", ("/session/totp", 201))
    device.find("play", tap=True)
    device.find("role_list")
    checkpoint("roster", ("/session/ticket", 201))
    device.launch()
    device.find("play")
    checkpoint("reopened", ("/server", 200), ("/session/refresh", 200))
    device.find("sign_out", tap=True)
    device.find("remember_lesson", checked=False)
    device.launch()
    device.find("server_line")
    device.find("remember_lesson", checked=False)
    checkpoint("signed-out", ("/session", 204), ("/server", 200))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--adb", default="adb")
    parser.add_argument("--profile", default="PwmApi278", choices=("PwmApi278", "PwmApi278A"))
    parser.add_argument("--ca", type=Path, required=True)
    parser.add_argument("--replies", type=Path, required=True)
    args = parser.parse_args()
    der = ssl.PEM_cert_to_DER_cert(args.ca.read_text(encoding="ascii"))
    launcher = Launcher([args.adb, "-P", "5193", "-s", "emulator-5756"], args.profile)
    fingerprint_labels(launcher, hashlib.sha256(der).digest())
    try:
        exercise(launcher, args.replies)
    finally:
        launcher.route(False)
    print("PASS first contact")
