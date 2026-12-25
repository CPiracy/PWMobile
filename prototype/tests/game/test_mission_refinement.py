"""Exercise authored refinement objectives through ordinary item and mission operations."""

import unittest
from contextlib import closing
from dataclasses import replace
from functools import partial

import test_global_game as fixture
import test_global_practice as practice
from protocol.fixture_fields import integer

from pwm.config.inventory import Refinement
from pwm.config.quests import Quest
from pwm.game.global_game import Scene, SceneNpc
from pwm.game.global_inventory import EquipmentRule, load_bag, parse_bag
from pwm.game.global_missions import (
    ACCEPTED,
    COMPLETED,
    MISSION_ACCEPT,
    MISSION_COMMIT,
    MISSION_STATE_REQUEST,
    TURNED_IN,
    mission_stage,
    parse_missions,
)

SCENE = 820201
NPC = 820202
CONTACT = 820203
QUEST = 8120
FIRST = 820204
SECOND = 820205
OTHER = 820206
MATERIAL = 820207
POINT = (0, 0, 0)
TARGET = {"item_ids": [FIRST, SECOND], "level": 1}
MISSION = {
    "mission_id": QUEST,
    "scene_class": SCENE,
    "npc": {"data_id": CONTACT, "position": list(POINT), "radius": 2},
    "action": {"refine_gear": TARGET},
    "silver": 11,
}
RULE = {
    "item_ids": [FIRST, SECOND, OTHER],
    "material_id": MATERIAL,
    "material_quantity": 1,
    "min_level": 1,
    "npc_data_id": CONTACT,
    "npc_radius": 2,
}
BAG = {
    "slots": 20,
    "items": {
        **{str(item): {"max_stack": 1, "bound": True} for item in (FIRST, SECOND, OTHER)},
        str(MATERIAL): {"max_stack": 10, "bound": True},
    },
    "refinement": RULE,
}


class MissionRefinementTest(unittest.TestCase):
    """Credit only an accepted role's new, eligible refinement rank."""

    setUp = fixture.GlobalGameTest.setUp
    serve = fixture.GlobalGameTest.serve
    ticket = fixture.GlobalGameTest.ticket
    connect = fixture.GlobalGameTest.connect
    take = fixture.GlobalGameTest.take
    take_body = fixture.GlobalGameTest.take_body
    read_scene = fixture.GlobalGameTest.read_scene
    replies = practice.GlobalPracticeTest.replies

    def start(self, *, bag=BAG, mission=MISSION):
        """Create an isolated game with one refinement contact and ordinary mission.

        Args:
            bag: Authored items and refinement rule.
            mission: Authored objective and reward.

        Returns:
            Context manager for a running local game and HTTP listener.
        """
        scene = Scene(SCENE, POINT, npcs=(SceneNpc(NPC, CONTACT, POINT, 1, 0),))
        bag = replace(parse_bag(bag), equipment={item: EquipmentRule(0, 1, 999, 1) for item in (FIRST, SECOND, OTHER)})
        return self.serve(scene, quest=mission, bag=bag, starting_stats=fixture.LAB_STARTING_STATS)

    def prepare(self, web, game, *, materials=5):
        """Grant synthetic bound items.

        Args:
            web: Running local HTTP listener.
            game: Running game listener.
            materials: Number of granted refinement materials.

        Returns:
            Stored role ID, game connection ticket, HTTP request function and stack GUIDs.
        """
        role = game.create_role("local", "TrainingSmith", {2: 0, 3: 1, 4: 17, 5: 23, 6: 31}, [42, 131])["id"]
        for item, amount in ((FIRST, 1), (SECOND, 1), (OTHER, 1), (MATERIAL, materials)):
            self.assertTrue(game.grant_item("local", role, item, amount))
        token, ticket = self.ticket(web, fixture.TEST_KEY)
        send = partial(fixture.request, web.server_port, token=token)
        path = f"/characters/{role}/inventory"
        guids = {item["item_id"]: item["guid"] for item in send("GET", path)[1]["items"]}
        return role, ticket, send, guids

    def stage(self, web, role):
        """Read committed objective progress independently of the notification.

        Args:
            web: Local HTTP listener connected to the game database.
            role: Stored character ID.

        Returns:
            Current mission stage, or None before acceptance.
        """
        with closing(web.connect()) as database:
            return mission_stage(database, role, QUEST)

    def select(self, client, role):
        """Enter the scene and acknowledge the inventory and mission snapshot.

        Args:
            client: Authenticated loopback connection.
            role: Stored character ID.
        """
        self.take(client, 10003)
        client.send(11271, integer(1, role))
        self.assertEqual(self.take(client, 12354), {1: 0, 2: role})
        self.read_scene(client, role, class_id=SCENE)
        client.send(10276, integer(1, 1))
        self.replies(client)

    def test_refine_new_alternative_and_turn_in_once(self):
        """Ignore prior ranks, views and other eligible equipment; credit a native upgrade."""
        with self.start() as (web, game):
            role, ticket, send, guids = self.prepare(web, game)
            paths = {item: f"/characters/{role}/refinement/{guid}" for item, guid in guids.items()}
            self.assertEqual(send("POST", paths[FIRST], body={})[0], 200)
            with self.connect(game, ticket) as client:
                self.select(client, role)
                client.send(MISSION_ACCEPT, integer(1, QUEST))
                self.replies(client)
                self.assertEqual(self.stage(web, role), ACCEPTED)
                client.send(MISSION_STATE_REQUEST, integer(1, QUEST) + integer(2, 0) + integer(3, 2))
                self.replies(client)
                client.send(MISSION_COMMIT, integer(1, QUEST))
                self.assertEqual(self.take(client, 12550)[2], 0)
                self.assertEqual(send("GET", paths[FIRST])[1]["level"], 1)
                self.assertEqual(send("POST", paths[FIRST], body={})[1]["level"], 1)
                self.assertEqual(send("POST", paths[OTHER], body={})[1]["level"], 1)
                self.replies(client)
                self.assertEqual(self.stage(web, role), ACCEPTED)
                client.send(11816, integer(1, guids[SECOND]))
                self.replies(client)
                client.send(
                    10180,
                    integer(1, 1) + integer(2, guids[SECOND]) + integer(3, guids[MATERIAL]) + integer(7, NPC),
                )
                packets = self.replies(client)
                self.assertIn(10171, dict(packets))
                self.assertEqual(dict(fixture.scalar_fields(dict(packets)[11827])), {1: QUEST, 2: 0, 3: 2})
                self.assertEqual(self.stage(web, role), COMPLETED)
                worn = next(
                    dict(fixture.scalar_fields(body))
                    for number, body in packets
                    if number == 10408 and dict(fixture.scalar_fields(body))[1] == 1
                )
                self.assertEqual(dict(fixture.scalar_fields(worn[3]))[14], 1)
                self.assertEqual(send("GET", paths[SECOND])[1]["level"], 1)
                bag = send("GET", f"/characters/{role}/inventory")[1]["items"]
                self.assertEqual(next(item["quantity"] for item in bag if item["item_id"] == MATERIAL), 2)
                client.send(MISSION_COMMIT, integer(1, QUEST))
                self.assertEqual(self.take(client, 12550)[2], 1)
                self.replies(client)
                client.send(MISSION_COMMIT, integer(1, QUEST))
                self.assertEqual(self.take(client, 12550)[2], 0)
                self.assertEqual(self.stage(web, role), TURNED_IN)

    def test_refinement_lesson_waits_for_weapon_and_material(self):
        """Check readiness before acceptance and charge only a new native improvement."""
        target = TARGET | {"require_inputs": True}
        mission = MISSION | {"action": {"refine_gear": target}}
        with self.start(mission=mission) as (web, game):
            account = "local"
            role = game.create_role(account, "ReadySmith", {2: 0, 3: 1, 4: 17, 5: 23, 6: 31}, [42, 131])["id"]
            quest = game.missions[QUEST]
            self.assertTrue(game.grant_item(account, role, FIRST, 1))
            self.assertIsNone(game.change_mission(account, role, quest, commit=False))
            self.assertIsNone(self.stage(web, role))

            self.assertTrue(game.grant_item(account, role, MATERIAL, 1))
            with web.transaction() as database:
                first = next(stack.guid for stack in load_bag(database, role).values() if stack.item_id == FIRST)
            self.assertEqual(game.item_refinement(web.accounts[account], role, first, improve=True)["level"], 1)
            self.assertTrue(game.grant_item(account, role, MATERIAL, 1))
            self.assertIsNone(game.change_mission(account, role, quest, commit=False))
            self.assertIsNone(self.stage(web, role))

            self.assertTrue(game.grant_item(account, role, SECOND, 1))
            with web.transaction() as database:
                stacks = {stack.item_id: stack for stack in load_bag(database, role).values()}
            with self.connect(game, self.ticket(web, fixture.TEST_KEY)[1]) as client:
                self.select(client, role)
                client.send(MISSION_ACCEPT, integer(1, QUEST))
                self.replies(client)
                self.assertEqual(self.stage(web, role), ACCEPTED)
                client.send(MISSION_COMMIT, integer(1, QUEST))
                self.assertEqual(self.take(client, 12550)[2], 0)
                client.send(
                    10180,
                    integer(1, 0)
                    + integer(2, stacks[SECOND].guid)
                    + integer(3, stacks[MATERIAL].guid)
                    + integer(7, NPC),
                )
                packets = dict(self.replies(client))
                self.assertEqual(dict(fixture.scalar_fields(packets[10171])), {1: 1, 2: 1})
                self.assertEqual(self.stage(web, role), COMPLETED)
                with web.transaction() as database:
                    self.assertNotIn(MATERIAL, {stack.item_id for stack in load_bag(database, role).values()})
                client.send(MISSION_COMMIT, integer(1, QUEST))
                self.assertEqual(self.take(client, 12550)[2], 1)
                self.replies(client)
                client.send(MISSION_COMMIT, integer(1, QUEST))
                self.assertEqual(self.take(client, 12550)[2], 0)
                self.assertEqual(self.stage(web, role), TURNED_IN)

    def test_mission_write_failure_rolls_back_rank_and_material(self):
        """Treat a skipped mandatory stage update as an atomic refinement failure."""
        with self.start() as (web, game):
            role, _, send, guids = self.prepare(web, game)
            self.assertTrue(game.change_mission("local", role, game.missions[QUEST], commit=False))
            inventory = f"/characters/{role}/inventory"
            path = f"/characters/{role}/refinement/{guids[FIRST]}"
            before = send("GET", inventory)
            with closing(web.connect()) as database, database:
                database.execute(
                    "CREATE TRIGGER skip_credit BEFORE UPDATE OF stage ON global_missions "
                    "BEGIN SELECT RAISE(IGNORE); END"
                )
            self.assertEqual(send("POST", path, body={}), (503, {"error": "storage_unavailable"}))
            self.assertEqual(self.stage(web, role), ACCEPTED)
            self.assertEqual(send("GET", path)[1]["level"], 0)
            self.assertEqual(send("GET", inventory), before)
            with closing(web.connect()) as database, database:
                database.execute("DROP TRIGGER skip_credit")
            self.assertEqual(send("POST", path, body={})[1]["level"], 1)
            self.assertEqual(self.stage(web, role), COMPLETED)

    def test_only_live_role_in_objective_scene_earns_credit(self):
        """Do not complete an objective when the rank is raised elsewhere or while dead."""
        with self.start() as (web, game):
            role, _, send, guids = self.prepare(web, game)
            self.assertTrue(game.change_mission("local", role, game.missions[QUEST], commit=False))
            path = f"/characters/{role}/refinement/{{}}"
            with closing(web.connect()) as database, database:
                database.execute("UPDATE global_roles SET scene_class = ? WHERE character_id = ?", (SCENE + 1, role))
            self.assertEqual(send("POST", path.format(guids[FIRST]), body={})[1]["level"], 1)
            self.assertEqual(self.stage(web, role), ACCEPTED)
            with closing(web.connect()) as database, database:
                database.execute("UPDATE global_roles SET scene_class = ? WHERE character_id = ?", (SCENE, role))
                database.execute("UPDATE global_role_stats SET hp = 0 WHERE character_id = ?", (role,))
            self.assertEqual(send("POST", path.format(guids[SECOND]), body={})[1]["level"], 1)
            self.assertEqual(self.stage(web, role), ACCEPTED)

    def test_second_refinement_gate_uses_the_earned_weapon_and_survives_restart(self):
        """The client step is only a later successful upgrade of the issued weapon."""
        grant_id, next_id, step_id, source_id = QUEST - 1, QUEST + 2, QUEST + 1, QUEST + 3
        grant = MISSION | {
            "mission_id": grant_id,
            "action": {"complete_on_accept": True},
            "profession_items": {str(profession): FIRST for profession in range(15)},
            "items": [{"item_id": MATERIAL, "quantity": 1}],
        }
        first = MISSION | {"prerequisite_id": grant_id}
        successor = MISSION | {
            "mission_id": next_id,
            "prerequisite_id": QUEST,
            "action": {"complete_on_accept": True},
            "refinement_prerequisite": {"client_mission_id": step_id, "grant_mission_id": grant_id, "level": 2},
        }
        bag = BAG | {"refinement": RULE | {"ladder": [{"material_quantity": 1, "min_level": 1}]}}
        supply = MISSION | {
            "mission_id": source_id,
            "prerequisite_id": QUEST,
            "action": {"complete_on_accept": True},
            "items": [{"item_id": MATERIAL, "quantity": 1}],
        }
        missions = [grant, first, supply, successor]
        with self.start(bag=bag, mission=missions) as (web, game):
            role, _, send, guids = self.prepare(web, game, materials=2)
            self.assertTrue(game.change_mission("local", role, game.missions[grant_id], commit=False))
            self.assertTrue(game.change_mission("local", role, game.missions[grant_id], commit=True))
            bag_items = send("GET", f"/characters/{role}/inventory")[1]["items"]
            (earned,) = [
                item["guid"] for item in bag_items if item["item_id"] == FIRST and item["guid"] != guids[FIRST]
            ]
            self.assertTrue(game.change_mission("local", role, game.missions[QUEST], commit=False))
            path = f"/characters/{role}/refinement/{{}}"
            self.assertEqual(send("POST", path.format(earned), body={})[1]["level"], 1)
            self.assertTrue(game.change_mission("local", role, game.missions[QUEST], commit=True))
            self.assertFalse(game.change_mission("local", role, game.missions[next_id], commit=False))
            for level in (1, 2):
                self.assertEqual(send("POST", path.format(guids[FIRST]), body={})[1]["level"], level)
            self.assertFalse(game.change_mission("local", role, game.missions[next_id], commit=False))
            self.assertEqual(
                send("POST", path.format(earned), body={}), (409, {"error": "refinement_material_required"})
            )
            self.assertTrue(game.change_mission("local", role, game.missions[source_id], commit=False))
            self.assertTrue(game.change_mission("local", role, game.missions[source_id], commit=True))
            with closing(web.connect()) as database, database:
                database.execute(
                    "CREATE TRIGGER skip_extension BEFORE UPDATE OF verified_refinement_rank ON global_missions "
                    "WHEN OLD.stage = 3 BEGIN SELECT RAISE(IGNORE); END"
                )
            inventory = f"/characters/{role}/inventory"
            before = send("GET", inventory)
            self.assertEqual(send("POST", path.format(earned), body={}), (503, {"error": "storage_unavailable"}))
            self.assertEqual(send("GET", path.format(earned))[1]["level"], 1)
            self.assertEqual(send("GET", inventory), before)
            with closing(web.connect()) as database, database:
                database.execute("DROP TRIGGER skip_extension")
            self.assertEqual(send("POST", path.format(earned), body={})[1]["level"], 2)
        with self.start(bag=bag, mission=missions) as (_, game):
            self.assertTrue(game.change_mission("local", role, game.missions[next_id], commit=False))

    def test_auto_upgrade_counts_only_newly_crossed_target_rank(self):
        """A lower rank, stopped order and replay cannot satisfy the rank-two objective."""
        rule = RULE | {"ladder": [{"material_quantity": 2, "min_level": 1}], "allow_auto": True}
        mission = MISSION | {"action": {"refine_gear": TARGET | {"level": 2}}}
        with self.start(bag=BAG | {"refinement": rule}, mission=mission) as (web, game):
            role, _, send, guids = self.prepare(web, game, materials=1)
            self.assertTrue(game.change_mission("local", role, game.missions[QUEST], commit=False))
            path = f"/characters/{role}/refinement/{guids[SECOND]}"
            order = {"request_id": "initial-order", "target_level": 2}
            self.assertEqual(send("POST", path, body=order)[1]["level"], 1)
            self.assertEqual(self.stage(web, role), ACCEPTED)
            self.assertTrue(game.grant_item("local", role, MATERIAL, 2))
            self.assertEqual(send("POST", path, body=order)[1]["level"], 1)
            self.assertEqual(self.stage(web, role), ACCEPTED)
            self.assertEqual(send("POST", path, body=order | {"request_id": "finish-order"})[1]["level"], 2)
            self.assertEqual(self.stage(web, role), COMPLETED)

    def test_transferred_rank_on_alternative_does_not_complete_objective(self):
        """Keep same-kind transfers working without awarding refinement objective credit."""
        rule = RULE | {"allow_transfer": True}
        with self.start(bag=BAG | {"refinement": rule}) as (web, game):
            role, _, send, guids = self.prepare(web, game)
            self.assertTrue(game.grant_item("local", role, SECOND, 1))
            inventory = send("GET", f"/characters/{role}/inventory")[1]["items"]
            destination = next(
                item["guid"] for item in inventory if item["item_id"] == SECOND and item["guid"] != guids[SECOND]
            )
            source = f"/characters/{role}/refinement/{guids[SECOND]}"
            self.assertEqual(send("POST", source, body={})[1]["level"], 1)
            self.assertTrue(game.change_mission("local", role, game.missions[QUEST], commit=False))
            order = {"request_id": "move-rank", "destination_guid": destination}
            self.assertEqual(
                send("POST", source, body=order | {"destination_guid": guids[FIRST]}),
                (404, {"error": "refinement_item_unavailable"}),
            )
            self.assertEqual(
                send("POST", source, body=order),
                (200, {"source_guid": guids[SECOND], "destination_guid": destination, "item_id": SECOND, "level": 1}),
            )
            self.assertEqual(self.stage(web, role), ACCEPTED)
            self.assertEqual(send("GET", source)[1]["level"], 0)

    def test_profile_requires_distinct_positive_target_items(self):
        """Validate both authored and runtime layouts and retain the singular format."""
        self.assertEqual(Refinement.model_validate(RULE).item_ids, [FIRST, SECOND, OTHER])
        self.assertEqual(Quest.model_validate(MISSION).action.refine_gear.item_ids, [FIRST, SECOND])
        legacy = {key: value for key, value in RULE.items() if key != "item_ids"} | {"item_id": FIRST}
        self.assertEqual(Refinement.model_validate(legacy).item_id, FIRST)
        self.assertIsNotNone(parse_bag(BAG | {"refinement": legacy}).refinement)
        for selection in ([], [FIRST, FIRST], [0], [MATERIAL], [FIRST, 999999]):
            with self.subTest(items=selection), self.assertRaises(ValueError):
                parse_bag(BAG | {"refinement": RULE | {"item_ids": selection}})

        for selection in ([], [FIRST, FIRST], [0], [True]):
            with self.subTest(objective=selection), self.assertRaises(ValueError):
                parse_missions(MISSION | {"action": {"refine_gear": {"item_ids": selection, "level": 1}}})
        for target in (TARGET | {"level": 2}, {"item_ids": [MATERIAL], "level": 1}):
            with (
                self.subTest(target=target),
                self.assertRaises(ValueError),
                self.start(mission=MISSION | {"action": {"refine_gear": target}}),
            ):
                self.fail("An unsatisfiable mission was accepted")
