"""Verify the role's Constellation attack while selecting a Starplate trait."""

import unittest
from contextlib import closing, contextmanager
from dataclasses import replace
from functools import partial

import test_global_game as fixture

from pwm.game.global_game import GlobalGameServer
from pwm.game.global_inventory import EquipmentRule, parse_bag
from pwm.protocol.global_wire import integer, scalar_fields

MOON_PLATE = 37799
PROFILE = {"item_id": MOON_PLATE, "min_star_level": 20, "stars": {"1": 20, "2": 1}}
CONSTELLATION = {
    "planet_id": 1,
    "minimum_level": 99,
    "slots": [{"slot_id": slot, "item_id": 1216, "quantity": 1} for slot in (100, 101)],
    "star_shift": {
        "slot_id": 101,
        "initial": {"element_id": 135, "element_value": 290, "base_id": 30, "base_value": 27},
        "replacement": {"element_id": 127, "element_value": 290, "base_id": 32, "base_value": 27},
    },
}


class StarplateElementTest(unittest.TestCase):
    """Run Earth-to-Metal through native selection and the role's property request."""

    setUp = fixture.GlobalGameTest.setUp
    serve = fixture.GlobalGameTest.serve
    ticket = fixture.GlobalGameTest.ticket
    connect = fixture.GlobalGameTest.connect
    take_body = fixture.GlobalGameTest.take_body
    take = fixture.GlobalGameTest.take
    read_scene = fixture.GlobalGameTest.read_scene
    flush_commands = fixture.GlobalGameTest.flush_commands

    @contextmanager
    def enter(self, web, game, role):
        token, ticket = self.ticket(web, fixture.TEST_KEY)
        with self.connect(game, ticket) as client:
            self.take(client, 10003)
            client.send(11271, integer(1, role))
            self.assertEqual(self.take(client, 12354), {1: 0, 2: role})
            self.read_scene(client, role, 115, config={587: 0, 1281: 1, 1463: 1})
            client.send(10276, integer(1, 1))
            self.take(client, 11606)
            stack = dict(scalar_fields(self.take(client, 10408)[3]))
            self.take(client, 11138)
            self.take(client, 12432)
            self.take(client, 11980)
            yield client, stack[2], token

    def role_elements(self, client):
        client.send(12356)
        properties = dict(scalar_fields(self.take(client, 10333)[1]))
        return tuple(properties.get(tag) for tag in (170, 178))

    def test_selected_earth_to_metal_changes_the_role_attack_properties(self):
        bag = parse_bag(
            {
                "slots": 2,
                "items": {
                    str(MOON_PLATE): {"bound": True, "max_stack": 1},
                    "1216": {"bound": True, "max_stack": 99},
                },
            }
        )
        bag = replace(bag, equipment={MOON_PLATE: EquipmentRule(16, 115, 999, 1)})
        factory = partial(GlobalGameServer, constellation=CONSTELLATION, starplate=PROFILE)
        serve = partial(self.serve, bag=bag, starting_stats=fixture.LAB_STARTING_STATS, game_factory=factory)
        activate = bytes.fromhex("08 01 10 02 18 00")
        cancel = bytes.fromhex("08 01 10 03 18 00")
        with serve() as (web, game):
            role = game.create_role("local", "StarplateElements", {2: 0, 3: 1, 4: 17, 5: 23, 6: 31}, (42, 131))["id"]
            with closing(web.connect()) as database, database:
                database.execute("UPDATE global_role_stats SET level = 115 WHERE character_id = ?", (role,))
                database.executemany(
                    "INSERT INTO global_constellation_slots VALUES (?, 1, ?, ?)", ((role, 100, 6), (role, 101, 5))
                )
            self.assertTrue(game.grant_item("local", role, MOON_PLATE, 1))
            with self.enter(web, game, role) as (client, guid, token):
                client.send(10309, activate)
                self.flush_commands(client)
                self.assertEqual(self.role_elements(client), (0, 290))
                client.send(11816, integer(1, guid))
                self.take(client, 10408)
                self.take(client, 10408)
                self.take(client, 11980)
                self.assertEqual(self.role_elements(client), (0, 290))
                for _ in range(2):
                    client.send(10309, activate)
                    self.assertEqual(self.take(client, 11980)[4], 1)
                    self.assertEqual(self.role_elements(client), (29, 261))
                status, properties = fixture.request(
                    web.server_port, "GET", f"/characters/{role}/client-properties", token
                )
                self.assertEqual(status, 200)
                fields = properties["messages"]["10333"]["fields"]
                self.assertEqual(tuple(fields[tag]["value"] for tag in ("170", "178")), (29, 261))
                client.send(10309, bytes.fromhex("08 02 10 02 18 00"))
                self.flush_commands(client)
                self.assertEqual(self.role_elements(client), (29, 261))

        with serve() as (web, game), self.enter(web, game, role) as (client, guid, _):
            self.assertEqual(self.role_elements(client), (29, 261))
            client.send(10657, integer(1, guid))
            self.take(client, 10408)
            self.take(client, 10408)
            self.assertEqual(self.take(client, 11980)[4], 0)
            self.assertEqual(self.role_elements(client), (0, 290))
            client.send(11816, integer(1, guid))
            self.take(client, 10408)
            self.take(client, 10408)
            self.assertEqual(self.take(client, 11980)[4], 1)
            self.assertEqual(self.role_elements(client), (29, 261))
            client.send(10309, cancel)
            self.assertEqual(self.take(client, 11980)[4], 0)
            self.assertEqual(self.role_elements(client), (0, 290))


if __name__ == "__main__":
    unittest.main()
