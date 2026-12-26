"""Exercise native engraving spend, quest credit and profile persistence."""

from contextlib import contextmanager
from functools import partial

import test_global_game as fixture
import test_global_practice as practice
from protocol.fixture_fields import integer
from test_personal_copy_trials import CONTACT, PUBLIC, START, fields

from pwm.config.models import Settings
from pwm.db import engraving, missions
from pwm.db.errors import IntegrityError
from pwm.db.wallet import save_wallet_balance, wallet_balance
from pwm.game.global_game import ENTER_SCENE_OK, OPEN_KITBAG, GlobalGameServer, Scene, SceneNpc
from pwm.game.global_inventory import BagItem, BagProfile, EquipmentRule, add_items, load_bag
from pwm.game.global_missions import MISSION_ACCEPT, MISSION_ACCEPT_RESULT, MISSION_COMMIT, MISSION_COMMIT_RESULT
from pwm.game.global_shop import SILVER_COIN
from pwm.protocol.catalog import command_type

ENGRAVE, AUTO, RESULT, SNAPSHOT = 12547, 11593, 10339, 10121
WEAPON, MATERIAL, ATTRIBUTE, SLOT = 830201, 2411, 8, 0
FIRST, SECOND = 1944, 1945


def test_native_engraving_loads_saved_slot_progress_and_completes_two_lessons(tmp_path, monkeypatch):
    """Debit a real material for a worn weapon and preserve progress across restart."""
    case = fixture.GlobalGameTest()
    case.database = tmp_path / "engraving.sqlite3"
    scene = Scene(PUBLIC, START, npcs=(SceneNpc(600, CONTACT, START, 1, 1),))
    npc = {"data_id": CONTACT, "position": list(START), "radius": 1}
    first = {
        "mission_id": FIRST,
        "scene_class": PUBLIC,
        "prerequisite_id": None,
        "npc": npc,
        "turn_in_npc": npc,
        "silver": 11,
        "action": {"item_operation": {"kind": "engrave", "count_by": "operations", "count": 1}},
    }
    second = first | {
        "mission_id": SECOND,
        "prerequisite_id": FIRST,
        "silver": 13,
        "action": {"item_operation": first["action"]["item_operation"] | {"min_rank": 1}},
    }
    rank = {"material_id": MATERIAL, "material_count": 1, "silver": 7, "experience": 100, "gain": 25, "value": 5}
    settings = Settings.model_validate(
        {
            "game": {
                "engraving": {
                    "min_level": 1,
                    "min_cultivation": 1,
                    "rules": [
                        {
                            "equipment_slot": SLOT,
                            "attribute_id": ATTRIBUTE,
                            "professions": [4],
                            "ranks": [rank, rank | {"value": 9}],
                        }
                    ],
                }
            }
        }
    )
    bag = BagProfile(
        40,
        {WEAPON: BagItem(1, True), MATERIAL: BagItem(99, True)},
        {WEAPON: EquipmentRule(SLOT, 0, 9, -1, physical_attack_bonus=(5, 20))},
        physical_attack_base=(100, 110),
    )
    serve = partial(
        case.serve,
        scene,
        settings=settings,
        quest=[first, second],
        bag=bag,
        starting_stats=fixture.LAB_STARTING_STATS,
        game_factory=partial(GlobalGameServer, kitbag_items={MATERIAL}),
    )

    @contextmanager
    def select(web, game, role):
        """Read the selected role's native engraving state after acknowledging its scene."""
        with case.connect(game, case.ticket(web, fixture.TEST_KEY)[1]) as client:
            case.take(client, 10003)
            client.send(11271, integer(1, role))
            case.take(client, 12354)
            case.read_scene(client, role, config={587: 0, OPEN_KITBAG: 1, 514: 1, 515: 1, 516: 2, 723: 0, 2020: 1})
            client.send(ENTER_SCENE_OK, integer(1, 1))
            packets = practice.GlobalPracticeTest.replies(case, client)
            snapshot = [command_type(SNAPSHOT).FromString(body) for op, body in packets if op == SNAPSHOT]
            yield client, snapshot

    def send(client, opcode, *args):
        """Collect the application updates after a native request."""
        client.send(opcode, b"".join(integer(field, value) for field, value in enumerate(args, 1)))
        return practice.GlobalPracticeTest.replies(case, client)

    with serve() as (world, game):
        role = game.create_role("local", "Engraving Witness", {2: 0, 3: 4, 4: 17, 5: 23, 6: 31}, [42, 131])["id"]
        assert game.grant_item("local", role, WEAPON, 1)
        assert game.grant_item("local", role, MATERIAL, 3)
        with world.transaction(write=True) as database:
            assert add_items(database, role, bag, MATERIAL, 1, kitbag=True)
            stacks = {stack.item_id: stack for stack in load_bag(database, role).values()}
            save_wallet_balance(database, role, SILVER_COIN, 100)
            starting = wallet_balance(database, role, SILVER_COIN, game.wallet_defaults.get(SILVER_COIN, 0))

        with select(world, game, role) as (client, state):
            assert len(state) == 1 and len(state[0].f1) == 25
            assert fields(send(client, MISSION_ACCEPT, FIRST), MISSION_ACCEPT_RESULT)[0][2] == 1
            invalid = send(client, ENGRAVE, SLOT, ATTRIBUTE)
            assert fields(invalid, RESULT)[0][1] == (2**64 - 1)
            send(client, 11816, stacks[WEAPON].guid)
            assert fields(send(client, AUTO, SLOT, ATTRIBUTE, 2), RESULT)[0][1] == (2**64 - 1)
            result = fields(send(client, ENGRAVE, SLOT, ATTRIBUTE), RESULT)
            assert result == [{1: 0, 2: SLOT, 3: ATTRIBUTE, 4: 25, 5: 0, 6: 0}]
            assert fields(send(client, MISSION_COMMIT, FIRST), MISSION_COMMIT_RESULT)[0][2] == 1
            assert fields(send(client, MISSION_COMMIT, FIRST), MISSION_COMMIT_RESULT)[0][2] == 0
        with world.transaction() as database:
            (remaining,) = load_bag(database, role).values()
            assert (remaining.item_id, remaining.quantity) == (MATERIAL, 2)
            assert wallet_balance(database, role, SILVER_COIN, 0) == starting + 11 - 7

    with serve() as (world, game):
        with select(world, game, role) as (client, state):
            (snapshot,) = state
            row = snapshot.f1[SLOT].f1[0]
            assert (row.f1, row.f2, row.f3) == (ATTRIBUTE, 0, 25)
            assert fields(send(client, MISSION_ACCEPT, SECOND), MISSION_ACCEPT_RESULT)[0][2] == 1
            partial_result = fields(send(client, ENGRAVE, SLOT, ATTRIBUTE), RESULT)
            assert partial_result == [{1: 0, 2: SLOT, 3: ATTRIBUTE, 4: 50, 5: 0, 6: 0}]
            assert fields(send(client, MISSION_COMMIT, SECOND), MISSION_COMMIT_RESULT)[0][2] == 0

            def refuse_save(*args):
                """Simulate a write failure after validating and debiting both bags."""
                raise IntegrityError("engraving storage unavailable")

            with monkeypatch.context() as storage:
                storage.setattr(engraving, "save_progress", refuse_save)
                assert fields(send(client, AUTO, SLOT, ATTRIBUTE, 1), RESULT)[0][1] == (2**64 - 1)
            with world.transaction() as database:
                assert next(iter(load_bag(database, role).values())).quantity == 1
                assert next(iter(load_bag(database, role, kitbag=True).values())).quantity == 1
                assert wallet_balance(database, role, SILVER_COIN, 0) == starting + 11 - 14
                assert engraving.slot_progress(database, role) == {(SLOT, ATTRIBUTE): (0, 50)}
            upgraded = fields(send(client, AUTO, SLOT, ATTRIBUTE, 1), RESULT)
            assert upgraded == [{1: 0, 2: SLOT, 3: ATTRIBUTE, 4: 0, 5: 1, 6: 0}]
            assert game.physical_attack_report(role)["effective"] == (110, 130)
            assert fields(send(client, MISSION_COMMIT, SECOND), MISSION_COMMIT_RESULT)[0][2] == 1
            assert fields(send(client, ENGRAVE, SLOT, ATTRIBUTE), RESULT)[0][1] == (2**64 - 1)
        with world.transaction() as database:
            assert not load_bag(database, role)
            assert not load_bag(database, role, kitbag=True)
            assert missions.mission_stage(database, role, SECOND) == missions.TURNED_IN
            assert wallet_balance(database, role, SILVER_COIN, 0) == starting - 4
