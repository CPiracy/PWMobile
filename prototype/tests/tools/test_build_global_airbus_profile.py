import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from build_global_airbus_profile import build_profiles


class BuildAirBusProfileTest(unittest.TestCase):
    def setUp(self):
        self.tables = Path(self.enterContext(TemporaryDirectory()))
        (self.tables / "ClientNpc_JD.txt").write_text(
            "Id\tDataID\tSceneID\tPosX\tPosY\tPosZ\tCreateMisId\tCreateMisState\tRemoveMisId\tRemoveMisState\t"
            "ForbidSceneType0\tForbidSceneType1\tForbidSceneType2\tQiYuTargetID\tMinCreateDate\tMaxCreateDate\t"
            "FellowDistance\tFlyDataID\tCreatType\tFlyStat\n"
            "3106\t9823\t592\t176.47\t330.13\t32.21\t5635\t1\t720\t2\t-1\t-1\t-1\t-1\t-1\t-1\t-1\t-1\t0\t0\n"
            "3107\t9824\t41\t10\t20\t30\t-1\t-1\t-1\t-1\t-1\t-1\t-1\t-1\t-1\t-1\t-1\t-1\t0\t0\n"
            "3108\t9824\t41\t10\t20\t30\t44\t2\t-1\t-1\t-1\t-1\t-1\t-1\t-1\t-1\t-1\t-1\t0\t0\n",
            encoding="utf-8",
        )
        (self.tables / "NpcAttr_JD.txt").write_text("Id\tDialogRadius\n9823\t2\n9824\t1\n", encoding="utf-8")
        self.lines = {0: {"m_UnlockMisID": [703, -1]}, 4: {"m_UnlockMisID": [5637, 139, -1]}}

    def test_links_selected_npc_coordinates_radius_and_quest_gates_to_each_line(self):
        self.assertEqual(
            build_profiles(self.lines, self.tables, [(4, 3106), (0, 3107)]),
            [
                {
                    "line_id": 4,
                    "scene_class": 592,
                    "position": [176.47, 330.13, 32.21],
                    "radius": 2.0,
                    "create_mission": 5635,
                    "remove_mission": 720,
                    "unlock_missions": [5637, 139],
                },
                {
                    "line_id": 0,
                    "scene_class": 41,
                    "position": [10.0, 20.0, 30.0],
                    "radius": 1.0,
                    "create_mission": None,
                    "remove_mission": None,
                    "unlock_missions": [703],
                },
            ],
        )

    def test_rejects_an_unverified_creation_state(self):
        with self.assertRaisesRegex(ValueError, "CreateMisState"):
            build_profiles(self.lines, self.tables, [(0, 3108)])
