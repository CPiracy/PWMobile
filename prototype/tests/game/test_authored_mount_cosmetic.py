"""Verify timed appearances in a standalone authored profile."""

import sqlite3
import unittest
from contextlib import closing, contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Lock, RLock
from time import monotonic
from types import SimpleNamespace
from unittest.mock import Mock, call, patch

from protocol.fixture_fields import integer, scalar_fields

from pwm.api.local_world import LocalWorldServer
from pwm.game.global_game import GameHandler, GlobalGameServer, Scene
from pwm.game.global_inventory import UPDATE_ITEM, parse_bag
from pwm.game.global_mount_skins import (
    FASHION_ADD,
    FASHION_SYNC,
    MOUNT_COLLECTED_FLAG,
    MOUNT_DATA,
    NO_MOUNT,
    MountSkin,
    collect_mount_skin,
    mount_collected,
    mount_data,
)

ITEM_ID = 700101
FASHION_ID = 710101
DURATION = 37
BAG = {
    "slots": 2,
    "items": {
        str(ITEM_ID): {
            "max_stack": 2,
            "bound": True,
            "mount_skin": {"fashion_id": FASHION_ID, "color_id": 12, "duration_seconds": DURATION},
        }
    },
}


class AuthoredMountCosmeticTest(unittest.TestCase):
    def setUp(self):
        """Create a fresh SQLite path and a controllable world clock."""
        self.database = Path(self.enterContext(TemporaryDirectory())) / "world.sqlite3"
        self.clock = Mock(return_value=2000)

    @contextmanager
    def game(self):
        """Open an authored world on loopback with an empty synthetic scene.

        Yields:
            Game service connected to the test's persistent database.
        """
        with LocalWorldServer(
            self.database, port=0, accounts={"local": "synthetic-local-cosmetic-fixture-key"}
        ) as world:
            world.clock = self.clock
            stats = {"4:0": {"max_hp": 20, "max_mp": 10, "strength": 1, "dexterity": 1, "vitality": 1, "magic": 1}}
            with GlobalGameServer(
                world,
                0,
                Scene(731, (1.0, 2.0, 3.0), mount_min_level=1),
                send_mask=b"local-test",
                bag=BAG,
                starting_stats=stats,
            ) as game:
                yield game

    def handler(self, game, role_id):
        """Attach the ordinary game handler to a role and record outgoing messages.

        Args:
            game: Open local game service.
            role_id: Current role on the local account.

        Returns:
            A handler using real wardrobe and inventory methods.
        """
        handler = object.__new__(GameHandler)
        handler.server = game
        handler.role_id = role_id
        handler.request = object()
        handler.token = "cosmetic-test-session"
        handler.account = SimpleNamespace(
            id="local", lock=RLock(), game_socket=handler.request, token=handler.token, deadline=monotonic() + 60
        )
        handler.scene_acknowledged = True
        handler.scene = game.scene
        handler.scene_player = None
        handler.supreme_calendar_config = None
        handler.mission_list_sent = False
        handler.next_mission_deadline = None
        handler.story_deadline = None
        handler.next_practice_counter_buff_deadline = None
        handler.copy_mount = None
        handler.selected_mount_skin = None
        handler.bag_slots = {}
        handler.scene_update_thread = None
        handler.send_lock = Lock()
        handler.mail_expirations = {}
        handler.write_wire_frame = Mock()
        handler.sync_mount_wardrobe(int(game.world.clock()))
        return handler

    def use_request(self, game, role_id, quantity):
        """Grant a synthetic token and construct its ordinary backpack request.

        Args:
            game: Open local game service.
            role_id: Character receiving the token.
            quantity: Number of tokens granted to the stack.

        Returns:
            Encoded use request and stack identifier.
        """
        self.assertTrue(game.grant_item("local", role_id, ITEM_ID, quantity))
        with closing(game.world.connect()) as database:
            guid = database.execute("SELECT guid FROM global_bag WHERE character_id = ?", (role_id,)).fetchone()[0]
        return integer(1, 0) + integer(2, guid) + integer(3, 1), guid

    def test_timed_cosmetic_lifecycle(self):
        """Spend one token and restore the original deadline until its boundary."""
        expires = self.clock.return_value + DURATION
        with self.game() as game:
            role = game.create_role("local", "LinenComet", {2: 0, 3: 4}, ())["id"]
            handler = self.handler(game, role)
            use, guid = self.use_request(game, role, 2)
            handler.write_wire_frame.reset_mock()
            handler.use_bag_item(use)
            self.assertEqual(
                [args[0] for args, _ in handler.write_wire_frame.call_args_list], [UPDATE_ITEM, FASHION_ADD]
            )
            appearance = dict(scalar_fields(handler.write_wire_frame.call_args.args[1]))[1]
            self.assertEqual(list(scalar_fields(appearance)), [(1, FASHION_ID), (2, expires), (3, 1), (4, 100000012)])
            handler.write_wire_frame.reset_mock()
            handler.use_bag_item(use)
            handler.write_wire_frame.assert_not_called()
            with closing(game.world.connect()) as database:
                self.assertEqual(
                    database.execute("SELECT quantity FROM global_bag WHERE guid = ?", (guid,)).fetchone()[0], 1
                )

        with self.game() as game:
            self.clock.return_value = expires - 1
            handler = self.handler(game, role)
            message, payload = handler.write_wire_frame.call_args.args
            self.assertEqual(message, FASHION_SYNC)
            self.assertEqual(dict(scalar_fields(payload))[1], appearance)
            self.clock.return_value = expires
            handler.write_wire_frame.reset_mock()
            handler.periodic_update()
            message, payload = handler.write_wire_frame.call_args_list[0].args
            self.assertEqual(message, FASHION_SYNC)
            self.assertNotIn(1, dict(scalar_fields(payload)))
            self.assertNotIn(1, dict(scalar_fields(self.handler(game, role).write_wire_frame.call_args.args[1])))
            handler.use_bag_item(use)
            new_appearance = dict(scalar_fields(handler.write_wire_frame.call_args.args[1]))[1]
            self.assertEqual(dict(scalar_fields(new_appearance))[2], expires + DURATION)
            with closing(game.world.connect()) as database:
                self.assertIsNone(database.execute("SELECT 1 FROM global_bag WHERE guid = ?", (guid,)).fetchone())

    def test_timed_mount_equipped_until_deadline(self):
        """Keep the deadline after riding and restore on foot when it expires."""
        mount = 73102
        expires = self.clock.return_value + DURATION
        self.enterContext(patch.dict(BAG["items"][str(ITEM_ID)]["mount_skin"], mount_id=mount))
        with self.game() as game:
            role = game.create_role("local", "LinenCloud", {2: 0, 3: 4}, ())["id"]
            handler = self.handler(game, role)
            use, _ = self.use_request(game, role, 1)
            handler.use_bag_item(use)
            self.assertIsNone(game.change_mount("local", role, game.scene, mount, riding=True))
            self.assertEqual(game.mark_mount("local", role, mount).expires_at, expires)
            riding = game.change_mount("local", role, game.scene, mount, riding=True)
            self.assertTrue(riding.riding)
            self.assertEqual(riding.expires_at, expires)

        with self.game() as game, closing(game.world.connect()) as database:
            self.clock.return_value = expires - 1
            handler = self.handler(game, role)
            owner = game.role("local", role)
            handler.selected_mount_skin = game.restore_mount(database, owner, game.scene)
            self.assertEqual(handler.selected_mount_skin, riding)
            handler.scene_player = SimpleNamespace(room=22)
            handler.practice_result_player = handler.scene_player
            peer = Mock(scene_player=SimpleNamespace(room=22))
            stranger = Mock(scene_player=SimpleNamespace(room=23))
            game.connections.update((peer, stranger))
            handler.write_wire_frame.reset_mock()
            self.clock.return_value = expires
            handler.periodic_update()
            game.connections.clear()
            peer.write_reply.assert_called_once_with(
                MOUNT_DATA, mount_data(role), expected_player=peer.scene_player, visible_player=handler.scene_player
            )
            stranger.write_reply.assert_not_called()
            self.assertIsNone(handler.selected_mount_skin)
            handler.write_wire_frame.assert_any_call(MOUNT_DATA, mount_data(role))
            handler.write_wire_frame.assert_any_call(MOUNT_COLLECTED_FLAG, mount_collected(NO_MOUNT))
            self.assertIsNone(game.restore_mount(database, owner, game.scene))
            self.assertIsNone(game.mark_mount("local", role, mount))

    def test_mount_profile_rejects_bad_or_ambiguous_selection(self):
        item = BAG["items"][str(ITEM_ID)]
        for mount in (True, 0, 2**31, 12):
            with self.subTest(mount=mount):
                items = {
                    str(ITEM_ID): item | {"mount_skin": item["mount_skin"] | {"mount_id": 11}},
                    str(ITEM_ID + 1): item | {"mount_skin": item["mount_skin"] | {"mount_id": mount}},
                }
                with self.assertRaisesRegex(ValueError, "mount ID"):
                    parse_bag(BAG | {"items": items})

    def test_timed_cosmetic_rollback(self):
        """Keep the original backpack and wardrobe when the stack debit fails."""
        with self.game() as game:
            role = game.create_role("local", "LinenSparrow", {2: 0, 3: 4}, ())["id"]
            handler = self.handler(game, role)
            use, guid = self.use_request(game, role, 1)
            with closing(game.world.connect()) as database, database:
                database.execute(f"""
                    CREATE TRIGGER reject_cosmetic_debit BEFORE DELETE ON global_bag WHEN OLD.guid = {guid}
                    BEGIN SELECT RAISE(FAIL, 'test backpack debit failure'); END
                """)
            handler.write_wire_frame.reset_mock()
            with self.assertRaisesRegex(sqlite3.IntegrityError, "test backpack debit failure"):
                handler.use_bag_item(use)
            handler.write_wire_frame.assert_not_called()
            with closing(game.world.connect()) as database:
                self.assertEqual(database.execute("SELECT COUNT(*) FROM global_mount_skins").fetchone()[0], 0)
                self.assertEqual(
                    database.execute("SELECT quantity FROM global_bag WHERE guid = ?", (guid,)).fetchone()[0], 1
                )

    def test_timed_cosmetic_with_session_appearance(self):
        """Retain a session appearance with the same ID through ownership expiry."""
        with self.game() as game:
            role = game.create_role("local", "LinenFinch", {2: 0, 3: 4}, ())["id"]
            handler = self.handler(game, role)
            session_appearance = MountSkin(FASHION_ID, 0, 3, 1).packet(deadline=self.clock.return_value + DURATION * 2)
            handler.copy_mount = SimpleNamespace(fashion_id=FASHION_ID), session_appearance
            use, _ = self.use_request(game, role, 1)
            handler.write_wire_frame.reset_mock()
            handler.use_bag_item(use)
            self.assertEqual([args[0] for args, _ in handler.write_wire_frame.call_args_list], [UPDATE_ITEM])
            handler.sync_mount_wardrobe(int(game.world.clock()))
            self.assertEqual(
                [value for field, value in scalar_fields(handler.write_wire_frame.call_args.args[1]) if field == 1],
                [session_appearance],
            )
            self.clock.return_value += DURATION
            handler.periodic_update()
            self.assertEqual(
                dict(scalar_fields(handler.write_wire_frame.call_args_list[-2].args[1]))[1], session_appearance
            )
            self.assertEqual(handler.sync_mount_wardrobe(int(game.world.clock())), [])

    def test_legacy_wardrobe_keeps_permanent_ownership(self):
        """Migrate a wardrobe row created before the expiration column existed."""
        permanent = MountSkin(FASHION_ID + 1, 0, 19, 1)
        with self.game() as game:
            role = game.create_role("local", "LinenHeron", {2: 0, 3: 4}, ())["id"]
            with closing(game.world.connect()) as database, database:
                self.assertTrue(collect_mount_skin(database, role, permanent))
                for column in ("expires_at", "riding", "auto_mount_id", "charm_value"):
                    database.execute(f"ALTER TABLE global_mount_skins DROP COLUMN {column}")

        with self.game() as game:
            handler = self.handler(game, role)
            message, payload = handler.write_wire_frame.call_args.args
            self.assertEqual(message, FASHION_SYNC)
            self.assertEqual(dict(scalar_fields(payload))[1], permanent.packet())
            handler.write_wire_frame.reset_mock()
            self.clock.return_value += DURATION * 2
            handler.periodic_update()
            self.assertNotIn(call(FASHION_SYNC, payload), handler.write_wire_frame.call_args_list)
