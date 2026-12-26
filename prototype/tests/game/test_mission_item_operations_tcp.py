"""Verify that native item actions and mission rewards commit only once."""

from functools import partial

import pytest
import test_global_game as fixture
import test_global_practice as practice
from loopback_client import integer, position
from protocol.fixture_fields import scalar_fields
from test_mission_choice_objectives import move_client, send
from test_mission_choices import CHOICE, LEFT, PRIOR, RIGHT
from test_mission_choices import profiles as choice_profiles
from test_mission_pickups import flat_scene
from test_read_message_quest import request_result

from pwm.db import missions as mission_store
from pwm.db.wallet import wallet_balance
from pwm.game.global_combat import USE_SKILL
from pwm.game.global_craft import CREATE_GATHER, GATHER, craft_state
from pwm.game.global_game import ENTER_SCENE_OK, GlobalGameServer, Scene, SceneNpc
from pwm.game.global_ground_items import DROP_ITEM_INFO, PICKUP_ITEM, PICKUP_RESULT
from pwm.game.global_inventory import BagItem, BagProfile, load_bag
from pwm.game.global_jump import MOVE
from pwm.game.global_missions import (
    MISSION_ACCEPT,
    MISSION_ACCEPT_RESULT,
    MISSION_COMMIT,
    MISSION_COMMIT_RESULT,
    MISSION_PARAM,
    MISSION_STATE_REQUEST,
)
from pwm.game.global_shop import SILVER_COIN
from pwm.protocol.global_wire import LOGIN_RESULT

CITY = 41
MISSION = 701
SUPPLY_MISSION = 702
RECIPIENT = 602
GIVER = 603
ITEM = 7100
REWARD = 6200
BARTER_OUTPUT = 6300
ENTRY_FEE = 17
SUPPLY_SILVER = 45
GATHER_POINT = 7
MONSTER_TEMPLATE = 6191
MONSTER = 2001310
SKILL = 42001
SPAWN = (0, 0, 0)
DELIVERY_POSITION = (3, 0, 0)
CONTACT = {"data_id": RECIPIENT, "position": list(SPAWN), "radius": 1}

CRAFT = {
    "starting_vigor": 10,
    "min_role_level": 1,
    "gather_level": 1,
    "cooking_level": 1,
    "source": {
        "scene_class": CITY,
        "pos_id": GATHER_POINT,
        "index": 0,
        "position": list(SPAWN),
        "radius": 3,
        "item_id": ITEM,
        "quantity": 2,
        "vigor": 4,
        "skill_level": 1,
        "respawn_seconds": 1,
    },
    "recipe": {
        "item_id": REWARD,
        "quantity": 1,
        "material_id": ITEM,
        "material_quantity": 1,
        "vigor": 1,
        "skill_level": 1,
    },
}
COMBAT = {
    "attacks": [{"profession": 1, "skill_id": SKILL, "min_level": 1, "damage": 5, "radius": 2.5, "cooldown_ms": 1000}],
    "targets": [
        {
            "scene_class": CITY,
            "server_id": MONSTER,
            "hp": 1,
            "shared_respawn_ms": 60_000,
            "victory_drop": {"item_id": ITEM, "quantity": 2},
        },
    ],
}


def packets_for(packets, message):
    """Decode scalar fields from all responses of one kind.

    Args:
        packets: Responses collected behind a heartbeat.
        message: Response opcode to keep.

    Returns:
        One field mapping per matching response.
    """
    return [dict(scalar_fields(body)) for opcode, body in packets if opcode == message]


def claim_supply(request):
    """Turn in an ordinary mission for the operation's supplies.

    Args:
        request: Sender that waits for the server to process the native command.
    """
    assert packets_for(request(MISSION_ACCEPT, SUPPLY_MISSION), MISSION_ACCEPT_RESULT)[0][2] == 1
    assert packets_for(request(MISSION_COMMIT, SUPPLY_MISSION), MISSION_COMMIT_RESULT) == [{1: SUPPLY_MISSION, 2: 1}]


def check_pickup(request, check_state):
    """Require a claim of the combat drop and reject claiming it again.

    Args:
        request: Sender that waits for the server to process the native command.
        check_state: Assertion for saved mission stage, inventory, and progress.
    """
    death = request(USE_SKILL, SKILL, MONSTER)
    (drop,) = packets_for(death, DROP_ITEM_INFO)
    assert (drop[3], drop[8]) == (ITEM, 2)
    assert not packets_for(death, MISSION_PARAM)
    check_state(mission_store.ACCEPTED, {}, count=0)
    assert packets_for(request(MISSION_COMMIT, MISSION), MISSION_COMMIT_RESULT) == [{1: MISSION, 2: 0}]
    pickup = request(PICKUP_ITEM, drop[1])
    assert packets_for(pickup, PICKUP_RESULT) == [{1: drop[1], 2: 0}]
    assert packets_for(pickup, MISSION_PARAM) == [{1: MISSION, 2: 0, 3: 0, 4: 2}]
    duplicate = request(PICKUP_ITEM, drop[1])
    assert packets_for(duplicate, PICKUP_RESULT) == [{1: drop[1], 2: 1}]
    assert not packets_for(duplicate, MISSION_PARAM)


def check_gather(game, request, check_state):
    """Count successful gathers and show the respawn to the connected player.

    Args:
        game: Running game listener with its world clock and service loop.
        request: Sender that waits for the server to process the native command.
        check_state: Assertion for saved mission stage, inventory, and progress.
    """
    now = game.world.clock()
    game.world.clock = lambda: now
    assert not packets_for(request(GATHER, GATHER_POINT, 1), MISSION_PARAM)
    check_state(mission_store.ACCEPTED, {}, count=0)
    assert packets_for(request(GATHER, GATHER_POINT, 0), MISSION_PARAM) == [{1: MISSION, 2: 0, 3: 0, 4: 1}]
    assert not packets_for(request(GATHER, GATHER_POINT, 0), MISSION_PARAM)
    check_state(mission_store.ACCEPTED, {ITEM: 2}, count=1)
    now += 1
    game.service_actions()
    assert packets_for(request(None), CREATE_GATHER) == [{1: GATHER_POINT, 2: 0, 3: 1}]
    assert packets_for(request(GATHER, GATHER_POINT, 0), MISSION_PARAM) == [{1: MISSION, 2: 0, 3: 0, 4: 2}]


@pytest.mark.parametrize(
    ("kind", "source_id"),
    [("deliver", RECIPIENT), ("exchange", RECIPIENT), ("pickup", MONSTER_TEMPLATE), ("gather", GATHER_POINT)],
)
def test_native_item_operation_earns_one_mission_reward(tmp_path, kind, source_id):
    """Check durable objective and reward transitions from each native action.

    Args:
        tmp_path: Directory for the isolated world database.
        kind: Item operation supported by the mission profile.
        source_id: Server catalog identifier that must match the operation.
    """
    case = fixture.GlobalGameTest()
    case.database = tmp_path / "mission-item.db"
    recipient_position = DELIVERY_POSITION if kind == "deliver" else SPAWN
    recipients = (SceneNpc(600, RECIPIENT, recipient_position, 1, 0),)
    if kind == "deliver":
        recipients += (SceneNpc(601, GIVER, SPAWN, 1, 0),)
    scene = Scene(CITY, SPAWN, npcs=(*recipients, SceneNpc(MONSTER, MONSTER_TEMPLATE, (1, 0, 0), 1, 2)))
    giver = CONTACT | {"data_id": GIVER} if kind == "deliver" else CONTACT
    turn_in = CONTACT | {"position": list(recipient_position)}
    operation = {"kind": kind, "item_id": ITEM, "count": 2, "source_id": source_id}
    operation.update(
        {
            "deliver": {"issue_at_accept": True},
            "exchange": {
                "item_id": BARTER_OUTPUT,
                "payment": {"item_id": ITEM, "quantity": 1},
                "entry_fee_silver": ENTRY_FEE,
            },
            "gather": {"count_by": "operations"},
        }.get(kind, {})
    )
    quest = dict(
        fixture.LAB_QUEST,
        npc=giver,
        turn_in_npc=turn_in,
        experience=0,
        action={"item_operation": operation},
        items=[{"item_id": REWARD, "quantity": 1}],
    )
    supply = dict(
        fixture.LAB_QUEST,
        mission_id=SUPPLY_MISSION,
        prerequisite_id=None,
        npc=CONTACT,
        experience=0,
        action={"complete_on_accept": True},
        silver=SUPPLY_SILVER,
    )
    with (
        case.serve(
            scene,
            quest=[quest, supply] if kind == "exchange" else quest,
            bag=BagProfile(
                4,
                {
                    ITEM: BagItem(10, False, pickup_bound=True),
                    REWARD: BagItem(10, False),
                    BARTER_OUTPUT: BagItem(10, False),
                },
            ),
            starting_stats=fixture.LAB_STARTING_STATS,
            craft=CRAFT if kind == "gather" else None,
            combat=COMBAT if kind == "pickup" else None,
            game_factory=partial(GlobalGameServer, scene_players=kind == "pickup"),
        ) as (web, game),
        case.connect(game, case.ticket(web, fixture.TEST_KEY)[1]) as client,
    ):
        case.take(client, LOGIN_RESULT)
        role = case.create(client, "QuestSupplier")
        case.read_scene(client, role, class_id=CITY)

        def request(message, *values):
            """Send scalar request fields and collect responses before the heartbeat.

            Args:
                message: Native request opcode, or None to collect unsolicited frames.
                *values: Ordered scalar field values beginning with field one.

            Returns:
                Ordered pairs of response opcode and payload.
            """
            if message is not None:
                client.send(message, b"".join(integer(field, value) for field, value in enumerate(values, 1)))
            return practice.GlobalPracticeTest.replies(case, client)

        def check_state(stage, items, *, count=None, silver=None):
            """Assert the stored mission state and exact backpack contents.

            Args:
                stage: Expected durable mission stage.
                items: Expected item quantities keyed by catalog ID.
                count: Expected stored operation count when applicable.
                silver: Expected available silver when applicable.
            """
            with web.transaction() as database:
                state, progress = {
                    key: (state, progress) for key, state, progress in mission_store.snapshot(database, role)
                }.get(MISSION, (None, 0))
                assert state == stage
                assert count is None or progress == count
                assert {stack.item_id: stack.quantity for stack in load_bag(database, role).values()} == items
                if silver is not None:
                    assert wallet_balance(database, role, SILVER_COIN, 0) == silver

        request(ENTER_SCENE_OK, 1)
        check_state(None, {})
        if kind == "exchange":
            assert packets_for(request(MISSION_ACCEPT, MISSION), MISSION_ACCEPT_RESULT)[0][2] == 0
            check_state(None, {}, silver=0)
            claim_supply(request)
        assert packets_for(request(MISSION_ACCEPT, MISSION), MISSION_ACCEPT_RESULT)[0][2] == 1
        if kind == "deliver":
            check_state(mission_store.ACCEPTED, {ITEM: 2}, count=0)
            assert packets_for(request(MISSION_ACCEPT, MISSION), MISSION_ACCEPT_RESULT)[0][2] == 0
            assert packets_for(request(MISSION_COMMIT, MISSION), MISSION_COMMIT_RESULT) == [{1: MISSION, 2: 0}]
            check_state(mission_store.ACCEPTED, {ITEM: 2}, count=0)
            client.send(MOVE, position(DELIVERY_POSITION))
        elif kind == "exchange":
            check_state(mission_store.ACCEPTED, {ITEM: 1}, count=0, silver=SUPPLY_SILVER - ENTRY_FEE)
            assert packets_for(request(MISSION_ACCEPT, MISSION), MISSION_ACCEPT_RESULT)[0][2] == 0
            check_state(mission_store.ACCEPTED, {ITEM: 1}, count=0, silver=SUPPLY_SILVER - ENTRY_FEE)
            client.send(MOVE, position((4, 0, 0)))
            assert packets_for(request(MISSION_COMMIT, MISSION), MISSION_COMMIT_RESULT) == [{1: MISSION, 2: 0}]
            check_state(mission_store.ACCEPTED, {ITEM: 1}, count=0, silver=SUPPLY_SILVER - ENTRY_FEE)
            client.send(MOVE, position(SPAWN))
        else:
            assert packets_for(request(MISSION_COMMIT, MISSION), MISSION_COMMIT_RESULT) == [{1: MISSION, 2: 0}]
            check_state(mission_store.ACCEPTED, {}, count=0)
            if kind == "pickup":
                check_pickup(request, check_state)
            else:
                check_gather(game, request, check_state)
            check_state(mission_store.COMPLETED, {ITEM: 2 if kind == "pickup" else 4}, count=2)
        assert packets_for(request(MISSION_COMMIT, MISSION), MISSION_COMMIT_RESULT) == [{1: MISSION, 2: 1}]
        assert packets_for(request(MISSION_COMMIT, MISSION), MISSION_COMMIT_RESULT) == [{1: MISSION, 2: 0}]
        if kind == "exchange":
            check_state(mission_store.TURNED_IN, {BARTER_OUTPUT: 2, REWARD: 1}, silver=SUPPLY_SILVER - ENTRY_FEE)
        elif kind == "deliver":
            check_state(mission_store.TURNED_IN, {REWARD: 1})
        elif kind == "pickup":
            check_state(mission_store.TURNED_IN, {ITEM: 2, REWARD: 1})
        else:
            check_state(mission_store.TURNED_IN, {ITEM: 4, REWARD: 1})
            with web.transaction() as database:
                assert craft_state(database, role, 10) == (2, 2, 0)


def test_selected_delivery_issues_its_item_only_at_the_original_giver(tmp_path):
    """Keep the selection while waiting for the ordinary item issue transaction."""
    quests = choice_profiles()
    prior, menu, delivery, _ = quests
    giver, recipient = prior["npc"], menu["npc"]
    delivery.update(
        npc=giver,
        prerequisite_id=PRIOR,
        choice_alternative=True,
        action={
            "item_operation": {
                "kind": "deliver",
                "item_id": ITEM,
                "count": 1,
                "source_id": recipient["data_id"],
                "issue_at_accept": True,
            }
        },
    )
    case = fixture.GlobalGameTest()
    case.database = tmp_path / "selected-delivery.sqlite3"
    with (
        case.serve(
            flat_scene(),
            quest=quests,
            bag=BagProfile(4, {ITEM: BagItem(10, False)}),
            starting_stats=fixture.LAB_STARTING_STATS,
        ) as (web, game),
        case.connect(game, case.ticket(web, fixture.TEST_KEY)[1]) as client,
    ):
        case.take(client, LOGIN_RESULT)
        role = case.create(client, "ParcelChoice")
        case.read_scene(client, role, class_id=prior["scene_class"])
        send(client, ENTER_SCENE_OK, 1)
        assert request_result(client, MISSION_ACCEPT, PRIOR, MISSION_ACCEPT_RESULT)[2] == 1
        assert request_result(client, MISSION_COMMIT, PRIOR, MISSION_COMMIT_RESULT)[2] == 1
        move_client(client, recipient["position"])
        assert request_result(client, MISSION_ACCEPT, CHOICE, MISSION_ACCEPT_RESULT)[2] == 1
        chosen = send(client, MISSION_STATE_REQUEST, CHOICE, 0, mission_store.COMPLETED)
        assert packets_for(chosen, MISSION_COMMIT_RESULT) == [{1: CHOICE, 2: 1}]
        assert not packets_for(chosen, MISSION_ACCEPT_RESULT)
        assert request_result(client, MISSION_ACCEPT, LEFT, MISSION_ACCEPT_RESULT)[2] == 0
        assert request_result(client, MISSION_ACCEPT, RIGHT, MISSION_ACCEPT_RESULT)[2] == 0
        with web.transaction() as db:
            assert mission_store.selected_successor(db, role, CHOICE) == LEFT
            assert mission_store.mission_stage(db, role, LEFT) is None
            assert not load_bag(db, role)
        move_client(client, giver["position"])
        assert request_result(client, MISSION_ACCEPT, LEFT, MISSION_ACCEPT_RESULT)[2] == 1
        assert request_result(client, MISSION_ACCEPT, LEFT, MISSION_ACCEPT_RESULT)[2] == 0
        with web.transaction() as db:
            (parcel,) = load_bag(db, role).values()
            assert (parcel.item_id, parcel.quantity) == (ITEM, 1)
        move_client(client, recipient["position"])
        assert request_result(client, MISSION_COMMIT, LEFT, MISSION_COMMIT_RESULT)[2] == 1
        assert request_result(client, MISSION_COMMIT, LEFT, MISSION_COMMIT_RESULT)[2] == 0
        with web.transaction() as db:
            assert mission_store.mission_stage(db, role, RIGHT) is None
            assert not load_bag(db, role)
