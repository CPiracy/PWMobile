"""Exercise an authored training ride with native local TCP actions."""

import struct
from contextlib import closing
from functools import partial

import test_global_game as fixture
from loopback_client import position
from protocol.fixture_fields import integer

from pwm.game import global_jump
from pwm.game.global_game import GlobalGameServer, Scene, SceneNpc
from pwm.game.global_inventory import USE_ITEM, BagItem, BagProfile, load_bag
from pwm.game.global_missions import (
    ACCEPTED,
    MISSION_ACCEPT,
    MISSION_COMMIT,
    MISSION_STATE_REQUEST,
    TURNED_IN,
    mission_stage,
)
from pwm.game.global_mount_skins import (
    MOUNT_DATA,
    MOUNT_MARK,
    MOUNT_MOUNT,
    MOUNT_UNMOUNT,
    MountSkin,
    collect_mount_skin,
    load_mount_skins,
)
from pwm.game.global_shop import MAX_BALANCE, SILVER_COIN, save_wallet_balance, wallet_balance
from pwm.game.navigation import PoleGrid

SCENE = 730201
PARENT = 8184
RIDING = 8185
ALTERNATIVE = 8186
ITEM = 730202
FASHION = 730203
MOUNT = 730204
CONTACT = 730205
POINT = [0.25, 6, 0.25]
NPC = {"data_id": CONTACT, "position": POINT, "radius": 1}
BAG = BagProfile(
    4,
    {ITEM: BagItem(1, True, mount_skin=MountSkin(FASHION, 0, 7, 50, auto_mount_id=MOUNT))},
    mount_skins_enabled=True,
    mount_ids_by_fashion={FASHION: MOUNT},
)
QUEST = [
    {
        "scene_class": SCENE,
        "mission_id": PARENT,
        "npc": NPC,
        "prerequisite_id": None,
        "auto_accept_next": RIDING,
        "turn_in_npc": {"position": POINT, "radius": 1},
        "action": {"position": POINT, "radius": 1, "requires_interaction": True},
        "turn_in_on_interaction": True,
    },
    {
        "scene_class": SCENE,
        "mission_id": RIDING,
        "npc": None,
        "prerequisite_id": PARENT,
        "action": {"mount_ride": {"item_id": ITEM, "mount_id": MOUNT}},
        "silver": 11,
    },
    {
        "scene_class": SCENE,
        "mission_id": ALTERNATIVE,
        "npc": NPC,
        "prerequisite_id": PARENT,
        "action": {"complete_on_accept": True},
        "silver": 3,
    },
]
STATS = {"1:0": {"max_hp": 20, "max_mp": 10, "strength": 1, "dexterity": 1, "vitality": 1, "magic": 1}}


class TrainingRideTest(fixture.unittest.TestCase):
    setUp = fixture.GlobalGameTest.setUp
    serve = fixture.GlobalGameTest.serve
    connect = fixture.GlobalGameTest.connect
    ticket = fixture.GlobalGameTest.ticket
    take = fixture.GlobalGameTest.take
    take_body = fixture.GlobalGameTest.take_body

    def flush_commands(self, client):
        """Read all application packets queued before a heartbeat.

        Args:
            client: Connected synthetic role.

        Returns:
            Received application packets.
        """
        client.send(1)
        packets = []
        while (packet := client.receive()) != (2, b""):
            self.assertIsNotNone(packet)
            if packet == (1, b""):
                client.send(2)
            else:
                packets.append(packet)
        return packets

    def select(self, client, role):
        """Enter and acknowledge an existing synthetic role over TCP.

        Args:
            client: Loopback client authenticated for the role.
            role: Stored character ID.
        """
        self.take(client, 10003)
        client.send(11271, integer(1, role))
        self.assertEqual(self.take(client, 12354), {1: 0, 2: role})
        self.take(client, 12035)
        self.take(client, 10954)
        self.take(client, 12507)
        client.send(10276, integer(1, 1))
        self.flush_commands(client)

    def state(self, game, role):
        """Inspect the role's committed mission, mount and balance data.

        Args:
            game: Open local game server.
            role: Stored character ID.

        Returns:
            Stages, matching bag stacks, owned skins and silver balance.
        """
        with closing(game.world.connect()) as database:
            return (
                [mission_stage(database, role, key) for key in (PARENT, RIDING, ALTERNATIVE)],
                [stack for stack in load_bag(database, role).values() if stack.item_id == ITEM],
                load_mount_skins(database, role),
                wallet_balance(database, role, SILVER_COIN, game.wallet_defaults[SILVER_COIN]),
            )

    def test_training_ride_rejects_early_completion_and_rewards_once(self):
        """Grant the role one token at the contact and credit one verified mount transition."""
        scene = Scene(
            SCENE, tuple(POINT), npcs=(SceneNpc(CONTACT + 1, CONTACT, tuple(POINT), 1, 0),), mount_min_level=1
        )
        with self.serve(scene, quest=QUEST, bag=BAG, starting_stats=STATS) as (web, game):
            role = game.create_role("local", "TrainingCedar", {2: 0, 3: 1}, ())["id"]
            other = game.create_role("second", "TrainingBirch", {2: 0, 3: 1}, ())["id"]
            initial = self.state(game, role)
            self.assertEqual(initial[:3], ([None, None, None], [], []))
            with self.connect(game, self.ticket(web, fixture.TEST_KEY)[1]) as client:
                self.select(client, role)
                client.send(MOUNT_MOUNT, integer(1, MOUNT))
                client.send(MISSION_COMMIT, integer(1, RIDING))
                self.flush_commands(client)
                self.assertEqual(self.state(game, role), initial)
                client.send(MISSION_ACCEPT, integer(1, PARENT))
                client.send(MISSION_STATE_REQUEST, integer(1, PARENT) + integer(2, 0) + integer(3, 2))
                self.flush_commands(client)
                stages, stacks, skins, balance = self.state(game, role)
                self.assertEqual(stages, [TURNED_IN, ACCEPTED, None])
                self.assertEqual([stack.quantity for stack in stacks], [1])
                self.assertEqual(skins, [])
                self.assertEqual(balance, initial[3])
                client.send(MOUNT_MOUNT, integer(1, MOUNT))
                self.flush_commands(client)
                self.assertEqual(self.state(game, role)[0], stages)
                client.send(USE_ITEM, integer(1, 0) + integer(2, stacks[0].guid) + integer(3, 1))
                client.send(MOUNT_MARK, integer(1, MOUNT))
                self.flush_commands(client)
                self.assertEqual(self.state(game, role)[1], [])
                self.assertFalse(self.state(game, role)[2][0].riding)
                self.assertEqual(self.state(game, other)[:3], ([None, None, None], [], []))

        with self.serve(scene, quest=QUEST, bag=BAG, starting_stats=STATS) as (web, game):
            with self.connect(game, self.ticket(web, fixture.TEST_KEY)[1]) as client:
                self.select(client, role)
                client.send(MOUNT_MOUNT, integer(1, MOUNT + 1))
                self.flush_commands(client)
                self.assertEqual(self.state(game, role)[0], stages)
                client.send(MOUNT_MOUNT, integer(1, MOUNT))
                self.flush_commands(client)
                self.assertEqual(self.state(game, role)[0], [TURNED_IN, TURNED_IN, None])
                self.assertTrue(self.state(game, role)[2][0].riding)
                self.assertEqual(self.state(game, role)[3], initial[3] + 11)
                client.send(MOUNT_MOUNT, integer(1, MOUNT))
                client.send(MOUNT_UNMOUNT, integer(1, MOUNT))
                client.send(MOUNT_MOUNT, integer(1, MOUNT))
                client.send(MISSION_STATE_REQUEST, integer(1, PARENT) + integer(2, 0) + integer(3, 2))
                self.flush_commands(client)
                self.assertEqual(self.state(game, role)[3], initial[3] + 11)
                client.send(MISSION_ACCEPT, integer(1, ALTERNATIVE))
                client.send(MISSION_COMMIT, integer(1, ALTERNATIVE))
                self.flush_commands(client)
                self.assertEqual(self.state(game, role)[0], [TURNED_IN, TURNED_IN, TURNED_IN])
                self.assertEqual(self.state(game, role)[3], initial[3] + 14)
                self.assertEqual(self.state(game, role)[1], [])
                self.assertEqual(self.state(game, other)[:3], ([None, None, None], [], []))

    def test_training_ride_and_scoped_jump_exclude_each_other(self):
        """Keep both actions available in the same scene without overlapping their states."""
        upper = struct.pack("<IBBHH", 0, 1, 0, 600, 550)
        lower = struct.pack("<IBBHH", 0, 1, 0, 250, 200)
        hole = struct.pack("<IBB", 0, 0, 0)
        ground = PoleGrid(struct.pack("<4sI4fii", b"POLE", 2, 0.5, 3.0, 0.5, 0.0, 6, 1) + upper + hole * 3 + lower * 2)
        scene = Scene(
            SCENE,
            tuple(POINT),
            ground=ground,
            npcs=(SceneNpc(CONTACT + 1, CONTACT, tuple(POINT), 1, 0),),
            require_ground_contact=True,
            practice_jump=True,
            mount_min_level=1,
            jump_landing={
                "mission_id": PARENT,
                "departure": POINT,
                "departure_radius": 0.1,
                "landing": [2.25, 2.5, 0.25],
                "landing_radius": 0.1,
            },
        )
        with self.serve(
            scene,
            quest=QUEST,
            bag=BAG,
            starting_stats=STATS,
            game_factory=partial(GlobalGameServer, scene_players=True),
        ) as (web, game):
            role = game.create_role("local", "TrainingJump", {2: 0, 3: 1}, ())["id"]
            self.assertTrue(game.change_mission("local", role, game.missions[PARENT], commit=False))
            self.assertIsNotNone(
                game.change_mission("local", role, game.missions[PARENT], commit=True, from_interaction=True)
            )
            token = self.state(game, role)[1][0].guid
            with self.connect(game, self.ticket(web, fixture.TEST_KEY)[1]) as client:
                self.select(client, role)
                client.send(USE_ITEM, integer(1, 0) + integer(2, token) + integer(3, 1))
                client.send(MOUNT_MARK, integer(1, MOUNT))
                client.send(MOUNT_MOUNT, integer(1, MOUNT))
                self.flush_commands(client)
                self.assertTrue(self.state(game, role)[2][0].riding)
                jump = (
                    integer(1, 1)
                    + position(POINT, 2)
                    + position((27.0,), 5)
                    + integer(6, 1)
                    + position((0.25, 0, 0, 0.125), 7)
                )
                client.send(global_jump.REPORT, jump)
                self.assertNotIn(global_jump.NOTIFY, [opcode for opcode, _ in self.flush_commands(client)])
                self.assertTrue(self.state(game, role)[2][0].riding)
                client.send(MOUNT_UNMOUNT, integer(1, MOUNT))
                self.flush_commands(client)
                client.send(global_jump.REPORT, jump)
                self.assertIn(global_jump.NOTIFY, [opcode for opcode, _ in self.flush_commands(client)])
                client.send(MOUNT_MOUNT, integer(1, MOUNT))
                self.assertNotIn(MOUNT_DATA, [opcode for opcode, _ in self.flush_commands(client)])
                self.assertFalse(self.state(game, role)[2][0].riding)
                client.send(13032, position(POINT))
                self.flush_commands(client)
                client.send(MOUNT_MOUNT, integer(1, MOUNT))
                self.assertIn(MOUNT_DATA, [opcode for opcode, _ in self.flush_commands(client)])
                self.assertTrue(self.state(game, role)[2][0].riding)

    def test_existing_permanent_mount_and_failed_reward_never_create_duplicates(self):
        """Keep an owned mount intact and roll back a ride whose reward cannot be paid."""
        scene = Scene(
            SCENE, tuple(POINT), npcs=(SceneNpc(CONTACT + 1, CONTACT, tuple(POINT), 1, 0),), mount_min_level=1
        )
        with self.serve(scene, quest=QUEST, bag=BAG, starting_stats=STATS) as (web, game):
            role = game.create_role("local", "TrainingBirch", {2: 0, 3: 1}, ())["id"]
            self.assertTrue(game.change_mission("local", role, game.missions[PARENT], commit=False))
            with web.transaction(write=True) as database:
                self.assertTrue(collect_mount_skin(database, role, BAG.items[ITEM].mount_skin))
                save_wallet_balance(database, role, SILVER_COIN, MAX_BALANCE)
            with self.connect(game, self.ticket(web, fixture.TEST_KEY)[1]) as client:
                self.select(client, role)
                client.send(MISSION_STATE_REQUEST, integer(1, PARENT) + integer(2, 0) + integer(3, 2))
                self.flush_commands(client)
                initial = self.state(game, role)
                self.assertEqual(initial[0], [TURNED_IN, ACCEPTED, None])
                self.assertEqual(initial[1], [])
                self.assertEqual(len(initial[2]), 1)
                self.assertEqual(initial[2][0], BAG.items[ITEM].mount_skin)
                client.send(MOUNT_MOUNT, integer(1, MOUNT))
                self.flush_commands(client)
                self.assertEqual(self.state(game, role), initial)
                with web.transaction(write=True) as database:
                    save_wallet_balance(database, role, SILVER_COIN, 5)
                client.send(MOUNT_MOUNT, integer(1, MOUNT))
                self.flush_commands(client)
                self.assertEqual(self.state(game, role)[0], [TURNED_IN, TURNED_IN, None])
                self.assertEqual(self.state(game, role)[1], [])
                self.assertTrue(self.state(game, role)[2][0].riding)
                self.assertEqual(self.state(game, role)[3], 16)

    def test_training_ride_requires_a_mount_enabled_scene_and_valid_token(self):
        """Reject unavailable training ride definitions at server startup."""
        scene = Scene(SCENE, tuple(POINT))
        with self.assertRaisesRegex(ValueError, "mount-enabled scene"):
            with self.serve(scene, quest=QUEST, bag=BAG, starting_stats=STATS):
                self.fail("Training ride entered a scene without mount permission")
        allowed = Scene(SCENE, tuple(POINT), mount_min_level=1)
        with self.assertRaisesRegex(ValueError, "permanent mount token"):
            with self.serve(allowed, quest=QUEST, starting_stats=STATS):
                self.fail("Training ride started without its configured token")

    def test_follow_up_ride_needs_a_later_mount_transition(self):
        """Keep a newly accepted ride active until the role remounts."""
        scene = Scene(
            SCENE, tuple(POINT), npcs=(SceneNpc(CONTACT + 1, CONTACT, tuple(POINT), 1, 0),), mount_min_level=1
        )
        quests = [
            QUEST[0],
            QUEST[1] | {"auto_accept_next": ALTERNATIVE},
            QUEST[1] | {"mission_id": ALTERNATIVE, "prerequisite_id": RIDING, "silver": 3},
        ]
        with self.serve(scene, quest=quests, bag=BAG, starting_stats=STATS) as (web, game):
            role = game.create_role("local", "TrainingChain", {2: 0, 3: 1}, ())["id"]
            with web.transaction(write=True) as database:
                self.assertTrue(collect_mount_skin(database, role, BAG.items[ITEM].mount_skin))
            self.assertTrue(game.change_mission("local", role, game.missions[PARENT], commit=False))
            self.assertIsNotNone(
                game.change_mission("local", role, game.missions[PARENT], commit=True, from_interaction=True)
            )
            self.assertTrue(game.change_mount("local", role, scene, MOUNT, riding=True).riding)
            self.assertEqual(self.state(game, role)[0], [TURNED_IN, TURNED_IN, ACCEPTED])
            self.assertIsNone(game.change_mount("local", role, scene, MOUNT, riding=True))
            self.assertEqual(self.state(game, role)[0], [TURNED_IN, TURNED_IN, ACCEPTED])
            self.assertFalse(game.change_mount("local", role, scene, MOUNT, riding=False).riding)
            self.assertTrue(game.change_mount("local", role, scene, MOUNT, riding=True).riding)
            self.assertEqual(self.state(game, role)[0], [TURNED_IN, TURNED_IN, TURNED_IN])
            self.assertEqual(self.state(game, role)[1], [])
