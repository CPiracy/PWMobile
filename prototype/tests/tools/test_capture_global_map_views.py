import json
import subprocess
import sys
import unittest
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

from capture_global_map_views import PointDeclined, capture, capture_points, copy_exit_result, events_since, main
from check_lab_space import GIB
from PIL import Image


class ScreenshotEvidenceTest(unittest.TestCase):
    def test_map_capture_keeps_the_source_and_labels_the_reported_gles_renderer(self):
        cases = (
            (
                "Google (Mesa), Android Emulator OpenGL ES Translator (llvmpipe (LLVM 19.1.7, 256 bits)), OpenGL ES 3.1",
                "GLES · Mesa llvmpipe",
            ),
            (
                "Google (Google), Android Emulator OpenGL ES Translator (Google SwiftShader), OpenGL ES 3.0",
                "GLES · SwiftShader",
            ),
            ("Qualcomm, Adreno (TM) 740, OpenGL ES 3.2", "GLES · Adreno (TM) 740"),
            (None, "GLES · unknown"),
        )
        original = Image.new("RGBA", (640, 360), (55, 96, 123, 240))
        stream = BytesIO()
        original.save(stream, format="PNG")
        frame = stream.getvalue()

        for info, label in cases:
            with self.subTest(renderer=label), TemporaryDirectory() as output:
                output = Path(output)
                log = output / "world.log"
                event = {
                    "event": "game_scene_assigned",
                    "role_id": 2,
                    "scene": 11,
                    "instance": 1,
                    "position": [206.42, 323.46, 201.0],
                }
                log.write_text(json.dumps(event) + "\n", encoding="utf-8")
                argv = [
                    "capture_global_map_views.py",
                    "11",
                    "--serial",
                    "emulator-5554",
                    "--out",
                    str(output),
                    "--account",
                    "map-review",
                    "--role",
                    "2",
                    "--server-log",
                    str(log),
                    "--request",
                    str(output / "transfer.json"),
                    "--settle-seconds",
                    "0",
                    "--walk-count",
                    "0",
                ]
                dumpsys = f"SurfaceFlinger\n  GLES: {info}\n".encode() if info else b"SurfaceFlinger\n"
                replies = {
                    ("get-serialno",): b"emulator-5554\n",
                    ("shell", "dumpsys", "SurfaceFlinger"): dumpsys,
                    ("exec-out", "screencap", "-p"): frame,
                }

                def adb_reply(command, **options):
                    self.assertEqual(command[:3], ["adb", "-s", "emulator-5554"])
                    return subprocess.CompletedProcess(command, 0, stdout=replies[tuple(command[3:])])

                with (
                    patch.object(sys, "argv", argv),
                    patch("check_lab_space.disk_usage", return_value=(8 * GIB, GIB, 7 * GIB)),
                    patch("capture_global_map_views.place", return_value=0),
                    patch.object(subprocess, "run", side_effect=adb_reply),
                ):
                    main()

                raw = output / "11-entry.png"
                self.assertEqual(raw.read_bytes(), frame)
                self.assertEqual(json.loads((output / "11.json").read_text(encoding="utf-8"))["gles"], info)
                review = output / "review" / raw.name
                self.assertTrue(review.exists(), "Missing screenshot with the renderer label")
                with Image.open(review) as annotated:
                    width, height = original.size
                    self.assertEqual(annotated.width, width)
                    self.assertGreater(annotated.height, height)
                    self.assertEqual(annotated.crop((0, 0, width, height)).tobytes(), original.tobytes())
                    self.assertEqual(annotated.info["GLES"], info or "unknown")
                    self.assertEqual(annotated.info["Device"], "emulator-5554")
                    self.assertEqual(annotated.info["Description"], f"{label}  |  emulator-5554")
                    self.assertGreater(len(annotated.crop((0, height, width, annotated.height)).getcolors()), 1)


class EntryTimelineTest(unittest.TestCase):
    def test_reads_complete_lf_and_crlf_events_with_byte_offsets(self):
        with TemporaryDirectory() as output:
            log = Path(output) / "world.log"
            prefix = b"Listening\r\n"
            first = b'{"event": "assigned"}\r\n'
            second = b'{"event": "acknowledged"}\n'
            incomplete = b'{"event": "next"}\r'
            log.write_bytes(prefix + first + second + incomplete)

            start = len(prefix)
            self.assertEqual(events_since(log, start, start + len(first)), [{"event": "assigned"}])
            self.assertEqual(events_since(log, start), [{"event": "assigned"}, {"event": "acknowledged"}])
            self.assertEqual(events_since(log, start, start + len(first) - 1), [])

    def test_observes_new_entry_and_records_actual_screenshot_windows(self):
        with TemporaryDirectory() as output:
            output = Path(output)
            log = output / "world.log"
            ack = {"event": "game_scene_acknowledged", "role_id": 2, "scene": 11}
            assignment = {
                "event": "game_scene_assigned",
                "role_id": 2,
                "scene": 11,
                "instance": 1,
                "position": [120.22427, 299.48001, 71.80779],
            }
            log.write_text(json.dumps(ack) + "\n", encoding="utf-8")
            clock = 100.0
            durations = iter((0.125, 1.25, 0.125))

            def wait(seconds):
                nonlocal clock
                events = {100.0: [ack], 100.5: [assignment, {**ack, "role_id": 1}], 101.0: [ack]}.get(clock, [])
                with log.open("a", encoding="utf-8") as writer:
                    for event in events:
                        writer.write(json.dumps(event) + "\n")
                clock += seconds

            def take_frame(*unused, **options):
                nonlocal clock
                clock += next(durations)
                return 960, 540

            argv = [
                "capture_global_map_views.py",
                "11",
                "--observe-entry",
                "--server-log",
                str(log),
                "--out",
                str(output),
                "--role",
                "2",
                "--serial",
                "emulator-5554",
                "--sample-at",
                "2",
                "4",
                "--settle-seconds",
                "5",
            ]
            with (
                patch.object(sys, "argv", argv),
                patch("check_lab_space.disk_usage", return_value=(8 * GIB, GIB, 7 * GIB)),
                patch("capture_global_map_views.monotonic", side_effect=lambda: clock),
                patch("capture_global_map_views.sleep", side_effect=wait),
                patch("capture_global_map_views.read_device", return_value="emulator-5554"),
                patch("capture_global_map_views.read_gles", return_value=None),
                patch("capture_global_map_views.image", side_effect=take_frame),
                patch("capture_global_map_views.adb") as adb,
            ):
                main()
            adb.assert_not_called()
            result = json.loads((output / "11.json").read_text(encoding="utf-8"))
            self.assertEqual(result["entry"], assignment["position"])
            self.assertEqual(
                result["entry_timeline"],
                {
                    "relative_to": "game_scene_acknowledged_observed",
                    "frames": [
                        {"file": "11-settle-2s.png", "start_seconds": 2, "end_seconds": 2.125},
                        {"file": "11-settle-4s.png", "start_seconds": 4, "end_seconds": 5.25},
                        {"file": "11-entry.png", "start_seconds": 5.25, "end_seconds": 5.375},
                    ],
                },
            )


class CopySceneExitTest(unittest.TestCase):
    position = [206.4199981689453, 323.4630126953125, 201.0]
    transition = {
        "event": "game_scene_transition",
        "role_id": 2,
        "source": 3505,
        "destination": 11,
        "position": position,
    }
    assignment = {"event": "game_scene_assigned", "role_id": 2, "scene": 11, "instance": 1, "position": position}
    acknowledgement = {"event": "game_scene_acknowledged", "role_id": 2, "scene": 11}

    def result(self, events):
        return copy_exit_result(events, 2, 3505, 11, (206.42, 323.463, 201.0))

    def test_records_the_assigned_point_after_the_apk_acknowledges_exit(self):
        evidence = self.result([self.transition, self.assignment, self.acknowledgement])
        self.assertEqual(
            evidence,
            {"source": 3505, "destination": 11, "position": self.position, "instance": 1, "acknowledged": True},
        )

    def test_ignores_acknowledgement_before_assignment_and_from_another_role(self):
        other_role = {**self.acknowledgement, "role_id": 1}
        self.assertIsNone(self.result([self.acknowledgement, self.transition, self.assignment, other_role]))
        with self.assertRaisesRegex(ValueError, "did not assign exit scene"):
            self.result([self.transition, self.acknowledgement, self.assignment])

    def test_rejects_an_exit_to_a_different_scene_or_position(self):
        with self.assertRaisesRegex(ValueError, "Expected exit"):
            self.result([{**self.transition, "destination": 12}])
        for position in ([206.42, 300.0, 201.0], [206.42, 323.463]):
            with self.subTest(position=position), self.assertRaisesRegex(ValueError, "Unexpected exit position"):
                self.result([{**self.transition, "position": position}, {**self.assignment, "position": position}])


class WalkEvidenceTest(unittest.TestCase):
    def test_pairs_each_walk_frame_with_only_its_own_server_positions(self):
        def event(name, position, *, role=2, scene=11, **fields):
            return {"event": name, "role_id": role, "scene": scene, "position": position, **fields}

        entry = [206.42, 323.46, 201.0]
        settled = [206.39, 323.46, 201.1]
        accepted = [206.0, 323.5, 201.4]
        rejected = [205.3, 322.0, 202.0]
        passes = iter(
            (
                [
                    event("game_position_saved", accepted),
                    event("game_position_saved", [207.0, 323.0, 201.0], role=1),
                    event("game_position_saved", [208.0, 323.0, 201.0], scene=12),
                ],
                [event("game_position_rejected", rejected)],
            )
        )
        with TemporaryDirectory() as output:
            output = Path(output)
            log = output / "world.log"

            def append(events):
                with log.open("a", encoding="utf-8") as writer:
                    for recorded in events:
                        writer.write(json.dumps(recorded) + "\n")

            append([event("game_scene_assigned", entry, instance=3), event("game_position_saved", settled)])
            args = SimpleNamespace(
                out=output,
                server_log=log,
                role=2,
                sample_at=[],
                settle_seconds=0,
                walk_count=2,
                walk_ms=1,
                look_around=False,
                expect_exit_to=None,
                gles=None,
                device="emulator-5554",
            )

            def send_swipe(*unused):
                append(next(passes))

            with (
                patch("capture_global_map_views.place", return_value=0),
                patch("capture_global_map_views.image", return_value=(960, 540)),
                patch("capture_global_map_views.adb", side_effect=send_swipe),
                patch("capture_global_map_views.sleep"),
            ):
                capture(args, [], 11)

            evidence = json.loads((output / "11.json").read_text(encoding="utf-8"))

        self.assertEqual(evidence["saved_positions"], [settled, accepted])
        self.assertEqual(evidence["rejected_positions"], [rejected])
        self.assertEqual(
            evidence["walk_probes"],
            [
                {
                    "frame": "11-walk-1.png",
                    "start_position": settled,
                    "last_saved_position": accepted,
                    "saved_count": 1,
                    "rejected_count": 0,
                },
                {
                    "frame": "11-walk-2.png",
                    "start_position": accepted,
                    "last_saved_position": None,
                    "saved_count": 0,
                    "rejected_count": 1,
                },
            ],
        )

    def test_point_capture_uses_the_resolved_position_in_the_existing_scene(self):
        with TemporaryDirectory() as output:
            output = Path(output)
            log = output / "world.log"
            requested = [0.75, 2.75, 0.25]
            resolved = [0.75, 2.5, 0.25]
            args = SimpleNamespace(
                out=output,
                server_log=log,
                role=2,
                sample_at=[],
                settle_seconds=0,
                walk_count=0,
                look_around=False,
                expect_exit_to=None,
                gles=None,
                device="emulator-5554",
            )
            received = [0.75, 2.500001, 0.25]
            events = (
                {"event": "map_test_point", "role_id": 2, "scene": 11, "instance": 3, "position": resolved},
                {"event": "game_position_saved", "role_id": 2, "scene": 11, "position": [0.25, 2.5, 0.25]},
                {"event": "game_position_saved", "role_id": 2, "scene": 11, "position": received},
            )
            log.write_text("".join(json.dumps(event) + "\n" for event in events), encoding="utf-8")
            with (
                patch("capture_global_map_views.place", return_value=0) as place,
                patch("capture_global_map_views.image", return_value=(960, 540)) as snapshot,
                patch("capture_global_map_views.sleep"),
            ):
                capture(args, [], 11, point=requested, label="11-point-001")
            place.assert_called_once_with(args, 11, requested)
            snapshot.assert_called_once_with([], output / "11-point-001-entry.png", gles=None, device="emulator-5554")
            evidence = json.loads((output / "11-point-001.json").read_text(encoding="utf-8"))
            self.assertEqual(evidence["entry"], resolved)
            self.assertEqual(evidence["instance"], 3)
            self.assertEqual(evidence["client_position"], received)

    def test_point_batch_keeps_capturing_after_a_decline(self):
        points = [[1, 2, 3], [4, 5, 6], [7, 8, 9]]
        with TemporaryDirectory() as output:
            output = Path(output)
            manifest = output / "points.json"
            manifest.write_text(json.dumps(points), encoding="utf-8")
            args = SimpleNamespace(out=output, points=manifest, classes=[11])
            results = [PointDeclined("Rejected"), {"client_position": None}, {"client_position": points[2]}]
            with patch("capture_global_map_views.capture", side_effect=results) as captures:
                with self.assertRaises(SystemExit) as failure:
                    capture_points(args, [], None)
            self.assertEqual(failure.exception.code, 1)
            self.assertEqual(captures.call_count, 3)
            captures.assert_called_with(args, [], 11, point=points[2], label="11-point-003")
            declined = json.loads((output / "11-point-001.json").read_text(encoding="utf-8"))
            self.assertEqual(declined, {"class_id": 11, "requested_xyz": points[0], "declined": True})


if __name__ == "__main__":
    unittest.main()
