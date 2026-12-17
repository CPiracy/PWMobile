"""Verify the synthetic TOTP clock without a network or authentication data."""

import unittest
from types import SimpleNamespace
from unittest.mock import patch

from serve import ClientHandler, install_pair_clock


class PairClockTest(unittest.TestCase):
    """The paired lesson advances once, only after an accepted confirmation."""

    def test_committed_confirmation_starts_one_interval(self):
        """Ignore unrelated replies and hold the next sample for one full step."""
        world = SimpleNamespace()
        install_pair_clock(world)
        handler = object.__new__(world.RequestHandlerClass)
        handler.server = world
        with patch("serve.monotonic") as clock, patch.object(ClientHandler, "reply") as reply:
            clock.return_value = 10
            handler.path = "/session"
            handler.reply(201, {})
            handler.path = "/session/totp"
            handler.reply(401, {})
            clock.return_value = 100
            self.assertEqual(world.clock() // 30, 1)
            handler.reply(201, {})
            clock.return_value = 129.999
            self.assertEqual(world.clock() // 30, 1)
            clock.return_value = 130
            self.assertEqual(world.clock() // 30, 2)
            handler.reply(201, {})
            self.assertEqual(world.clock() // 30, 2)
            clock.return_value = 1000
            self.assertEqual(world.clock() // 30, 2)
            self.assertEqual(reply.call_count, 4)

    def test_report_only_known_paths_and_status(self):
        """Omit query strings, unknown paths and payloads from the lesson timeline."""
        world = SimpleNamespace()
        install_pair_clock(world)
        handler = object.__new__(world.RequestHandlerClass)
        with patch("builtins.print") as output:
            for handler.path in ("/session?debug=example", "/unknown", "/session/ticket?ignored"):
                handler.log_request(404)
            output.assert_not_called()
            handler.path = "/session/ticket"
            handler.log_request(201)
            output.assert_called_once()
            tag, stamp, path, status = output.call_args.args
            self.assertEqual((tag, path, status), ("REPLY", "/session/ticket", 201))
            self.assertIsInstance(stamp, int)
