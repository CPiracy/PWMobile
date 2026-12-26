"""Exercise item-specific ranks and a worn refinement objective on the native wire."""

from dataclasses import replace

import pytest
import test_global_game as fixture
import test_mission_refinement as refinement
from protocol.fixture_fields import integer, scalar_fields

from pwm.game.global_game import Scene, SceneNpc
from pwm.game.global_inventory import EquipmentRule, parse_bag
from pwm.game.global_item_data import backpack_from_tables
from pwm.game.global_missions import ACCEPTED, COMPLETED, MISSION_ACCEPT, MISSION_COMMIT, parse_mission


def test_default_worn_slots_preserve_earlier_refinement_lessons():
    """Keep the normal workshop valid after resolving unset slot selectors."""
    row = refinement.MISSION | {"action": {"refine_gear": refinement.TARGET | {"equipped_slots": None}}}
    assert parse_mission(row, None).refine_gear.equipped_slots == ()


@pytest.mark.parametrize(
    ("subtype", "slot", "bound", "eligible"),
    [(1, 2, True, True), (1, 10, True, True), (1, 2, False, False), (2, 2, True, False)],
)
def test_prebound_profession_ring_uses_its_native_slot(tmp_path, subtype, slot, bound, eligible):
    """Honor the bound catalog ring and refuse a different accessory or binding."""
    (tmp_path / "CommonItem_JD.txt").write_text(
        "Id\tMaxStackSize\tCanUse\tMinLevelRequire\tMaxLevelRequire\tNeedXiuZhenLv\t"
        "IsSeasonLimit\tProfessionRequire\tSexReq\tClassID\tSubClassID\tThirdClassID\tBindType\tUniqueEquip\n"
        f"42537\t1\t0\t12\t999\t-1\t0\t0\t-1\t1\t3\t{subtype}\t2\t0\n",
        encoding="utf-8",
    )
    (tmp_path / "UsableItem_JD.txt").write_text(
        "Id\tScriptId\tIsSkillUse\tConsumeFlag\tUseParamA\tUseParamB\tCoolDownId\n", encoding="utf-8"
    )
    profile = {"slots": 2, "items": {"42537": {"bound": bound, "equipment_slot": slot}}}
    if not eligible:
        with pytest.raises(ValueError, match="requires a supported item"):
            backpack_from_tables(tmp_path, profile)
        return
    rule = backpack_from_tables(tmp_path, profile).equipment[42537]
    assert (rule.slot, rule.min_level, rule.profession) == (slot, 12, 0)


@pytest.mark.parametrize(("item", "slot"), [(refinement.FIRST, 2), (refinement.SECOND, 10), (refinement.FIRST, None)])
def test_equipped_ring_can_reach_four_in_either_slot(tmp_path, item, slot):
    """Keep the old item at +2 and credit only a +4 upgrade in a supported slot."""
    case = refinement.MissionRefinementTest()
    case.database = tmp_path / "ring.sqlite3"
    step = {"material_quantity": 1, "min_level": 1}
    ids = refinement.RULE["item_ids"]
    ring_rules = {str(key): [step, step] for key in ids[:2]}
    rule = refinement.RULE | {"ladder": [step], "extra_ladder_by_item": ring_rules}
    bag = replace(
        parse_bag(refinement.BAG | {"refinement": rule}),
        equipment={key: EquipmentRule(place, 1, 999, 1) for key, place in zip(ids, [2, 10, 0], strict=True)},
    )
    quest = refinement.MISSION | {
        "action": {"refine_gear": {"item_ids": ids[:2], "level": 4, "equipped_slots": [2, 10]}}
    }
    scene = Scene(
        refinement.SCENE, refinement.POINT, npcs=(SceneNpc(refinement.NPC, refinement.CONTACT, refinement.POINT, 1, 0),)
    )
    with case.serve(scene, quest=quest, bag=bag, starting_stats=fixture.LAB_STARTING_STATS) as (web, game):
        role, ticket, send, guids = case.prepare(web, game, materials=8)
        with case.connect(game, ticket) as client:
            case.select(client, role)
            client.send(MISSION_ACCEPT, integer(1, refinement.QUEST))
            case.replies(client)
            if slot is not None:
                client.send(11816, integer(1, guids[item]))
                case.replies(client)
            for rank in range(1, 5):
                payload = integer(1, int(slot is not None)) + integer(2, guids[item])
                payload += integer(3, guids[refinement.MATERIAL]) + integer(7, refinement.NPC)
                client.send(10180, payload)
                packets = dict(case.replies(client))
                assert dict(scalar_fields(packets[10171]))[2] == rank
                expected = COMPLETED if rank == 4 and slot is not None else ACCEPTED
                assert case.stage(web, role) == expected
            client.send(MISSION_COMMIT, integer(1, refinement.QUEST))
            assert case.take(client, 12550)[2] == int(slot is not None)
            path = f"/characters/{role}/refinement/{guids[refinement.OTHER]}"
            assert [send("POST", path, body={})[1]["level"] for _ in range(3)] == [1, 2, 2]
