"""Check the local lesson's world profiles without opening a game connection."""

from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from serve import lesson_world


class LessonWorldTest(TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(TemporaryDirectory()))
        self.profile = self.folder / "world.toml"
        self.scenes = """
[scenario.profiles.scene]
class_id = 11
spawn = [1, 2, 3]

[[scenario.profiles.extra_scene]]
class_id = 12
spawn = [5, 6, 7]
start_professions = [4, 9]
intro_cutscene = 8123
"""

    def test_persistent_lesson_reopens_its_database_and_loads_every_scene(self):
        self.profile.write_text('[server]\ndatabase = "lesson.db"\n' + self.scenes, encoding="utf-8")
        for first in (True, False):
            with lesson_world(self.profile) as (path, scene, extras, created):
                self.assertEqual(path, self.folder / "lesson.db")
                self.assertEqual(created, first)
                self.assertEqual((scene.class_id, tuple(scene.spawn)), (11, (1, 2, 3)))
                self.assertEqual(len(extras), 1)
                self.assertEqual(extras[0].start_professions, (4, 9))
                self.assertEqual(extras[0].intro_cutscene, 8123)
        self.assertTrue(path.is_file())

    def test_disposable_lesson_leaves_no_database(self):
        self.profile.write_text(self.scenes, encoding="utf-8")
        with lesson_world(self.profile) as (path, _, _, created):
            self.assertTrue(created)
            self.assertTrue(path.is_file())
        self.assertFalse(path.exists())

    def test_missing_scene_is_rejected_before_creating_a_database(self):
        self.profile.write_text('[server]\ndatabase = "lesson.db"\n', encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "scenario.profiles.scene"), lesson_world(self.profile):
            self.fail("An incomplete profile cannot start a lesson")
        self.assertFalse((self.folder / "lesson.db").exists())
