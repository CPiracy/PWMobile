import hashlib
import json
import struct
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from test_inspect_poles import HEADER

from pwm.game.global_game import load_scene


class PrepareGlobalScenesTest(unittest.TestCase):
    def test_prepares_only_audited_points_from_local_resources(self):
        from prepare_global_scenes import prepare

        root = Path(self.enterContext(TemporaryDirectory()))
        cache = root / "cache"
        poles = cache / "SubResPackage/Map/TestScene.poles"
        poles.parent.mkdir(parents=True)
        body = HEADER + struct.pack("<IBBHHIBB", 0, 1, 0, 243, 181, 0, 0, 0)
        poles.write_bytes(body)
        index = {"Map/TestScene.poles": {"size": len(body), "md5": hashlib.md5(body).hexdigest()}}
        (poles.parent.parent / "SubUpdate.info").write_text(json.dumps(index), encoding="utf-8")
        for package, manifest in (("UpdateResPackage", "Update.info"), ("PufResPackage", "PufUpdate.info")):
            directory = cache / package
            directory.mkdir()
            (directory / manifest).write_text("{}", encoding="utf-8")
        audit = root / "coverage.tsv"
        audit.write_text(
            "scene_class\tpoles\tentry_status\tcopy_scene\n"
            "42\tmap/testscene.poles\tstatic_grounded_candidate\t0\n"
            "43\tmap/absent.poles\theld_for_review\t0\n",
            encoding="utf-8",
        )
        positions = {42: (0.25, 2.5, 0.25), 43: (9.0, 8.0, 7.0)}
        profiles = root / "scenes"
        self.assertEqual(prepare(cache, audit, profiles, positions, {42: 232}), 1)
        self.assertEqual([path.name for path in profiles.iterdir()], ["42.json"])
        scene = load_scene(profiles / "42.json")
        self.assertEqual(scene.spawn, (0.25, 2.43, 0.25))
        self.assertEqual(scene.environment_id, 232)
        self.assertTrue(scene.require_ground_contact)

        poles.write_bytes(body[:-1] + b"\x02")
        with self.assertRaisesRegex(ValueError, "MD5"):
            prepare(cache, audit, root / "corrupt", positions, {})


if __name__ == "__main__":
    unittest.main()
