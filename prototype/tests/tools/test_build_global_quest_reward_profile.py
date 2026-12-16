import unittest

from build_global_quest_reward_profile import quest_profile_with_rewards

from pwm.game.global_missions import parse_missions


def quest(mission_id):
    return {
        "scene_class": 11,
        "mission_id": mission_id,
        "npc": {"data_id": 9094, "position": [108.4, 299.18, 43.19], "radius": 4},
        "action": {"position": [108.4, 299.18, 43.19], "radius": 2},
    }


def bonus(experience=0, silver=0, tool_ids=(-1, -1), tool_counts=(-1, -1)):
    return {
        "m_Exp": experience,
        "m_Money": silver,
        "m_GoldIssueRandomId": 0,
        "m_ChoosedID": -1,
        "m_ProItemID": [-1],
        "m_ProNum": [-1],
        "m_ItemID": [-1],
        "m_ItemNum": [-1],
        "m_ToolID": list(tool_ids),
        "m_ToolNum": list(tool_counts),
    }


class GlobalQuestRewardProfileTests(unittest.TestCase):
    def test_profile_loads_mayor_potionmaster_and_lost_sword_rewards(self):
        profile = [quest(mission_id) for mission_id in (262, 327, 2449)]
        missions = {mission_id: {"m_BonusID": mission_id} for mission_id in (262, 327, 2449)}
        bonuses = {
            262: bonus(115, 97, (6200, 6300), (10, 10)),
            327: bonus(155, 162, (6200, 6300), (100, 100)),
            2449: bonus(tool_ids=(2000, -1), tool_counts=(1, 0)) | {"m_ChoosedID": 0},
        }

        generated = quest_profile_with_rewards(profile, missions, bonuses)
        parsed = parse_missions(generated)

        self.assertEqual(list(parsed), [262, 327, 2449])
        self.assertEqual(
            [(entry.experience, entry.silver, entry.items) for entry in parsed.values()],
            [
                (115, 97, ((6200, 10), (6300, 10))),
                (155, 162, ((6200, 100), (6300, 100))),
                (0, 0, ((2000, 1),)),
            ],
        )
        self.assertEqual(
            [{key: entry[key] for key in original} for entry, original in zip(generated, profile)], profile
        )

    def test_profile_keeps_both_recovery_items_and_empty_slots_in_leaf_lamp_branch(self):
        profile = [quest(472), quest(473)]
        missions = {472: {"m_BonusID": 472}, 473: {"m_BonusID": 473}}
        bonuses = {
            472: bonus(1167, 430, (6100, -1), (20, -1)),
            473: bonus(6500, 2472, (6000, 6100), (20, 20)),
        }

        parsed = parse_missions(quest_profile_with_rewards(profile, missions, bonuses))

        self.assertEqual(
            [(entry.experience, entry.silver, entry.items) for entry in parsed.values()],
            [
                (1167, 430, ((6100, 20),)),
                (6500, 2472, ((6000, 20), (6100, 20))),
            ],
        )

    def test_profile_uses_bonus_reference_and_accepts_empty_item_slots(self):
        profile = quest(105)
        generated = quest_profile_with_rewards(profile, {105: {"m_BonusID": 7}}, {7: bonus(16, 29)})
        mission = parse_missions(generated)[105]
        self.assertEqual((mission.experience, mission.silver, mission.items), (16, 29, ()))

    def test_title_import_resolves_permanent_system_titles_from_the_bonus(self):
        profile = [quest(321), quest(945)]
        missions = {321: {"m_BonusID": 321}, 945: {"m_BonusID": 945}}
        bonuses = {321: bonus(73, 117) | {"m_TitleID": 114}, 945: bonus(0, 100) | {"m_TitleID": 150}}
        titles = {114: {"m_Class": 0, "m_OwnerTime": -1}, 150: {"m_Class": 0, "m_OwnerTime": -1}}

        generated = quest_profile_with_rewards(profile, missions, bonuses, system_titles=titles)
        self.assertEqual([entry["title_id"] for entry in generated], [114, 150])
        parsed = parse_missions(generated)
        self.assertEqual(
            [(mission.title_id, mission.experience, mission.silver) for mission in parsed.values()],
            [(114, 73, 117), (150, 0, 100)],
        )
        self.assertNotIn("title_id", quest_profile_with_rewards(profile, missions, bonuses)[0])

        unsupported = ({}, {"m_Class": 1, "m_OwnerTime": -1}, {"m_Class": 0, "m_OwnerTime": 60})
        for title in unsupported:
            with self.subTest(title=title), self.assertRaisesRegex(ValueError, r"TitleData\[114\]"):
                quest_profile_with_rewards(profile, missions, bonuses, system_titles={114: title})

    def test_profile_rejects_rewards_that_need_a_choice_or_have_incomplete_pairs(self):
        fixtures = (
            bonus() | {"m_ChoosedID": 101},
            bonus() | {"m_ProItemID": [1581], "m_ProNum": [1]},
            bonus() | {"m_GoldIssueRandomId": 500},
            bonus() | {"m_ToolID": [6200], "m_ToolNum": [-1]},
            bonus() | {"m_ToolID": [6200], "m_ToolNum": []},
        )
        for row in fixtures:
            with self.subTest(row=row), self.assertRaisesRegex(ValueError, "MisBonus"):
                quest_profile_with_rewards(quest(262), {262: {"m_BonusID": 262}}, {262: row})


if __name__ == "__main__":
    unittest.main()
