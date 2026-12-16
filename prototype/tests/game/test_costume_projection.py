"""Exercise both TCP views when replacing a dyed costume and reconnecting."""

import unittest
from functools import partial

import test_global_game as fixture

from pwm.game.global_costumes import (
    BLACK_COLOR,
    BLACK_DYE_ITEM,
    BROADCAST_BODY_FASHION_COLOR,
    BROADCAST_BODY_FASHION_VISUAL,
    CHARMING_YOUTH,
    CHARMING_YOUTH_BLACK_MAIN,
    CHARMING_YOUTH_DYE_COST,
    CHARMING_YOUTH_VISUAL,
    CREATE_BODY_FASHION_COLOR,
    CREATE_BODY_FASHION_VISUAL,
    DYE_COSTUME,
    EQUIP_COSTUME,
)
from pwm.game.global_game import GlobalGameServer
from pwm.protocol.global_wire import integer, scalar_fields


class CostumeProjectionTest(unittest.TestCase):
    setUp = fixture.GlobalGameTest.setUp
    serve = fixture.GlobalGameTest.serve
    ticket = fixture.GlobalGameTest.ticket
    connect = fixture.GlobalGameTest.connect
    take_body = fixture.GlobalGameTest.take_body
    take = fixture.GlobalGameTest.take
    create = fixture.GlobalGameTest.create

    def test_replacing_dyed_costume_clears_the_color_in_both_scene_snapshots(self):
        first_item, second_item, second_fashion, second_visual = 940001, 940002, 950011, 960021
        bag = {
            "slots": 3,
            "items": {
                str(first_item): {
                    "max_stack": 1,
                    "bound": True,
                    "costume": CHARMING_YOUTH,
                    "costume_visual": CHARMING_YOUTH_VISUAL,
                },
                str(second_item): {
                    "max_stack": 1,
                    "bound": True,
                    "costume": second_fashion,
                    "costume_visual": second_visual,
                },
                str(BLACK_DYE_ITEM): {"max_stack": 10, "bound": True},
            },
        }
        serve = partial(self.serve, bag=bag, game_factory=partial(GlobalGameServer, scene_players=True))

        def packet(client, expected, *, role=None, id_field=1):
            while (reply := client.receive()) is not None:
                opcode, payload = reply
                if opcode == 1:
                    client.send(2)
                elif opcode == expected:
                    fields = list(scalar_fields(payload))
                    if role is None or dict(fields).get(id_field) == role:
                        return fields
            self.fail(f"Disconnected before receiving packet {expected}")

        def enter(client, *, role=None, name=None, profession=1):
            self.take(client, 10003)
            if role is None:
                role = self.create(client, name, profession=profession)
            else:
                client.send(11271, integer(1, role))
                self.assertEqual(self.take(client, 12354), {1: 0, 2: role})
            self.take(client, 12035)
            self.take(client, 10954)
            own_player = dict(packet(client, 12507, role=role, id_field=4))
            client.send(10276, integer(1, 1))
            return role, own_player, packet(client, 10431)

        def verify_change(role, visual, color):
            for client in (owner, observer):
                self.assertEqual(
                    dict(packet(client, 10716, role=role)),
                    {
                        1: role,
                        8: visual,
                        BROADCAST_BODY_FASHION_VISUAL: visual,
                        BROADCAST_BODY_FASHION_COLOR: color,
                    },
                )

        with serve() as (web, game):
            with (
                self.connect(game, self.ticket(web, fixture.TEST_KEY)[1]) as owner,
                self.connect(game, self.ticket(web, fixture.OTHER_KEY)[1]) as observer,
            ):
                watcher, _, _ = enter(observer, name="OutfitWatcher")
                role, initial, _ = enter(owner, name="OutfitOwner", profession=4)
                for view in (initial, dict(packet(observer, 12507, role=role, id_field=4))):
                    self.assertTrue({CREATE_BODY_FASHION_VISUAL, CREATE_BODY_FASHION_COLOR}.isdisjoint(view))
                for item in (first_item, second_item):
                    self.assertTrue(game.grant_item("local", role, item, 1))
                    stack = dict(scalar_fields(dict(packet(owner, 10408))[3]))
                    owner.send(10894, integer(1, 0) + integer(2, stack[2]) + integer(3, 1))
                    packet(owner, 13062)
                owner.send(EQUIP_COSTUME, integer(1, CHARMING_YOUTH))
                for client in (owner, observer):
                    projection = dict(packet(client, 10716, role=role))
                    self.assertEqual(
                        projection,
                        {
                            1: role,
                            8: CHARMING_YOUTH_VISUAL,
                            BROADCAST_BODY_FASHION_VISUAL: CHARMING_YOUTH_VISUAL,
                        },
                    )
                self.assertTrue(game.grant_item("local", role, BLACK_DYE_ITEM, CHARMING_YOUTH_DYE_COST))
                packet(owner, 10408)
                owner.send(
                    DYE_COSTUME, integer(1, CHARMING_YOUTH) + integer(2, BLACK_COLOR) + integer(3, 1) + integer(4, 0)
                )
                verify_change(role, CHARMING_YOUTH_VISUAL, CHARMING_YOUTH_BLACK_MAIN)
                owner.send(EQUIP_COSTUME, integer(1, second_fashion))
                verify_change(role, second_visual, 2**64 - 1)

        with serve() as (web, game):
            with (
                self.connect(game, self.ticket(web, fixture.TEST_KEY)[1]) as owner,
                self.connect(game, self.ticket(web, fixture.OTHER_KEY)[1]) as observer,
            ):
                enter(observer, role=watcher)
                _, initial, wardrobe = enter(owner, role=role)
                self.assertEqual([value for field, value in wardrobe if field == 2][2], second_fashion)
                for view in (initial, dict(packet(observer, 12507, role=role, id_field=4))):
                    self.assertEqual((view[11], view[CREATE_BODY_FASHION_VISUAL]), (second_visual, second_visual))
                    self.assertNotIn(CREATE_BODY_FASHION_COLOR, view)
                owner.send(EQUIP_COSTUME, integer(1, CHARMING_YOUTH))
                verify_change(role, CHARMING_YOUTH_VISUAL, CHARMING_YOUTH_BLACK_MAIN)
