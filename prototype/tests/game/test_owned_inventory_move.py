"""Verify whole-stack moves through the authored owned-inventory API."""

import unittest
from contextlib import closing, contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from unittest.mock import Mock, patch

from test_local_world import request

from pwm.api.local_world import LocalWorldServer
from pwm.game.global_game import GlobalGameServer, Scene
from pwm.game.global_inventory import Stack

ACCOUNTS = {
    "local": "local-synthetic-inventory-fixture-key",
    "other": "foreign-synthetic-inventory-fixture-key",
}
BAG = {"slots": 4, "items": {"78031": {"max_stack": 10, "bound": True}, "78032": {"max_stack": 10, "bound": False}}}


class OwnedInventoryMoveTest(unittest.TestCase):
    def setUp(self):
        """Allocate a fresh world database for each HTTP scenario."""
        self.database = Path(self.enterContext(TemporaryDirectory())) / "inventory.sqlite3"

    @contextmanager
    def serve(self):
        """Run the HTTP endpoint with the local backpack service.

        Yields:
            The HTTP world and its inventory service.
        """
        with LocalWorldServer(self.database, port=0, accounts=ACCOUNTS) as world:
            with GlobalGameServer(world, 0, Scene(731, (1.0, 2.0, 3.0)), send_mask=b"local-test", bag=BAG) as game:
                world.game = game
                worker = Thread(target=world.serve_forever)
                worker.start()
                try:
                    yield world, game
                finally:
                    world.shutdown()
                    worker.join()

    def owner(self, world, account="local"):
        """Open an authenticated HTTP session for a test account.

        Args:
            world: Running local HTTP service.
            account: Configured test account key.

        Returns:
            The issued bearer token.
        """
        status, response = request(world.server_port, "POST", "/session", ACCOUNTS[account])
        self.assertEqual(status, 201, response)
        return response["token"]

    def inventory(self, world, token, role, body=None):
        """Read or mutate the ordinary backpack selected by the inventory path.

        Args:
            world: Running local HTTP service.
            token: Bearer token authenticating the caller.
            role: Character selected in the request path.
            body: Mutation command, or None for a read-only snapshot.

        Returns:
            HTTP status and JSON response.
        """
        method = "GET" if body is None else "POST"
        return request(world.server_port, method, f"/characters/{role}/inventory", token, body)

    def test_move_retains_the_stack_notifies_only_its_active_role_and_replays_after_restart(self):
        """Move a bound stack between explicit slots without changing its identity."""
        with self.serve() as (world, game):
            owner, foreign = self.owner(world), self.owner(world, "other")
            role = game.create_role("local", "Woven Satchel", {2: 0, 3: 1}, ())["id"]
            sibling = game.create_role("local", "Spare Satchel", {2: 0, 3: 1}, ())["id"]
            outsider = game.create_role("other", "Other Satchel", {2: 0, 3: 1}, ())["id"]
            self.assertTrue(game.grant_item("local", role, 78031, 5))
            self.assertTrue(game.grant_item("local", role, 78032, 1))
            self.assertTrue(game.grant_item("local", sibling, 78032, 2))
            self.assertTrue(game.grant_item("other", outsider, 78031, 2))
            _, before = self.inventory(world, owner, role)
            stack, neighbour = before["items"]
            _, outsider_bag = self.inventory(world, foreign, outsider)
            _, sibling_bag = self.inventory(world, owner, sibling)
            command = {"action": "move", "request_id": "move-whole", "guid": stack["guid"], "destination_slot": 3}
            after = before | {"items": [neighbour, stack | {"slot": 3}]}
            self.assertEqual(self.inventory(world, foreign, role, command)[0], 404)
            for other_bag in (outsider_bag, sibling_bag):
                other_guid = other_bag["items"][0]["guid"]
                self.assertEqual(
                    self.inventory(world, owner, role, command | {"guid": other_guid}),
                    (409, {"error": "inventory_move_unavailable"}),
                )
            self.assertEqual(self.inventory(world, owner, role), (200, before))

            account = world.account_for_session("local")
            connection = object()
            peer = Mock(account=account, request=connection, role_id=sibling, scene_acknowledged=True, token=owner)
            with account.lock, game.connections_lock:
                account.game_socket = connection
                game.connections.add(peer)
            try:
                self.assertEqual(self.inventory(world, owner, role, command), (200, after))
                peer.publish_bag_slots.assert_not_called()
                with account.lock:
                    peer.role_id = role
                next_move = command | {"request_id": "move-again", "destination_slot": 2}
                current = before | {"items": [neighbour, stack | {"slot": 2}]}
                self.assertEqual(self.inventory(world, owner, role, next_move), (200, current))
                peer.publish_bag_slots.assert_called_once_with({3: None, 2: Stack(78031, stack["guid"], True, 5)})
                self.assertEqual(self.inventory(world, owner, role, command), (200, after))
                self.assertEqual(peer.publish_bag_slots.call_count, 1)
            finally:
                with account.lock, game.connections_lock:
                    game.connections.remove(peer)
                    account.game_socket = None
            self.assertEqual(self.inventory(world, foreign, outsider), (200, outsider_bag))
            self.assertEqual(self.inventory(world, owner, sibling), (200, sibling_bag))

        with self.serve() as (world, _):
            owner = self.owner(world)
            self.assertEqual(self.inventory(world, owner, role, command), (200, after))
            self.assertEqual(
                self.inventory(world, owner, role, command | {"destination_slot": 2}),
                (409, {"error": "request_id_reused"}),
            )
            split = command | {"action": "split", "quantity": 1}
            self.assertEqual(self.inventory(world, owner, role, split), (409, {"error": "request_id_reused"}))
            self.assertEqual(self.inventory(world, owner, role), (200, current))

    def test_refused_or_skipped_moves_leave_the_backpack_intact(self):
        """Keep both stacks intact after invalid slots and SQLite write failures."""
        with self.serve() as (world, game):
            owner = self.owner(world)
            role = game.create_role("local", "Square Satchel", {2: 0, 3: 1}, ())["id"]
            self.assertTrue(game.grant_item("local", role, 78031, 3))
            self.assertTrue(game.grant_item("local", role, 78032, 2))
            _, before = self.inventory(world, owner, role)
            stack, neighbour = before["items"]
            command = {"action": "move", "request_id": "retry-move", "guid": stack["guid"], "destination_slot": 2}
            for slot, code, error in (
                (-1, 400, "invalid_inventory_move"),
                (0, 409, "inventory_move_unavailable"),
                (1, 409, "inventory_move_unavailable"),
                (4, 409, "inventory_move_unavailable"),
            ):
                with self.subTest(slot=slot):
                    self.assertEqual(
                        self.inventory(world, owner, role, command | {"destination_slot": slot}),
                        (code, {"error": error}),
                    )
                    self.assertEqual(self.inventory(world, owner, role), (200, before))

            for write in (
                "UPDATE OF slot ON global_bag WHEN NEW.slot = 2",
                "INSERT ON global_bag_split_receipts WHEN NEW.request_id = 'retry-move'",
            ):
                with self.subTest(write=write), closing(world.connect()) as database, database:
                    database.execute(f"CREATE TRIGGER skip_move BEFORE {write} BEGIN SELECT RAISE(IGNORE); END")
                    try:
                        self.assertEqual(
                            self.inventory(world, owner, role, command), (503, {"error": "storage_unavailable"})
                        )
                        self.assertEqual(self.inventory(world, owner, role), (200, before))
                    finally:
                        database.execute("DROP TRIGGER skip_move")

            after = before | {"items": [neighbour, stack | {"slot": 2}]}
            self.assertEqual(self.inventory(world, owner, role, command), (200, after))

    def test_merge_and_sort_preserve_stack_identity_and_replay_after_restart(self):
        """Restore a split and reorder whole stacks through the owned HTTP inventory."""
        with self.serve() as (world, game):
            owner, foreign = self.owner(world), self.owner(world, "other")
            role = game.create_role("local", "Training Satchel", {2: 0, 3: 1}, ())["id"]
            self.assertTrue(game.grant_item("local", role, 78032, 3))
            self.assertTrue(game.grant_item("local", role, 78031, 5))
            _, before = self.inventory(world, owner, role)
            neighbour, recipient = before["items"]
            split = {
                "action": "split",
                "request_id": "separate-for-merge",
                "guid": recipient["guid"],
                "quantity": 2,
                "destination_slot": 3,
            }
            status, separated = self.inventory(world, owner, role, split)
            self.assertEqual(status, 200, separated)
            donor = separated["items"][-1]
            self.assertNotEqual(donor["guid"], recipient["guid"])

            merge = {
                "action": "merge",
                "request_id": "merge-split",
                "guid": donor["guid"],
                "destination_guid": recipient["guid"],
            }
            sort = {"action": "sort", "request_id": "sort-pack"}
            self.assertEqual(self.inventory(world, foreign, role, merge), (404, {"error": "character_not_found"}))
            self.assertEqual(self.inventory(world, foreign, role, sort), (404, {"error": "character_not_found"}))
            for guid in (donor["guid"], neighbour["guid"]):
                self.assertEqual(
                    self.inventory(world, owner, role, merge | {"destination_guid": guid}),
                    (409, {"error": "inventory_merge_unavailable"}),
                )
            self.assertEqual(self.inventory(world, owner, role), (200, separated))
            self.assertEqual(self.inventory(world, owner, role, merge), (200, before))
            self.assertEqual(self.inventory(world, owner, role, split), (200, separated))
            self.assertEqual(self.inventory(world, owner, role), (200, before))

            with closing(world.connect()) as database, database:
                database.execute("""
                    CREATE TRIGGER skip_sort_receipt BEFORE INSERT ON global_bag_split_receipts
                    WHEN NEW.request_id = 'sort-pack' BEGIN SELECT RAISE(IGNORE); END
                """)
            self.assertEqual(self.inventory(world, owner, role, sort), (503, {"error": "storage_unavailable"}))
            self.assertEqual(self.inventory(world, owner, role), (200, before))
            with closing(world.connect()) as database, database:
                database.execute("DROP TRIGGER skip_sort_receipt")
            sorted_pack = before | {"items": [recipient | {"slot": 0}, neighbour | {"slot": 1}]}
            self.assertEqual(self.inventory(world, owner, role, sort), (200, sorted_pack))
            self.assertEqual(
                self.inventory(world, owner, role, sort | {"request_id": merge["request_id"]}),
                (409, {"error": "request_id_reused"}),
            )

        with self.serve() as (world, _):
            owner = self.owner(world)
            self.assertEqual(self.inventory(world, owner, role, merge), (200, before))
            self.assertEqual(self.inventory(world, owner, role, sort), (200, sorted_pack))
            self.assertEqual(self.inventory(world, owner, role), (200, sorted_pack))

    def test_sort_refuses_over_capacity_after_profile_change_and_retries(self):
        """Keep overflowing saved slots intact and still compact a pack that fits."""
        sort = {"action": "sort", "request_id": "sort-after-resize"}
        with self.serve() as (world, game):
            owner = self.owner(world)
            full = game.create_role("local", "Full Satchel", {2: 0, 3: 1}, ())["id"]
            sparse = game.create_role("local", "Sparse Satchel", {2: 0, 3: 1}, ())["id"]
            for role, quantity in ((full, 11), (sparse, 1)):
                self.assertTrue(game.grant_item("local", role, 78032, 1))
                self.assertTrue(game.grant_item("local", role, 78031, quantity))
            _, full_start = self.inventory(world, owner, full)
            _, sparse_start = self.inventory(world, owner, sparse)
            move = {
                "action": "move",
                "request_id": "make-sparse",
                "guid": sparse_start["items"][0]["guid"],
                "destination_slot": 3,
            }
            status, sparse_saved = self.inventory(world, owner, sparse, move)
            self.assertEqual(status, 200, sparse_saved)
            self.assertEqual([item["slot"] for item in sparse_saved["items"]], [1, 3])

        with patch.dict(BAG, slots=2), self.serve() as (world, _):
            owner = self.owner(world)
            self.assertEqual(self.inventory(world, owner, full, sort), (409, {"error": "inventory_sort_unavailable"}))
            self.assertEqual(self.inventory(world, owner, full), (200, full_start | {"capacity": 2}))
            compact = [item | {"slot": slot} for slot, item in enumerate(sparse_saved["items"])]
            self.assertEqual(self.inventory(world, owner, sparse, sort), (200, {"capacity": 2, "items": compact}))

        with self.serve() as (world, _):
            owner = self.owner(world)
            self.assertEqual(self.inventory(world, owner, full), (200, full_start))
            ordered = sorted(full_start["items"], key=lambda item: item["item_id"])
            sorted_pack = full_start | {"items": [item | {"slot": slot} for slot, item in enumerate(ordered)]}
            self.assertEqual(self.inventory(world, owner, full, sort), (200, sorted_pack))
            self.assertEqual(self.inventory(world, owner, full, sort), (200, sorted_pack))

    def test_merge_requires_active_recipient_but_recovers_a_stack_from_a_retired_slot(self):
        """Recover items into an active slot and keep receipts from the old capacity."""
        with self.serve() as (world, game):
            owner = self.owner(world)
            role = game.create_role("local", "Recovered Satchel", {2: 0, 3: 1}, ())["id"]
            self.assertTrue(game.grant_item("local", role, 78031, 5))
            _, start = self.inventory(world, owner, role)
            split = {
                "action": "split",
                "request_id": "first-split",
                "guid": start["items"][0]["guid"],
                "quantity": 2,
                "destination_slot": 3,
            }
            status, separated = self.inventory(world, owner, role, split)
            self.assertEqual(status, 200, separated)
            first, last = separated["items"]
            old_merge = {
                "action": "merge",
                "request_id": "original-merge",
                "guid": first["guid"],
                "destination_guid": last["guid"],
            }
            status, old_receipt = self.inventory(world, owner, role, old_merge)
            self.assertEqual(status, 200, old_receipt)
            status, saved = self.inventory(
                world,
                owner,
                role,
                split
                | {
                    "request_id": "second-split",
                    "guid": last["guid"],
                    "quantity": 3,
                    "destination_slot": 0,
                },
            )
            self.assertEqual(status, 200, saved)
            active, retired = saved["items"]

        with patch.dict(BAG, slots=2), self.serve() as (world, _):
            owner = self.owner(world)
            self.assertEqual(self.inventory(world, owner, role, old_merge), (200, old_receipt))
            refused = old_merge | {"request_id": "recover-merge", "guid": active["guid"]}
            self.assertEqual(
                self.inventory(world, owner, role, refused), (409, {"error": "inventory_merge_unavailable"})
            )
            self.assertEqual(self.inventory(world, owner, role), (200, saved | {"capacity": 2}))
            recover = refused | {"guid": retired["guid"], "destination_guid": active["guid"]}
            recovered = {"capacity": 2, "items": [active | {"quantity": 5}]}
            self.assertEqual(self.inventory(world, owner, role, recover), (200, recovered))
            self.assertEqual(self.inventory(world, owner, role, recover), (200, recovered))

    def test_stack_binding_and_retired_guid_survive_profile_restart(self):
        """Keep saved binding and keep an old GUID from addressing a new split."""
        unbound_items = BAG["items"] | {"78031": {"max_stack": 10, "bound": False}}
        with patch.dict(BAG, items=unbound_items), self.serve() as (_, game):
            role = game.create_role("local", "Mixed Satchel", {2: 0, 3: 1}, ())["id"]
            sibling = game.create_role("local", "Other Satchel", {2: 0, 3: 1}, ())["id"]
            self.assertTrue(game.grant_item("local", role, 78031, 5))
            self.assertTrue(game.grant_item("local", sibling, 78031, 1))

        with self.serve() as (world, game):
            owner = self.owner(world)
            self.assertTrue(game.grant_item("local", role, 78031, 1))
            _, initial = self.inventory(world, owner, role)
            source, bound = initial["items"]
            self.assertFalse(source["bound"])
            self.assertTrue(bound["bound"])
            _, sibling_bag = self.inventory(world, owner, sibling)
            (other,) = sibling_bag["items"]
            split = {
                "action": "split",
                "request_id": "separate-unbound",
                "guid": source["guid"],
                "quantity": 2,
                "destination_slot": 3,
            }
            status, separated = self.inventory(world, owner, role, split)
            self.assertEqual(status, 200, separated)
            donor = separated["items"][-1]
            self.assertNotEqual(donor["guid"], source["guid"])
            self.assertEqual(
                separated,
                initial
                | {
                    "items": [
                        source | {"quantity": 3},
                        bound,
                        source | {"guid": donor["guid"], "slot": 3, "quantity": 2},
                    ],
                },
            )

            move = {"action": "move", "request_id": "move-unbound", "guid": donor["guid"], "destination_slot": 2}
            moved = separated | {"items": [*separated["items"][:-1], donor | {"slot": 2}]}
            self.assertEqual(self.inventory(world, owner, role, move), (200, moved))
            merge = {
                "action": "merge",
                "request_id": "merge-unbound",
                "guid": donor["guid"],
                "destination_guid": source["guid"],
            }
            for destination in (bound, other):
                with self.subTest(destination=destination):
                    self.assertEqual(
                        self.inventory(world, owner, role, merge | {"destination_guid": destination["guid"]}),
                        (409, {"error": "inventory_merge_unavailable"}),
                    )
                    self.assertEqual(self.inventory(world, owner, role), (200, moved))
            self.assertEqual(self.inventory(world, owner, role, merge), (200, initial))
            self.assertEqual(self.inventory(world, owner, sibling), (200, sibling_bag))

        with self.serve() as (world, _):
            owner = self.owner(world)
            fresh_split = split | {"request_id": "split-again", "destination_slot": 2}
            status, current = self.inventory(world, owner, role, fresh_split)
            self.assertEqual(status, 200, current)
            replacement = current["items"][-1]
            self.assertGreater(replacement["guid"], donor["guid"])
            expected = donor | {"guid": replacement["guid"], "slot": 2}
            self.assertEqual(current, moved | {"items": [*moved["items"][:-1], expected]})
            for command, receipt in ((split, separated), (move, moved), (merge, initial)):
                with self.subTest(action=command["action"]):
                    self.assertEqual(self.inventory(world, owner, role, command), (200, receipt))
            self.assertEqual(
                self.inventory(world, owner, role, merge | {"request_id": "stale-donor"}),
                (409, {"error": "inventory_merge_unavailable"}),
            )
            self.assertEqual(self.inventory(world, owner, role), (200, current))
