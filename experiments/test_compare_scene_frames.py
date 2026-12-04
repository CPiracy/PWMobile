import json
from pathlib import Path
import unittest

from PIL import ImageChops

from compare_scene_frames import compare, load_frame


ROOT = Path(__file__).resolve().parents[1]
FRAMES = ROOT / 'research/screenshots/map-acceptance'
PROFILE = ROOT / 'experiments/scene_visual_profiles/design-preview-457.json'


class SceneFramesTest(unittest.TestCase):
    def test_design_preview_flags_missing_pavilion_and_railings(self):
        profile = json.loads(PROFILE.read_text(encoding='utf-8'))
        reference = load_frame(FRAMES / 'recheck/457-entry.png')
        incomplete = load_frame(FRAMES / 'entry/457.png')
        shifted_reference = ImageChops.offset(reference, 4, -2)
        for frames, expected in (
            ([incomplete, incomplete], 'mismatch'),
            ([reference, incomplete], 'unstable'),
            ([incomplete, reference, shifted_reference], 'matched'),
        ):
            with self.subTest(expected=expected):
                results = compare(reference, frames, profile)
                self.assertEqual([result['status'] for result in results], [expected] * 3)

    def test_power_saving_changes_brightness_without_removing_structures(self):
        profile = json.loads((PROFILE.parent / 'abyssal-realm-3504.json').read_text(encoding='utf-8'))
        reference = load_frame(FRAMES / 'structures/3504-entry.png')
        dimmed = load_frame(FRAMES / 'structures/3504-power-saving.png')
        results = compare(reference, [reference, dimmed], profile)
        self.assertTrue(all(result['status'] == 'matched' for result in results))
        light = results[-1]['observations']
        self.assertEqual([item['state'] for item in light], ['stable', 'uniform_brightness_shift'])

    def test_abyssal_realm_flags_disappearing_bed_without_affecting_gate_or_wall(self):
        profile = json.loads((PROFILE.parent / 'abyssal-realm-3505.json').read_text(encoding='utf-8'))
        reference = load_frame(FRAMES / 'structures/3505-entry.png')
        missing_bed = reference.copy()
        x0, y0, x1, y1 = profile['regions'][2]['box']
        offset = profile['pixel_offset']
        missing_bed.paste(reference.getpixel((x0, y0)), (x0 - offset, y0 - offset, x1 + offset, y1 + offset))
        results = compare(reference, [missing_bed, missing_bed], profile)
        self.assertEqual({result['label']: result['status'] for result in results[:-1]}, {
            'courtyard_gate': 'matched', 'courtyard_wall': 'matched', 'courtyard_bed': 'mismatch',
        })

    def test_persistent_local_darkening_is_a_lighting_mismatch(self):
        profile = json.loads((PROFILE.parent / 'cuju-464.json').read_text(encoding='utf-8'))
        reference = load_frame(FRAMES / 'structures/464-entry.png')
        changed = reference.copy()
        box = profile['lighting']['regions'][1]['box']
        changed.paste(reference.crop(box).point(lambda level: level // 2), box)
        result = compare(reference, [changed, changed], profile)[-1]
        self.assertEqual(result['status'], 'mismatch')
        self.assertEqual([item['state'] for item in result['observations']], ['local_lighting_change'] * 2)


if __name__ == '__main__':
    unittest.main()
