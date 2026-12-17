"""Two disposable AVDs and a loopback-only HTTPS scoreboard."""

import argparse
import json
import re
import ssl
import subprocess
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from threading import Thread
from time import monotonic, sleep

from board import Board

PACKAGE = "lab.pwm.twins"
PORT = "tcp:19544"


class Handler(BaseHTTPRequestHandler):
    """Accept only empty synthetic button events. Never read credentials."""

    def do_POST(self):
        step = re.fullmatch(r"/([AB])/(code|play|accept|resume|logout)", self.path)
        if (
            not step
            or self.headers.get("Content-Length", "0") != "0"
            or "Transfer-Encoding" in self.headers
        ):
            self.send_error(400)
            return
        screen, player, day = self.server.board.apply(*step.groups())
        body = json.dumps({"screen": screen, "player": player, "day": day}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


@contextmanager
def serve(path, board):
    """Expose just one random host port via the two lab-only reverse mappings."""
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(path / "board.pem", path / "board.key")
    with HTTPServer(("127.0.0.1", 0), Handler) as server:
        server.board = board
        server.socket = context.wrap_socket(server.socket, server_side=True)
        worker = Thread(target=server.serve_forever)
        worker.start()
        try:
            yield f"tcp:{server.server_port}"
        finally:
            server.shutdown()
            worker.join()


class Device:
    """Refuse any serial that does not match the two purpose-built empty AVDs."""

    def __init__(self, adb, seat, serial):
        if not re.fullmatch(r"emulator-[0-9]+", serial):
            raise ValueError(serial)
        self.seat = seat
        self.command = [adb, "-P", "5187", "-s", serial]
        self.check()
        if self.adb("shell", "pm", "list", "packages", "-3") or self.adb(
            "reverse", "--list"
        ):
            raise ValueError(
                "Expected a clean AVD without third-party packages or tunnels"
            )

    def adb(self, *args):
        return subprocess.check_output(
            self.command + list(args), timeout=45, encoding="utf-8"
        ).strip()

    def check(self):
        if self.adb("emu", "avd", "name").splitlines()[0] != "PwmTwins278" + self.seat:
            raise ValueError("Wrong lab profile")
        if self.adb("shell", "getprop", "sys.boot_completed") != "1":
            raise ValueError("Boot incomplete")
        if "Active default network: none" not in self.adb(
            "shell", "dumpsys", "connectivity"
        ):
            raise ValueError("External network active")
        for family in ("-4", "-6"):
            routes = self.adb("shell", "ip", family, "route", "show", "table", "all")
            if re.search(r"\bdev (?!(?:lo|dummy0)\b)", routes):
                raise ValueError(routes)

    def boot_count(self):
        return int(self.adb("shell", "settings", "get", "global", "boot_count"))

    def wait_for_reboot(self, before):
        """Wait for a manual reset of this disposable emulator and recheck isolation."""
        limit = monotonic() + 300
        while monotonic() < limit:
            sleep(3)
            try:
                if self.adb("shell", "getprop", "sys.boot_completed") != "1":
                    continue
                count = self.boot_count()
            except (subprocess.SubprocessError, ValueError):
                continue
            if count > before:
                self.check()
                if (
                    self.adb("shell", "pm", "list", "packages", "-3")
                    != "package:" + PACKAGE
                ):
                    raise RuntimeError("Unexpected installation after reboot")
                print(f"BOOT {self.seat} {before} -> {count}", flush=True)
                return
        raise TimeoutError("Expected a reboot of the disposable AVD")

    @contextmanager
    def installed(self, apk):
        if "Success" not in self.adb("install", str(apk)):
            raise RuntimeError("Install failed")
        try:
            yield
        finally:
            self.check()
            if "Success" not in self.adb("uninstall", PACKAGE):
                raise RuntimeError("Cleanup failed")

    @contextmanager
    def connected(self, port):
        self.adb("reverse", "--no-rebind", PORT, port)
        try:
            yield
        finally:
            self.adb("reverse", "--remove", PORT)

    def verify(self, screen, player, *, steps="", day=0, count=1, saved=True):
        self.adb("shell", "am", "force-stop", PACKAGE)
        if PACKAGE in self.adb("shell", "ps", "-A", "-o", "NAME").splitlines():
            raise RuntimeError("Process still running")
        values = {
            "seat": self.seat,
            "screen": screen,
            "player": player,
            "day": day,
            "count": count,
            "saved": saved,
        }
        if steps:
            values["steps"] = steps
        flags = [
            value for key, item in values.items() for value in ("-e", key, str(item))
        ]
        result = self.adb(
            "shell", "am", "instrument", "-w", *flags, PACKAGE + "/.Verify"
        )
        if (
            f"PASS {self.seat} {screen}" not in result
            or "INSTRUMENTATION_CODE: -1" not in result
        ):
            raise AssertionError(result)
        print("PASS", values, flush=True)


def run(path, a, b, wait_reboot):
    """Cold-start each UI assertion, including one real loss of loopback on each device."""
    state = path / "board.db"
    if state.exists():
        raise ValueError("Use a fresh output directory")
    board = Board(state)
    with a.installed(path / "twins.apk"), b.installed(path / "twins.apk"):
        with serve(path, board) as port, a.connected(port):
            a.verify("login", "-", count=0, saved=False)
            a.verify("playing", "A", steps="login,code,play,accept")
            with b.connected(port):
                b.verify("login", "-", count=0, saved=False)
                b.verify("ready", "A", steps="login,code")
                b.verify("pending", "A", steps="play")
                a.verify("playing", "A")
                b.verify("playing", "B", steps="play,accept")
                a.verify("replaced", "B")
            b.verify("retry", "-")
            board.advance()
        if wait_reboot:
            first, second = a.boot_count(), b.boot_count()
            print("WAIT Reboot both disposable lab AVDs within 5 minutes", flush=True)
            a.wait_for_reboot(first)
            b.wait_for_reboot(second)
        with serve(path, Board(state)) as port, b.connected(port):
            b.verify("playing", "B", day=2)
            a.verify("retry", "-")
            with a.connected(port):
                a.verify("ready", "B", day=2)
                a.verify("playing", "A", steps="play,accept", day=2)
                b.verify("replaced", "A", day=2)
                b.verify("login", "A", steps="logout", day=2, saved=False)
                b.verify("login", "-", saved=False)
                a.verify("playing", "A", day=2)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("path", type=Path)
    parser.add_argument("--adb", default="adb")
    parser.add_argument("--first", required=True)
    parser.add_argument("--second", required=True)
    parser.add_argument(
        "--wait-reboot",
        action="store_true",
        help="Pause for manual restarts of both lab AVDs",
    )
    args = parser.parse_args()
    run(
        args.path,
        Device(args.adb, "A", args.first),
        Device(args.adb, "B", args.second),
        args.wait_reboot,
    )
