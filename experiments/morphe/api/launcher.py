"""Exercise the Android launcher using only the disposable loopback APK and fixed UI choices."""

import argparse
import re
import subprocess
import time
import xml.etree.ElementTree as ET
from pathlib import Path

from run import PACKAGE, PORT, check_avd


def labels():
    """Load both translations of fixed controls from the two lesson source trees.

    Returns:
        Mapping from Android string IDs to normalized labels.
    """
    folder = Path(__file__).resolve().parent
    result = {}
    for source in (folder, folder.parent / "dialog"):
        for path in (source / "res").glob("values*/strings.xml"):
            for node in ET.parse(path).findall("string"):
                result.setdefault(node.attrib["name"], set()).add(node.text.casefold())
    return result


class Launcher:
    """Observe and drive the visible activity of an isolated lesson, without reading app storage."""

    def __init__(self, adb, profile="PwmApi278"):
        """Check the target before making any change.

        Args:
            adb: ADB command prefix for the isolated emulator.
            profile: Expected single-device or twin exercise profile.

        Raises:
            RuntimeError: Profile isolation checks failed.
        """
        check_avd(adb, profile)
        self.adb = adb
        self.labels = labels()
        self.connected = []

    def command(self, *args):
        """Invoke a fixed ADB command without emitting its output.

        Args:
            *args: Command and parameters.

        Returns:
            Command output, held only in memory.

        Raises:
            subprocess.SubprocessError: The command failed or timed out.
        """
        return subprocess.check_output([*self.adb, *args], encoding="utf-8", timeout=25)

    def route(self, enabled):
        """Change only this lesson's HTTPS and game mappings.

        Args:
            enabled: True to forward the test port, False to close it.
        """
        if enabled:
            for endpoint in (PORT, "tcp:19546"):
                if endpoint not in self.connected:
                    self.command("reverse", "--no-rebind", endpoint, endpoint)
                    self.connected.append(endpoint)
        else:
            while self.connected:
                self.command("reverse", "--remove", self.connected[-1])
                self.connected.pop()

    def launch(self, *, cold=True, next_tick=False):
        """Open the launcher component, optionally stopping the previous process.

        Args:
            cold: Require a cold restart. Otherwise bring the current task to the foreground.
            next_tick: Select the second public sample in the paired demonstration.

        Raises:
            RuntimeError: The original process did not stop.
        """
        if cold:
            self.command("shell", "am", "force-stop", PACKAGE)
            if PACKAGE in self.command("shell", "ps", "-A", "-o", "NAME").splitlines():
                raise RuntimeError("Process still present")
        intent = ["-a", "android.intent.action.MAIN", "-c", "android.intent.category.LAUNCHER"]
        component = PACKAGE + "/lab.pwm.dialog.Lab"
        selected = self.command("shell", "cmd", "package", "resolve-activity", "--brief", *intent, "-p", PACKAGE)
        if component not in selected.splitlines():
            raise RuntimeError("Unexpected launcher")
        if next_tick:
            intent.extend(["--ez", "lesson_next_tick", "true"])
        result = self.command("shell", "am", "start", "-W", *intent, "-f", "0x10200000", "-n", component)
        if "Status: ok" not in result or ("LaunchState: COLD" in result) != cold:
            raise RuntimeError("Unexpected launch state")

    def find(self, key, *, tap=False, checked=None):
        """Check a localized label and optionally press its visible control.

        Args:
            key: String resource ID in the exercise.
            tap: Limit matches to enabled, clickable controls and press the match.
            checked: Required initial state of a checkbox, if specified.

        Raises:
            RuntimeError: Timed out, or an unexpected editable field appeared.
        """
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline:
            xml = self.command("exec-out", "uiautomator", "dump", "/dev/tty")
            start = xml.find("<hierarchy")
            if start == -1 or "</hierarchy>" not in xml:
                time.sleep(0.3)
                continue
            tree = ET.fromstring(xml[start : xml.index("</hierarchy>") + len("</hierarchy>")])
            nodes = [node.attrib for node in tree.iter("node") if node.get("package") == PACKAGE]
            if any(item["class"] == "android.widget.EditText" for item in nodes):
                raise RuntimeError("Unexpected text input")
            count = sum(item["text"].casefold() in self.labels["play"] for item in nodes)
            if count > 1:
                raise RuntimeError("Multiple Play controls")
            for item in nodes:
                if item["text"].casefold() not in self.labels[key]:
                    continue
                if checked is not None and (item["checkable"] != "true" or item["checked"] != str(checked).lower()):
                    raise RuntimeError("Unexpected checkbox state: " + key)
                if key == "role_list":
                    rows = [
                        node
                        for node in nodes
                        if node["class"] == "android.widget.Button" and node["enabled"] == "false"
                    ]
                    if [row["text"] for row in rows] != ["1 · LumenFox", "2 · AsterOwl"]:
                        raise RuntimeError("Unexpected lesson roster order")
                    if any(row["clickable"] != "false" for row in rows):
                        raise RuntimeError("Unexpected character action")
                if key in {"ready", "remember_lesson", "role_list"} and count:
                    raise RuntimeError("Unexpected Play control")
                if not tap:
                    return
                if item["clickable"] == "true" and item["enabled"] == "true":
                    left, top, right, bottom = map(int, re.findall(r"-?\d+", item["bounds"]))
                    self.command("shell", "input", "tap", str((left + right) // 2), str((top + bottom) // 2))
                    return
        raise RuntimeError("Expected control missing: " + key)

    def forget_server(self):
        """Clear just the saved server through the UI before the next exercise."""
        self.find("remember_lesson", checked=False)
        self.find("back", tap=True)
        self.find("remember_server", checked=True, tap=True)
        self.find("connect", tap=True)
        self.find("remember_lesson", checked=False)
        self.launch()
        self.find("remember_server", checked=False)

    def preferences(self):
        """Keep host and sign-in choices independent across process death and an outage."""
        self.find("remember_server", checked=False)
        self.find("connect", tap=True)
        self.find("remember_lesson", checked=False, tap=True)
        self.find("enter", tap=True)
        self.find("play")
        self.launch()
        self.find("remember_server", checked=False, tap=True)
        self.find("connect", tap=True)
        self.find("play")
        print("PASS sign-in only waits for server choice", flush=True)
        self.route(False)
        self.launch()
        self.find("offline")
        self.find("remember_server", checked=True)
        self.route(True)
        self.find("connect", tap=True)
        self.find("play")
        print("PASS outage preserves both preferences", flush=True)
        self.find("sign_out", tap=True)
        self.find("remember_lesson", checked=False)
        self.launch()
        self.forget_server()
        print("PASS logout keeps server until the choice is cleared", flush=True)

    def idle(self, phase):
        """Check user-initiated actions after expiry without restarting the open form.

        Args:
            phase: Short-lived access with TOTP, logout, no persistence or expired renewal.

        Raises:
            RuntimeError: The expected Android controls are missing.
        """
        if phase == "idle-totp":
            self.find("remember_server", checked=False, tap=True)
        self.find("connect", tap=True)
        if phase != "idle-guest":
            self.find("remember_lesson", tap=True)
        self.find("enter", tap=True)
        if phase == "idle-totp":
            self.find("confirm", tap=True)
        self.find("play")
        time.sleep(31 if phase == "idle-totp" else 11)
        print("CHECK after-pause", phase, flush=True)
        if phase == "idle-totp":
            self.route(False)
            self.find("play", tap=True)
            self.find("offline")
            self.route(True)
        self.find("sign_out" if phase == "idle-logout" else "play", tap=True)
        if phase in {"idle-guest", "idle-expired"}:
            self.find("expired")
        elif phase == "idle-totp":
            self.find("ready")
            self.launch()
            self.find("play")
            self.find("sign_out", tap=True)
        self.find("remember_lesson", checked=False)
        self.launch()
        if phase == "idle-totp":
            self.forget_server()
        else:
            self.find("connect")

    def exercise(self, phase):
        """Check a single launcher scenario including the visible result of a cold restart.

        Args:
            phase: Chosen fixture, saved-state preparation or revoked-session check.

        Raises:
            RuntimeError: A visible state or process check failed.
        """
        self.route(True)
        self.launch(next_tick=phase == "second-totp")
        if phase == "preferences":
            self.preferences()
            return
        if phase.startswith("idle-"):
            self.idle(phase)
            return
        if phase == "revoked":
            self.find("expired")
            self.launch()
            self.forget_server()
            return
        self.find("connect", tap=True)
        if phase == "wrong-root":
            self.find("invalid")
            return
        self.find("back", tap=True)
        if phase != "plain":
            self.find("remember_server", checked=False, tap=True)
        self.find("connect", tap=True)
        if phase == "plain":
            self.find("enter", tap=True)
            self.find("play")
            self.launch()
            self.find("remember_server", checked=False, tap=True)
            self.find("connect", tap=True)
        self.find("remember_lesson", tap=True)
        self.find("enter", tap=True)
        if phase in {"first-totp", "second-totp"}:
            self.find("confirm", tap=True)
        if phase == "totp":
            self.find("confirm")
            self.find("back", tap=True)
            self.find("enter", tap=True)
            self.find("confirm", tap=True)
        self.find("play")
        if phase in {"prepare", "first-totp", "second-totp"}:
            return
        self.route(False)
        self.launch()
        self.find("offline")
        self.route(True)
        self.find("connect", tap=True)
        self.find("play")
        self.launch()
        self.find("play")
        print("CHECK before-play", time.time_ns(), flush=True)
        self.find("play", tap=True)
        if phase == "roster":
            self.find("role_list")
            self.launch()
            self.find("play", tap=True)
            self.find("role_list")
        else:
            self.find("ready")
        self.find("sign_out", tap=True)
        self.find("remember_lesson", checked=False)
        self.launch()
        self.forget_server()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--adb", default="adb")
    parser.add_argument("--profile", default="PwmApi278", choices=("PwmApi278", "PwmApi278A"))
    parser.add_argument(
        "--phase",
        required=True,
        choices=[
            "wrong-root",
            "preferences",
            "plain",
            "totp",
            "prepare",
            "revoked",
            "roster",
            "idle-totp",
            "idle-guest",
            "idle-expired",
            "idle-logout",
        ],
    )
    args = parser.parse_args()
    launcher = Launcher([args.adb, "-P", "5193", "-s", "emulator-5756"], args.profile)
    try:
        launcher.exercise(args.phase)
    finally:
        launcher.route(False)
    print("PASS launcher", args.phase)
