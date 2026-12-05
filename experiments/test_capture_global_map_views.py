import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from capture_global_map_views import capture, copy_exit_result


class CopySceneExitTest(unittest.TestCase):
    position = [206.4199981689453, 323.4630126953125, 201.0]
    transition = {"event": "game_scene_transition", "role_id": 2, "source": 3505,
                  "destination": 11, "position": position}
    assignment = {"event": "game_scene_assigned", "role_id": 2, "scene": 11, "instance": 1,
                  "position": position}
    acknowledgement = {"event": "game_scene_acknowledged", "role_id": 2, "scene": 11}

    def result(self, events):
        return copy_exit_result(events, 2, 3505, 11, (206.42, 323.463, 201.0))

    def test_records_the_assigned_point_after_the_apk_acknowledges_exit(self):
        evidence = self.result([self.transition, self.assignment, self.acknowledgement])
        self.assertEqual(evidence, {"source": 3505, "destination": 11, "position": self.position,
                                    "instance": 1, "acknowledged": True})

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
        passes = iter((
            [event("game_position_saved", accepted),
             event("game_position_saved", [207.0, 323.0, 201.0], role=1),
             event("game_position_saved", [208.0, 323.0, 201.0], scene=12)],
            [event("game_position_rejected", rejected)],
        ))
        with TemporaryDirectory() as output:
            output = Path(output)
            log = output / "world.log"

            def append(events):
                with log.open("a", encoding="utf-8") as writer:
                    for recorded in events:
                        writer.write(json.dumps(recorded) + "\n")

            append([event("game_scene_assigned", entry, instance=3),
                    event("game_position_saved", settled)])
            args = SimpleNamespace(out=output, server_log=log, role=2, sample_at=[],
                                   settle_seconds=0, walk_count=2, walk_ms=1,
                                   look_around=False, expect_exit_to=None)

            def send_swipe(*unused):
                append(next(passes))

            with patch("capture_global_map_views.place", return_value=0), \
                    patch("capture_global_map_views.image", return_value=(960, 540)), \
                    patch("capture_global_map_views.adb", side_effect=send_swipe), \
                    patch("capture_global_map_views.sleep"):
                capture(args, [], 11)

            evidence = json.loads((output / "11.json").read_text(encoding="utf-8"))

        self.assertEqual(evidence["saved_positions"], [settled, accepted])
        self.assertEqual(evidence["rejected_positions"], [rejected])
        self.assertEqual(evidence["walk_probes"], [
            {"frame": "11-walk-1.png", "start_position": settled,
             "last_saved_position": accepted, "saved_count": 1, "rejected_count": 0},
            {"frame": "11-walk-2.png", "start_position": accepted,
             "last_saved_position": None, "saved_count": 0, "rejected_count": 1},
        ])


if __name__ == "__main__":
    unittest.main()
