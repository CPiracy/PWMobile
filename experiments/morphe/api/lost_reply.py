"""Interrupt a single committed renewal on this disposable lesson server only."""

import argparse
import time
from contextlib import ExitStack
from pathlib import Path
from threading import Lock

from launcher import Launcher
from serve import ClientHandler, run


class LostReplyHandler(ClientHandler):
    """Report only fixed operations and omit exactly one committed refresh body."""

    lock = Lock()
    dropped = False

    def reply(self, status, value):
        """Close the first accepted refresh before its declared body is written.

        Args:
            status: Result returned after the normal handler's database transaction.
            value: Uninspected response passed to the normal handler in all other cases.
        """
        if self.path == "/session/refresh" and status == 200:
            with self.lock:
                if not LostReplyHandler.dropped:
                    LostReplyHandler.dropped = True
                    self.close_connection = True
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", "1")
                    self.send_header("Connection", "close")
                    self.end_headers()
                    print("DROPPED body", flush=True)
                    return
        super().reply(status, value)

    def log_request(self, code="-", size="-"):
        """Record the time and status of a known operation without parameters or headers.

        Args:
            code: HTTP status of this response.
            size: Ignored standard handler argument.
        """
        if self.path in {"/server", "/session", "/session/ticket", "/session/refresh"}:
            print("REPLY", time.time_ns(), self.path, int(code), flush=True)


def exercise(first, second):
    """Prove that a lost response affects only one remembered installation.

    Args:
        first: Empty launcher A, which receives the truncated response.
        second: Independent launcher B with the same synthetic account.

    Raises:
        RuntimeError: A launcher did not reach its expected visible state.
    """
    first.exercise("prepare")
    second.exercise("prepare")
    second.find("play", tap=True)
    second.find("ready")
    first.launch()
    first.find("connect")
    time.sleep(3)
    first.find("connect")
    second.find("ready")
    print("CHECK retry", time.time_ns(), flush=True)
    first.find("connect", tap=True)
    first.find("expired")
    first.find("remember_lesson")
    second.find("ready")
    print("CHECK sign-in", time.time_ns(), flush=True)
    first.exercise("prepare")
    first.launch()
    first.find("play")
    first.find("sign_out", tap=True)
    first.find("remember_lesson")
    second.find("ready")
    print("CHECK independent", time.time_ns(), flush=True)
    second.launch()
    second.find("play", tap=True)
    second.find("ready")
    second.find("sign_out", tap=True)
    second.find("remember_lesson")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--folder", type=Path, help="start the one-use server with the lab TLS files")
    group.add_argument("--adb", help="run the two isolated launchers against the waiting server")
    args = parser.parse_args()
    if args.folder:
        try:
            run(args.folder, "plain", handler=LostReplyHandler)
        except KeyboardInterrupt:
            pass
    else:
        base = [args.adb, "-P", "5193", "-s"]
        a = Launcher([*base, "emulator-5756"], "PwmApi278A")
        b = Launcher([*base, "emulator-5758"], "PwmApi278B")
        with ExitStack() as cleanup:
            cleanup.callback(a.route, False)
            cleanup.callback(b.route, False)
            exercise(a, b)
        print("PASS lost reply")
