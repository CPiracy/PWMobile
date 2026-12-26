"""Exercise the opt-in mentor board with owned roles and a real personal battle."""

import tomllib
from contextlib import closing
from dataclasses import replace
from functools import partial
from pathlib import Path
from time import monotonic, sleep

import test_global_game as fixture
import test_mission_pickups as pickup_fixture
import test_personal_open_defeats as personal
from protocol.fixture_fields import integer
from test_mission_pickups import CITY, POINTS, SPAWN, flat_scene
from test_personal_open_defeats import ACTORS, COMBAT, OTHER, POINT, QUESTS, SCENE_PROFILE

from pwm.config.models import Settings
from pwm.db import missions as mission_store
from pwm.db.roles import owned_role
from pwm.db.wallet import wallet_balance
from pwm.game.global_craft import MAKE
from pwm.game.global_inventory import BagItem, BagProfile, load_bag, spend_material
from pwm.game.global_missions import MISSION_COMMIT, parse_mission
from pwm.game.global_shop import SILVER_COIN

ACCOUNTS = fixture.ACCOUNTS | {"third": "third-account-local-mentor-pilot-key"}


def open_session(world, account):
    status, payload = fixture.request(world.server_port, "POST", "/session", ACCOUNTS[account])
    assert status == 201
    return payload["token"]


def create(game, account):
    attributes = {2: 0, 3: 1, 4: 17, 5: 23, 6: 31}
    return game.create_role(account, account.title() + "Player", attributes, [42, 131])["id"]


def board(world, token, role, action=None, **fields):
    route = f"/characters/{role}/mentor"
    if action is None:
        return fixture.request(world.server_port, "GET", route, token)
    return fixture.request(world.server_port, "POST", route, token, {"action": action, **fields})


def test_mentor_board_is_disabled_by_default(tmp_path):
    case = fixture.GlobalGameTest()
    case.database = tmp_path / "disabled.sqlite3"
    with case.serve() as (world, game):
        role = create(game, "local")
        assert board(world, open_session(world, "local"), role)[0] == 404


def test_mentor_consent_and_offers_bind_both_roles_and_survive_restart(tmp_path):
    case = personal.PersonalDefeatTest()
    case.database = tmp_path / "mentor.sqlite3"
    settings = Settings.model_validate({"game": {"mentor": {"mentor_min_level": 1, "missions": [OTHER]}}})
    missions = [quest | {"can_abandon": False} if quest["mission_id"] == OTHER else quest for quest in QUESTS]
    options = dict(
        settings=settings,
        quest=missions,
        combat=COMBAT,
        accounts=ACCOUNTS,
        starting_stats=fixture.LAB_STARTING_STATS,
        game_factory=partial(fixture.GlobalGameServer, scene_players=True),
    )
    with case.serve(SCENE_PROFILE, **options) as (world, game):
        mentor, apprentice, outsider = [create(game, account) for account in ACCOUNTS]
        owner, student, third = [open_session(world, account) for account in ACCOUNTS]
        quest = game.missions[OTHER]
        assert game.change_mission("second", apprentice, quest, commit=False) is None
        assert board(world, third, mentor)[0] == 404
        assert board(world, owner, mentor, "invite", apprentice_id=mentor, request_key="self")[0] == 409

        status, created = board(world, owner, mentor, "invite", apprentice_id=apprentice, request_key="first")
        assert status == 200
        first = created["relationships"][0]["id"]
        assert board(world, owner, mentor, "consent", relationship_id=first)[0] == 409
        assert board(world, third, outsider, "consent", relationship_id=first)[0] == 409
        assert board(world, owner, mentor, "close", relationship_id=first)[0] == 200
        assert board(world, student, apprentice, "consent", relationship_id=first)[0] == 409
        assert board(world, owner, mentor, "invite", apprentice_id=apprentice, request_key="first")[0] == 409

        status, created = board(world, owner, mentor, "invite", apprentice_id=apprentice, request_key="second")
        assert status == 200
        second = created["relationships"][0]["id"]
        assert first != second
        assert board(world, student, apprentice, "consent", relationship_id=second)[0] == 200
        assert board(world, student, apprentice, "consent", relationship_id=second)[0] == 409
        assert (
            board(world, student, apprentice, "offer", relationship_id=second, mission_id=OTHER, request_key="foreign")[
                0
            ]
            == 409
        )
        status, offered = board(
            world, owner, mentor, "offer", relationship_id=second, mission_id=OTHER, request_key="first-offer"
        )
        assert status == 200
        stale = offered["offers"][0]["id"]
        assert board(world, owner, mentor, "close", relationship_id=second)[0] == 200
        assert board(world, student, apprentice, "enroll", offer_id=stale)[0] == 409

        status, created = board(world, owner, mentor, "invite", apprentice_id=apprentice, request_key="third")
        assert status == 200
        active = created["relationships"][0]["id"]
        assert board(world, student, apprentice, "consent", relationship_id=active)[0] == 200
        assert (
            board(world, owner, mentor, "offer", relationship_id=active, mission_id=OTHER, request_key="first-offer")[0]
            == 409
        )
        status, offered = board(
            world, owner, mentor, "offer", relationship_id=active, mission_id=OTHER, request_key="next-offer"
        )
        assert status == 200
        offer = offered["offers"][0]["id"]
        assert board(world, third, outsider, "enroll", offer_id=offer)[0] == 409
        assert board(world, student, apprentice, "enroll", offer_id=stale)[0] == 409
        game.save_position("second", apprentice, (5, 0, 0), scene=SCENE_PROFILE)
        assert board(world, student, apprentice, "enroll", offer_id=offer)[0] == 409
        assert board(world, student, apprentice)[1]["offers"][0]["status"] == "offered"

    with case.serve(SCENE_PROFILE, **options) as (world, game):
        student, ticket = case.ticket(world, ACCOUNTS["second"])
        game.save_position("second", apprentice, POINT, scene=SCENE_PROFILE)
        with world.transaction() as connection:
            previous = wallet_balance(connection, apprentice, SILVER_COIN, game.wallet_defaults.get(SILVER_COIN, 0))
        with case.connect(game, ticket) as client:
            assert sum(number == 10870 for number, _ in case.select(client, apprentice)) == 1
            assert board(world, student, apprentice, "enroll", offer_id=offer)[0] == 200
            assert sum(number == 10870 for number, _ in case.replies(client)) == 1
            assert board(world, student, apprentice, "enroll", offer_id=offer)[0] == 409
            assert board(world, student, apprentice, "close", relationship_id=active)[0] == 200
            assert game.attack("third", outsider, SCENE_PROFILE, 42001, ACTORS[2]) is None
            client.send(12890, integer(1, 42001) + integer(2, ACTORS[2]))
            case.replies(client)
            assert case.state(game, apprentice)[OTHER] == (mission_store.COMPLETED, 1)
            client.send(12890, integer(1, 42001) + integer(2, ACTORS[2]))
            case.replies(client)
            assert case.state(game, apprentice)[OTHER] == (mission_store.COMPLETED, 1)
            client.send(MISSION_COMMIT, integer(1, OTHER))
            assert case.take(client, 12550)[2] == 1
            case.replies(client)
            client.send(MISSION_COMMIT, integer(1, OTHER))
            assert case.take(client, 12550)[2] == 0
        with world.transaction() as connection:
            assert mission_store.mission_stage(connection, apprentice, OTHER) == mission_store.TURNED_IN
            assert wallet_balance(connection, apprentice, SILVER_COIN, 0) == previous + game.missions[OTHER].silver


def test_mentor_crafting_credits_one_enrolled_recipe_per_operation(tmp_path):
    """Keep recipe choice, production counts and one-shot payment distinct.

    Args:
        tmp_path: Isolated save for the workshop and board.
    """
    case = personal.PersonalDefeatTest()
    case.database = tmp_path / "mentor-workshop.sqlite3"
    first, following, potion = 701, 702, 703
    settings = Settings.model_validate(
        {"game": {"mentor": {"mentor_min_level": 1, "missions": [first, following, potion]}}}
    )
    contact = {"data_id": QUESTS[0]["npc"]["data_id"], "position": list(POINT), "radius": 1}
    food, pill, vegetable, herb, ap_potion = 6200, 6000, 7100, 7000, 705
    missions = [
        {
            "mission_id": key,
            "repeat_daily": key == first,
            "scene_class": SCENE_PROFILE.class_id,
            "prerequisite_id": None,
            "npc": contact,
            "turn_in_npc": contact,
            "action": {
                "item_operation": {
                    "kind": "craft",
                    "count_by": "operations",
                    "item_id": product,
                    "source_id": material,
                    "count": count,
                }
            },
            "silver": 7,
        }
        for key, product, material, count in (
            (first, food, vegetable, 2),
            (following, food, vegetable, 1),
            (potion, pill, herb, 1),
        )
    ]
    food_recipe = {
        "item_id": food,
        "quantity": 3,
        "material_id": vegetable,
        "material_quantity": 2,
        "vigor": 4,
        "skill_level": 1,
    }
    craft = {
        "starting_vigor": 16,
        "vigor_cap": 30,
        "min_role_level": 1,
        "gather_level": 1,
        "cooking_level": 1,
        "potion_level": 1,
        "source": {
            "scene_class": SCENE_PROFILE.class_id,
            "pos_id": 7,
            "index": 0,
            "position": list(POINT),
            "radius": 1,
            "item_id": vegetable,
            "quantity": 2,
            "vigor": 2,
            "skill_level": 1,
        },
        "recipe": food_recipe,
        "additional_recipes": [food_recipe | {"item_id": pill, "material_id": herb, "quantity": 2, "skill_type": 12}],
    }
    bag = BagProfile(8, {key: BagItem(99, key in (food, pill)) for key in (food, pill, vegetable, herb)})
    bag.items[ap_potion] = BagItem(99, True, restore_resource="vigor", restore_amount=20)
    serve = partial(
        case.serve,
        SCENE_PROFILE,
        settings=settings,
        quest=missions,
        accounts=ACCOUNTS,
        craft=craft,
        bag=bag,
        starting_stats=fixture.LAB_STARTING_STATS,
    )
    with serve() as (world, game):
        world.clock = lambda: 100_000
        mentor, apprentice = [create(game, account) for account in ("local", "second")]
        owner = open_session(world, "local")
        student, ticket = case.ticket(world, ACCOUNTS["second"])
        assert game.grant_item("second", apprentice, vegetable, 6)
        assert game.grant_item("second", apprentice, herb, 2)
        _, pair = board(world, owner, mentor, "invite", apprentice_id=apprentice, request_key="workshop")
        relationship = pair["relationships"][0]["id"]
        assert board(world, student, apprentice, "consent", relationship_id=relationship)[0] == 200
        game.save_position("second", apprentice, POINT, scene=SCENE_PROFILE)
        with case.connect(game, ticket) as client:
            case.select(client, apprentice)
            for key in (first, following, potion):
                status, state = board(
                    world, owner, mentor, "offer", relationship_id=relationship, mission_id=key, request_key=str(key)
                )
                assert status == 200
                offer = next(row["id"] for row in state["offers"] if row["mission_id"] == key)
                assert board(world, student, apprentice, "enroll", offer_id=offer)[0] == 200
            case.replies(client)
            pending = (mission_store.ACCEPTED, 0)
            done = (mission_store.COMPLETED, 1)
            for product, material, expected in (
                (food, herb, {first: pending, following: pending, potion: pending}),
                (food, vegetable, {first: (mission_store.ACCEPTED, 1), following: pending, potion: pending}),
                (pill, herb, {first: (mission_store.ACCEPTED, 1), following: pending, potion: done}),
                (food, vegetable, {first: (mission_store.COMPLETED, 2), following: pending, potion: done}),
                (food, vegetable, {first: (mission_store.COMPLETED, 2), following: done, potion: done}),
            ):
                client.send(MAKE, integer(1, product) + integer(2, material) + integer(3, 1))
                case.replies(client)
                assert case.state(game, apprentice) == expected

    with serve() as (world, game):
        world.clock = lambda: 100_000
        owner = open_session(world, "local")
        student, ticket = case.ticket(world, ACCOUNTS["second"])
        with case.connect(game, ticket) as client:
            case.select(client, apprentice)
            for key in (first, following, potion):
                for expected in (1, 0):
                    client.send(MISSION_COMMIT, integer(1, key))
                    assert case.take(client, 12550)[2] == expected
                    case.replies(client)
        with world.transaction() as connection:
            assert {s.item_id: s.quantity for s in load_bag(connection, apprentice).values()} == {food: 9, pill: 2}
            assert (
                wallet_balance(connection, apprentice, SILVER_COIN, 0) == game.wallet_defaults.get(SILVER_COIN, 0) + 21
            )
        assert (
            board(
                world, owner, mentor, "offer", relationship_id=relationship, mission_id=first, request_key="same-day"
            )[0]
            == 409
        )

    with serve() as (world, game):
        world.clock = lambda: 186_400
        owner = open_session(world, "local")
        student, ticket = case.ticket(world, ACCOUNTS["second"])
        status, state = board(
            world, owner, mentor, "offer", relationship_id=relationship, mission_id=first, request_key="next-day"
        )
        assert status == 200
        offer = next(row["id"] for row in state["offers"] if row["mission_id"] == first)
        assert board(world, student, apprentice, "enroll", offer_id=offer)[0] == 200
        assert case.state(game, apprentice)[first] == (mission_store.ACCEPTED, 0)
        assert (
            board(
                world,
                owner,
                mentor,
                "offer",
                relationship_id=relationship,
                mission_id=following,
                request_key="one-shot",
            )[0]
            == 409
        )
        assert game.grant_item("second", apprentice, vegetable, 4)
        assert game.grant_item("second", apprentice, ap_potion, 1)
        with world.transaction() as connection:
            ap_guid = next(
                stack.guid for stack in load_bag(connection, apprentice).values() if stack.item_id == ap_potion
            )
        with case.connect(game, ticket) as client:
            case.select(client, apprentice)
            client.send(MAKE, integer(1, food) + integer(2, vegetable) + integer(3, 1))
            case.replies(client)
            assert case.state(game, apprentice)[first] == (mission_store.ACCEPTED, 0)
            client.send(10894, integer(1, 0) + integer(2, ap_guid) + integer(3, 1))
            case.replies(client)
            for value in (1, 2):
                client.send(MAKE, integer(1, food) + integer(2, vegetable) + integer(3, 1))
                case.replies(client)
                assert case.state(game, apprentice)[first][1] == value
            client.send(MISSION_COMMIT, integer(1, first))
            assert case.take(client, 12550)[2] == 1
        with world.transaction() as connection:
            assert (
                wallet_balance(connection, apprentice, SILVER_COIN, 0) == game.wallet_defaults.get(SILVER_COIN, 0) + 28
            )


def test_authored_mentor_workshop_uses_separate_cooking_and_alchemy_recipes():
    """Keep the original production counts with a verified workshop contact."""
    import tomlkit
    from attach_mentor_crafts import add_workshop_supplies, build_mentor_crafts

    pack = Path(__file__).resolve().parents[2] / "config/acceptance/mentor-craft-pack.toml"
    policy = tomllib.loads(pack.read_text(encoding="utf-8"))
    contact = QUESTS[0]["npc"]
    workshop = parse_mission(
        {
            "mission_id": 5243,
            "scene_class": SCENE_PROFILE.class_id,
            "npc": contact,
            "turn_in_npc": contact,
            "action": {"speak": True},
        },
        None,
    )
    rows = build_mentor_crafts(policy, {SCENE_PROFILE.class_id: SCENE_PROFILE}, {5243: workshop})
    actual = {}
    for row in rows:
        lesson = parse_mission(row, None)
        objective = lesson.item_operation
        assert objective.kind == "craft" and objective.count_by == "operations"
        assert lesson.repeat_daily
        assert lesson.npc == lesson.turn_in_npc == workshop.turn_in_npc
        actual[lesson.mission_id] = (objective.item_id, objective.source_id, objective.count)
    assert actual == {
        5249: (6200, 7100, 10),
        5250: (6200, 7100, 30),
        5251: (6200, 7100, 50),
        5252: (6000, 7000, 10),
        5253: (6000, 7000, 30),
        5254: (6000, 7000, 50),
    }
    world = tomlkit.parse("[scenario.profiles.scene]\n[economy.shop]\n[scenario.profiles.craft]\n")
    bag = tomlkit.parse("[items]\n")
    add_workshop_supplies(world, bag, policy)
    profiles = tomllib.loads(tomlkit.dumps(world))["scenario"]["profiles"]
    offers = profiles["common_limit_shop"]["offers"]
    assert {offer["item_id"] for offer in offers.values()} == {705, 7000, 7100}
    assert all(not offer["include_in_rotation"] for offer in offers.values())


def test_personal_crafting_uses_ordinary_recipe_with_no_mentor(tmp_path):
    """Retry a full-bag craft, then return to the public contact exactly once."""
    case = pickup_fixture.MissionPickupTest()
    case.database = tmp_path / "craft-room.sqlite3"
    quest_id, room_id = 7463, 812
    public = flat_scene()
    room = replace(public, class_id=room_id, exit_to=CITY, environment_id=9, personal_copy=True, npcs=())
    raw, dust = 7001, 7002
    recipe = {"material": raw, "quantity": 1, "product": dust}
    quest = {
        "scene_class": CITY,
        "mission_id": quest_id,
        "npc": {"data_id": 602, "position": list(SPAWN), "radius": 0.3},
        "action": {
            "copy_scene": {
                "scene_class": room_id,
                "profession": 1,
                "min_level": 1,
                "excluded_missions": [],
                "return_position": list(SPAWN),
                "events": [{"interaction": {"position": list(POINTS[0]), "radius": 0.2}, "recipe": recipe}],
                "enter_on_accept": False,
            }
        },
        "silver": 11,
    }
    bag = BagProfile(1, {raw: BagItem(2, True), dust: BagItem(1, True)})
    serve = partial(
        case.serve, public, extra_scenes=(room,), quest=quest, bag=bag, starting_stats=fixture.LAB_STARTING_STATS
    )

    def saved(game, role):
        """Read role, bag and mission stage from the same world snapshot."""
        with game.world.transaction() as database:
            stacks = {stack.item_id: stack.quantity for stack in load_bag(database, role).values()}
            state = mission_store.mission_stage(database, role, quest_id)
            owner = owned_role(database, "local", role)
            return owner["scene_class"], state, stacks

    interaction = integer(1, quest_id) + integer(2, 0) + integer(3, mission_store.COMPLETED)
    with serve() as (web, game), case.connect(game, case.ticket(web, fixture.TEST_KEY)[1]) as client:
        case.take(client, 10003)
        earlier = create(game, "local")
        role = case.create(client, "CraftRoom")
        assert role != earlier and role != room.instance
        case.assignment(client, role, CITY)
        assert game.grant_item("local", role, raw, 2)
        client.send(11257, integer(1, quest_id))
        assert case.reply(client, 10482)[2] == 1
        client.send(12040, interaction)
        case.barrier(client)
        assert saved(game, role) == (CITY, mission_store.ACCEPTED, {raw: 2})
        client.send(11385, integer(1, quest_id))
        entry = case.reply(client, 10954)
        assert (entry[1], entry[2], entry[5]) == (room_id, role, role)
        case.reply(client, 12507)
        client.send(10276, integer(1, 1))
        case.barrier(client)
        client.send(12040, interaction)
        case.barrier(client)
        assert saved(game, role) == (room_id, mission_store.ACCEPTED, {raw: 2})
        case.send_move(client, POINTS[0])
        client.send(12040, interaction)
        case.barrier(client)
        assert saved(game, role) == (room_id, mission_store.ACCEPTED, {raw: 2})
        with game.world.transaction(write=True) as database:
            assert spend_material(database, role, raw, 1)
        with closing(web.connect()) as database:
            database.execute(
                f"CREATE TRIGGER reject_return BEFORE UPDATE OF scene_class ON global_roles "
                f"WHEN OLD.scene_class = {room_id} AND NEW.scene_class = {CITY} "
                "BEGIN SELECT RAISE(ABORT, 'return rejected'); END"
            )
        client.send(12040, interaction)
        case.barrier(client)
        assert saved(game, role) == (room_id, mission_store.ACCEPTED, {raw: 1})
        with closing(web.connect()) as database:
            database.execute("DROP TRIGGER reject_return")
        client.send(12040, interaction)
        expected = (CITY, mission_store.COMPLETED, {dust: 1})
        deadline = monotonic() + 3
        while saved(game, role) != expected and monotonic() < deadline:
            sleep(0.01)
        assert saved(game, role) == expected

    with serve() as (web, game), case.connect(game, case.ticket(web, fixture.TEST_KEY)[1]) as client:
        case.take(client, 10003)
        client.send(11271, integer(1, role))
        case.reply(client, 12354)
        case.assignment(client, role, CITY)
        client.send(12040, interaction)
        case.barrier(client)
        assert saved(game, role) == (CITY, mission_store.COMPLETED, {dust: 1})
        for result in (1, 0):
            client.send(MISSION_COMMIT, integer(1, quest_id))
            assert case.reply(client, 12550) == {1: quest_id, 2: result}
        assert saved(game, role) == (CITY, mission_store.TURNED_IN, {dust: 1})
