"""Verify the independently assembled guild and mentor continuation policy."""

from pathlib import Path

from pwm.config.base import read_profile_document

PACK = Path(__file__).resolve().parents[2] / "config" / "acceptance" / "quest-guild-guide.toml"


def test_compiled_guild_guide_keeps_one_circle_ten_jobs_and_one_real_skill_rank():
    """Link the documented contacts and reward sources without conflating the three outcomes."""
    from attach_guild_circle_mentoring import GuidePack, mount_rules

    policy = GuidePack.model_validate(read_profile_document(PACK))
    issue = {"data_id": 3373, "position": [1.0, 3.0, 1.0], "radius": 0.8}
    mentor = {"data_id": 5834, "position": [4.0, 3.0, 2.0], "radius": 0.8}
    world = {
        "game": {"mentor": {"missions": [5246]}},
        "scenario": {
            "profiles": {
                "quest": [
                    {
                        "mission_id": 3701,
                        "scene_class": 1000,
                        "npc": issue,
                        "action": {"guild_commission": {"kind": "fight"}},
                    },
                    {
                        "mission_id": 4004,
                        "scene_class": 1000,
                        "npc": issue,
                        "action": {"guild_commission": {"kind": "clear"}},
                    },
                    {
                        "mission_id": 5246,
                        "scene_class": 91,
                        "npc": mentor,
                        "turn_in_npc": mentor,
                        "action": {"fish": {}},
                    },
                ],
                "craft": {"rank_up": {"starting_contribution": 1, "rows": {"2001": {"silver": 8}}}},
            }
        },
    }
    source = {
        "minimum_circle": 17,
        "minimum_skill": 22,
        "minimum_mentor": 1,
        "mentor_count": 10,
        "story_payout": {"silver": 100, "skill_soul": 20},
        "skill_payout": {"silver": 100, "skill_soul": 20},
        "mentor_payout": {"experience": 9, "silver": 14},
        "rank_cost": {"player_level": 17, "contribution": 1, "silver": 1000},
        "contribution": 4,
    }
    mount_rules(world, policy, source)
    profiles = world["scenario"]["profiles"]
    result = {entry["mission_id"]: entry for entry in profiles["quest"]}
    assert result[1969]["action"] == {"guild_circle": {"guide_mission_id": 1968}}
    assert result[1969]["npc"] == issue
    assert result[5261]["action"] == {"mentor_result": {"kind": "guild_commission", "count": 10}}
    assert result[5261]["npc"] == result[5261]["turn_in_npc"] == mentor
    assert result[643]["prerequisite_id"] == 1969
    assert result[643]["action"] == {"life_skill_rank": {"skill_id": 21, "rank": 1}}
    assert result[3701]["action"]["guild_commission"]["contribution"] == 4
    assert "contribution" not in result[4004]["action"]["guild_commission"]
    assert profiles["craft"]["rank_up"]["rows"] == {
        "2001": {"silver": 8},
        "21001": {"player_level": 17, "contribution": 1, "silver": 1000},
    }
    assert world["game"]["mentor"]["missions"] == [5246, 5261]
