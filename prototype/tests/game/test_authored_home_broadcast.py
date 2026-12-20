"""Focused live-room tests for authored home building updates."""

import unittest
from contextlib import ExitStack, closing
from functools import partial

import test_authored_home as home_tests
import test_global_game as game_tests
from loopback_client import assert_game_config
from protocol.fixture_fields import blob, integer, real, scalar_fields

from pwm.game.global_game import GlobalGameServer


class HomeUpdateTest(unittest.TestCase):
    setUp = game_tests.GlobalGameTest.setUp
    serve = game_tests.GlobalGameTest.serve
    connect = game_tests.GlobalGameTest.connect
    ticket = game_tests.GlobalGameTest.ticket
    take_body = game_tests.GlobalGameTest.take_body
    take = game_tests.GlobalGameTest.take
    create = game_tests.GlobalGameTest.create
    flush_commands = game_tests.GlobalGameTest.flush_commands
    select = home_tests.AuthoredHomeTest.select
    assigned_home = home_tests.AuthoredHomeTest.assigned_home
    expect_scene = home_tests.AuthoredHomeTest.expect_scene
    acknowledge = home_tests.AuthoredHomeTest.acknowledge
    expect_home_layout = home_tests.AuthoredHomeTest.expect_home_layout
    set_guest_access = home_tests.AuthoredHomeTest.set_guest_access

    def test_committed_move_reaches_only_active_admitted_home_guests(self):
        """Publish an owner's committed move to admitted guests in that home."""
        factory = partial(
            GlobalGameServer, home_scene=home_tests.HOME, scene_players=True, home_min_level=home_tests.MIN_LEVEL
        )
        accounts = game_tests.ACCOUNTS | {"third": "home-update-third-account-key-123456789"}
        access_keys = {
            "local": game_tests.TEST_KEY,
            "second": game_tests.OTHER_KEY,
            "third": accounts["third"],
        }
        serve = partial(
            self.serve,
            home_tests.START,
            game_factory=factory,
            starting_stats=game_tests.LAB_STARTING_STATS,
            accounts=accounts,
        )
        identities = (("local", "PlanOwner"), ("second", "PlanGuest"), ("third", "OtherHomeOwner"))

        with serve() as (web, game):
            roles = {}
            for key, name in identities:
                _, ticket = self.ticket(web, access_keys[key])
                with self.connect(game, ticket) as client:
                    self.take(client, 10003)
                    roles[key] = self.create(client, name)
                    assert_game_config(self, client, home_tests.CONFIG)
                    self.expect_scene(client, roles[key], home_tests.START)
                    self.acknowledge(client)

            with closing(game.world.connect()) as database, database:
                database.executemany(
                    "UPDATE global_role_stats SET level = ? WHERE character_id = ?",
                    ((home_tests.MIN_LEVEL, role) for role in roles.values()),
                )

            homes = {}
            host_token = None
            for key, _ in identities:
                token, ticket = self.ticket(web, access_keys[key])
                if key == "local":
                    host_token = token
                with self.connect(game, ticket) as client:
                    self.select(client, roles[key])
                    homes[key] = self.assigned_home(client, roles[key])
                    self.expect_scene(client, roles[key], home_tests.START)
                    client.send(11866, integer(1, roles[key]))
                    self.flush_commands(client)
            self.assertEqual(len(set(homes.values())), 3)

            host = roles["local"]
            guest = roles["second"]
            home = homes["local"]
            with closing(game.world.connect()) as database, database:
                campaign = home_tests.local_campaign.load(database, host, 0)
                campaign.data["plot"] = {
                    "objects": [
                        {"kind": "waypost", "cell": [0, 0], "level": 2},
                        {"kind": "waypost", "cell": [2, 1], "level": 1},
                    ]
                }
                home_tests.local_campaign.save(database, host, campaign)
            self.set_guest_access(web, host_token, host, guest, allowed=True)

            sessions = {key: self.ticket(web, access_keys[key]) for key, _ in identities}
            tokens = {key: ticket for key, (_, ticket) in sessions.items()}
            with ExitStack() as stack:
                clients = {key: stack.enter_context(self.connect(game, tokens[key])) for key, _ in identities}

                def enter(key, target_home, owner):
                    """Enter one role into its permitted home instance."""
                    client = clients[key]
                    role = roles[key]
                    self.select(client, role)
                    self.assigned_home(client, role)
                    self.expect_scene(client, role, home_tests.START)
                    self.acknowledge(client)
                    client.send(11866, integer(1, target_home))
                    self.expect_scene(client, role, home_tests.HOME, instance=owner)
                    return self.expect_home_layout(client, target_home, owner, acknowledge=True)

                before = enter("local", home, host)
                self.assertEqual(enter("second", home, host), before)
                enter("third", homes["third"], roles["third"])
                (moving,) = [guid for guid, point in before.items() if point == (11.0, 7.0, 81.0)]

                def move(x, z):
                    """Build one saved building move request.

                    Args:
                        x: Destination coordinate on the home grid.
                        z: Destination depth on the home grid.

                    Returns:
                        Request body and its encoded building record.
                    """
                    item = (
                        integer(1, moving)
                        + integer(2, 732403)
                        + integer(3, 2)
                        + integer(4, 0)
                        + real(5, x)
                        + real(6, 7.0)
                        + real(7, z)
                    )
                    return integer(1, home) + integer(2, host) + integer(3, 2) + blob(4, item), item

                def updates(key):
                    """Collect building updates before the role's heartbeat reply.

                    Args:
                        key: Role key identifying the receiving client.

                    Returns:
                        Decoded building updates in delivery order.
                    """
                    client = clients[key]
                    client.send(1)
                    result = []
                    while True:
                        packet = client.receive()
                        self.assertIsNotNone(packet)
                        if packet == (2, b""):
                            return result
                        if packet == (1, b""):
                            client.send(2)
                        elif packet[0] == 10971:
                            result.append(list(scalar_fields(packet[1])))

                client = clients["local"]
                request, item = move(12.0, 82.0)
                client.send(12712, request)
                expected = [(2, home), (3, 2), (4, item)]
                self.assertEqual(updates("local"), [expected])
                self.assertEqual(updates("second"), [expected])
                self.assertEqual(updates("third"), [])

                forged, _ = move(12.0, 81.0)
                with closing(game.world.connect()) as database:
                    saved_plot = home_tests.local_campaign.load(database, host, int(game.world.clock())).data["plot"]
                clients["second"].send(12712, forged)
                self.assertEqual(updates("second"), [])
                with closing(game.world.connect()) as database:
                    self.assertEqual(
                        home_tests.local_campaign.load(database, host, int(game.world.clock())).data["plot"],
                        saved_plot,
                    )
                self.set_guest_access(web, sessions["local"][0], host, guest, allowed=False)
                client.send(12712, forged)
                self.assertEqual(len(updates("local")), 1)
                self.assertEqual(updates("second"), [])
