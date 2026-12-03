from contextlib import closing, contextmanager
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
from threading import Thread
import unittest

from local_world import LocalWorldServer
from test_local_world import TEST_KEY, request


class CampaignTest(unittest.TestCase):
    endpoint_port = 0

    def setUp(self):
        directory = Path(self.enterContext(TemporaryDirectory()))
        self.database = directory / "campaign.sqlite3"
        self.now = 2_000
        self.sequence = 0

    @contextmanager
    def serve(self):
        with LocalWorldServer(self.database, TEST_KEY, port=self.endpoint_port) as server:
            server.clock = lambda: self.now
            self.port = server.server_port
            thread = Thread(target=server.serve_forever)
            thread.start()
            try:
                status, session = request(self.port, "POST", "/session", TEST_KEY)
                self.assertEqual(status, 201)
                self.token = session["token"]
                yield
            finally:
                server.shutdown()
                thread.join()

    def create(self, name):
        status, character = request(self.port, "POST", "/characters", self.token, {"name": name})
        self.assertEqual(status, 201)
        return character["id"]

    def enter(self, character, locale="EN"):
        self.character = character
        status, entry = request(
            self.port, "POST", "/world/enter", self.token,
            {"character_id": character, "locale": locale, "resource_revision": "lab-2"},
        )
        self.assertEqual(status, 200, entry)
        self.assertEqual(entry["locale"], locale)
        return entry["campaign"]

    def command(self, action, target=None, *, status=200, key=None, **extra):
        self.sequence += 1
        result, response = request(
            self.port, "POST", "/world/action", self.token,
            {
                "character_id": self.character,
                "request_id": key if key is not None else f"step-{self.sequence}",
                "action": action,
                "target": target,
                **extra,
            },
        )
        self.assertEqual(result, status, response)
        return response["campaign"] if result == 200 else response

    def walk(self, *coordinates):
        for x in coordinates:
            self.command("move", [x, 0, 0])

    def finish_field(self):
        self.command("talk", "lab-guide")
        self.command("accept", "field-study")
        self.command("accept", "field-log")
        self.command("turn_in", "field-study", status=409)
        self.walk(1, 2, 3, 4)
        self.command("travel", "field-path")
        self.walk(1)
        gathered = self.command("gather", "reed-bank", key="first-gather")
        self.assertEqual(self.command("gather", "reed-bank", key="first-gather"), gathered)
        self.command("gather", "reed-bank", status=409)
        self.walk(2)
        self.command("use_skill", "field-mote", skill="spark")
        self.command("use_skill", "field-mote", skill="spark", status=409)
        self.walk(3)
        self.command("use_skill", "field-mote", skill="strike")
        self.walk(2, 1, 0)
        self.command("travel", "entry-path")
        self.walk(3, 2)
        rewarded = self.command("turn_in", "field-study", key="field-reward")
        self.assertEqual(rewarded["quests"]["field-study"]["status"], "complete")
        self.assertEqual(rewarded["items"]["copper-tool"], 1)
        self.assertNotIn("reed", self.command("turn_in", "field-log")["items"])
        self.command("equip", "copper-tool")
        return rewarded

    def reach_vault(self):
        self.command("accept", "vault-trial")
        self.walk(3, 4)
        self.command("travel", "field-path")
        self.walk(1, 2, 3, 4, 5, 6)
        return self.command("travel", "vault-gate")

    def test_story_to_vault_and_restart(self):
        with self.serve():
            avatar = self.create("Field Cartographer")
            state = self.enter(avatar)
            self.assertEqual(state["scene"], "lab-entry")
            self.command("accept", "field-study", status=409)
            self.command("accept", "vault-trial", status=409)
            field_reward = self.finish_field()
            state = self.reach_vault()
            self.assertEqual(state["instance"]["phase"], "entry")
            self.assertEqual([monster["id"] for monster in state["monsters"]], ["vault-sentinel"])
            self.walk(1, 2, 3)
            self.command("move", [4, 0, 0], status=409)
            self.command("use_skill", "vault-keeper", skill="spark", status=404)
            state = self.command("use_skill", "vault-sentinel", skill="strike")
            self.assertEqual(state["instance"]["phase"], "warden")
            self.walk(4)
            self.command("use_skill", "vault-keeper", skill="strike")
            state = self.command("use_skill", "vault-keeper", skill="strike")
            self.assertEqual(state["last_instance"]["status"], "cleared")
            self.walk(3, 2, 1, 0)
            self.command("travel", "vault-exit")
            self.walk(5, 4, 3, 2, 1, 0)
            self.command("travel", "entry-path")
            self.walk(3, 2)
            settled = self.command("turn_in", "vault-trial", key="vault-reward")
            self.assertGreaterEqual(settled["level"], 3)
            self.assertEqual(settled["quests"]["vault-trial"]["status"], "complete")

        with self.serve():
            reloaded = self.enter(avatar, "ES")
            for name in ("scene", "position", "coins", "items", "quests", "last_instance"):
                self.assertEqual(reloaded[name], settled[name], name)
            self.assertEqual(self.command("turn_in", "vault-trial", key="vault-reward"), settled)
            self.assertEqual(self.command("turn_in", "field-study", key="field-reward"), field_reward)
            self.command("turn_in", "vault-trial", status=409)

    def test_instance_timeout_survives_restart_and_a_new_instance_is_distinct(self):
        with self.serve():
            avatar = self.create("First")
            self.enter(avatar)
            self.finish_field()
            first = self.reach_vault()["instance"]
            other = self.create("Second")
            self.assertIsNone(self.enter(other)["instance"])
            resumed = self.enter(avatar)["instance"]
            self.assertEqual(resumed, first)

        self.now += 90
        with self.serve():
            expired = self.enter(avatar)
            self.assertEqual(expired["scene"], "lab-field")
            self.assertIsNone(expired["instance"])
            self.assertEqual(expired["last_instance"]["status"], "timeout")
            self.assertEqual(expired["last_instance"]["id"], first["id"])
            second = self.command("travel", "vault-gate")["instance"]
            self.assertNotEqual(second["id"], first["id"])
            state = self.command("travel", "vault-exit")
            self.assertEqual(state["last_instance"]["status"], "abandoned")
            self.assertIsNone(self.enter(other)["instance"])

    def test_world_revision_range_requests_and_respawn(self):
        with self.serve():
            avatar = self.create("Scout")
            status, bootstrap = request(self.port, "GET", "/bootstrap")
            self.assertEqual((status, bootstrap["resource_revision"]), (200, "lab-2"))
            status, catalog = request(self.port, "GET", "/world/catalog")
            self.assertEqual((status, catalog["revision"]), (200, "lab-2"))
            self.assertIn("lab-vault", catalog["scenes"])
            status, _ = request(
                self.port, "POST", "/world/enter", self.token,
                {"character_id": avatar, "locale": "EN", "resource_revision": "old"},
            )
            self.assertEqual(status, 409)
            self.enter(avatar)
            self.command("move", [4, 0, 0], status=409)
            self.command("move", [1, 1, 0], status=400)
            self.command("move", [1, 0, 0], key="move-once")
            self.command("move", [2, 0, 0], key="move-once", status=409)
            self.command("move", [1, 0, 1], status=409)
            self.walk(2, 3, 4)
            self.command("travel", "field-path")
            purchased = self.command("buy", "tonic")
            self.assertEqual(purchased["items"]["tonic"], 2)
            self.command("use_skill", "field-mote", skill="spark", status=409)
            self.walk(1, 2, 3, 4, 5, 6)
            self.command("travel", "vault-gate", status=409)
            self.walk(5, 4, 3)
            for _ in range(6):
                state = self.command("wait")
            self.assertEqual(state["health"], 0)
            self.command("move", [2, 0, 0], status=409)
            recovered = self.command("respawn")
            self.assertEqual(recovered["scene"], "lab-entry")
            self.assertEqual(recovered["health"], recovered["max_health"])
            self.assertEqual(recovered["items"]["tonic"], 2)

    def test_expiry_during_action_and_defeat_in_vault(self):
        with self.serve():
            avatar = self.create("Vault Scout")
            self.enter(avatar)
            self.finish_field()
            first = self.reach_vault()["instance"]
            self.now += 60
            status, response = request(self.port, "POST", "/world/action", self.token, {
                "character_id": avatar, "request_id": "expired-move", "action": "move", "target": [1, 0, 0],
            })
            self.assertEqual((status, response["event"]), (200, "instance_timeout"))
            state = response["campaign"]
            self.assertEqual(state["scene"], "lab-field")
            self.assertEqual(state["last_instance"], {"id": first["id"], "status": "timeout"})
            self.assertEqual(state["position"], [6, 0, 0])

            second = self.command("travel", "vault-gate")
            self.walk(1, 2)
            for _ in range((second["health"] + 1) // 2):
                state = self.command("wait")
            self.assertEqual(state["last_instance"], {"id": second["instance"]["id"], "status": "defeated"})
            self.assertEqual(state["health"], 0)
            respawned = self.command("respawn")
            self.assertEqual(respawned["scene"], "lab-entry")
            self.assertIsNone(respawned["instance"])

    def test_inventory_trade_and_resource_use(self):
        with self.serve():
            avatar = self.create("Trader")
            self.enter(avatar)
            self.command("buy", "tonic", status=404)
            self.walk(1, 2, 3, 4)
            self.command("travel", "field-path")
            bought = self.command("buy", "tonic")
            self.assertEqual(bought["coins"], 2)
            self.command("buy", "tonic", status=409)
            self.command("use_item", "tonic", status=409)
            self.walk(1)
            self.command("gather", "reed-bank")
            sold = self.command("sell", "reed")
            self.assertEqual(sold["coins"], 3)
            self.assertNotIn("reed", sold["items"])
            self.command("sell", "reed", status=409)
            self.walk(2)
            hurt = self.command("use_skill", "field-mote", skill="spark")
            self.assertLess(hurt["health"], hurt["max_health"])
            healed = self.command("use_item", "tonic")
            self.assertEqual(healed["health"], healed["max_health"])
            self.assertEqual(healed["items"]["tonic"], 1)
            self.assertEqual(self.command("wait")["energy"], hurt["energy"] + 1)

    def test_failed_command_receipt_rolls_back_the_game_state(self):
        with self.serve():
            avatar = self.create("Keeper")
            self.enter(avatar)
            self.walk(1, 2, 3, 4)
            self.command("travel", "field-path")
            self.walk(1)
            with closing(sqlite3.connect(self.database, isolation_level=None)) as database:
                database.execute("""
                    CREATE TRIGGER reject_receipt BEFORE INSERT ON campaign_requests
                    WHEN NEW.request_id = 'gather-retry'
                    BEGIN SELECT RAISE(ABORT, 'fixture rejects receipt'); END
                """)
                self.command("gather", "reed-bank", key="gather-retry", status=503)
                state = self.enter(avatar)
                self.assertNotIn("reed", state["items"])
                self.assertTrue(state["nodes"][0]["available"])
                database.execute("DROP TRIGGER reject_receipt")

            state = self.command("gather", "reed-bank", key="gather-retry")
            self.assertEqual(state["items"]["reed"], 1)
            self.assertEqual(self.command("gather", "reed-bank", key="gather-retry"), state)

    def test_action_session_scope_and_input_validation(self):
        with self.serve():
            avatar = self.create("First")
            other = self.create("Second")
            self.enter(avatar)
            for identity, token, result in ((other, self.token, 409), (avatar, None, 401)):
                with self.subTest(identity=identity):
                    status, _ = request(self.port, "POST", "/world/action", token, {
                        "character_id": identity, "request_id": "scope", "action": "move", "target": [1, 0, 0],
                    })
                    self.assertEqual(status, result)
            for action, target, key in (("move", [True, 0, 0], "key"), ("talk", "lab-guide", "bad key"),
                                        ("unknown", "lab-guide", "key")):
                with self.subTest(action=action, key=key):
                    self.command(action, target, key=key, status=400)
            first = self.command("move", [1, 0, 0], key="same")
            self.assertEqual(self.enter(other)["position"], [0, 0, 0])
            self.command("move", [0, 0, 1], key="same")
            self.assertEqual(self.enter(avatar)["position"], first["position"])
