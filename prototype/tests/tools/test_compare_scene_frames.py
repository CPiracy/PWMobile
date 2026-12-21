import json
import unittest
from pathlib import Path

from compare_scene_frames import compare, compare_entry_timeline, compare_lighting, load_frame
from PIL import Image, ImageChops

ROOT = Path(__file__).resolve().parents[3]
FRAMES = ROOT / "research/screenshots/map-acceptance"
PROFILE = ROOT / "experiments/scene_visual_profiles/design-preview-457.json"


class SceneFramesTest(unittest.TestCase):
    def test_dark_reference_region_cannot_hide_local_lighting_changes(self):
        """Check shadows separately when two brighter regions scale together."""
        options = {
            "max_luma_delta": 8,
            "regions": [{"label": str(i), "box": [i, 0, i + 1, 1]} for i in range(3)],
        }
        reference = Image.frombytes("L", (3, 1), bytes([100, 200, 5]))
        for pixels, expected in (
            ([50, 100, 2], "uniform_brightness_shift"),
            ([50, 100, 80], "local_lighting_change"),
            ([50, 100, 11], "local_lighting_change"),
        ):
            with self.subTest(pixels=pixels):
                frame = Image.frombytes("L", (3, 1), bytes(pixels))
                result = compare_lighting(reference, [frame, frame.copy()], options)
                self.assertEqual([row["state"] for row in result["observations"]], [expected] * 2)

    def test_etherblade_requires_two_consecutive_matches_after_water(self):
        frames = ROOT / "research/screenshots/bugs/etherblade-terrain-122"
        evidence = json.loads((frames / "mesa-delayed-npc.json").read_text(encoding="utf-8"))
        profile = json.loads((PROFILE.parent / "etherblade-11-loading.json").read_text(encoding="utf-8"))
        reference = load_frame(frames / "mesa-ground-before-npc.png")
        capture = {
            "class_id": evidence["scene"]["class_id"],
            "entry": evidence["scene"]["position"],
            "entry_timeline": {
                "relative_to": "game_scene_acknowledged_observed",
                "frames": [
                    {
                        "file": frame["file"],
                        "end_seconds": frame["capture_end_after_ack_seconds"],
                        "start_seconds": round(
                            frame["capture_start_after_enter_seconds"] - evidence["ack_after_enter_seconds"], 6
                        ),
                    }
                    for frame in evidence["frames"][1:]
                ],
            },
        }
        result = compare_entry_timeline(reference, frames, capture, profile)
        self.assertEqual([frame["matched"] for frame in result["frames"]], [False, True, True])
        self.assertEqual(
            result["visible_geometry"],
            {
                "last_nonmatch_start_seconds": 15.777861,
                "first_match_end_seconds": 21.743606,
                "confirmation_end_seconds": 79.355485,
            },
        )

        capture["entry_timeline"]["frames"].pop()
        result = compare_entry_timeline(reference, frames, capture, profile)
        self.assertEqual([frame["matched"] for frame in result["frames"]], [False, True])
        self.assertIsNone(result["visible_geometry"])

        series = capture["entry_timeline"]["frames"]
        series[0]["file"] = "./" + series[1]["file"]
        with self.assertRaisesRegex(ValueError, "distinct"):
            compare_entry_timeline(reference, frames, capture, profile)

        capture["entry"] = [120.22427, 290.0, 71.80779]
        with self.assertRaisesRegex(ValueError, "position"):
            compare_entry_timeline(reference, frames, capture, profile)

    def test_design_preview_flags_missing_pavilion_and_railings(self):
        profile = json.loads(PROFILE.read_text(encoding="utf-8"))
        reference = load_frame(FRAMES / "recheck/457-entry.png")
        incomplete = load_frame(FRAMES / "entry/457.png")
        shifted_reference = ImageChops.offset(reference, 4, -2)
        for frames, expected in (
            ([reference], "unstable"),
            ([incomplete], "unstable"),
            ([incomplete, incomplete], "mismatch"),
            ([reference, incomplete], "unstable"),
            ([incomplete, reference, shifted_reference], "matched"),
        ):
            with self.subTest(expected=expected):
                results = compare(reference, frames, profile)
                self.assertEqual([result["status"] for result in results], [expected] * 3)

    def test_walkway_distinguishes_occlusion_from_camera_jitter(self):
        """Check each landmark independently at the approved camera angle."""
        profile = json.loads((PROFILE.parent / "ancient-forbidden-land-698.json").read_text(encoding="utf-8"))
        reference = load_frame(ROOT / profile["reference"])
        shifted = ImageChops.offset(reference, 4, -2)
        for hidden in profile["regions"]:
            with self.subTest(hidden=hidden["label"]):
                masked = reference.copy()
                left, top, right, bottom = hidden["box"]
                pad = profile["pixel_offset"]
                masked.paste(0, (left - pad, top - pad, right + pad, bottom + pad))
                for frames, expected in (
                    ([reference, shifted], "matched"),
                    ([shifted, masked], "unstable"),
                    ([masked, masked], "mismatch"),
                ):
                    results = compare(reference, frames, profile)
                    self.assertEqual(
                        {row["label"]: row["status"] for row in results},
                        {region["label"]: expected if region == hidden else "matched" for region in profile["regions"]},
                    )

    def test_power_saving_changes_brightness_without_removing_structures(self):
        profile = json.loads((PROFILE.parent / "abyssal-realm-3504.json").read_text(encoding="utf-8"))
        reference = load_frame(FRAMES / "structures/3504-entry.png")
        dimmed = load_frame(FRAMES / "structures/3504-power-saving.png")
        results = compare(reference, [reference, dimmed], profile)
        self.assertTrue(all(result["status"] == "matched" for result in results))
        light = results[-1]["observations"]
        self.assertEqual([item["state"] for item in light], ["stable", "uniform_brightness_shift"])

    def test_abyssal_realm_flags_disappearing_bed_without_affecting_gate_or_wall(self):
        profile = json.loads((PROFILE.parent / "abyssal-realm-3505.json").read_text(encoding="utf-8"))
        reference = load_frame(FRAMES / "structures/3505-entry.png")
        missing_bed = reference.copy()
        x0, y0, x1, y1 = profile["regions"][2]["box"]
        offset = profile["pixel_offset"]
        missing_bed.paste(reference.getpixel((x0, y0)), (x0 - offset, y0 - offset, x1 + offset, y1 + offset))
        results = compare(reference, [missing_bed, missing_bed], profile)
        self.assertEqual(
            {result["label"]: result["status"] for result in results[:-1]},
            {
                "courtyard_gate": "matched",
                "courtyard_wall": "matched",
                "courtyard_bed": "mismatch",
            },
        )

    def test_black_path_preserves_gate_and_wall_across_renderers(self):
        """Check the same landmarks and surface in both archived black-ground captures."""
        path = PROFILE.parent / "abyssal-realm-3505-renderers.json"
        profile = json.loads(path.read_text(encoding="utf-8"))
        reference = load_frame(ROOT / profile["reference"])
        frames = [load_frame(FRAMES / folder / "3505.png") for folder in ("entry", "swiftshader-repeat")]
        gate, wall, lighting = compare(reference, frames, profile)
        self.assertEqual((gate["status"], wall["status"]), ("matched", "matched"))
        self.assertEqual(lighting["status"], "mismatch")
        for sample in lighting["observations"]:
            self.assertEqual(sample["state"], "local_lighting_change")
            self.assertEqual(sample["luma"][1], 0)
            self.assertAlmostEqual(sample["luma"][0], lighting["reference_luma"][0], delta=8)

    def test_black_ground_in_both_samples_does_not_count_as_power_saving(self):
        """Detect a fully dark path even when the gate and wall still match."""
        path = PROFILE.parent / "abyssal-realm-3505-renderers.json"
        profile = json.loads(path.read_text(encoding="utf-8"))
        profile["lighting"]["regions"] = [
            {"label": "left_path", "box": [92, 242, 199, 281]},
            {"label": "right_path", "box": [199, 242, 306, 281]},
        ]
        reference = load_frame(ROOT / profile["reference"])
        frames = [load_frame(FRAMES / folder / "3505.png") for folder in ("entry", "swiftshader-repeat")]
        gate, wall, lighting = compare(reference, frames, profile)
        self.assertEqual((gate["status"], wall["status"]), ("matched", "matched"))
        self.assertEqual(lighting["status"], "mismatch")
        self.assertEqual([row["state"] for row in lighting["observations"]], ["insufficient_light"] * 2)

    def test_persistent_local_darkening_is_a_lighting_mismatch(self):
        profile = json.loads((PROFILE.parent / "cuju-464.json").read_text(encoding="utf-8"))
        reference = load_frame(FRAMES / "structures/464-entry.png")
        changed = reference.copy()
        box = profile["lighting"]["regions"][1]["box"]
        changed.paste(reference.crop(box).point(lambda level: level // 2), box)
        result = compare(reference, [changed, changed], profile)[-1]
        self.assertEqual(result["status"], "mismatch")
        self.assertEqual([item["state"] for item in result["observations"]], ["local_lighting_change"] * 2)


if __name__ == "__main__":
    unittest.main()
