"""Verify the native recast preview, paid replacement and durable quest credit."""

from functools import partial

import test_global_game as fixture
import test_global_practice as practice
from protocol.fixture_fields import integer
from test_mission_item_operations_tcp import CITY, CONTACT, RECIPIENT, SPAWN, packets_for

from pwm.config.models import Settings
from pwm.db import missions, recast
from pwm.db.errors import IntegrityError
from pwm.db.wallet import save_wallet_balance, wallet_balance
from pwm.game.global_game import ENTER_SCENE_OK, Scene, SceneNpc
from pwm.game.global_inventory import BagItem, BagProfile, EquipmentRule, load_bag
from pwm.game.global_missions import MISSION_ACCEPT, MISSION_COMMIT, MISSION_COMMIT_RESULT, MISSION_PARAM
from pwm.game.global_shop import SILVER_COIN
from pwm.protocol.catalog import command_type
from pwm.protocol.global_wire import LOGIN_RESULT

ROLL, REPLACE, QUERY, PREVIEW, UPDATE = 11794, 11830, 12404, 12900, 10408
WEAPON, MATERIAL, LESSON = 62010, 2026, 641


def test_recast_charges_once_and_promotes_only_committed_weapon_attributes(tmp_path, monkeypatch):
    """Check possession, costs, persisted preview, replacement and re-entry projection."""
    case = fixture.GlobalGameTest()
    case.database = tmp_path / "recast.sqlite3"
    scene = Scene(CITY, SPAWN, npcs=(SceneNpc(600, RECIPIENT, SPAWN, 1, 1),))
    bag = BagProfile(
        12,
        {WEAPON: BagItem(1, True), MATERIAL: BagItem(99, False)},
        {WEAPON: EquipmentRule(0, 0, 9, -1, physical_attack_bonus=(5, 20))},
        physical_attack_base=(100, 110),
    )
    rule = {
        "item_id": WEAPON,
        "material_id": MATERIAL,
        "material_count": 1,
        "silver": 400,
        "attribute": 7,
        "min_value": 3,
        "max_value": 6,
    }
    settings = Settings.model_validate({"game": {"recast": {"min_level": 1, "rules": [rule]}}})
    lesson = {
        "scene_class": CITY,
        "mission_id": LESSON,
        "prerequisite_id": None,
        "npc": CONTACT,
        "action": {"item_operation": {"kind": "recast", "count_by": "operations", "count": 1}},
    }
    serve = partial(
        case.serve, scene, settings=settings, quest=lesson, bag=bag, starting_stats=fixture.LAB_STARTING_STATS
    )

    def send(client, opcode, *args):
        client.send(opcode, b"".join(integer(field, value) for field, value in enumerate(args, 1)))
        return practice.GlobalPracticeTest.replies(case, client)

    def payloads(packets, opcode):
        return [command_type(opcode).FromString(body) for message, body in packets if message == opcode]

    def reject_write(*args):
        """Force the transaction to unwind after its validity checks."""
        raise IntegrityError("Cannot write recast state")

    with serve() as (world, game):
        role = game.create_role("local", "RecastWitness", {2: 0, 3: 4, 4: 17, 5: 23, 6: 31}, [42, 131])["id"]
        assert game.grant_item("local", role, WEAPON, 1)
        assert game.grant_item("local", role, MATERIAL, 2)
        with world.transaction(write=True) as db:
            save_wallet_balance(db, role, SILVER_COIN, 399)
            guid = next(stack.guid for stack in load_bag(db, role).values() if stack.item_id == WEAPON)
        with case.connect(game, case.ticket(world, fixture.TEST_KEY)[1]) as client:
            case.take(client, LOGIN_RESULT)
            client.send(11271, integer(1, role))
            case.take(client, 12354)
            case.read_scene(client, role, class_id=CITY)
            send(client, ENTER_SCENE_OK, 1)
            send(client, MISSION_ACCEPT, LESSON)
            assert not payloads(send(client, ROLL, 0, guid, 1), PREVIEW)
            with world.transaction(write=True) as db:
                save_wallet_balance(db, role, SILVER_COIN, 900)
            assert not payloads(send(client, ROLL, 0, guid + 100, 1), PREVIEW)
            assert not payloads(send(client, ROLL, 1, guid, 1), PREVIEW)
            assert not payloads(send(client, ROLL, 0, guid, 2), PREVIEW)
            with monkeypatch.context() as storage:
                storage.setattr(recast, "save_preview", reject_write)
                assert not payloads(send(client, ROLL, 0, guid, 1), PREVIEW)
            with world.transaction() as db:
                assert wallet_balance(db, role, SILVER_COIN, 0) == 900
                assert recast.pending(db, role) is None
            replies = send(client, ROLL, 0, guid, 1)
            (preview,) = payloads(replies, PREVIEW)
            assert preview.f1 == guid and list(preview.f2) == [7] and list(preview.f4) == [1]
            assert 3 <= preview.f3[0] <= 6
            assert not packets_for(replies, MISSION_PARAM)
            assert payloads(send(client, ROLL, 0, guid), PREVIEW) == [preview]
            assert not packets_for(send(client, REPLACE, 0, guid, 1), MISSION_PARAM)
            assert not packets_for(send(client, REPLACE, 0, guid, 2), MISSION_PARAM)
            assert packets_for(send(client, MISSION_COMMIT, LESSON), MISSION_COMMIT_RESULT) == [{1: LESSON, 2: 0}]
        with world.transaction() as db:
            assert wallet_balance(db, role, SILVER_COIN, 0) == 500
            assert sum(stack.quantity for stack in load_bag(db, role).values() if stack.item_id == MATERIAL) == 1

    with serve() as (world, game), case.connect(game, case.ticket(world, fixture.TEST_KEY)[1]) as client:
        case.take(client, LOGIN_RESULT)
        client.send(11271, integer(1, role))
        case.take(client, 12354)
        case.read_scene(client, role, class_id=CITY)
        send(client, ENTER_SCENE_OK, 1)
        assert payloads(send(client, QUERY), PREVIEW) == [preview]
        send(client, 11816, guid)
        before = game.physical_attack_report(role)["effective"]
        assert not packets_for(send(client, REPLACE, 0, guid, 0), MISSION_PARAM)
        with monkeypatch.context() as storage:
            storage.setattr(recast, "apply_preview", reject_write)
            assert not packets_for(send(client, REPLACE, 1, guid, 0), MISSION_PARAM)
        assert payloads(send(client, QUERY), PREVIEW) == [preview]
        committed = send(client, REPLACE, 1, guid, 0)
        assert packets_for(committed, MISSION_PARAM) == [{1: LESSON, 2: 0, 3: 0, 4: 1}]
        (update,) = [packet for packet in payloads(committed, UPDATE) if packet.f3.f2 == guid]
        assert (list(update.f3.f23), list(update.f3.f24), list(update.f3.f25)) == ([7], list(preview.f3), [1])
        assert game.physical_attack_report(role)["effective"] == tuple(value + preview.f3[0] for value in before)
        assert not packets_for(send(client, REPLACE, 1, guid, 0), MISSION_PARAM)
        assert packets_for(send(client, MISSION_COMMIT, LESSON), MISSION_COMMIT_RESULT) == [{1: LESSON, 2: 1}]
        assert packets_for(send(client, MISSION_COMMIT, LESSON), MISSION_COMMIT_RESULT) == [{1: LESSON, 2: 0}]
        with world.transaction() as db:
            assert wallet_balance(db, role, SILVER_COIN, 0) == 500
            assert missions.mission_stage(db, role, LESSON) == missions.TURNED_IN
        (reroll,) = payloads(send(client, ROLL, 1, guid, 1), PREVIEW)
        assert reroll.f3[0] != preview.f3[0]
        assert game.physical_attack_report(role)["effective"] == tuple(value + preview.f3[0] for value in before)
