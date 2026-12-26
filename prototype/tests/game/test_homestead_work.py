"""Verify state changes behind Native Global homestead actions."""

from functools import partial

import test_authored_home as home_tests
import test_global_game as fixture
from loopback_client import assert_game_config, integer
from test_mission_choice_objectives import send
from test_mission_pickups import CITY, flat_scene
from test_read_message_quest import packets_through_heartbeat, request_result

from pwm.config.homestead import HomeWork
from pwm.db import homestead, missions
from pwm.game import global_home_quests, local_campaign
from pwm.game.global_game import ENTER_SCENE_OK, GlobalGameServer, Scene
from pwm.game.global_homestead import ENTER_HOME
from pwm.game.global_inventory import UPDATE_ITEM, add_items, load_bag, parse_bag
from pwm.game.global_missions import MISSION_ACCEPT, MISSION_ACCEPT_RESULT, MISSION_COMMIT, MISSION_COMMIT_RESULT
from pwm.protocol.catalog import command_type
from pwm.protocol.global_wire import LOGIN_RESULT

LIMIT = 5000
PERMIT, SEED, PLAN, DONOR = 16021, 16100, 16020, 16413
ZONE, FACILITY, GUID = 4, 751, 24503

CONFIG = {
    "production": [
        {
            "zone": ZONE,
            "guid": GUID,
            "facility_id": FACILITY,
            "seed": SEED,
            "resource": 0,
            "duration": 14400,
            "expires_after": 259200,
            "output": 80,
            "guest_output": 3,
        }
    ],
    "construction": [
        {
            "previous_guid": 24001,
            "previous_id": 601,
            "next_guid": 24002,
            "next_id": 602,
            "material": {"item_id": PLAN, "quantity": 1},
            "required_resources": [180, 180, 180],
            "raises_home_level": True,
        }
    ],
    "unlock_material": {"item_id": PERMIT, "quantity": 1},
    "resource_limit": LIMIT,
    "initial_atmosphere": 3000,
    "atmosphere_limit": LIMIT,
    "atmosphere_gain": 30,
    "atmosphere_interval": 1200,
    "donated_item": DONOR,
    "donation_contribution": 8,
    "study_cost": 500,
    "fortune_cost": 500,
    "prayer_cost": 1000,
    "study_item": 101,
    "fortune_results": [1, 2],
    "prayer_attribute": 1,
    "prayer_value": 1,
    "prayer_seconds": 86400,
}

START = (100, 180, 180)


def test_native_home_operations_consume_and_persist_real_state(tmp_path):
    """Exercise item costs, resource transfer, cooldowns and trusted mission events."""
    case = fixture.GlobalGameTest()
    case.database = tmp_path / "home-work.sqlite3"
    work = HomeWork.model_validate(CONFIG)
    bag = parse_bag(
        {"slots": 20, "items": {str(item): {"max_stack": 99, "bound": True} for item in work.required_items}}
    )
    factory = partial(GlobalGameServer, home_scene=Scene(87, (60, 300.0, 56), exit_to=CITY))
    with case.serve(flat_scene(), bag=bag, starting_stats=fixture.LAB_STARTING_STATS, game_factory=factory) as (
        _,
        game,
    ):
        owner, guest = (
            game.create_role("local", name, {2: 0, 3: 1, 4: 17, 5: 23, 6: 31}, [42, 131])["id"]
            for name in ("HomeOwner", "HomeGuest")
        )
        now = 1797987600
        with game.world.transaction(write=True) as db:
            homestead.assign(db, owner)
            homestead.assign(db, guest)
            home = homestead.personal_home(db, owner)
            owner_plot = local_campaign.load(db, owner, now)
            owner_plot.data["plot"] = {"guests": [guest]}
            local_campaign.save(db, owner, owner_plot)
            for role in (owner, guest):
                for item in (PERMIT, SEED, PLAN, DONOR):
                    assert add_items(db, role, bag, item, 2)

        def apply(role, command, *args, at=None):
            """Send a typed command through the same transaction used by TCP."""
            body = command_type(command)(**{f"f{index}": value for index, value in enumerate(args, 1)})
            with game.world.transaction(write=True) as db:
                return global_home_quests.apply(
                    db, work, START, owner, role, command, body.SerializeToString(), now if at is None else at
                )

        def count(role, item):
            """Read the true backpack stack, including an exhausted item."""
            with game.world.transaction() as db:
                return sum(row.quantity for row in load_bag(db, role).values() if row.item_id == item)

        assert apply(guest, 11049, home, ZONE) is None
        assert apply(owner, 11532, home, owner, GUID, 0, SEED) is None
        assert apply(owner, 10984, home, 24001) is None
        assert count(owner, PERMIT) == count(owner, SEED) == count(owner, PLAN) == 2
        assert apply(owner, 11049, home, ZONE).operation == "unlock"
        assert apply(owner, 11049, home, ZONE) is None
        assert count(owner, PERMIT) == 1
        assert apply(owner, 11532, home, owner, GUID, 0, SEED).operation == "produce"
        assert apply(owner, 11532, home, owner, GUID, 0, SEED) is None
        assert count(owner, SEED) == 1
        assert apply(owner, 11532, home, owner, GUID, 1, 0) is None
        assert apply(guest, 11532, home, owner, GUID, 7, 0) is None
        now += 14400
        assert apply(guest, 11532, home, owner, GUID, 7, 0).operation == "take"
        assert apply(guest, 11532, home, owner, GUID, 7, 0) is None
        assert apply(guest, 11532, home, owner, GUID, 1, 0) is None
        assert apply(owner, 11532, home, owner, GUID, 1, 0).operation == "collect"
        assert apply(owner, 11532, home, owner, GUID, 1, 0) is None
        assert apply(owner, 10984, home, 24001) is None
        assert apply(owner, 11532, home, owner, GUID, 0, SEED).operation == "produce"
        now += 14400
        assert apply(owner, 11532, home, owner, GUID, 1, 0).operation == "collect"
        assert apply(owner, 10984, home, 24001).operation == "upgrade"
        assert apply(owner, 10984, home, 24001) is None
        assert count(owner, PLAN) == 1
        assert apply(owner, 13011, 1).operation == "study"
        assert apply(owner, 13011, 1) is None
        assert apply(owner, 10594).operation == "fortune"
        assert apply(owner, 10701, home).operation == "pray"
        assert apply(owner, 10701, home) is None
        with game.world.transaction() as db:
            donor = next(item.guid for item in load_bag(db, owner).values() if item.item_id == DONOR)
        assert apply(owner, 12306, donor, 3) is None
        assert apply(owner, 12306, donor, 1).operation == "donate"
        assert count(owner, DONOR) == 1
        with game.world.transaction() as db:
            state = local_campaign.load(db, owner, now).data["homestead_work"]
            guest_state = local_campaign.load(db, guest, now).data["homestead_work"]
            assert state["zones"] == [ZONE]
            assert state["resources"] == [157, 0, 0]
            assert state["construction"] == [24001]
            assert state["study"][1] == work.study_item
            assert state["fortune"][1] in work.fortune_results
            assert state["prayer"][1] == now + work.prayer_seconds
            assert state["contribution"] == work.donation_contribution
            assert guest_state["resources"] == [3, 0, 0]
            assert state["atmosphere"] < work.initial_atmosphere
        assert apply(owner, 13011, 1, at=now + 86400).operation == "study"
        with game.world.transaction() as db:
            restored = local_campaign.load(db, owner, now + 86400).data["homestead_work"]
            assert restored["studies"] == [work.study_item, work.study_item]
            assert restored["atmosphere"] > state["atmosphere"]


def test_owner_unlock_credits_one_active_home_objective_over_tcp(tmp_path):
    """Make the one-time unlock, debit and quest credit commit together."""
    case = home_tests.AuthoredHomeTest()
    case.database = tmp_path / "home-unlock.sqlite3"
    profile = HomeWork.model_validate(CONFIG)
    bag = parse_bag(
        {"slots": 20, "items": {str(item): {"max_stack": 99, "bound": True} for item in profile.required_items}}
    )
    home = Scene(
        87,
        (60, 300.0, 56),
        exit_to=CITY,
        home_workshop=True,
        home_work=profile,
        home_stats={"level": 1, "plant": START[0], "tame": START[1], "mining": START[2]},
    )
    factory = partial(GlobalGameServer, home_scene=home, home_min_level=1)
    key = 5562
    quest = [
        {
            "mission_id": key,
            "prerequisite_id": None,
            "scene_class": home.class_id,
            "npc": None,
            "action": {"home_objective": {"operation": "unlock", "target": ZONE}},
        }
    ]
    with (
        case.serve(
            flat_scene(), quest=quest, bag=bag, starting_stats=fixture.LAB_STARTING_STATS, game_factory=factory
        ) as (web, game),
        case.connect(game, case.ticket(web, fixture.TEST_KEY)[1]) as client,
    ):
        case.take(client, LOGIN_RESULT)
        role = case.create(client, "ZoneLearner")
        assert_game_config(case, client, {587: 0, 824: 1, 825: 1, 849: 1, 1698: 1, 1765: 8})
        guid = case.assigned_home(client, role)
        case.expect_scene(client, role, flat_scene())
        send(client, ENTER_SCENE_OK, 1)
        with game.world.transaction(write=True) as db:
            assert add_items(db, role, bag, PERMIT, 2)
        assert request_result(client, MISSION_ACCEPT, key, MISSION_ACCEPT_RESULT)[2] == 0
        client.send(ENTER_HOME, integer(1, guid))
        case.expect_scene(client, role, home, instance=role)
        send(client, ENTER_SCENE_OK, 1)
        packets_through_heartbeat(client)
        unlock = integer(1, guid) + integer(2, ZONE)

        def unlock_attempt():
            """Run the same wire request and wait for its transaction."""
            client.send(global_home_quests.UNLOCK_ZONE, unlock)
            return [opcode for opcode, _ in packets_through_heartbeat(client)]

        assert global_home_quests.ZONE_UNLOCKED not in unlock_attempt()
        with game.world.transaction() as db:
            assert sum(item.quantity for item in load_bag(db, role).values()) == 2
        assert request_result(client, MISSION_ACCEPT, key, MISSION_ACCEPT_RESULT)[2] == 1
        assert request_result(client, MISSION_COMMIT, key, MISSION_COMMIT_RESULT)[2] == 0
        client.send(global_home_quests.UNLOCK_ZONE, unlock + integer(2, ZONE))
        assert not any(opcode == global_home_quests.ZONE_UNLOCKED for opcode, _ in packets_through_heartbeat(client))
        assert global_home_quests.ZONE_UNLOCKED in unlock_attempt()
        assert global_home_quests.ZONE_UNLOCKED not in unlock_attempt()
        with game.world.transaction() as db:
            assert sum(item.quantity for item in load_bag(db, role).values()) == 1
            assert local_campaign.load(db, role, 0).data["homestead_work"]["zones"] == [ZONE]
            assert missions.mission_stage(db, role, key) == missions.COMPLETED
        assert request_result(client, MISSION_COMMIT, key, MISSION_COMMIT_RESULT)[2] == 1
        assert request_result(client, MISSION_COMMIT, key, MISSION_COMMIT_RESULT)[2] == 0
        with game.world.transaction(write=True) as db:
            assert add_items(db, role, bag, SEED, 1)
            assert add_items(db, role, bag, DONOR, 2)
            donor = next(item.guid for item in load_bag(db, role).values() if item.item_id == DONOR)
        work = global_home_quests
        for request, values, response in (
            (work.PRODUCTION, (guid, role, GUID, work.START_PRODUCTION, SEED), work.PRODUCTION_STATE),
            (work.STUDY_GEOMANCY, (1,), work.FORTUNE_EQUIPMENT),
            (work.TELL_FORTUNE, (), work.FORTUNE_RESULT),
            (work.PRAY, (guid,), work.PRAYER_RESULT),
            (work.DONATE, (donor, 1), UPDATE_ITEM),
        ):
            assert response in dict(send(client, request, *values))
        client.send(work.LEAVE_HOME)
        case.expect_scene(client, role, flat_scene())
        with game.world.transaction() as db:
            state = local_campaign.load(db, role, 0).data[work.STATE_KEY]
            assert state["contribution"] == profile.donation_contribution
            assert state["studies"] == [profile.study_item]
            assert state["atmosphere"] == 1000
            assert str(GUID) in state["production"]
