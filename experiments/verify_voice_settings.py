#!/usr/bin/env python3
"""Verify and restore both Party voice switches in a disposable Global APK."""

import argparse
from functools import cache
from io import BytesIO
import json
from pathlib import Path
from time import sleep

from PIL import Image

from capture_android_frame import adb, read_device, read_gles, save_image
from check_lab_space import require_free_space


CONTROLS = {"party": (480, 260), "real_time": (773, 350), "close": (854, 55), "open": (36, 24)}
PARTY_CHAT = "party-chat"
UNKNOWN = "unknown"
SCREENSHOTS = Path(__file__).resolve().parents[1] / "research/screenshots"
SETTINGS_FRAME = SCREENSHOTS / "windows-android-pilot/chat-settings.png"
PARTY_FRAME = SCREENSHOTS / "voice-settings-121/closed.png"


def glyph_pixels(frame, box, threshold, light):
    """Find text pixels in a grayscale rectangle.

    Args:
        frame: Grayscale screen or reference image.
        box: Bounds of the text in the frame.
        threshold: Grayscale cutoff, or None to use the brightest tenth of the crop.
        light: Whether letters are lighter than the background.

    Returns:
        The offsets of pixels classified as letters within the rectangle.
    """
    pixels = frame.crop(box).tobytes()
    if threshold is None:
        threshold = sorted(pixels)[9 * len(pixels) // 10]
    return {i for i, pixel in enumerate(pixels) if (pixel >= threshold) == light}


@cache
def reference_glyphs(path, box, threshold, light):
    """Load a known screen's text pixels once per probe.

    Args:
        path: Reference frame recorded on the expected screen.
        box: Bounds of the reference title or tab label.
        threshold: Grayscale cutoff, or None to compute it from the crop.
        light: Whether the label uses light text.

    Returns:
        Pixel offsets forming the reference text.

    Raises:
        OSError: The reference frame could not be opened.
        ValueError: The reference crop did not yield any text pixels.
    """
    with Image.open(path) as frame:
        pixels = glyph_pixels(frame.convert("L"), box, threshold, light)
    if not pixels:
        raise ValueError(f"No text in Voice Settings reference {path.name} at {box}")
    return pixels


def matches_text(frame, path, box, threshold, *, light=False):
    """Compare a screen label with its reference glyphs.

    Compare the shared pixels against the union to account for both missing
    letters and unrelated foreground pixels.

    Args:
        frame: Current grayscale screen.
        path: Recorded screen containing the expected label.
        box: Bounds where the label appears in both frames.
        threshold: Grayscale cutoff, or None to compute it independently for each frame.
        light: Whether the label uses light text.

    Returns:
        Whether at least 80 percent of the union matches the reference.
    """
    expected = reference_glyphs(path, box, threshold, light)
    actual = glyph_pixels(frame, box, threshold, light)
    return len(expected & actual) >= 0.8 * len(expected | actual)


def read_switches(frame):
    """Identify the English Chat Settings panel or the selected Party chat.

    Args:
        frame: A 960 by 540 image from the disposable Global 17990 APK.

    Returns:
        The two switches in Party auto-play and real-time Party/Group order, PARTY_CHAT, or UNKNOWN.
    """
    if frame.size != (960, 540):
        return UNKNOWN
    gray = frame.convert("L")
    party_title = matches_text(gray, PARTY_FRAME, (181, 6, 333, 26), None, light=True)
    party_tab = matches_text(gray, PARTY_FRAME, (13, 151, 60, 178), 90)
    if not matches_text(gray, SETTINGS_FRAME, (439, 46, 545, 65), 104):
        return PARTY_CHAT if party_title and party_tab else UNKNOWN
    rgb = frame.convert("RGB")

    def count_pixels(box, matches):
        """Count pixels matching a switch indicator within its expected bounds.

        Args:
            box: Bounds of the indicator.
            matches: Predicate that takes red, green, and blue values.

        Returns:
            The number of matching pixels in the rectangle.
        """
        image = rgb.crop(box)
        return sum(count for count, value in image.getcolors(image.width * image.height) if matches(*value))

    left, right = (
        count_pixels(box, lambda *pixel: min(pixel) >= 218 and max(pixel) - min(pixel) < 33) >= 20
        for box in ((731, 344, 747, 359), (789, 344, 805, 359))
    )
    if left == right:
        return UNKNOWN
    indicator = (474, 253, 490, 267)
    party = count_pixels(indicator, lambda r, g, b: g - r > 29 and g - b > 13) >= 40
    unchecked = count_pixels(
        indicator, lambda r, g, b: 90 <= g < 145 and max(r, g, b) - min(r, g, b) < 20
    ) >= 200
    if party == unchecked:
        return UNKNOWN
    return party, right


def verify_voice_settings(tap, observe):
    """Change both settings independently, reopen the panel, and restore the original settings.

    Args:
        tap: Callback taking the action name of one switch or panel button.
        observe: Read-only callback returning the detected state for a named step.

    Raises:
        ValueError: A switch did not change independently, persist across reopen, or restore.
        ExceptionGroup: Both the probe and restoration failed.
    """
    def verify_state(name, expected):
        """Check the observed screen and switches before taking the next action.

        Args:
            name: Label for the observation.
            expected: Screen identifier or expected switch pair.

        Raises:
            ValueError: The observed screen or switches differ.
        """
        actual = observe(name)
        if actual != expected:
            raise ValueError(f"Voice Settings {name} saw {actual}, expected {expected}")

    original = observe("initial")
    if original == PARTY_CHAT:
        raise ValueError("Open Chat Settings before running the probe")
    if original == UNKNOWN:
        raise ValueError("Unknown screen. Start on English Chat Settings at 960×540")
    party, real_time = original

    def restore():
        """Restore the switches and verify them after another reopen.

        Raises:
            ValueError: The screen is unrecognized or restoration could not be verified.
        """
        current = observe("before-restore")
        if current == PARTY_CHAT:
            tap("open")
            current = observe("restore-opened")
        if current in (PARTY_CHAT, UNKNOWN):
            raise ValueError(f"Cannot restore the original settings from {current}")
        if current[0] != party:
            tap("party")
            verify_state("restore-party", (party, current[1]))
        if current[1] != real_time:
            tap("real_time")
        verify_state("restored", original)
        tap("close")
        verify_state("restore-closed", PARTY_CHAT)
        tap("open")
        verify_state("restored-reopened", original)

    try:
        tap("party")
        verify_state("party-changed", (not party, real_time))
        tap("real_time")
        verify_state("both-changed", (not party, not real_time))
        tap("close")
        verify_state("closed", PARTY_CHAT)
        tap("open")
        verify_state("reopened", (not party, not real_time))
    except BaseException as primary:
        try:
            restore()
        except BaseException as cleanup:
            raise BaseExceptionGroup("Voice Settings probe and restoration failed", [primary, cleanup]) from None
        raise
    restore()


def main(argv=None):
    """Drive the existing settings panel and save every verified state.

    Args:
        argv: Optional arguments to parse instead of the process command line.
    """
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--adb", default="adb", help="Android platform-tools executable")
    parser.add_argument("--adb-port", type=int, required=True, help="private ADB server port")
    parser.add_argument("--serial", required=True, help="selected disposable emulator serial")
    parser.add_argument("--out", required=True, type=Path, help="new directory for frames and the JSON report")
    args = parser.parse_args(argv)
    command = [args.adb, "-P", str(args.adb_port), "-s", args.serial]
    device, gles = read_device(command), read_gles(command)
    if not device.startswith("emulator-"):
        parser.error("Use a disposable local Android emulator")
    require_free_space(args.out)
    args.out.mkdir(parents=True, exist_ok=False)
    observations = {}
    frames = {}

    def tap(action):
        """Tap a verified English interface control using the selected ADB device.

        Args:
            action: Control name from the fixed 960 by 540 layout.
        """
        adb(command, "shell", "input", "tap", *CONTROLS[action])
        sleep(1.25)

    def observe(name):
        """Classify the selected Android screen and keep its PNG in memory.

        Disk writes run after the settings are restored, so an output failure
        cannot interrupt restoration.

        Args:
            name: Label for the captured verification step.

        Returns:
            The detected screen and switch state.
        """
        frames[name] = adb(command, "exec-out", "screencap", "-p")
        with Image.open(BytesIO(frames[name])) as frame:
            state = read_switches(frame)
        observations[name] = state
        return state

    failures = []
    try:
        verify_voice_settings(tap, observe)
    except Exception as error:
        failures.append(error)
    original = observations.get("initial")
    probe, restoration = "failed", "not-started"
    if isinstance(original, tuple):
        probe = "passed" if observations.get("reopened") == tuple(not value for value in original) else "failed"
        restoration = "passed" if observations.get("restored-reopened") == original else "failed"
    print(f"Voice Settings on {device}: probe {probe}, restoration {restoration}", flush=True)
    for name, frame in frames.items():
        try:
            save_image(frame, args.out / f"{name}.png", gles=gles, device=device)
        except (ValueError, OSError) as error:
            error.add_note(f"Writing {name}.png")
            failures.append(error)
    summary = {"device": device, "gles": gles, "controls": ["Party", "Real-time Party/Group MSG"],
               "probe": probe, "restoration": restoration, "observations": observations}
    try:
        (args.out / "summary.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    except OSError as error:
        failures.append(error)
    if len(failures) > 1:
        raise ExceptionGroup("Voice Settings run failed", failures)
    if failures:
        if isinstance(failures[0], ValueError) and not getattr(failures[0], "__notes__", None):
            parser.exit(1, f"{failures[0]}\n")
        raise failures[0]


if __name__ == "__main__":
    main()
