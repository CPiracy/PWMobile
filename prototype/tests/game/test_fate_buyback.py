"""Keep an authored Fate upgrade through a native shop repurchase."""

import unittest
from contextlib import closing
from functools import partial

import test_global_game as fixture
import test_global_practice as practice_fixture
from test_local_world import request

from pwm.game.global_game import GlobalGameServer, Scene, SceneNpc
from pwm.game.global_shop import BUYBACK_CAPACITY
from pwm.protocol.global_wire import integer, scalar_fields


class FateBuybackTest(unittest.TestCase):
    setUp = fixture.GlobalGameTest.setUp
    serve = fixture.GlobalGameTest.serve
    ticket = fixture.GlobalGameTest.ticket
    connect = fixture.GlobalGameTest.connect
    take_body = fixture.GlobalGameTest.take_body
    take = fixture.GlobalGameTest.take
    create = fixture.GlobalGameTest.create
    read_scene = fixture.GlobalGameTest.read_scene
    replies = practice_fixture.GlobalPracticeTest.replies

    def test_repurchase_keeps_rank_until_the_guid_leaves_the_buyback_history(self):
        """Keep the original rank without restoring an equipped slot or retaining evicted state."""
        charm, dust = 70101, 70102
        scene = Scene(11, (0, 0, 0), npcs=(SceneNpc(600, 612, (0, 0, 0), 1, 0),))
        bag = {"slots": 2, "items": {str(item): {"max_stack": 1, "bound": True} for item in (charm, dust)}}
        shop = {
            "shop_id": 4,
            "scene_class": 11,
            "npc_data_id": 612,
            "radius": 2,
            "buyback": True,
            "starting_balances": {"0": 100},
            "offers": {
                str(index): {"item_id": item, "buy_currency": 0, "buy_price": 2, "sell_currency": 0, "sell_price": 1}
                for index, item in enumerate((charm, dust))
            },
        }
        profile = {
            "slots": {"1": [charm], "2": [charm]},
            "strength": 3,
            "resonance_strength": 5,
            "upgrade": {"item_id": dust, "quantity": 1, "strength": 7},
        }
        factory = partial(GlobalGameServer, fate_presets=True, fate_charms=profile)
        with self.serve(scene, bag=bag, shop=shop, game_factory=factory, starting_stats=fixture.LAB_STARTING_STATS) as (
            web,
            game,
        ):
            token, ticket = self.ticket(web, fixture.TEST_KEY)
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                role = self.create(client, "FateBuyback")
                self.read_scene(client, role, config={587: 0, 2135: 1})
                client.send(10276, integer(1, 1))
                self.replies(client)
                path = f"/characters/{role}/fate-charms"

                def fate(body=None):
                    """Read or update the selected character's current Fate set."""
                    status, result = request(web.server_port, "GET" if body is None else "POST", path, token, body)
                    self.assertEqual(status, 200, result)
                    return result

                def backpack_item(packets):
                    """Read the backpack stack among the shop and wallet updates."""
                    updates = [dict(scalar_fields(body)) for opcode, body in packets if opcode == 10408]
                    (stack,) = [dict(scalar_fields(update[3])) for update in updates if update[1] == 0]
                    return stack

                def purchase(offer):
                    """Buy one item and return the GUID published in its backpack update."""
                    client.send(12131, integer(1, shop["shop_id"]) + integer(2, offer) + integer(3, 1))
                    return backpack_item(self.replies(client))[2]

                def sell(item_guid):
                    """Sell one backpack GUID and consume the resulting snapshot."""
                    client.send(11596, integer(1, 0) + integer(2, item_guid))
                    self.assertIn(12432, dict(self.replies(client)))

                def buy_upgraded():
                    """Purchase and rank a charm through the normal item operations."""
                    guid = purchase(0)
                    purchase(1)
                    equip = {"action": "equip", "slot": 1, "preset": 0, "guid": guid}
                    fate(equip)
                    self.assertEqual(fate({"action": "upgrade", "guid": guid})["upgraded"], [guid])
                    self.replies(client)
                    return equip

                def transfer_state(database, guid):
                    """Read the item locations, upgrade and silver affected by a transfer."""
                    return tuple(
                        database.execute(
                            """
                        SELECT
                            (SELECT slot FROM global_bag WHERE guid = :guid),
                            (SELECT slot FROM global_shop_buyback WHERE guid = :guid),
                            (SELECT rank FROM global_fate_item_upgrades WHERE guid = :guid),
                            (SELECT balance FROM global_wallet WHERE character_id = :role AND currency_type = 0)
                    """,
                            {"guid": guid, "role": role},
                        ).fetchone()
                    )

                def reject_transfer(opcode, payload, destination, guid):
                    """Skip the destination insert and require a silent rollback on the active socket."""
                    with closing(web.connect()) as database:
                        before = transfer_state(database, guid)
                        database.execute(f"""
                            CREATE TRIGGER skip_fate_transfer BEFORE INSERT ON {destination}
                            WHEN NEW.guid = {guid} BEGIN SELECT RAISE(IGNORE); END
                        """)
                        try:
                            client.send(opcode, payload)
                            self.assertFalse({10408, 12432} & dict(self.replies(client)).keys())
                            self.assertEqual(transfer_state(database, guid), before)
                        finally:
                            database.execute("DROP TRIGGER skip_fate_transfer")

                equip = buy_upgraded()
                guid = equip["guid"]
                repurchase = integer(1, shop["shop_id"]) + integer(2, guid)
                reject_transfer(11596, integer(1, 0) + integer(2, guid), "global_shop_buyback", guid)
                for cycle in range(2):
                    sell(guid)
                    self.assertEqual(fate()["slots"], {})
                    if cycle == 0:
                        reject_transfer(12393, repurchase, "global_bag", guid)
                    client.send(12393, repurchase)
                    restored = backpack_item(self.replies(client))
                    self.assertEqual((restored[1], restored[2], restored[4]), (charm, guid, 1))
                    self.assertEqual(fate()["slots"], {})
                    equipped = fate(equip)
                    self.assertEqual((equipped["upgraded"], equipped["strength_bonus"]), ([guid], 10))

                sell(guid)
                for _ in range(BUYBACK_CAPACITY):
                    sell(purchase(0))
                client.send(12393, repurchase)
                self.assertNotIn(10408, dict(self.replies(client)))
                with closing(web.connect()) as database:
                    self.assertIsNone(
                        database.execute(
                            "SELECT rank FROM global_fate_item_upgrades WHERE guid = ?",
                            (guid,),
                        ).fetchone()
                    )

                login_guid = buy_upgraded()["guid"]
                sell(login_guid)
                backpack_guid = buy_upgraded()["guid"]
                with closing(web.connect()) as database:
                    self.assertEqual(
                        database.execute(
                            "SELECT rank FROM global_fate_item_upgrades WHERE guid = ?",
                            (login_guid,),
                        ).fetchone()[0],
                        1,
                    )

            token, ticket = self.ticket(web, fixture.TEST_KEY)
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                client.send(11271, integer(1, role))
                self.take(client, 12354)
                self.read_scene(client, role, config={587: 0, 2135: 1})
                client.send(10276, integer(1, 1))
                self.replies(client)
                client.send(12393, integer(1, shop["shop_id"]) + integer(2, login_guid))
                self.assertNotIn(10408, dict(self.replies(client)))
                equipped = fate()
                self.assertEqual((equipped["upgraded"], equipped["strength_bonus"]), ([backpack_guid], 10))
                with closing(web.connect()) as database:
                    self.assertEqual(
                        database.execute(
                            "SELECT COUNT(*) FROM global_shop_buyback WHERE character_id = ?",
                            (role,),
                        ).fetchone()[0],
                        0,
                    )
                    self.assertEqual(
                        [
                            tuple(row)
                            for row in database.execute(
                                "SELECT guid, rank FROM global_fate_item_upgrades",
                            )
                        ],
                        [(backpack_guid, 1)],
                    )
