"""Run one private HTTPS lesson on a dedicated Android emulator."""

import argparse
import re
import subprocess

PORT = "tcp:19545"
PACKAGE = "lab.pwm.practice"


def check_avd(adb, profile="PwmApi278"):
    """Refuse devices outside the isolated lesson.

    Args:
        adb: Command prefix for the designated emulator.
        profile: Exact name of the single or paired disposable profile.

    Raises:
        RuntimeError: Profile, routes or installed packages differ from the fixture.
        subprocess.SubprocessError: The emulator did not answer.
    """

    def read(*args):
        """Read a diagnostic without invoking a host shell.

        Args:
            *args: Fixed ADB arguments for one isolation check.

        Returns:
            Trimmed UTF-8 output from the lab device.
        """
        return subprocess.check_output([*adb, *args], encoding="utf-8", timeout=20).strip()

    if profile not in {"PwmApi278", "PwmApi278A", "PwmApi278B"}:
        raise RuntimeError("Unknown lab profile")
    if read("emu", "avd", "name").splitlines()[0] != profile:
        raise RuntimeError("Wrong AVD")
    if read("shell", "getprop", "sys.boot_completed") != "1":
        raise RuntimeError("Boot incomplete")
    if read("shell", "pm", "list", "packages", "-3") != "package:" + PACKAGE:
        raise RuntimeError("Install only the patched exercise")
    if read("reverse", "--list"):
        raise RuntimeError("Expected no reverse ports")
    if "Active default network: none" not in read("shell", "dumpsys", "connectivity"):
        raise RuntimeError("Disconnect the emulator's external network")
    for family in ("-4", "-6"):
        routes = read("shell", "ip", family, "route", "show", "table", "all")
        if not routes or re.search(r"\bdev (?!(?:lo|dummy0)\b)", routes):
            raise RuntimeError("Unexpected routes")


def run(adb, mode, outage, profile="PwmApi278"):
    """Forward only the lab port and follow the instrumentation's two route signals.

    Args:
        adb: Command prefix for the designated emulator.
        mode: Server fixture, plain or totp, or wrong-root for TLS rejection.
        profile: Exact profile expected on emulator-5756.
        outage: Disconnect the loopback route before renewal and then restore it.

    Raises:
        ValueError: A renewal was requested after a TLS rejection.
        RuntimeError: Android reported a failure or missed a requested transition.
        subprocess.SubprocessError: ADB could not complete the exercise.
    """
    if mode == "wrong-root" and outage:
        raise ValueError("Offline renewal requires a trusted server")
    check_avd(adb, profile)
    connected = False

    def connect(enabled):
        """Change only the reverse mapping created by this run.

        Args:
            enabled: Whether to open the route or remove it.
        """
        nonlocal connected
        args = ["--no-rebind", PORT, PORT] if enabled else ["--remove", PORT]
        subprocess.run([*adb, "reverse", *args], check=True, timeout=10)
        connected = enabled

    command = [*adb, "shell", "am", "instrument", "-w", "-r", "-e", "mode", mode]
    if outage:
        command.extend(["-e", "outage", "yes"])
    command.append(PACKAGE + "/lab.pwm.dialog.ApiExercise")
    expected = f"PASS {mode}" + (" offline" if outage else "")
    signals = ["remove", "restore"] if outage else []
    result = done = False
    try:
        connect(True)
        with subprocess.Popen(command, stdout=subprocess.PIPE, text=True, encoding="utf-8") as process:
            for raw in process.stdout:
                line = raw.strip()
                if line.startswith("INSTRUMENTATION_STATUS: route="):
                    signal = line.split("=", 1)[1]
                    if not signals or signal != signals.pop(0):
                        raise RuntimeError("Unexpected route change")
                    connect(signal == "restore")
                if line == "INSTRUMENTATION_RESULT: result=" + expected:
                    result = True
                if line == "INSTRUMENTATION_CODE: -1":
                    done = True
                if line.startswith("INSTRUMENTATION_RESULT: failure="):
                    raise RuntimeError("Android exercise failed")
            if process.wait(timeout=10) or not done or not result or signals:
                raise RuntimeError("Incomplete Android exercise")
    finally:
        if connected:
            connect(False)
    print(expected)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--adb", default="adb")
    parser.add_argument("--profile", default="PwmApi278", choices=("PwmApi278", "PwmApi278A"))
    parser.add_argument("--mode", required=True, choices=["plain", "totp", "wrong-root"])
    parser.add_argument("--outage", action="store_true")
    args = parser.parse_args()
    run([args.adb, "-P", "5193", "-s", "emulator-5756"], args.mode, args.outage, args.profile)
