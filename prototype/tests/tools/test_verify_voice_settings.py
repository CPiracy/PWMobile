"""Check the Voice Settings acceptance sequence independently of an AVD."""

import json
import unittest
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import verify_voice_settings as probe
from PIL import Image, ImageDraw
from verify_voice_settings import read_switches, verify_voice_settings

SCREENSHOTS = Path(__file__).resolve().parents[3] / "research/screenshots"
CAPTURES = SCREENSHOTS / "windows-android-pilot"
PARTY_CAPTURE = SCREENSHOTS / "voice-settings-121/closed.png"


class VoiceSettingsEvidenceTest(unittest.TestCase):
    def test_reads_both_controls_from_confirmed_screens_and_rejects_another_screen(self):
        """Recognize checked and unchecked positions on the ordinary settings screen."""
        for filename, state in (("chat-settings.png", (True, True)), ("chat-settings-reopened.png", (False, False))):
            with self.subTest(filename=filename), Image.open(CAPTURES / filename) as frame:
                self.assertEqual(read_switches(frame), state)
        with Image.open(PARTY_CAPTURE) as frame:
            self.assertEqual(read_switches(frame.crop((0, 0, 960, 540))), "party-chat")

    def test_reads_each_setting_when_only_that_control_changes(self):
        """Recognize either setting changing alone using the saved endpoint screens."""
        with (
            Image.open(CAPTURES / "chat-settings.png") as enabled,
            Image.open(CAPTURES / "chat-settings-reopened.png") as disabled,
        ):
            party_off = enabled.copy()
            party_off.paste(disabled.crop((474, 253, 490, 267)), (474, 253))
            realtime_off = enabled.copy()
            realtime_off.paste(disabled.crop((715, 329, 820, 371)), (715, 329))

        self.assertEqual(read_switches(party_off), (False, True))
        self.assertEqual(read_switches(realtime_off), (True, False))

    def test_guest_party_switch_survives_restart_independently_of_real_time_audio(self):
        """Check the saved Guest sequence without operating a live device."""
        for name, enabled in (("chatsets", True), ("partyagain", False), ("partyboot", False), ("partyrestore", True)):
            with self.subTest(name=name), Image.open(SCREENSHOTS / "guest-chat-1212" / f"{name}.png") as frame:
                self.assertEqual(read_switches(frame), (enabled, True))

    def test_obscured_party_switch_stops_before_any_tap(self):
        """A missing checkmark alone does not establish that Party is off."""
        actions = []
        with Image.open(CAPTURES / "chat-settings.png") as frame:
            ImageDraw.Draw(frame).rectangle((463, 242, 498, 278), fill="white")
            self.assertEqual(read_switches(frame), "unknown")
            with self.assertRaises(ValueError):
                verify_voice_settings(actions.append, lambda _: read_switches(frame))
        self.assertEqual(actions, [])

    def test_gray_frame_with_a_switch_like_shape_is_unknown(self):
        frame = Image.new("RGB", (960, 540), (185, 185, 185))
        ImageDraw.Draw(frame).rectangle((789, 344, 805, 359), fill="white")
        self.assertEqual(read_switches(frame), "unknown")

    def test_dim_party_region_matches_but_the_world_hud_does_not(self):
        frame = Image.new("RGB", (960, 540))
        with Image.open(PARTY_CAPTURE.with_name("party-chat-dim-region.png")) as region:
            frame.paste(region, (0, 0))
        self.assertEqual(read_switches(frame), "party-chat")
        with Image.open(CAPTURES / "seeded-world.png") as world:
            self.assertEqual(read_switches(world), "unknown")

    def test_missing_party_reference_fails_before_switching(self):
        actions = []
        with (
            TemporaryDirectory() as temporary,
            Image.open(CAPTURES / "chat-settings.png") as frame,
            patch.object(probe, "PARTY_FRAME", Path(temporary) / "missing.png"),
        ):
            with self.assertRaises(FileNotFoundError):
                verify_voice_settings(actions.append, lambda _: read_switches(frame))
        self.assertEqual(actions, [])

    def test_unknown_after_close_does_not_trigger_open_or_hide_either_error(self):
        actions = []
        readings = {"initial": (True, True), "party-changed": (False, True), "both-changed": (False, False)}
        foreign = Image.new("RGB", (960, 540))

        def capture(name):
            return readings[name] if name in readings else read_switches(foreign)

        with self.assertRaises(ExceptionGroup) as caught:
            verify_voice_settings(actions.append, capture)
        self.assertEqual(actions, ["party", "real_time", "close"])
        primary, cleanup = caught.exception.exceptions
        self.assertIn("closed", str(primary))
        self.assertIn("restor", str(cleanup))
        self.assertIn("unknown", str(cleanup))

    def test_write_failure_at_first_switch_still_records_verified_restore(self):
        with (
            Image.open(CAPTURES / "chat-settings.png") as on,
            Image.open(CAPTURES / "chat-settings-reopened.png") as off,
        ):
            original, changed = on.convert("RGB"), off.convert("RGB")
        with Image.open(PARTY_CAPTURE) as frame:
            closed = frame.crop((0, 0, 960, 540))
        switches = [True, True]
        panel = True
        writes = []

        def adb(_, *args):
            nonlocal panel
            if args[:2] == ("exec-out", "screencap"):
                frame = original.copy() if panel else closed
                if panel:
                    for on, box in zip(switches, ((474, 253, 490, 267), (715, 329, 820, 371))):
                        if not on:
                            frame.paste(changed.crop(box), box)
                png = BytesIO()
                frame.save(png, format="PNG")
                return png.getvalue()
            action = next(name for name, point in probe.CONTROLS.items() if point == args[-2:])
            if action in ("party", "real_time"):
                index = action == "real_time"
                switches[index] = not switches[index]
            else:
                panel = action == "open"

        def save(png, path, **_):
            writes.append(path.stem)
            if path.stem in ("party-changed", "before-restore"):
                raise OSError("injected evidence write failure")
            path.write_bytes(png)

        with (
            TemporaryDirectory() as temporary,
            patch.object(probe, "adb", adb),
            patch.object(probe, "read_device", return_value="emulator-1234"),
            patch.object(probe, "read_gles", return_value=None),
            patch.object(probe, "require_free_space"),
            patch.object(probe, "sleep"),
            patch.object(probe, "save_image", save),
        ):
            output = Path(temporary) / "probe"
            with self.assertRaises(ExceptionGroup) as caught:
                probe.main(["--adb-port", "5000", "--serial", "emulator-1234", "--out", str(output)])
            self.assertEqual(switches, [True, True])
            self.assertIn("restored-reopened", writes)
            summary = json.loads((output / "summary.json").read_text(encoding="utf-8"))
            self.assertEqual((summary["probe"], summary["restoration"]), ("passed", "passed"))
            errors = caught.exception.exceptions
            self.assertEqual(len(errors), 2)
            self.assertTrue(all(isinstance(error, OSError) for error in errors))

    def test_each_control_changes_independently_and_original_state_is_restored(self):
        """Require a successful reopen and a verified restore even from a mixed initial state."""
        panel = True
        switches = [False, True]
        seen = []

        def tap(action):
            nonlocal panel
            if action in ("party", "real_time"):
                self.assertTrue(panel)
                index = action == "real_time"
                switches[index] = not switches[index]
            else:
                self.assertEqual(action, "close" if panel else "open")
                panel = not panel

        def capture(name):
            state = tuple(switches) if panel else "party-chat"
            seen.append((name, state))
            return state

        verify_voice_settings(tap, capture)
        self.assertIn(("closed", "party-chat"), seen)
        self.assertIn(("reopened", (True, False)), seen)
        self.assertIn(("restored", (False, True)), seen)
        self.assertEqual(seen[-1], ("restored-reopened", (False, True)))

    def test_lost_choice_is_a_failure_and_still_restores_the_original_state(self):
        """Report persistence loss even when the final cleanup restores both controls."""
        panel = True
        switches = [False, False]

        def tap(action):
            nonlocal panel
            if action in ("party", "real_time"):
                index = action == "real_time"
                switches[index] = not switches[index]
            else:
                panel = action == "open"
                if panel:
                    switches[0] = False

        def capture(_):
            return tuple(switches) if panel else "party-chat"

        with self.assertRaisesRegex(ValueError, "reopen"):
            verify_voice_settings(tap, capture)
        self.assertEqual(switches, [False, False])

    def test_rejects_a_close_button_that_does_not_close_the_settings(self):
        """Catch a no-op close even if the settings always show the newly toggled values."""
        switches = [False, False]

        def tap(action):
            if action in ("party", "real_time"):
                index = action == "real_time"
                switches[index] = not switches[index]

        with self.assertRaises(ExceptionGroup) as caught:
            verify_voice_settings(tap, lambda _: tuple(switches))
        self.assertIn("closed", str(caught.exception.exceptions[0]))
        self.assertIn("restore-closed", str(caught.exception.exceptions[1]))
        self.assertEqual(switches, [False, False])
