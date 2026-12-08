#!/usr/bin/env python3
"""Verify loopback API loss and recovery through an owned Android diagnostic app."""

import argparse
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from itertools import count
import json
from pathlib import Path
import re
import socket
import subprocess
from threading import Thread
from time import monotonic, sleep
from xml.etree import ElementTree


PACKAGE = "org.cpiracy.pwmobile.diagnostics"
BUTTON = "Проверить API"
GUEST_PORT = "tcp:18061"
APP_TIME = re.compile(r"^(\d+) мс\s+(.*)", re.DOTALL)
BOUNDS = re.compile(r"\[(\d+),(\d+)\]\[(\d+),(\d+)\]")
SCREENSHOT_HEADER = b"\x89PNG\r\n\x1a\n"


class ProbeError(RuntimeError):
    """The selected device or expected visible result could not be verified."""


class Android:
    """Use exactly one emulator attached to an explicitly selected ADB server."""

    def __init__(self, path, port, serial):
        """Store the ADB command prefix for this disposable emulator.

        Args:
            path: Platform Tools adb executable.
            port: Local ADB server port.
            serial: Emulator serial reported by that server.
        """
        self.command = [path, "-P", str(port), "-s", serial]
        self.port = port
        self.serial = serial

    def call(self, *args, timeout=8):
        """Run one bounded ADB command on the selected emulator.

        Keep the output as bytes because screenshots are transferred over the
        same command interface as text.

        Args:
            *args: ADB subcommand and arguments.
            timeout: Command deadline in seconds.

        Returns:
            Standard output as bytes.

        Raises:
            ProbeError: ADB failed or exceeded its deadline.
        """
        try:
            return subprocess.run([*self.command, *args], check=True, capture_output=True, timeout=timeout).stdout
        except (OSError, subprocess.SubprocessError) as error:
            raise ProbeError(f"ADB {' '.join(args[:3])}: {error}") from error

    def metadata(self):
        """Identify the emulator and record the installed test input.

        Confirm that the dedicated ADB server is already listening, since adb
        normally starts a new server when its first connection fails.

        Returns:
            Device, display, ADB, and installed APK identifiers for the report.

        Raises:
            ProbeError: The emulator or the diagnostic APK could not be verified.
        """
        try:
            with socket.create_connection(("127.0.0.1", self.port), timeout=1):
                pass
        except OSError as error:
            raise ProbeError(f"Start the dedicated ADB server on port {self.port}") from error
        if self.call("shell", "getprop", "ro.kernel.qemu").strip() != b"1":
            raise ProbeError("Select an Android emulator for this disposable test")
        package_lines = self.call("shell", "pm", "path", PACKAGE).decode().splitlines()
        if len(package_lines) != 1 or not package_lines[0].startswith("package:"):
            raise ProbeError(f"Install the single owned diagnostic APK {PACKAGE}")
        apk = package_lines[0].removeprefix("package:")
        if not re.fullmatch(r"/data/app/[A-Za-z0-9._~+\-/=]+/base\.apk", apk):
            raise ProbeError("Unexpected installed APK path")
        sha256 = self.call("shell", "sha256sum", apk).decode().split()[0]
        if not re.fullmatch("[0-9a-f]{64}", sha256):
            raise ProbeError("Could not verify the installed APK SHA-256")
        return {
            "serial": self.serial, "adb_port": self.port, "adb_version": self.call("version").decode().splitlines()[0],
            "android_api": int(self.call("shell", "getprop", "ro.build.version.sdk")),
            "android_build": self.call("shell", "getprop", "ro.build.fingerprint").decode().strip(),
            "display": self.call("shell", "wm", "size").decode().strip(), "apk_sha256": sha256,
        }


class BootstrapHandler(BaseHTTPRequestHandler):
    """Serve a different synthetic marker on each ordinary localhost request."""

    timeout = 2

    def do_GET(self):
        """Return a new marker for each request to the diagnostic endpoint."""
        if self.path != "/bootstrap":
            self.send_error(404)
            return
        body = json.dumps({"fixture": "local", "visit": next(self.server.visits)}).encode("ascii")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, _format, *_args):
        """Suppress HTTP access logs to keep stdout focused on the UI checks.

        Args:
            _format: Unused HTTP server logging format.
            *_args: Unused HTTP server logging arguments.
        """


@contextmanager
def bootstrap_fixture():
    """Serve the synthetic fixture for the lifetime of one probe.

    Yields:
        The automatically assigned loopback port.
    """
    with ThreadingHTTPServer(("127.0.0.1", 0), BootstrapHandler) as server:
        server.visits = count(1)
        worker = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.1}, daemon=True)
        worker.start()
        try:
            yield server.server_port
        finally:
            server.shutdown()
            worker.join()


def parse_layout(raw, package):
    """Find the enabled probe button and text inside its Android package.

    UIAutomator appends a status line after its XML hierarchy. Keeping just the
    hierarchy avoids treating that trailer as part of the window.

    Args:
        raw: UIAutomator output.
        package: Android package to inspect.

    Returns:
        A pair containing the button center or None and the package's text.

    Raises:
        ProbeError: The hierarchy was invalid or had multiple matching buttons.
    """
    start, end = raw.find(b"<hierarchy"), raw.rfind(b"</hierarchy>")
    if start < 0 or end < start:
        raise ProbeError("Android did not return a UI hierarchy")
    try:
        tree = ElementTree.fromstring(raw[start:end + len(b"</hierarchy>")])
    except ElementTree.ParseError as error:
        raise ProbeError("Android returned a malformed UI hierarchy") from error
    buttons, texts = [], []
    for node in tree.iter("node"):
        if node.get("package") != package:
            continue
        visible = node.get("text", "")
        if visible:
            texts.append(visible)
        if (visible.casefold() == BUTTON.casefold() and node.get("class") == "android.widget.Button"
                and node.get("enabled") == "true"):
            if bounds := BOUNDS.fullmatch(node.get("bounds", "")):
                left, top, right, bottom = map(int, bounds.groups())
                if left < right and top < bottom:
                    buttons.append(((left + right) // 2, (top + bottom) // 2))
    if len(buttons) > 1:
        raise ProbeError("The API check button is ambiguous")
    return (buttons[0] if buttons else None), texts


def current_route(device):
    """Read the ADB reverse mapping for the app's fixed guest port.

    Args:
        device: ADB connection for the selected emulator.

    Returns:
        The mapping target, or None if the port has no mapping.

    Raises:
        ProbeError: ADB failed or reported multiple targets for the same port.
    """
    routes = (line.split() for line in device.call("reverse", "--list").decode().splitlines())
    matches = [parts[-1] for parts in routes if len(parts) >= 2 and parts[-2] == GUEST_PORT]
    if len(matches) > 1:
        raise ProbeError("Android reported multiple mappings for the diagnostic port")
    return matches[0] if matches else None


def app_running(device):
    """Check whether the diagnostic app has a running process.

    Args:
        device: ADB connection for the selected emulator.

    Returns:
        Whether Android reports a process for the diagnostic package.

    Raises:
        ProbeError: ADB could not inspect the selected emulator.
    """
    return bool(device.call("shell", f"pidof {PACKAGE} || true").strip())


def wait_for_view(device, predicate, deadline):
    """Poll the accessibility tree until the expected UI state appears.

    Args:
        device: ADB connection for the selected emulator.
        predicate: Callable that receives the button and text from each dump.
        deadline: Deadline from the monotonic clock.

    Returns:
        The first truthy observation returned by the predicate.

    Raises:
        ProbeError: No matching result arrived or the hierarchy could not be read.
    """
    while (remaining := deadline - monotonic()) > 0:
        view = parse_layout(device.call("exec-out", "uiautomator", "dump", "/dev/tty",
                                        timeout=min(remaining, 6)), PACKAGE)
        if value := predicate(*view):
            return value
        sleep(min(max(deadline - monotonic(), 0), 0.15))
    raise ProbeError("Timeout waiting for the expected state in the diagnostic app")


def check_view(device, *, visit, timeout):
    """Press the diagnostic button and wait for the expected response.

    Fresh server markers distinguish a new success from any result still drawn
    by the application before a request has completed.

    Args:
        device: ADB connection for the selected emulator.
        visit: Expected fixture marker, or None when the route is disconnected.
        timeout: Maximum seconds for the interaction and its visible outcome.

    Returns:
        The displayed response and elapsed time, with its marker on success.

    Raises:
        ProbeError: The interaction or its result could not be verified.
    """
    deadline = monotonic() + timeout
    button = wait_for_view(device, lambda button, _: button, deadline)
    device.call("shell", "input", "tap", *map(str, button), timeout=max(deadline - monotonic(), 0.001))

    def result(button, texts):
        """Return the matching response once the app has reenabled the button.

        Args:
            button: Center of the enabled button, or None.
            texts: Text nodes from the diagnostic app.

        Returns:
            The matching response dictionary, or None while waiting.
        """
        if button is None:
            return None
        for text in texts:
            if match := APP_TIME.match(text):
                elapsed, body = match.groups()
                if visit is None and body.startswith("Ошибка запроса"):
                    return {"app_elapsed_ms": int(elapsed), "response": "Request failed", "observed": body}
                if visit is not None and (status := re.fullmatch(r"HTTP 200\s+(\{.*\})", body, re.DOTALL)):
                    try:
                        payload = json.loads(status[1])
                    except json.JSONDecodeError:
                        continue
                    if payload == {"fixture": "local", "visit": visit}:
                        return {"app_elapsed_ms": int(elapsed), "response": "HTTP 200", "visit": visit}
        return None

    return wait_for_view(device, result, deadline)


def screenshot(device, path):
    """Save a PNG frame from the diagnostic emulator.

    Args:
        device: ADB connection for the selected emulator.
        path: Destination image file.

    Raises:
        ProbeError: Android did not provide a PNG.
        OSError: The output file could not be written.
    """
    captured = device.call("exec-out", "screencap", "-p")
    if not captured.startswith(SCREENSHOT_HEADER):
        raise ProbeError("Android did not return a PNG frame")
    path.write_bytes(captured)


def run_probe(device, output, timeout):
    """Exercise the connected, disconnected, and recovered API states.

    The route belongs to this run only when its target is the fixture's assigned
    port. ADB mappings found on entry are left in place.

    Args:
        device: ADB connection for the selected emulator.
        output: Directory for screenshots.
        timeout: Maximum seconds for each visible response.

    Returns:
        Ordered results for the checks, including any cleanup failure.
    """
    checks = []
    try:
        if current_route(device) is not None:
            raise ProbeError(f"The guest diagnostic port {GUEST_PORT} is already mapped")
        if app_running(device):
            raise ProbeError("The diagnostic app is already running on the selected emulator")
    except ProbeError as error:
        return [{"name": "preflight", "status": "failed", "detail": str(error)}]

    with bootstrap_fixture() as port:
        target = f"tcp:{port}"

        def detach():
            """Remove this probe's ADB route and verify that it is gone.

            Raises:
                ProbeError: The mapping changed, or ADB could not remove it.
            """
            current = current_route(device)
            if current is None:
                return
            if current != target:
                raise ProbeError("The diagnostic route changed outside the probe")
            device.call("reverse", "--remove", GUEST_PORT)
            if current_route(device) is not None:
                raise ProbeError("The diagnostic route was not removed")

        try:
            device.call("shell", "am", "start", "-W", "-n", f"{PACKAGE}/.MainActivity", timeout=25)
            for name, visit in (("connected", 1), ("disconnected", None), ("recovered", 2)):
                if any(row["status"] == "failed" for row in checks):
                    checks.append({"name": name, "status": "skipped"})
                    continue
                start = monotonic()
                row = {"name": name, "status": "passed", "host_loopback_port": port}
                try:
                    if visit is None:
                        detach()
                    else:
                        device.call("reverse", "--no-rebind", GUEST_PORT, target)
                        if current_route(device) != target:
                            raise ProbeError("ADB did not install the requested loopback route")
                    row.update(check_view(device, visit=visit, timeout=timeout))
                except ProbeError as error:
                    row.update(status="failed", detail=str(error))
                row["wall_ms"] = round((monotonic() - start) * 1000)
                try:
                    screenshot(device, output / f"{name}.png")
                except (ProbeError, OSError) as error:
                    row.update(status="failed", artifact_error=str(error))
                checks.append(row)
        except ProbeError as error:
            checks.append({"name": "launch", "status": "failed", "detail": str(error)})
        except KeyboardInterrupt:
            checks.append({"name": "cancelled", "status": "failed", "detail": "Interrupted before all checks completed"})
        finally:
            cleanup = {"name": "cleanup", "status": "passed"}
            errors = []

            def stop_app():
                """Stop the diagnostic process started during this run.

                Raises:
                    ProbeError: The diagnostic package is still running or ADB failed.
                """
                device.call("shell", "am", "force-stop", PACKAGE)
                if app_running(device):
                    raise ProbeError("The diagnostic app is still running after cleanup")

            for action in (detach, stop_app):
                try:
                    action()
                except ProbeError as error:
                    errors.append(str(error))
            if errors:
                cleanup.update(status="failed", detail="; ".join(errors))
            checks.append(cleanup)
    return checks


def write_report(output, metadata, checks):
    """Write the same observations as JSON and JUnit XML.

    Args:
        output: Directory for both reports.
        metadata: Identifiers for the test environment.
        checks: Ordered results with status and optional timing or error details.

    Raises:
        OSError: Either report could not be written.
    """
    with (output / "summary.json").open("w", encoding="utf-8") as file:
        json.dump({"device": metadata, "checks": checks}, file, ensure_ascii=False, indent=2)
        file.write("\n")
    suite = ElementTree.Element("testsuite", name="diagnostic-android-api", tests=str(len(checks)),
                                failures=str(sum(row["status"] == "failed" for row in checks)),
                                skipped=str(sum(row["status"] == "skipped" for row in checks)))
    for row in checks:
        case = ElementTree.SubElement(suite, "testcase", name=row["name"],
                                      time=f"{row.get('wall_ms', 0) / 1000:.3f}")
        if row["status"] == "failed":
            ElementTree.SubElement(case, "failure", message=row.get("detail", row.get("artifact_error", "")))
        elif row["status"] == "skipped":
            ElementTree.SubElement(case, "skipped")
    ElementTree.ElementTree(suite).write(output / "junit.xml", encoding="utf-8", xml_declaration=True)


def main(argv=None):
    """Run the probe and save its report for one isolated Android emulator.

    Args:
        argv: Optional arguments overriding the command line.

    Returns:
        Zero after all checks pass and one when any check fails.

    Raises:
        OSError: The output directory or reports could not be written.
    """
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--adb", default="adb", help="path to the platform-tools adb executable")
    parser.add_argument("--adb-port", type=int, required=True, help="local ADB server port")
    parser.add_argument("--serial", required=True, help="serial of the dedicated Android emulator")
    parser.add_argument("--out", type=Path, required=True, help="new directory for the results and screenshots")
    parser.add_argument("--timeout", type=float, default=20, help="maximum seconds per visible UI result")
    args = parser.parse_args(argv)
    if not re.fullmatch(r"emulator-\d+", args.serial) or not 1 <= args.adb_port <= 65535:
        parser.error("set the serial and ADB server port of a dedicated emulator")
    if not 1 <= args.timeout <= 60:
        parser.error("--timeout must be between 1 and 60 seconds")
    args.out.mkdir(parents=True, exist_ok=False)
    metadata = {"serial": args.serial, "adb_port": args.adb_port, "phase_timeout_s": args.timeout}
    device = Android(args.adb, args.adb_port, args.serial)
    try:
        metadata.update(device.metadata())
        checks = run_probe(device, args.out, args.timeout)
    except ProbeError as error:
        checks = [{"name": "preflight", "status": "failed", "detail": str(error)}]
    except KeyboardInterrupt:
        checks = [{"name": "cancelled", "status": "failed", "detail": "Interrupted before the probe started"}]
    write_report(args.out, metadata, checks)
    print(f"Android API probe {args.serial}: " + ", ".join(f"{row['name']} {row['status']}" for row in checks))
    return int(any(row["status"] == "failed" for row in checks))


if __name__ == "__main__":
    raise SystemExit(main())
