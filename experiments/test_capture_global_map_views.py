import unittest

from capture_global_map_views import copy_exit_result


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


if __name__ == "__main__":
    unittest.main()
