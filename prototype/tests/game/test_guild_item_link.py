"""Exercise item tooltips sent through ordinary Guild chat."""

import unittest
from contextlib import ExitStack, closing
from functools import partial

import test_authored_meridians
import test_global_game as fixture

from pwm.game.global_game import GlobalGameServer
from pwm.protocol.global_wire import blob, integer, scalar_fields


class GuildItemLinkTest(unittest.TestCase):
    setUp = fixture.GlobalGameTest.setUp
    serve = fixture.GlobalGameTest.serve
    connect = fixture.GlobalGameTest.connect
    ticket = fixture.GlobalGameTest.ticket
    take_body = fixture.GlobalGameTest.take_body
    take = fixture.GlobalGameTest.take
    create = fixture.GlobalGameTest.create
    read_scene = fixture.GlobalGameTest.read_scene
    replies = test_authored_meridians.AuthoredMeridianTest.replies

    def test_only_live_guild_members_can_receive_and_open_an_owned_item(self):
        third_key = "guild-item-link-outsider-fixture"
        bag = {"slots": 4, "items": {"6000": {"max_stack": 5, "bound": True}}}
        with (
            self.serve(
                accounts=fixture.ACCOUNTS | {"third": third_key},
                bag=bag,
                game_factory=partial(GlobalGameServer, scene_players=True),
            ) as (web, game),
            ExitStack() as stack,
        ):
            tokens, tickets = zip(*(self.ticket(web, key) for key in (fixture.TEST_KEY, fixture.OTHER_KEY, third_key)))
            clients = tuple(stack.enter_context(self.connect(game, ticket)) for ticket in tickets)
            author, reader, outsider = clients
            roles = []
            for client, token, name in zip(clients, tokens, ("GuildLinkA", "GuildLinkB", "GuildLinkC")):
                self.take(client, 10003)
                role = self.create(client, name, profession=4)
                self.read_scene(client, role)
                status, state = fixture.request(
                    web.server_port, "POST", "/world/enter", token, {"character_id": role, "locale": "EN"}
                )
                self.assertEqual(status, 200, state)
                client.send(10276, integer(1, 1))
                self.replies(client)
                roles.append(role)
            for client in clients:
                self.replies(client)

            def guild_action(index, action, **fields):
                status, state = fixture.request(
                    web.server_port, "POST", "/world/guild", tokens[index], {"action": action} | fields
                )
                self.assertEqual(status, 200, state)
                return state

            guild = guild_action(0, "create", name="Link Guild")["guild"]["id"]
            guild_action(0, "invite", target=roles[1])
            guild_action(1, "accept", guild_id=guild)
            self.assertTrue(game.grant_item("local", roles[0], 6000, 1))
            self.replies(author)
            self.replies(reader)
            with closing(web.connect()) as database:
                guid = database.execute("SELECT guid FROM global_bag WHERE character_id = ?", (roles[0],)).fetchone()[0]

            label = b"<a^Healing Pill^a>"

            def link(item_guid):
                """Encode the ordinary item metadata on the Guild channel."""
                return (
                    blob(1, label) + integer(2, 3) + blob(10, integer(1, 0) + integer(3, item_guid) + integer(4, 6000))
                )

            author.send(10879, link(guid + 1))
            self.assertEqual(self.replies(author), [])
            self.assertEqual(self.replies(reader), [])
            author.send(10879, link(guid))
            pairs = []
            for member in (author, reader):
                message = self.take(member, 12560)
                self.assertEqual((message[1], message[2]), (label, 3))
                info = list(scalar_fields(message[10]))
                self.assertEqual(info[:3], [(1, 0), (3, guid), (4, 6000)])
                pairs.append([value for field, value in info if field == 5])
            self.assertNotEqual(*pairs)
            self.assertEqual(self.replies(outsider), [])
            first, second = pairs[1]
            download = integer(1, 0) + integer(2, first) + integer(4, second)
            outsider.send(10776, download)
            self.assertEqual(self.replies(outsider), [])
            reader.send(10776, download)
            item = self.take(reader, 10253)[1]
            self.assertEqual(dict(scalar_fields(item)), {1: 6000, 2: guid, 3: 1, 4: 1})

            with closing(web.connect()) as database:
                database.execute("INSERT INTO local_chat_blocks VALUES (?, ?)", (roles[1], roles[0]))
            author.send(10879, link(guid))
            self.take(author, 12560)
            self.assertEqual(self.replies(reader), [])
            with closing(web.connect()) as database:
                database.execute("DELETE FROM local_chat_blocks WHERE recipient_id = ?", (roles[1],))
            guild_action(1, "leave")
            self.replies(reader)
            reader.send(10776, download)
            self.assertEqual(self.replies(reader), [])
