"""Verify an authored personal home over the local TCP service."""

import json
import sqlite3
import unittest
from contextlib import closing
from functools import partial
from struct import unpack
from unittest.mock import patch

import test_global_game as game_tests
from protocol.examples import example_body

from pwm.game import global_homestead, local_campaign
from pwm.game.global_game import GlobalGameServer, Scene, load_scene
from pwm.protocol.global_wire import blob, integer, real, scalar_fields

START = Scene(732401, (21.0, 5.0, 36.0))
HOME = Scene(732402, (11.0, 7.0, 81.0), exit_to=START.class_id)
HOME_WORLD_POSITION = (60.0, 299.99, 56.0)
HOME_GRID_ORIGIN = (240.0, 300.0, 224.0)
MIN_LEVEL = 6
CONFIG = {587: 0, 824: 1, 825: MIN_LEVEL}


class AuthoredHomeTest(unittest.TestCase):
    setUp = game_tests.GlobalGameTest.setUp
    serve = game_tests.GlobalGameTest.serve
    connect = game_tests.GlobalGameTest.connect
    ticket = game_tests.GlobalGameTest.ticket
    take_body = game_tests.GlobalGameTest.take_body
    take = game_tests.GlobalGameTest.take
    create = game_tests.GlobalGameTest.create
    flush_commands = game_tests.GlobalGameTest.flush_commands

    def test_home_binding_and_layout_keep_the_owner_and_scene_values(self):
        """Check the wire layout including a zero balance and the owner's UTF-8 name."""
        home, owner = 4294967297, 4294967298
        self.assertEqual(global_homestead.personal_home_message(home, owner), example_body(12510, "personal_home"))
        campaign = local_campaign.Campaign(0)
        campaign.data["plot"] = {"objects": [{"kind": "waypost", "cell": [1, 1], "level": 2}]}
        layout = global_homestead.home_layout_message(
            home,
            owner,
            campaign,
            HOME.spawn,
            home_stats=global_homestead.HomeStats(1, 66, 32, 0),
            master_name="Лис",
        )
        layout += global_homestead.home_furniture_ownership({247: 1})
        self.assertEqual(layout, example_body(12510, "waypost"))

    def test_home_stats_are_optional_and_reject_invalid_values(self):
        """Keep the default home snapshot unchanged and validate UI fixture values."""
        payload = global_homestead.home_layout_message(
            1,
            2,
            local_campaign.Campaign(0),
            HOME.spawn,
        )
        self.assertFalse({8, 9, 10, 11} & {tag for tag, _ in scalar_fields(payload)})
        for stats in (
            {"level": True, "plant": 180, "tame": 180, "mining": 180},
            {"level": 1, "plant": -1, "tame": 180, "mining": 180},
            {"level": 1, "plant": 180, "tame": 180, "mining": 2**31},
            {"level": 1, "plant": 180, "tame": 180},
        ):
            with self.subTest(stats=stats), self.assertRaises(ValueError):
                Scene(HOME.class_id, HOME.spawn, home_stats=stats)

    def test_home_grid_origin_requires_a_finite_three_coordinate_position(self):
        """Reject malformed editor-grid anchors at profile construction."""
        for origin in (
            (1.0, 2.0),
            (1.0, 2.0, float("nan")),
            (1.0, 2.0, float("inf")),
            (True, 2.0, 3.0),
            (0.0, 0.0, 1e7 + 1),
        ):
            with self.subTest(origin=origin), self.assertRaises(ValueError):
                Scene(HOME.class_id, HOME.spawn, home_grid_origin=origin)

    def select(self, client, role, *, config=CONFIG):
        """Select an existing role after the loopback login succeeds.

        Args:
            client: Loopback TCP client.
            role: Character GUID owned by the authenticated account.
            config: Expected home settings in the native configuration packet.
        """
        self.take(client, 10003)
        client.send(11271, integer(1, role))
        self.assertEqual(self.take(client, 12354), {1: 0, 2: role})
        self.assertEqual(self.take(client, 12035), config)

    def assigned_home(self, client, role):
        """Read the exact self-home binding from the role entry.

        Args:
            client: Loopback TCP client.
            role: Character GUID that should be the assigned master.

        Returns:
            The assigned positive home GUID.
        """
        fields = self.take(client, 12510, repeated=True)
        self.assertEqual(len(fields), 3)
        self.assertEqual(fields[0], (1, 1))
        self.assertEqual(fields[2], (3, role))
        tag, guid = fields[1]
        self.assertEqual(tag, 2)
        self.assertTrue(0 < guid < 2**64 - 1)
        return guid

    def expect_scene(self, client, role, scene, *, instance=1, position=None):
        """Check the target scene, its isolated instance, and the player's role.

        Args:
            client: Loopback TCP client.
            role: Expected role GUID.
            scene: Expected authored scene.
            instance: Expected identifier of the assigned scene instance.
            position: Optional expected world-space player position.
        """
        packet = self.take(client, 10954)
        self.assertEqual((packet[1], packet[2], packet[5]), (scene.class_id, instance, role))
        if position is not None:
            actual = tuple(unpack("<f", packet[field])[0] for field in (6, 7, 8))
            for value, expected in zip(actual, position, strict=True):
                self.assertAlmostEqual(value, expected, places=4)
        player = self.take(client, 12507)
        self.assertEqual((player[3], player[4]), (scene.class_id, role))

    def acknowledge(self, client):
        """Acknowledge the assigned scene and drain pre-heartbeat messages.

        Args:
            client: Loopback TCP client.
        """
        client.send(10276, integer(1, 1))
        client.send(1)
        while (packet := client.receive()) != (2, b""):
            self.assertIsNotNone(packet)
            if packet == (1, b""):
                client.send(2)

    def test_paid_or_occupied_plot_is_unchanged_and_free_claim_survives_restart(self):
        """Keep one public plot per home and one owner per plot on the authored map."""
        factory = partial(GlobalGameServer, home_scene=HOME, home_min_level=1, homestead_map=True)
        serve = partial(self.serve, START, game_factory=factory)
        keys = game_tests.TEST_KEY, game_tests.OTHER_KEY
        config = {587: 0, 824: 1, 825: 1}
        region, plot = 2, 7
        requested = integer(1, region) + integer(2, 0)
        free = integer(4, 0)
        expected_empty = {1: region, 2: 0, 6: 2**64 - 1}
        roles, homes = [], []

        def map_for(client):
            client.send(10051, requested)
            return self.take(client, 11251, repeated=True)

        with serve() as (web, game):
            tickets = [self.ticket(web, key)[1] for key in keys]
            with self.connect(game, tickets[0]) as first, self.connect(game, tickets[1]) as second:
                for client, name in ((first, "CedarParcel"), (second, "LarkParcel")):
                    self.take(client, 10003)
                    role = self.create(client, name)
                    self.assertEqual(self.take(client, 12035), config)
                    self.assertEqual(self.take(client, 12640), {1: 1})
                    homes.append(self.assigned_home(client, role))
                    self.expect_scene(client, role, START)
                    roles.append(role)

                first.send(10677, requested + integer(3, plot) + free)
                self.flush_commands(first)
                for client in (first, second):
                    self.acknowledge(client)
                    self.assertEqual(dict(map_for(client)), expected_empty)

                first.send(10677, requested + integer(3, plot) + integer(4, 10))
                self.flush_commands(first)
                self.assertEqual(dict(map_for(second)), expected_empty)
                first.send(10677, requested + integer(3, plot) + free)
                self.assertEqual(self.take(first, 12640), {1: 0})
                expected_first = expected_empty | {3: plot, 4: homes[0], 5: 1, 7: 0, 8: 1, 9: 0, 10: b""}
                self.assertEqual(dict(map_for(second)), expected_first)

                second.send(10677, requested + integer(3, plot) + free)
                self.flush_commands(second)
                first.send(10677, requested + integer(3, plot + 1) + free)
                self.flush_commands(first)
                self.assertEqual(dict(map_for(second)), expected_first)
                second.send(10677, requested + integer(3, plot + 1) + free)
                self.assertEqual(self.take(second, 12640), {1: 0})

        with serve() as (web, game):
            for role, home, key in zip(roles, homes, keys):
                _, ticket = self.ticket(web, key)
                with self.connect(game, ticket) as client:
                    self.take(client, 10003)
                    client.send(11271, integer(1, role))
                    self.assertEqual(self.take(client, 12354), {1: 0, 2: role})
                    self.assertEqual(self.take(client, 12035), config)
                    self.assertEqual(self.take(client, 12640), {1: 0})
                    self.assertEqual(self.assigned_home(client, role), home)
                    self.expect_scene(client, role, START)
                    self.acknowledge(client)
                    snapshot = map_for(client)
                    self.assertEqual([value for field, value in snapshot if field == 3], [plot, plot + 1])
                    self.assertEqual([value for field, value in snapshot if field == 4], homes)
                    client.send(11795)
                    counts = self.take(client, 12766, repeated=True)
                    self.assertEqual([value for _, value in counts], [0, 0, 2] + [0] * 9)

    def test_owner_gets_a_private_home_and_reenters_after_restart(self):
        """Assign once, gate early requests, and keep the two owners separate."""
        factory = partial(GlobalGameServer, home_scene=HOME, home_min_level=MIN_LEVEL)
        serve = partial(self.serve, START, game_factory=factory, starting_stats=game_tests.LAB_STARTING_STATS)
        keys = game_tests.TEST_KEY, game_tests.OTHER_KEY
        owners = []
        with serve() as (web, game):
            for key, name in zip(keys, ("BirchCartographer", "LinenGardener")):
                _, ticket = self.ticket(web, key)
                with self.connect(game, ticket) as client:
                    self.take(client, 10003)
                    role = self.create(client, name)
                    self.assertEqual(self.take(client, 12035), CONFIG)
                    self.expect_scene(client, role, START)
                    self.acknowledge(client)
                    client.send(11866, integer(1, role))
                    self.flush_commands(client)
                    owners.append(role)
            with closing(game.world.connect()) as database:
                self.assertEqual(database.execute("SELECT COUNT(*) FROM global_personal_homes").fetchone()[0], 0)
                database.executemany(
                    "UPDATE global_role_stats SET level = ? WHERE character_id = ?",
                    ((MIN_LEVEL, role) for role in owners),
                )

            _, first_ticket = self.ticket(web, keys[0])
            _, second_ticket = self.ticket(web, keys[1])
            with self.connect(game, first_ticket) as first, self.connect(game, second_ticket) as second:
                clients = first, second
                home_guids = []
                for client, role in zip(clients, owners):
                    self.select(client, role)
                    guid = self.assigned_home(client, role)
                    home_guids.append(guid)
                    self.expect_scene(client, role, START)
                    client.send(11866, integer(1, guid))
                    self.flush_commands(client)
                    self.acknowledge(client)
                self.assertNotEqual(*home_guids)
                for index, (client, role, guid) in enumerate(zip(clients, owners, home_guids)):
                    for target in (integer(1, home_guids[1 - index]), integer(1, guid) * 2, b"\x08"):
                        client.send(11866, target)
                        self.flush_commands(client)
                    client.send(11866, integer(1, guid))
                    self.expect_scene(client, role, HOME, instance=role)
                    self.acknowledge(client)

        with closing(sqlite3.connect(self.database)) as database, database:
            database.execute("ALTER TABLE global_roles DROP COLUMN scene_instance")
        with serve() as (web, game):
            for key, role, guid in zip(keys, owners, home_guids):
                _, ticket = self.ticket(web, key)
                with self.connect(game, ticket) as client:
                    self.select(client, role)
                    self.assertEqual(self.assigned_home(client, role), guid)
                    self.expect_scene(client, role, HOME, instance=role)
                    self.acknowledge(client)
                    client.send(11866, integer(1, guid))
                    self.flush_commands(client)
                    client.send(10449)
                    self.expect_scene(client, role, START)
                    self.acknowledge(client)
                    client.send(11866, integer(1, guid))
                    self.expect_scene(client, role, HOME, instance=role)
                    self.acknowledge(client)

            with closing(game.world.connect()) as database:
                self.assertEqual(database.execute("SELECT COUNT(*) FROM global_personal_homes").fetchone()[0], 2)

    def test_guest_enters_an_allowed_home_and_cannot_restore_a_revoked_visit(self):
        """Use the authored plot permission for entry and recheck it on login."""
        home_scene = Scene(
            HOME.class_id, HOME_WORLD_POSITION, exit_to=START.class_id, home_grid_origin=HOME_GRID_ORIGIN
        )
        factory = partial(GlobalGameServer, home_scene=home_scene, home_min_level=1)
        serve = partial(self.serve, START, game_factory=factory)
        guest_key, host_key = game_tests.OTHER_KEY, game_tests.TEST_KEY
        roles = []
        home_guids = []
        with serve() as (web, game):
            for key, name in ((guest_key, "ParcelVisitor"), (host_key, "PaintedHeron")):
                _, ticket = self.ticket(web, key)
                with self.connect(game, ticket) as client:
                    self.take(client, 10003)
                    role = self.create(client, name)
                    self.assertEqual(self.take(client, 12035), {587: 0, 824: 1, 825: 1})
                    roles.append(role)
                    home_guids.append(self.assigned_home(client, role))
                    self.expect_scene(client, role, START)
                    self.acknowledge(client)
            with closing(game.world.connect()) as database, database:
                campaign = local_campaign.load(database, roles[1], int(game.world.clock()))
                campaign.data["plot"] = {
                    "objects": [
                        {"kind": "waypost", "cell": [0, 0], "level": 2},
                    ]
                }
                local_campaign.save(database, roles[1], campaign)

        guest, host = roles
        guest_guid, host_guid = home_guids
        for stage, expected, instance in (
            ("grant", START, START.instance),
            ("restore", HOME, host),
            ("revoked", START, START.instance),
        ):
            with self.subTest(stage=stage), serve() as (web, game):
                host_token, _ = self.ticket(web, host_key)
                _, guest_ticket = self.ticket(web, guest_key)
                if stage == "revoked":
                    self.set_guest_access(web, host_token, host, guest, allowed=False)
                with self.connect(game, guest_ticket) as client:
                    self.take(client, 10003)
                    client.send(11271, integer(1, guest))
                    self.assertEqual(self.take(client, 12354), {1: 0, 2: guest})
                    self.assertEqual(self.take(client, 12035), {587: 0, 824: 1, 825: 1})
                    self.assertEqual(self.assigned_home(client, guest), guest_guid)
                    self.expect_scene(
                        client,
                        guest,
                        expected,
                        instance=instance,
                        position=HOME_WORLD_POSITION if expected is HOME else None,
                    )
                    if expected is HOME:
                        layout = self.expect_home_layout(
                            client, host_guid, host, acknowledge=True, owner_name="PaintedHeron"
                        )
                        self.assertEqual(list(layout.values()), [HOME_GRID_ORIGIN])
                    else:
                        self.acknowledge(client)
                    if expected is START:
                        for target in (host_guid, 2**64 - 2):
                            client.send(11866, integer(1, target))
                            self.flush_commands(client)
                    if stage == "grant":
                        self.set_guest_access(web, host_token, host, guest, allowed=True)
                        client.send(11866, integer(1, host_guid))
                        self.expect_scene(client, guest, home_scene, instance=host, position=HOME_WORLD_POSITION)
                        layout = self.expect_home_layout(
                            client, host_guid, host, acknowledge=True, owner_name="PaintedHeron"
                        )
                        self.assertEqual(list(layout.values()), [HOME_GRID_ORIGIN])

    def set_guest_access(self, web, token, host, guest, *, allowed):
        """Change the guest permission through its authenticated HTTP entry point.

        Args:
            web: Running local HTTP service.
            token: Owner's HTTP login token.
            host: Character ID of the home owner.
            guest: Character ID of the guest.
            allowed: Whether the owner grants the permission.
        """
        body = {"character_id": host, "locale": "EN"}
        status, response = game_tests.request(web.server_port, "POST", "/world/enter", token, body)
        self.assertEqual(status, 200, response)
        body = {
            "character_id": host,
            "request_id": str(allowed),
            "action": "plot_guest",
            "target": {"role_id": guest, "allowed": allowed},
        }
        status, response = game_tests.request(web.server_port, "POST", "/world/action", token, body)
        self.assertEqual(status, 200, response)

    def test_owner_upgrades_a_configured_function_and_keeps_it_after_restart(self):
        """Debit the owner only once and publish the replacement function before the receipt."""
        old_guid, new_guid = 2**32 + 17, 2**32 + 18
        profile = self.directory / "home.json"
        profile.write_text(
            json.dumps(
                {
                    "class_id": HOME.class_id,
                    "spawn": HOME_WORLD_POSITION,
                    "exit_to": START.class_id,
                    "home_grid_origin": HOME_GRID_ORIGIN,
                    "home_function_upgrade": {
                        "old_guid": old_guid,
                        "old_config_id": 601,
                        "new_guid": new_guid,
                        "new_config_id": 602,
                        "material_id": 734001,
                        "quantity": 2,
                    },
                    "home_stats": {"level": 1, "plant": 180, "tame": 180, "mining": 180},
                }
            ),
            encoding="utf-8",
        )
        factory = partial(GlobalGameServer, home_scene=load_scene(profile), home_min_level=1)
        config = {587: 0, 824: 1, 825: 1}
        bag = {"slots": 2, "items": {"734001": {"max_stack": 10, "bound": True}}}
        serve = partial(self.serve, START, game_factory=factory, bag=bag, starting_stats=game_tests.LAB_STARTING_STATS)

        with serve() as (web, game):
            with closing(web.connect()) as db, db:
                db.execute("INSERT INTO sqlite_sequence (name, seq) VALUES ('global_personal_homes', ?)", (2**32,))
            owner_token, owner_ticket = self.ticket(web, game_tests.TEST_KEY)
            _, guest_ticket = self.ticket(web, game_tests.OTHER_KEY)
            with self.connect(game, owner_ticket) as owner, self.connect(game, guest_ticket) as guest:
                roles, homes = [], []
                for client, name in ((owner, "CedarSmith"), (guest, "LinenVisitor")):
                    self.take(client, 10003)
                    role = self.create(client, name)
                    self.assertEqual(self.take(client, 12035), config)
                    homes.append(self.assigned_home(client, role))
                    self.expect_scene(client, role, START)
                    self.acknowledge(client)
                    roles.append(role)
                owner_id, guest_id = roles
                home, guest_home = homes
                with closing(game.world.connect()) as database:
                    layout = local_campaign.load(database, owner_id, int(game.world.clock()))
                    layout.data["plot"] = {
                        "objects": [
                            {"kind": "waypost", "cell": [1, 2], "level": 2},
                        ]
                    }
                    local_campaign.save(database, owner_id, layout)
                request = example_body(10984, "selected_hue_house_example")
                self.assertEqual(request, integer(1, home) + integer(2, old_guid))
                self.set_guest_access(web, owner_token, owner_id, guest_id, allowed=True)
                owner.send(10984, request)
                self.flush_commands(owner)

                for client, role in ((owner, owner_id), (guest, guest_id)):
                    client.send(11866, integer(1, home))
                    self.expect_scene(client, role, HOME, instance=owner_id)
                    self.expect_home_function(
                        client,
                        home,
                        owner_id,
                        old_guid,
                        601,
                        entering=True,
                        stats={8: 1, 9: 180, 10: 180, 11: 180},
                        expected_layout=[(241.0, 300.0, 226.0)],
                        expected_master_name="CedarSmith",
                    )

                self.assertTrue(game.grant_item("second", guest_id, 734001, 4))
                self.take(guest, 10408)
                self.assertTrue(game.grant_item("local", owner_id, 734001, 1))
                self.take(owner, 10408)
                guest.send(10984, request)
                self.flush_commands(guest)
                owner.send(10984, request)
                self.flush_commands(owner)
                self.assertTrue(game.grant_item("local", owner_id, 734001, 3))
                self.take(owner, 10408)

                for invalid in (
                    integer(1, home + 1) + integer(2, old_guid),
                    integer(1, home) + integer(2, new_guid),
                    request + integer(2, old_guid),
                ):
                    owner.send(10984, invalid)
                    self.flush_commands(owner)

                with closing(game.world.connect()) as database:
                    database.execute("""
                        CREATE TRIGGER reject_home_upgrade BEFORE UPDATE ON campaign_state
                        BEGIN SELECT RAISE(ABORT, 'test write failure'); END
                    """)
                    owner.send(10984, request)
                    self.flush_commands(owner)
                    database.execute("DROP TRIGGER reject_home_upgrade")
                    self.assertEqual(
                        list(
                            map(
                                tuple,
                                database.execute("""
                        SELECT character_id, quantity FROM global_bag ORDER BY character_id
                    """),
                            )
                        ),
                        [(owner_id, 4), (guest_id, 4)],
                    )

                owner.send(10984, request)
                self.expect_home_function(
                    owner,
                    home,
                    owner_id,
                    new_guid,
                    602,
                    stats={8: 1, 9: 180, 10: 180, 11: 180},
                    expected_layout=[(241.0, 300.0, 226.0)],
                    expected_master_name="CedarSmith",
                )
                self.assertEqual(self.take_body(owner, 12966), example_body(12966, "hue_house_levelup_example"))
                item = dict(scalar_fields(self.take(owner, 10408)[3]))
                self.assertEqual((item[1], item[4]), (734001, 2))
                self.expect_home_function(
                    guest,
                    home,
                    owner_id,
                    new_guid,
                    602,
                    stats={8: 1, 9: 180, 10: 180, 11: 180},
                    expected_layout=[(241.0, 300.0, 226.0)],
                    expected_master_name="CedarSmith",
                )
                owner.send(10984, request)
                self.flush_commands(owner)

        with serve() as (web, game):
            for key, role, own_home in (
                (game_tests.TEST_KEY, owner_id, home),
                (game_tests.OTHER_KEY, guest_id, guest_home),
            ):
                _, ticket = self.ticket(web, key)
                with self.connect(game, ticket) as client:
                    self.select(client, role, config=config)
                    self.assertEqual(self.assigned_home(client, role), own_home)
                    self.expect_scene(client, role, HOME, instance=owner_id)
                    self.expect_home_function(
                        client,
                        home,
                        owner_id,
                        new_guid,
                        602,
                        entering=True,
                        stats={8: 1, 9: 180, 10: 180, 11: 180},
                        expected_layout=[(241.0, 300.0, 226.0)],
                        expected_master_name="CedarSmith",
                    )
                    client.send(10984, request)
                    self.flush_commands(client)
            with closing(game.world.connect()) as database:
                self.assertEqual(
                    list(
                        map(
                            tuple,
                            database.execute("""
                    SELECT character_id, quantity FROM global_bag ORDER BY character_id
                """),
                        )
                    ),
                    [(owner_id, 2), (guest_id, 4)],
                )

    def expect_home_function(
        self,
        client,
        home,
        owner_id,
        guid,
        config_id,
        *,
        entering=False,
        stats=None,
        expected_layout=None,
        expected_master_name=None,
    ):
        """Read the authored function list and optionally complete scene entry.

        Args:
            client: Loopback TCP client receiving the scene-home snapshot.
            home: Identifier of the active home.
            owner_id: Character who owns the home.
            guid: Expected function instance identifier.
            config_id: Expected function configuration identifier.
            entering: Whether the test must acknowledge initial scene entry.
            stats: Optional authored home snapshot fields for the UI fixture.
            expected_layout: Optional ordered list of native furniture coordinates.
            expected_master_name: Optional canonical owner name in the snapshot.
        """
        if entering:
            client.send(10276, integer(1, 1))
            client.send(1)
        snapshot = self.take(client, 12510, repeated=True)
        self.assertEqual(
            [dict(scalar_fields(body)) for field, body in snapshot if field == 64], [{1: guid, 2: config_id}]
        )
        self.assertEqual(dict(snapshot)[66], 1)
        self.assertEqual([dict(snapshot)[field] for field in (1, 2, 3)], [2, home, owner_id])
        if expected_master_name is not None:
            self.assertEqual(dict(snapshot)[4], expected_master_name.encode("utf-8"))
        if stats is not None:
            self.assertEqual({field: dict(snapshot)[field] for field in stats}, stats)
        if expected_layout is not None:
            layout = []
            for field, payload in snapshot:
                if field == 20:
                    element = dict(scalar_fields(payload, wire_types={1: 0, 2: 0, 3: 0, 4: 5, 5: 5, 6: 5}))
                    layout.append(tuple(unpack("<f", element[tag])[0] for tag in (4, 5, 6)))
            self.assertEqual(layout, expected_layout)
        if entering:
            while (packet := client.receive()) != (2, b""):
                self.assertIsNotNone(packet)
                if packet == (1, b""):
                    client.send(2)

    def test_owner_opens_decoration_and_places_one_configured_furniture(self):
        """Save the first authored furniture and restore its assigned identity."""
        decoration = Scene(
            HOME.class_id,
            HOME_WORLD_POSITION,
            exit_to=START.class_id,
            home_grid_origin=HOME_GRID_ORIGIN,
            home_furniture_id=247,
        )
        factory = partial(GlobalGameServer, home_scene=decoration)
        serve = partial(self.serve, START, game_factory=factory, starting_stats=game_tests.LAB_STARTING_STATS)
        config = {587: 0, 824: 1, 825: 1, 1698: 1, 1765: 8}
        fields65 = integer(1, 247)

        def edit_mode(home, master, *, begin=True):
            """Encode the client's request to open or leave Decoration."""
            return integer(1, home) + integer(2, int(begin)) + integer(3, master)

        def placement(home, master, *, item_id=247, guid=0, xyz=(239.9998779296875, 299.99371337890625, 224.0)):
            """Encode one Scene-state furniture entry at the measured preview position."""
            entry = (
                integer(1, guid)
                + integer(2, item_id)
                + integer(3, 2)
                + integer(4, 0)
                + b"".join(real(tag, value) for tag, value in enumerate(xyz, start=5))
            )
            return integer(1, home) + integer(2, master) + integer(3, 2) + blob(4, entry)

        def scene_snapshot(client, home, master, *, owned):
            """Verify the shared layout identity and return the encoded objects."""
            fields = self.take(client, 12510, repeated=True)
            identity = [(1, 2), (2, home), (3, master), (4, b"LampOwner"), (48, 1)]
            if owned is not None:
                identity += [(65, fields65 + integer(2, owned)), (67, 1)]
            self.assertEqual([(tag, value) for tag, value in fields if tag != 20], identity)
            return [value for tag, value in fields if tag == 20]

        with serve() as (web, game):
            owner = game.create_role("local", "LampOwner", {2: 0, 3: 1}, ())["id"]
            guest = game.create_role("second", "LampGuest", {2: 0, 3: 1}, ())["id"]
            owner_token, ticket = self.ticket(web, game_tests.TEST_KEY)
            self.set_guest_access(web, owner_token, owner, guest, allowed=True)
            _, guest_ticket = self.ticket(web, game_tests.OTHER_KEY)
            with self.connect(game, ticket) as client, self.connect(game, guest_ticket) as visitor:
                self.select(client, owner, config=config)
                home = self.assigned_home(client, owner)
                self.expect_scene(client, owner, START)
                self.acknowledge(client)
                client.send(12289, edit_mode(home, owner))
                self.flush_commands(client)

                self.select(visitor, guest, config=config)
                self.assigned_home(visitor, guest)
                self.expect_scene(visitor, guest, START)
                self.acknowledge(visitor)
                for peer, role in ((client, owner), (visitor, guest)):
                    peer.send(11866, example_body(11866, "visit"))
                    self.expect_scene(peer, role, decoration, instance=owner, position=HOME_WORLD_POSITION)
                    peer.send(10276, integer(1, 1))
                    self.assertEqual(scene_snapshot(peer, home, owner, owned=1 if role == owner else None), [])
                    self.assertEqual(self.take(peer, 12432)[1], role)
                    self.flush_commands(peer)

                request = placement(home, owner)
                for peer, message, rejected in (
                    (visitor, 12289, edit_mode(home, owner)),
                    (visitor, 12712, request),
                    (client, 12712, request),
                    (client, 12289, edit_mode(home + 1, owner)),
                ):
                    peer.send(message, rejected)
                    self.flush_commands(peer)

                client.send(12289, example_body(12289, "begin"))
                self.assertEqual(self.take_body(client, 12738), example_body(12738, "opened"))
                client.send(12289, example_body(12289, "end"))
                self.flush_commands(client)
                client.send(12712, request)
                self.flush_commands(client)
                client.send(12289, edit_mode(home, owner))
                self.assertEqual(self.take(client, 12738), {1: home, 2: 1, 3: 1})
                for rejected in (
                    placement(home, owner, item_id=248),
                    placement(home, owner, guid=999),
                    placement(home, owner, xyz=(239, 300, 224)),
                    placement(home, owner, xyz=(240, 299.98, 224)),
                    placement(home, owner, xyz=(float("nan"), 300, 224)),
                ):
                    client.send(12712, rejected)
                    self.flush_commands(client)

                with closing(web.connect()) as database:
                    before = dict(local_campaign.load(database, owner, 0).data)
                    database.execute("""
                        CREATE TRIGGER reject_furniture_write BEFORE UPDATE ON campaign_state
                        BEGIN SELECT RAISE(ABORT, 'test write failure'); END
                    """)
                    client.send(12712, request)
                    self.flush_commands(client)
                    self.flush_commands(visitor)
                    self.assertEqual(local_campaign.load(database, owner, 0).data, before)
                    database.execute("DROP TRIGGER reject_furniture_write")

                client.send(12712, example_body(12712, "place_lamp"))
                (building,) = scene_snapshot(client, home, owner, owned=1)
                self.assertEqual(scene_snapshot(visitor, home, owner, owned=None), [building])
                values = dict(scalar_fields(building))
                self.assertGreater(values[1], 0)
                self.assertEqual((values[2], values[3]), (247, 0))
                self.assertEqual(tuple(unpack("<f", values[tag])[0] for tag in (4, 5, 6)), HOME_GRID_ORIGIN)

                for repeated in (request, placement(home, owner, xyz=(241, 300, 225))):
                    client.send(12712, repeated)
                    self.flush_commands(client)
                    self.flush_commands(visitor)
                with closing(web.connect()) as database:
                    saved = local_campaign.load(database, owner, 0)
                    self.assertEqual(saved.data["coins"], before["coins"])
                    self.assertEqual([item["guid"] for item in saved.plot_objects()], [values[1]])

        with serve() as (web, game):
            _, ticket = self.ticket(web, game_tests.TEST_KEY)
            with self.connect(game, ticket) as client:
                self.select(client, owner, config=config)
                self.assertEqual(self.assigned_home(client, owner), home)
                self.expect_scene(client, owner, decoration, instance=owner)
                client.send(10276, integer(1, 1))
                self.assertEqual(scene_snapshot(client, home, owner, owned=1), [building])
                self.assertEqual(self.take(client, 12432)[1], owner)
                self.flush_commands(client)

    def test_owner_crafts_redwood_stools_and_restores_workshop_resources(self):
        """Debit all three home resources and restore the granted furniture together."""
        workshop = Scene(
            HOME.class_id,
            (240.0, 300.0, 224.0),
            exit_to=START.class_id,
            home_workshop=True,
            home_stats={"level": 1, "plant": 66, "tame": 32, "mining": 32},
        )
        factory = partial(GlobalGameServer, home_scene=workshop)
        serve = partial(self.serve, START, game_factory=factory, starting_stats=game_tests.LAB_STARTING_STATS)
        config = {587: 0, 824: 1, 825: 1, 849: 1, 1698: 1, 1765: 8}

        def craft(home, recipe=14, quantity=1):
            """Encode the measured Workshop request for the active home."""
            return integer(1, home) + integer(2, recipe) + integer(3, quantity)

        def snapshot(client, home, owner, states, *, owned=None, placed=None):
            """Verify the shared resources and the owner's optional furniture count."""
            fields = self.take(client, 12510, repeated=True)
            selected = dict(fields)
            self.assertEqual((selected[1], selected[2], selected[3]), (2, home, owner))
            self.assertEqual(selected[4], b"WorkshopOwner")
            self.assertEqual(tuple(selected[tag] for tag in (8, 9, 10, 11)), (1, *states))
            self.assertEqual(
                [body for tag, body in fields if tag == 65],
                [] if owned is None else [integer(1, 14) + integer(2, owned)],
            )
            if owned is None:
                self.assertNotIn(67, selected)
            else:
                self.assertEqual(selected[67], 1)
            if placed is None:
                self.assertNotIn(20, selected)
            else:
                element = dict(scalar_fields(selected[20]))
                self.assertEqual((element[1], element[2]), (placed, 14))

        initial = (66, 32, 32)
        with serve() as (web, game):
            owner = game.create_role("local", "WorkshopOwner", {2: 0, 3: 1}, ())["id"]
            guest = game.create_role("second", "WorkshopGuest", {2: 0, 3: 1}, ())["id"]
            owner_session, ticket = self.ticket(web, game_tests.TEST_KEY)
            self.set_guest_access(web, owner_session, owner, guest, allowed=True)
            _, guest_ticket = self.ticket(web, game_tests.OTHER_KEY)
            with self.connect(game, ticket) as client, self.connect(game, guest_ticket) as visitor:
                for peer, role in ((client, owner), (visitor, guest)):
                    self.select(peer, role, config=config)
                    assigned = self.assigned_home(peer, role)
                    if role == owner:
                        home = assigned
                    self.expect_scene(peer, role, START)
                    self.acknowledge(peer)
                    peer.send(11866, integer(1, home))
                    self.expect_scene(peer, role, workshop, instance=owner)
                    peer.send(10276, integer(1, 1))
                    snapshot(peer, home, owner, initial)
                    self.assertEqual(self.take(peer, 12432)[1], role)
                    self.flush_commands(peer)

                for peer, rejected in (
                    (visitor, craft(home)),
                    (client, craft(home + 1)),
                    (client, craft(home, 999)),
                    (client, craft(home, quantity=0)),
                    (client, craft(home, quantity=3)),
                    (client, craft(home) + integer(3, 1)),
                ):
                    peer.send(12422, rejected)
                    self.flush_commands(client)
                    self.flush_commands(visitor)
                with closing(web.connect()) as database:
                    before = local_campaign.load(database, owner, 0).data
                    database.execute("""
                        CREATE TRIGGER reject_workshop_write BEFORE UPDATE ON campaign_state
                        BEGIN SELECT RAISE(ABORT, 'test write failure'); END
                    """)
                    client.send(12422, craft(home))
                    self.flush_commands(client)
                    self.flush_commands(visitor)
                    self.assertEqual(local_campaign.load(database, owner, 0).data, before)
                    database.execute("DROP TRIGGER reject_workshop_write")

                for remaining, owned in (((33, 16, 16), 1), ((0, 0, 0), 2)):
                    client.send(12422, craft(home))
                    snapshot(client, home, owner, remaining, owned=owned)
                    snapshot(visitor, home, owner, remaining)
                client.send(12422, craft(home))
                self.flush_commands(client)
                self.flush_commands(visitor)

                client.send(12289, integer(1, home) + integer(2, 1) + integer(3, owner))
                self.assertEqual(self.take(client, 12738), {1: home, 2: 1, 3: 1})
                preview = (
                    integer(1, 0)
                    + integer(2, 14)
                    + integer(3, 2)
                    + integer(4, 0)
                    + real(5, 240)
                    + real(6, 300)
                    + real(7, 224)
                )
                placement = integer(1, home) + integer(2, owner) + integer(3, 2) + blob(4, preview)
                client.send(12712, placement)
                snapshot(client, home, owner, (0, 0, 0), owned=2, placed=1)
                snapshot(visitor, home, owner, (0, 0, 0), placed=1)

        with serve() as (web, game):
            _, ticket = self.ticket(web, game_tests.TEST_KEY)
            with self.connect(game, ticket) as client:
                self.select(client, owner, config=config)
                self.assertEqual(self.assigned_home(client, owner), home)
                self.expect_scene(client, owner, workshop, instance=owner)
                client.send(10276, integer(1, 1))
                snapshot(client, home, owner, (0, 0, 0), owned=2, placed=1)
                self.assertEqual(self.take(client, 12432)[1], owner)
                self.flush_commands(client)

    def test_owner_relocates_one_saved_object_through_the_native_editor(self):
        """Move a legacy object in the owned scene and restore it from SQLite."""
        factory = partial(GlobalGameServer, home_scene=HOME, home_min_level=MIN_LEVEL)
        serve = partial(self.serve, START, game_factory=factory, starting_stats=game_tests.LAB_STARTING_STATS)

        with serve() as (web, game):
            token, ticket = self.ticket(web, game_tests.TEST_KEY)
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                role = self.create(client, "MapleArchitect")
                self.assertEqual(self.take(client, 12035), CONFIG)
                self.expect_scene(client, role, START)
                self.acknowledge(client)
                with closing(game.world.connect()) as database:
                    database.execute("UPDATE global_role_stats SET level = ? WHERE character_id = ?", (MIN_LEVEL, role))
                    legacy = local_campaign.load(database, role, 0)
                    legacy.data["coins"] = 9
                    legacy.data["plot"] = {
                        "objects": [
                            {"kind": "waypost", "cell": [0, 0], "level": 2},
                            {"kind": "waypost", "cell": [2, 1], "level": 1},
                        ]
                    }
                    local_campaign.save(database, role, legacy)

            token, ticket = self.ticket(web, game_tests.TEST_KEY)
            with self.connect(game, ticket) as client:
                self.select(client, role)
                home = self.assigned_home(client, role)
                self.expect_scene(client, role, START)
                self.acknowledge(client)
                client.send(11866, integer(1, home))
                self.expect_scene(client, role, HOME, instance=role)
                before = self.expect_home_layout(client, home, role, acknowledge=True, owner_name="MapleArchitect")
                self.assertEqual(list(before.values()), [(11.0, 7.0, 81.0), (13.0, 7.0, 82.0)])
                moving, stationary = before

                def move(x, y, z, *, master=role, home_guid=home, object_guid=moving, object_id=732403):
                    """Build the client save message with one Scene-status object."""
                    item = (
                        integer(1, object_guid)
                        + integer(2, object_id)
                        + integer(3, 2)
                        + integer(4, 0)
                        + real(5, x)
                        + real(6, y)
                        + real(7, z)
                    )
                    return integer(1, home_guid) + integer(2, master) + integer(3, 2) + blob(4, item)

                for refused in (
                    move(12, 7, 82, master=role + 1),
                    move(12, 7, 82, home_guid=home + 1),
                    move(12, 7, 82, object_guid=999),
                    move(12, 7, 82, object_id=732404),
                    move(13, 7, 82),
                    move(14, 7, 81),
                    move(12, 8, 82),
                    move(float("nan"), 7, 82),
                ):
                    client.send(12712, refused)
                    self.flush_commands(client)

                with closing(game.world.connect()) as database:
                    database.execute("""
                        CREATE TRIGGER reject_plot_write BEFORE UPDATE ON campaign_state
                        BEGIN SELECT RAISE(ABORT, 'test write failure'); END
                    """)
                    prior = database.execute(
                        "SELECT state FROM campaign_state WHERE character_id = ?", (role,)
                    ).fetchone()
                    client.send(12712, move(12, 7, 82))
                    self.flush_commands(client)
                    self.assertEqual(
                        database.execute("SELECT state FROM campaign_state WHERE character_id = ?", (role,)).fetchone(),
                        prior,
                    )
                    database.execute("DROP TRIGGER reject_plot_write")

                request = move(12, 7, 82)
                client.send(12712, request)
                building = dict(scalar_fields(request))[4]
                self.assertEqual(self.take(client, 10971, repeated=True), [(2, home), (3, 2), (4, building)])
                client.send(12712, move(12, 7, 82))
                self.flush_commands(client)

            status, _ = game_tests.request(
                web.server_port, "POST", "/world/enter", token, {"character_id": role, "locale": "EN"}
            )
            self.assertEqual(status, 200)
            status, plot = game_tests.request(web.server_port, "GET", f"/world/plots/{role}", token)
            self.assertEqual(status, 200)
            self.assertEqual(
                plot["objects"],
                [
                    {"kind": "waypost", "cell": [1, 1], "level": 2},
                    {"kind": "waypost", "cell": [2, 1], "level": 1},
                ],
            )
            with closing(game.world.connect()) as database:
                self.assertEqual(local_campaign.load(database, role, 0).data["coins"], 9)

        with serve() as (web, game):
            token, ticket = self.ticket(web, game_tests.TEST_KEY)
            with self.connect(game, ticket) as client:
                self.select(client, role)
                self.assertEqual(self.assigned_home(client, role), home)
                self.expect_scene(client, role, HOME, instance=role)
                self.assertEqual(
                    self.expect_home_layout(client, home, role, acknowledge=True, owner_name="MapleArchitect"),
                    {moving: (12.0, 7.0, 82.0), stationary: before[stationary]},
                )

                status, _ = game_tests.request(
                    web.server_port, "POST", "/world/enter", token, {"character_id": role, "locale": "EN"}
                )
                self.assertEqual(status, 200)
                with patch.dict(local_campaign.CONTENT["plot"], {"allow_remove": True}):
                    for action in ("plot_remove", "plot_place"):
                        status, _ = game_tests.request(
                            web.server_port,
                            "POST",
                            "/world/action",
                            token,
                            {
                                "character_id": role,
                                "request_id": action,
                                "action": action,
                                "target": {"kind": "waypost", "cell": [1, 1]},
                            },
                        )
                        self.assertEqual(status, 200)
                client.send(12712, move(11, 7, 81))
                self.flush_commands(client)
                status, replacement = game_tests.request(web.server_port, "GET", f"/world/plots/{role}", token)
                self.assertEqual(status, 200)
                self.assertCountEqual(
                    replacement["objects"],
                    [
                        {"kind": "waypost", "cell": [1, 1], "level": 1},
                        {"kind": "waypost", "cell": [2, 1], "level": 1},
                    ],
                )

    def test_owner_moves_owned_furniture_with_native_fractional_ground_height(self):
        """Accept the native editor's small Y drift and notify the active visitor."""
        decoration = Scene(
            HOME.class_id,
            HOME_WORLD_POSITION,
            exit_to=START.class_id,
            home_grid_origin=HOME_GRID_ORIGIN,
            home_furniture_id=247,
        )
        factory = partial(GlobalGameServer, home_scene=decoration)
        serve = partial(self.serve, START, game_factory=factory, starting_stats=game_tests.LAB_STARTING_STATS)

        with serve() as (web, game):
            owner_token, owner_ticket = self.ticket(web, game_tests.TEST_KEY)
            with self.connect(game, owner_ticket) as client:
                self.take(client, 10003)
                owner = self.create(client, "LampOwner")
                self.assertEqual(self.take(client, 12035), {587: 0, 824: 1, 825: 1, 1698: 1, 1765: 8})
                home = self.assigned_home(client, owner)
                self.expect_scene(client, owner, START)
                self.acknowledge(client)
                client.send(11866, integer(1, home))
                self.expect_scene(client, owner, decoration, instance=owner)
                client.send(10276, integer(1, 1))
                self.take(client, 12510, repeated=True)
                self.take(client, 12432)
                self.flush_commands(client)
            _, guest_ticket = self.ticket(web, game_tests.OTHER_KEY)
            with self.connect(game, guest_ticket) as visitor:
                self.take(visitor, 10003)
                guest = self.create(visitor, "LampGuest")
                self.assertEqual(self.take(visitor, 12035), {587: 0, 824: 1, 825: 1, 1698: 1, 1765: 8})
                self.assigned_home(visitor, guest)
                self.expect_scene(visitor, guest, START)
                self.acknowledge(visitor)
            with closing(game.world.connect()) as database:
                campaign = local_campaign.load(database, owner, 0)
                campaign.data["plot"] = {
                    "objects": [{"kind": "furniture", "furniture_id": 247, "cell": [0, 0], "level": 1, "guid": 1}]
                }
                local_campaign.save(database, owner, campaign)
            self.set_guest_access(web, owner_token, owner, guest, allowed=True)
            _, owner_ticket = self.ticket(web, game_tests.TEST_KEY)
            _, guest_ticket = self.ticket(web, game_tests.OTHER_KEY)
            with self.connect(game, owner_ticket) as client, self.connect(game, guest_ticket) as visitor:
                self.select(client, owner, config={587: 0, 824: 1, 825: 1, 1698: 1, 1765: 8})
                self.assertEqual(self.assigned_home(client, owner), home)
                self.expect_scene(client, owner, decoration, instance=owner)
                client.send(10276, integer(1, 1))
                self.take(client, 12510, repeated=True)
                self.take(client, 12432)
                self.flush_commands(client)
                self.select(visitor, guest, config={587: 0, 824: 1, 825: 1, 1698: 1, 1765: 8})
                self.assigned_home(visitor, guest)
                self.expect_scene(visitor, guest, START)
                self.acknowledge(visitor)
                visitor.send(11866, integer(1, home))
                self.expect_scene(visitor, guest, decoration, instance=owner)
                visitor.send(10276, integer(1, 1))
                layout = self.take(visitor, 12510, repeated=True)
                elements = [
                    dict(scalar_fields(value, wire_types={1: 0, 2: 0, 3: 0, 4: 5, 5: 5, 6: 5}))
                    for tag, value in layout
                    if tag == 20
                ]
                self.assertEqual([(element[1], element[2], element[3]) for element in elements], [(1, 247, 0)])
                self.assertEqual(
                    [tuple(unpack("<f", element[tag])[0] for tag in (4, 5, 6)) for element in elements],
                    [(240.0, 300.0, 224.0)],
                )
                self.assertEqual(self.take(visitor, 12432)[1], guest)
                self.flush_commands(visitor)

                def move(x=241.0, y=299.993713, z=224.0, *, guid=1, item_id=247):
                    """Encode a native Move for the existing placed lamp."""
                    item = (
                        integer(1, guid)
                        + integer(2, item_id)
                        + integer(3, 2)
                        + integer(4, 0)
                        + real(5, x)
                        + real(6, y)
                        + real(7, z)
                    )
                    return integer(1, home) + integer(2, owner) + integer(3, 2) + blob(4, item)

                for refused in (move(item_id=248), move(y=299.98), move(x=float("nan"))):
                    client.send(12712, refused)
                    self.flush_commands(client)
                    self.flush_commands(visitor)

                client.send(12712, example_body(12712, "off_grid"))
                self.flush_commands(client)
                self.flush_commands(visitor)
                self.assertEqual(move(), example_body(12712, "move_lamp"))
                client.send(12712, example_body(12712, "move_lamp"))
                self.assertEqual(self.take_body(client, 10971), example_body(10971, "lamp_moved"))
                self.assertEqual(self.take_body(visitor, 10971), example_body(10971, "lamp_moved"))

            with closing(game.world.connect()) as database:
                saved = local_campaign.load(database, owner, 0).data["plot"]["objects"]
                self.assertEqual(
                    saved, [{"kind": "furniture", "furniture_id": 247, "cell": [1, 0], "level": 1, "guid": 1}]
                )

    def expect_home_layout(self, client, home, role, *, acknowledge=False, owner_name=None):
        """Decode the native scene home synchronization and its placed elements.

        Args:
            client: Loopback TCP client receiving the snapshot.
            home: Expected persistent home GUID.
            role: Expected master of the scene home.
            acknowledge: Send the scene acknowledgment that initiates the snapshot.
            owner_name: Optional canonical owner name in the snapshot.

        Returns:
            Object GUIDs mapped to their three coordinates.
        """
        if acknowledge:
            client.send(10276, integer(1, 1))
            client.send(1)
        fields = self.take(client, 12510, repeated=True)
        snapshot = [(key, value) for key, value in fields if key != 20 and (owner_name is not None or key != 4)]
        expected = [(1, 2), (2, home), (3, role)]
        if owner_name is not None:
            expected.append((4, owner_name.encode("utf-8")))
        expected.append((48, 1))
        self.assertEqual(snapshot, expected)
        layout = {}
        for tag, payload in fields:
            if tag == 20:
                element = dict(scalar_fields(payload, wire_types={1: 0, 2: 0, 3: 0, 4: 5, 5: 5, 6: 5}))
                self.assertEqual((element[2], element[3]), (732403, 0))
                self.assertNotIn(element[1], layout)
                layout[element[1]] = tuple(unpack("<f", element[axis])[0] for axis in (4, 5, 6))
        if acknowledge:
            while (packet := client.receive()) != (2, b""):
                self.assertIsNotNone(packet)
                if packet == (1, b""):
                    client.send(2)
        return layout
