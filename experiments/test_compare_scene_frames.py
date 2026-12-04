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


if __name__ == '__main__':
    unittest.main()
