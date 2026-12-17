"""Verify one shared game across two isolated, independent Android installations."""

import argparse
import time
from contextlib import ExitStack

from launcher import Launcher


def exercise(first, second):
    """Check admission, replacement and cancellation through normal Android buttons.

    Args:
        first: Verified launcher for the first isolated emulator.
        second: Verified launcher for the second isolated emulator.

    Raises:
        RuntimeError: The expected state was missing or Play was offered twice.
    """

    def play(device, seat):
        """Press the sole visible Play control and require game admission.

        Args:
            device: Launcher of the requesting emulator.
            seat: Synthetic seat name for the host checkpoint.
        """
        print("CHECK play", seat, time.time_ns(), flush=True)
        device.find("play", tap=True)
        device.find("ready")

    first.exercise("prepare")
    play(first, "A")
    second.exercise("prepare")
    first.find("ready")
    print("PASS B sign-in leaves A playing", flush=True)
    play(second, "B")
    first.find("disconnected")
    first.find("play")
    first.launch()
    first.find("play")
    second.find("ready")
    print("PASS A restart leaves B playing", flush=True)
    play(first, "A")
    second.find("disconnected")
    second.find("sign_out", tap=True)
    second.find("remember_lesson")
    first.find("ready")
    print("PASS B signs out without taking play", flush=True)
    first.command("shell", "input", "keyevent", "KEYCODE_HOME")
    time.sleep(2)
    first.launch(cold=False)
    first.find("ready")
    print("PASS foreground return", flush=True)
    first.command("shell", "input", "keyevent", "KEYCODE_BACK")
    time.sleep(2)
    first.launch()
    first.find("play")
    print("PASS reopening waits for Play", flush=True)
    play(first, "A")
    first.find("sign_out", tap=True)
    first.find("remember_lesson")
    for device in (first, second):
        device.launch()
        device.find("connect")
    print("PASS both signed out", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--adb", default="adb")
    args = parser.parse_args()
    base = [args.adb, "-P", "5193", "-s"]
    a = Launcher([*base, "emulator-5756"], "PwmApi278A")
    b = Launcher([*base, "emulator-5758"], "PwmApi278B")
    with ExitStack() as cleanup:
        cleanup.callback(a.route, False)
        cleanup.callback(b.route, False)
        exercise(a, b)
    print("PASS two launchers")
