import hashlib
import json
import struct
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import build_global_quest_reward_profile as builder
from verify_cdn_cache import CATALOGS

from pwm.game.global_game import load_scene
from pwm.game.global_missions import parse_missions

SOURCE_NPC = (0.25, 2.43, 0.25)
ARRIVAL = (0.75, 2.47, 0.25)


def xyz(prefix, position):
    return {f"m_{prefix}{axis}": value for axis, value in zip("XYZ", position, strict=True)}


def quest_tables():
    return {
        "MisBase": {
            945: {},
            713: {
                "m_LogicType": 7,
                "m_LogicID": [133, -1, -1],
                "m_LimitID": 713,
                "m_IsClientMis": 0,
                "m_AutoAccept": 0,
                "m_EventTriggerID": 1982,
            },
        },
        "CDN MisBase": {
            713: {
                "LogicType": "7",
                "LogicID0": "133",
                "LogicID1": "-1",
                "LogicID2": "-1",
                "LimitID": "713",
                "ScriptID": "-1",
                "EventTriggerID": "1982",
                "IsClientMis": "0",
                "AutoAccept": "0",
                "IsFriendMis": "0",
                "AutoComit": "0",
                "AutoSendMailWriterName": "",
                "AutoSendMailContent": "",
                "AddSpeedBuff": "0",
            }
        },
        "MisCopyScene": {
            133: {
                "m_SceneID": 185,
                "m_EnterSceneID": 11,
                "m_EnterNpcDataID": 5657,
                "m_EnterNpcIsFly": 0,
                **xyz("EnterPos", SOURCE_NPC),
            }
        },
        "MisLimit": {
            713: {
                "m_LowLevel": 1,
                "m_ProfessionID": 4,
                "m_RaceID": 0,
                "m_PreMisIDOr": [945, -1],
                "m_PreMisIDAnd": [-1],
                "m_PreMisIDNot": [1982, 705, 137, -1],
                "m_LowXiuZhenLevel": -1,
                "m_ServerStartTime": -1,
                "m_SeasonLimit": -1,
                "m_UnlockNewFunId": -1,
                "m_Camp": -1,
                "m_RechargeCase": -1,
                "m_IsLoop": 0,
            }
        },
        "ProfessionConfigCom": {4: {"m_Race": 0}},
        "MisDictionary": {
            713: {
                "AceptNpcSceneID": 11,
                "AceptNpcDataID": 5657,
                "ComitNpcSceneID": 11,
                "ComitNpcDataID": 5657,
            }
        },
        "SceneNpc": {1309: {"m_SceneID": 11, "m_DataID": 5657, **xyz("Pos", SOURCE_NPC)}},
        "NpcAttr": {5657: {"m_DialogID": 292, "m_DialogRadius": 2.0, "m_Level": 10, "m_ForceId": 1}},
        "NpcDialog": {292: {"m_MisID": [945, 713, -1]}},
        "MisEventTrigger": {},
        "SceneClass": {
            11: {"m_SceneResource": 23, "m_SourceSceneClass": 11, "m_BlockID": 0},
            185: {
                "m_SceneResource": 23,
                "m_SourceSceneClass": 11,
                "m_BlockID": 0,
                "m_CopySceneID": 113,
                **xyz("Entry", ARRIVAL),
            },
        },
        "SceneResource": {23: {"m_ScenePolesInfo": ""}},
        "SceneBlockInfo": {
            0: {
                "m_SceneClassId": [-1, 11],
                "m_ScenePolesInfo": ["", "Zc_jianxiancheng.poles"],
                "m_LengthX": [0, 1],
                "m_LengthZ": [0, 1],
                "m_OffsetX": [0, 0],
                "m_OffsetZ": [0, 0],
            }
        },
        "CopyScene": {
            113: {
                "m_IsOpen": 1,
                "m_EnterMode": 1,
                "m_RuleID": 94,
                "m_OpenID": -1,
                "m_ResetID": -1,
                "m_EnterSubMod": -1,
                "m_UnlockFunctionID": -1,
                "m_CopySceneEnterCountId": -1,
                "m_IsMarryAutoConfirmEnter": -1,
                "m_DifficultySelect": -1,
            }
        },
        "CopySceneRule": {
            94: {
                "m_MinLv": 1,
                "m_MythActivityId": -1,
                "m_MythSeasonStageGroupID": -1,
            }
        },
    }


class GlobalQuestCopyProfileTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.resources = Path(temp.name)
        relative = "Map/Zc_jianxiancheng.poles"
        self.pole_path = self.resources / CATALOGS[0][0] / relative
        self.pole_path.parent.mkdir(parents=True)
        header = struct.pack("<4sI4fii", b"POLE", 2, 0.5, 1.0, 0.5, 18.0, 2, 1)
        cell = struct.pack("<IBBHH", 0, 1, 0, 243, 181)
        data = header + cell * 2
        self.pole_path.write_bytes(data)
        for package, manifest in CATALOGS:
            path = self.resources / package / manifest
            path.parent.mkdir(exist_ok=True)
            entry = {"size": len(data), "md5": hashlib.md5(data, usedforsecurity=False).hexdigest()}
            path.write_text(json.dumps({relative: entry} if package == CATALOGS[0][0] else {}), encoding="utf-8")

    def test_derives_runtime_entry_and_scene_from_the_jd_links(self):
        profile = builder.copy_scene_profile(713, quest_tables(), self.resources)
        mission = profile["mission"]
        prior = {
            "scene_class": 11,
            "mission_id": 945,
            "npc": mission["npc"],
            "action": {"position": list(SOURCE_NPC), "radius": 2},
        }
        parsed = parse_missions([prior, mission])[713]
        self.assertEqual((parsed.prerequisite_id, parsed.npc.scene_class, parsed.npc.data_id), (945, 11, 5657))
        self.assertEqual((parsed.npc.area.position, parsed.npc.area.radius), (SOURCE_NPC, 2.0))
        self.assertEqual(
            (
                parsed.copy_scene.scene_class,
                parsed.copy_scene.min_level,
                parsed.copy_scene.profession,
                parsed.copy_scene.excluded_missions,
            ),
            (185, 1, 4, (1982, 705, 137)),
        )
        self.assertEqual((parsed.experience, parsed.silver, parsed.items), (0, 0, ()))
        self.assertEqual(
            profile["source_npc"],
            {
                "scene_npc_id": 1309,
                "data_id": 5657,
                "position": list(SOURCE_NPC),
                "level": 10,
                "force": 1,
            },
        )
        self.assertEqual(profile["source_scene"]["ground_poles"], self.pole_path.resolve().as_posix())
        scene_path = self.resources / "destination.json"
        scene_path.write_text(json.dumps(profile["destination_scene"]), encoding="utf-8")
        destination = load_scene(scene_path)
        self.assertEqual((destination.class_id, tuple(destination.spawn), destination.exit_to), (185, ARRIVAL, None))
        self.assertTrue(destination.require_ground_contact)

    def test_rejects_routes_whose_admission_is_outside_the_model(self):
        cases = (
            ("CDN MisBase", 713, "ScriptID", "4682", "ScriptID 4682"),
            ("CDN MisBase", 713, "AutoComit", "1", "AutoComit"),
            ("CDN MisBase", 713, "LogicID0", "7050", "CDN.*disagrees"),
            ("MisCopyScene", 133, "m_EnterNpcIsFly", 1, "airborne"),
            ("MisLimit", 713, "m_PreMisIDOr", [945, 321], "prerequisite"),
            ("MisLimit", 713, "m_PreMisIDAnd", [321], "prerequisite"),
            ("MisLimit", 713, "m_PreMisIDOr", [713], "own mission"),
            ("MisLimit", 713, "m_SeasonLimit", 3, "SeasonLimit"),
            ("ProfessionConfigCom", 4, "m_Race", 1, "race"),
            ("MisDictionary", 713, "AceptNpcDataID", 5666, "MisDictionary"),
            ("NpcDialog", 292, "m_MisID", [945], "NpcDialog"),
            ("SceneNpc", 1309, "m_PosY", 1.0, "SceneNpc"),
            ("SceneClass", 185, "m_EntryX", 2.0, "navigation grid"),
            ("CopyScene", 113, "m_CopySceneEnterCountId", 1, "CopySceneEnterCountId"),
        )
        for table, row, field, value, reason in cases:
            with self.subTest(table=table, field=field):
                tables = quest_tables()
                tables[table][row][field] = value
                with self.assertRaisesRegex(ValueError, reason):
                    builder.copy_scene_profile(713, tables, self.resources)

    def test_rejects_an_existing_client_event(self):
        tables = quest_tables()
        tables["MisEventTrigger"][1982] = {}
        with self.assertRaisesRegex(ValueError, "client event"):
            builder.copy_scene_profile(713, tables, self.resources)

    def test_inspects_scripted_entry_without_emitting_a_playable_profile(self):
        tables = quest_tables()
        tables["CDN MisBase"][713]["ScriptID"] = "4730"
        tables["SceneNpc"].clear()
        tables["SceneClass"][185].update(xyz("Entry", (0.75, 3.49, 0.25)))
        tables["ClientNpc"] = {
            4: {"m_SceneID": 11, "m_DataID": 5657, **xyz("Pos", SOURCE_NPC)},
            38: {"m_SceneID": 185, "m_DataID": 14516, "m_CreateMisId": 713, "m_CreateMisState": 1},
            39: {"m_SceneID": 185, "m_DataID": 14516, "m_CreateMisId": 945, "m_CreateMisState": 1},
        }
        evidence = builder.inspect_copy_scene_entry(713, tables, self.resources)
        self.assertEqual(evidence["server_script_id"], 4730)
        self.assertEqual(evidence["source"]["client_npc_ids"], [4])
        self.assertEqual(evidence["source"]["static_npc_ids"], [])
        self.assertEqual(evidence["source"]["ground"]["resolved_position"], list(SOURCE_NPC))
        self.assertEqual(evidence["destination"]["mission_client_npc_ids"], [38])
        self.assertEqual(evidence["destination"]["ground"]["base_surfaces"], [2.43])
        self.assertFalse(evidence["destination"]["ground"]["on_surface"])
        self.assertIn("more than one grid step", evidence["destination"]["ground"]["reason"])
        self.assertNotIn("mission", evidence)
        self.assertNotIn("destination_scene", evidence)
        with self.assertRaisesRegex(ValueError, "ScriptID 4730"):
            builder.copy_scene_profile(713, tables, self.resources)

    def test_rejects_poles_that_do_not_match_the_catalog(self):
        self.pole_path.write_bytes(b"wrong file")
        with self.assertRaisesRegex(ValueError, "POLE size or MD5 mismatch"):
            builder.copy_scene_profile(713, quest_tables(), self.resources)

    def test_cli_lists_the_new_mode_and_retains_the_existing_one(self):
        result = subprocess.run(
            [sys.executable, "-B", builder.__file__, "--help"],
            check=True,
            capture_output=True,
            text=True,
        )
        self.assertIn("--quest-profile", result.stdout)
        self.assertIn("--copy-scene-mission", result.stdout)
        self.assertIn("--inspect-copy-scene-mission", result.stdout)


if __name__ == "__main__":
    unittest.main()
