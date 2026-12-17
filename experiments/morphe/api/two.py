"""Verify one shared game across two isolated, independent Android installations."""

import argparse
import time
from contextlib import ExitStack

from launcher import Launcher


def exercise(first, second, *, paired_codes=False):
    """Check admission, replacement and cancellation through normal Android buttons.

    Args:
        first: Verified launcher for the first isolated emulator.
        second: Verified launcher for the second isolated emulator.
        paired_codes: Confirm sign-in on distinct sample steps and sign out A first.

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
        print("CHECK ready", seat, time.time_ns(), flush=True)

    def recover(displaced, current, seat):
        """Restart the displaced process and verify the other device retains play.

        Args:
            displaced: Launcher that must show the disconnect notice and restore sign-in.
            current: Launcher that took over play.
            seat: Synthetic name of the displaced installation.
        """
        displaced.find("disconnected")
        displaced.find("play")
        displaced.launch()
        displaced.find("play")
        current.find("ready")
        print("PASS", seat, "cold restart preserves the other device's play", flush=True)

    first.exercise("first-totp" if paired_codes else "prepare")
    confirmed = time.monotonic()
    play(first, "A")
    if paired_codes:
        time.sleep(max(0, 31 - (time.monotonic() - confirmed)))
        if time.monotonic() - confirmed < 30:
            raise RuntimeError("The second sample step is not available yet")
        print("PASS next test interval", flush=True)
    second.exercise("second-totp" if paired_codes else "prepare")
    first.find("ready")
    print("PASS B sign-in leaves A playing", flush=True)
    play(second, "B")
    recover(first, second, "A")
    play(first, "A")
    if paired_codes:
        recover(second, first, "B")
        play(second, "B")
        recover(first, second, "A")
        waiting, playing, seat = first, second, "B"
    else:
        second.find("disconnected")
        waiting, playing, seat = second, first, "A"
    waiting.find("sign_out", tap=True)
    waiting.find("remember_lesson")
    playing.find("ready")
    print("PASS waiting device signs out without taking play", flush=True)
    playing.command("shell", "input", "keyevent", "KEYCODE_HOME")
    time.sleep(2)
    playing.launch(cold=False)
    playing.find("ready")
    print("PASS foreground return", flush=True)
    playing.command("shell", "input", "keyevent", "KEYCODE_BACK")
    time.sleep(2)
    playing.launch()
    playing.find("play")
    print("PASS reopening waits for Play", flush=True)
    play(playing, seat)
    playing.find("sign_out", tap=True)
    playing.find("remember_lesson")
    for device in (first, second):
        device.launch()
        device.find("connect")
    print("PASS both signed out", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--adb", default="adb")
    parser.add_argument("--totp-pair", action="store_true", help="use consecutive public example steps")
    args = parser.parse_args()
    base = [args.adb, "-P", "5193", "-s"]
    a = Launcher([*base, "emulator-5756"], "PwmApi278A")
    b = Launcher([*base, "emulator-5758"], "PwmApi278B")
    with ExitStack() as cleanup:
        cleanup.callback(a.route, False)
        cleanup.callback(b.route, False)
        exercise(a, b, paired_codes=args.totp_pair)
    print("PASS two launchers")
