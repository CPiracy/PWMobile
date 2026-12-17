"""Verify one shared game across two isolated, independent Android installations."""

import argparse
import time
from contextlib import ExitStack
from pathlib import Path

from launcher import Launcher


def verify_tickets(lines, clicks):
    """Match exactly one successful ticket to each observed Play action.

    Args:
        lines: Fresh lesson server output from the same host as the driver.
        clicks: Pairs of host timestamps from the tap and the visible game response.

    Raises:
        RuntimeError: A ticket reply was missing, unexpected or outside its action.
    """
    tickets = []
    for line in lines:
        parts = line.split()
        if parts[:1] != ["REPLY"] or parts[2:3] != ["/session/ticket"]:
            continue
        if len(parts) != 4 or parts[3] != "201" or not parts[1].isdecimal():
            raise RuntimeError("Expected a complete 201 ticket reply")
        tickets.append(int(parts[1]))
    if not clicks or len(tickets) != len(clicks):
        raise RuntimeError(f"Expected {len(clicks)} ticket replies, received {len(tickets)}")
    for number, (stamp, (start, end)) in enumerate(zip(tickets, clicks, strict=True), 1):
        if not start <= stamp <= end:
            raise RuntimeError(f"Ticket reply outside Play action {number}")


def exercise(first, second, *, paired_codes=False):
    """Check admission, replacement and cancellation through normal Android buttons.

    Args:
        first: Verified launcher for the first isolated emulator.
        second: Verified launcher for the second isolated emulator.
        paired_codes: Confirm sign-in on distinct sample steps and sign out A first.

    Returns:
        Host timestamps bounding each requested game admission.

    Raises:
        RuntimeError: The expected state was missing or Play was offered twice.
    """

    clicks = []

    def play(device, seat):
        """Press the sole visible Play control and require game admission.

        Args:
            device: Launcher of the requesting emulator.
            seat: Synthetic seat name for the host checkpoint.
        """
        start = time.time_ns()
        print("CHECK play", seat, start, flush=True)
        device.find("play", tap=True)
        device.find("ready")
        end = time.time_ns()
        clicks.append((start, end))
        print("CHECK ready", seat, end, flush=True)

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
    waiting.find("remember_lesson", checked=False)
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
    playing.find("remember_lesson", checked=False)
    for device in (first, second):
        device.launch()
        device.find("remember_lesson", checked=False)
        device.find("back", tap=True)
        device.find("remember_server", checked=True)
    print("PASS both signed out", flush=True)
    return clicks


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--adb", default="adb")
    parser.add_argument("--totp-pair", action="store_true", help="use consecutive public example steps")
    parser.add_argument("--replies", type=Path, help="check the fresh lesson log for one ticket per Play action")
    args = parser.parse_args()
    if args.replies and not args.replies.is_file():
        parser.error("--replies must point to a fresh lesson log")
    base = [args.adb, "-P", "5193", "-s"]
    a = Launcher([*base, "emulator-5756"], "PwmApi278A")
    b = Launcher([*base, "emulator-5758"], "PwmApi278B")
    with ExitStack() as cleanup:
        cleanup.callback(a.route, False)
        cleanup.callback(b.route, False)
        clicks = exercise(a, b, paired_codes=args.totp_pair)
    if args.replies:
        verify_tickets(args.replies.read_text(encoding="utf-8").splitlines(), clicks)
        print(f"PASS {len(clicks)} tickets for {len(clicks)} Play actions")
    print("PASS two launchers")
