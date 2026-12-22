import http.client
import json
import shutil
import sqlite3
import ssl
import subprocess
import unittest
from contextlib import closing, contextmanager
from email.message import Message
from io import BytesIO
from pathlib import Path
from select import select
from tempfile import TemporaryDirectory
from unittest.mock import patch

from listeners import running_listeners
from sqlalchemy import event

from pwm.api.local_world import LocalWorldServer, WorldHandler
from pwm.db import accounts

TEST_KEY = "local-test-key-used-only-by-this-suite"


def request(port, method, path, token=None, body=None, host="127.0.0.1", tls=None):
    options = {"timeout": 5}
    connect = http.client.HTTPConnection
    if tls is not None:
        options["context"] = tls
        connect = http.client.HTTPSConnection
    headers = {}
    if token is not None:
        headers["Authorization"] = f"Bearer {token}"
    if body is not None:
        headers["Content-Type"] = "application/json"
        body = json.dumps(body).encode("utf-8")
    connection = connect(host, port, **options)
    try:
        connection.request(method, path, body, headers)
        response = connection.getresponse()
        return response.status, json.loads(response.read())
    finally:
        connection.close()


def short_busy_timeout(connection, *_, milliseconds=10):
    """Report a genuine SQLite lock promptly on each test connection.

    Args:
        connection: SQLite connection available for the test.
        *_: Optional SQLAlchemy checkout callback arguments.
        milliseconds: Maximum time to wait for the real SQLite lock.
    """
    connection.execute(f"PRAGMA busy_timeout = {milliseconds}").close()


@contextmanager
def short_pool_timeout():
    """Use a shorter real QueuePool timeout while running a saturation test."""
    create_engine = accounts.create_engine

    def create_short_pool(*args, **kwargs):
        """Create the normal engine with a short wait for exhausted pooled connections."""
        if "pool_timeout" in kwargs:
            kwargs["pool_timeout"] = 0.02
        return create_engine(*args, **kwargs)

    with patch.object(accounts, "create_engine", create_short_pool):
        yield


class LocalWorldTest(unittest.TestCase):
    def setUp(self):
        self.directory = Path(self.enterContext(TemporaryDirectory()))
        self.database = self.directory / "local.sqlite3"

    @contextmanager
    def serve(self, tls=None):
        """Start a local HTTP or HTTPS world.

        Args:
            tls: Optional TLS configuration.

        Yields:
            The listener port.
        """
        with LocalWorldServer(self.database, TEST_KEY, port=0, tls=tls) as server:
            with running_listeners(server):
                yield server.server_port

    def login(self, port):
        status, response = request(port, "POST", "/session", TEST_KEY)
        self.assertEqual(status, 201)
        self.assertEqual(response["expires_in"], 3600)
        token = response["token"]
        self.assertNotEqual(token, TEST_KEY)
        return token

    def test_denied_json_posts_wait_for_the_body_before_replying(self):
        """Read a complete rejection when the JSON arrives after the headers."""
        body = b'{"name":"Local role"}'
        with self.serve() as port:
            for path, status, error in (
                ("/characters", 401, "session_required"),
                ("/accounts", 404, "unknown_route"),
                ("/unknown", 404, "unknown_route"),
            ):
                with (
                    self.subTest(path=path),
                    closing(http.client.HTTPConnection("127.0.0.1", port, timeout=5)) as connection,
                ):
                    connection.putrequest("POST", path)
                    connection.putheader("Authorization", "Bearer False")
                    connection.putheader("Content-Type", "application/json")
                    connection.putheader("Content-Length", str(len(body)))
                    connection.endheaders()
                    readable, _, _ = select([connection.sock], [], [], 0.25)
                    self.assertFalse(readable, "The server closed the request before receiving the body")
                    connection.send(body)
                    response = connection.getresponse()
                    self.assertEqual((response.status, json.loads(response.read())), (status, {"error": error}))

    def test_denied_post_does_not_read_an_unsupported_body(self):
        """Leave the input untouched when a denied POST cannot be safely drained."""
        cases = (
            (),
            (("Content-Length", "invalid"),),
            (("Content-Length", "2"), ("Content-Length", "2")),
            (("Content-Length", "4097"),),
            (("Content-Length", "2"), ("Transfer-Encoding", "chunked")),
            (("Content-Length", "2"), ("Expect", "100-continue")),
        )
        for headers in cases:
            with self.subTest(headers=headers):
                handler = object.__new__(WorldHandler)
                handler.command = "POST"
                handler.path = "/characters"
                handler.headers = Message()
                handler.headers["Content-Type"] = "application/json"
                for name, value in headers:
                    handler.headers[name] = value
                handler.rfile = BytesIO(b"{}")
                handler.discard_denied_body()
                self.assertEqual(handler.rfile.tell(), 0)

    def test_enters_world_and_retains_character_and_quest_after_restart(self):
        with self.serve() as port:
            status, bootstrap = request(port, "GET", "/bootstrap")
            self.assertEqual(status, 200)
            self.assertEqual(bootstrap["api_version"], 1)
            self.assertIn("EN", bootstrap["locales"])
            self.assertIn("ES", bootstrap["locales"])
            status, _ = request(port, "GET", "/characters")
            self.assertEqual(status, 401)
            token = self.login(port)
            status, character = request(port, "POST", "/characters", token, {"name": " A\u0301lba "})
            self.assertEqual(status, 201)
            self.assertEqual(character["name"], "Álba")
            status, entry = request(
                port, "POST", "/world/enter", token, {"character_id": character["id"], "locale": "ES"}
            )
            self.assertEqual(status, 200)
            self.assertEqual(entry["character"], character)
            self.assertEqual(entry["locale"], "ES")
            self.assertEqual(entry["world"], "lab")
            self.assertEqual(entry.get("scene"), "lab-entry")
            self.assertEqual(entry.get("spawn"), [0, 0, 0])
            self.assertEqual(entry.get("npcs"), [{"id": "lab-guide", "position": [2, 0, 0]}])
            self.assertEqual(entry.get("quest"), {"id": "lab-meet-guide", "complete": False})
            interaction = {"character_id": character["id"], "npc_id": "lab-guide"}
            complete = {"quest": {"id": "lab-meet-guide", "complete": True}}
            for attempt in range(2):
                with self.subTest(attempt=attempt):
                    self.assertEqual(request(port, "POST", "/world/interact", token, interaction), (200, complete))

        with self.serve() as port:
            self.assertEqual(request(port, "GET", "/characters", token)[0], 401)
            token = self.login(port)
            self.assertEqual(request(port, "GET", "/characters", token), (200, {"characters": [character]}))
            status, entry = request(
                port, "POST", "/world/enter", token, {"character_id": character["id"], "locale": "EN"}
            )
            self.assertEqual(status, 200)
            self.assertEqual(entry["character"], character)
            self.assertEqual(entry["locale"], "EN")
            self.assertEqual(entry.get("quest"), complete["quest"])
            status, other = request(port, "POST", "/characters", token, {"name": "Second"})
            self.assertEqual(status, 201)
            status, entry = request(port, "POST", "/world/enter", token, {"character_id": other["id"], "locale": "EN"})
            self.assertEqual(status, 200)
            self.assertFalse(entry["quest"]["complete"])

    def test_interaction_requires_current_character_and_recognized_npc(self):
        with closing(sqlite3.connect(self.database, isolation_level=None)) as database:
            database.execute("""
                CREATE TABLE characters (
                    id INTEGER PRIMARY KEY, name TEXT NOT NULL, name_key TEXT NOT NULL UNIQUE
                )
            """)
            database.execute("INSERT INTO characters VALUES (7, 'Existing', 'existing')")

        with self.serve() as port:
            token = self.login(port)
            route = "/world/interact"
            interaction = {"character_id": 7, "npc_id": "lab-guide"}
            self.assertEqual(request(port, "POST", route, None, interaction)[0], 401)
            self.assertEqual(request(port, "POST", route, token, interaction)[0], 409)
            status, entry = request(port, "POST", "/world/enter", token, {"character_id": 7, "locale": "EN"})
            self.assertEqual(status, 200)
            self.assertEqual(entry["character"], {"id": 7, "name": "Existing"})
            self.assertFalse(entry["quest"]["complete"])

            cases = ((7, "unknown", 404), (8, "lab-guide", 409), (True, "lab-guide", 400))
            for character_id, npc_id, expected in cases:
                with self.subTest(character_id=character_id, npc_id=npc_id):
                    target = {"character_id": character_id, "npc_id": npc_id}
                    self.assertEqual(request(port, "POST", route, token, target)[0], expected)
            new_token = self.login(port)
            self.assertEqual(request(port, "POST", route, token, interaction)[0], 401)
            self.assertEqual(request(port, "POST", route, new_token, interaction)[0], 409)

    def test_rejects_bad_credentials_and_replaced_session(self):
        with self.serve() as port:
            self.assertEqual(request(port, "POST", "/session", "wrong-key")[0], 401)
            self.assertEqual(request(port, "GET", "/characters", TEST_KEY)[0], 401)
            first = self.login(port)
            second = self.login(port)
            self.assertNotEqual(first, second)
            self.assertEqual(request(port, "GET", "/characters", first)[0], 401)
            self.assertEqual(request(port, "GET", "/characters", second)[0], 200)
            with patch("pwm.api.local_world.monotonic", return_value=float("inf")):
                self.assertEqual(request(port, "GET", "/characters", second)[0], 401)

    def test_validates_character_and_world_requests(self):
        with self.serve() as port:
            token = self.login(port)
            status, character = request(port, "POST", "/characters", token, {"name": "First"})
            self.assertEqual(status, 201)
            cases = (
                ("/characters", {"name": "fIRST"}, 409),
                ("/characters", {"name": ""}, 400),
                ("/world/enter", {"character_id": True, "locale": "EN"}, 400),
                ("/world/enter", {"character_id": 2**64, "locale": "EN"}, 400),
                ("/world/enter", {"character_id": character["id"], "locale": "ZZ"}, 400),
                ("/world/enter", {"character_id": character["id"] + 1, "locale": "EN"}, 404),
            )
            for path, body, expected in cases:
                with self.subTest(path=path, expected=expected):
                    self.assertEqual(request(port, "POST", path, token, body)[0], expected)
            self.assertEqual(request(port, "GET", "/characters", token), (200, {"characters": [character]}))

    def test_rejects_oversized_content_length_before_reading_body(self):
        with self.serve() as port:
            token = self.login(port)
            headers = {
                "Authorization": f"Bearer {token}",
                "Content-Type": "application/json",
                "Content-Length": "4097",
            }
            with closing(http.client.HTTPConnection("127.0.0.1", port, timeout=5)) as connection:
                connection.request("POST", "/characters", headers=headers)
                response = connection.getresponse()
                self.assertEqual(response.status, 413)
                self.assertEqual(json.loads(response.read()), {"error": "request_too_large"})

    def test_oversized_json_reply_precedes_bounded_cleanup_of_incoming_data(self):
        """Send 413 first and consume a small in-flight body before closing the connection."""
        for size, expect, consumed in ((4097, False, 4097), (4097, True, 0), (1_000_000, False, 0)):
            with self.subTest(size=size, expect=expect):
                header = b"POST /session HTTP/1.0\r\nContent-Type: application/json\r\n"
                if expect:
                    header += b"Expect: 100-continue\r\n"
                header += f"Content-Length: {size}\r\n\r\n".encode()
                handler = object.__new__(WorldHandler)
                handler.rfile = BytesIO(header + b"x" * 4097)
                handler.wfile = BytesIO()

                def check_reply(status, value):
                    """Check the wire response before reading any of the rejected body."""
                    self.assertEqual(handler.rfile.tell(), len(header))
                    WorldHandler.reply(handler, status, value)

                handler.reply = check_reply
                handler.handle_one_request()
                self.assertIn(b" 413 ", handler.wfile.getvalue())
                self.assertEqual(handler.rfile.tell() - len(header), consumed)

    def test_parser_rejects_incomplete_body(self):
        handler = object.__new__(WorldHandler)
        handler.path = "/characters"
        handler.headers = Message()
        handler.headers["Content-Type"] = "application/json"
        handler.headers["Content-Length"] = "3"
        handler.rfile = BytesIO(b"{}")
        with patch.object(handler, "reply") as reply:
            self.assertIsNone(handler.read_body())
            reply.assert_called_once_with(400, {"error": "incomplete_body"})

    def test_locked_database_returns_json_and_allows_retry(self):
        with LocalWorldServer(self.database, TEST_KEY, port=0) as server, running_listeners(server):
            event.listen(server.account_store.engine, "checkout", short_busy_timeout)
            port = server.server_port
            token = self.login(port)
            with closing(sqlite3.connect(self.database, isolation_level=None)) as database:
                database.execute("BEGIN EXCLUSIVE")
                try:
                    result = request(port, "POST", "/characters", token, {"name": "Retry"})
                    characters = request(port, "GET", "/characters", token)
                except (TimeoutError, http.client.RemoteDisconnected):
                    self.fail("Expected a JSON response while storage was unavailable")
                self.assertEqual(result, (503, {"error": "storage_unavailable"}))
                self.assertEqual(characters, (503, {"error": "storage_unavailable"}))
            self.assertEqual(request(port, "POST", "/characters", token, {"name": "Retry"})[0], 201)

    @unittest.skipUnless(shutil.which("openssl"), "OpenSSL is needed for the loopback TLS fixture")
    def test_tls_verifies_the_service_name(self):
        certificate = self.directory / "localhost.pem"
        key = self.directory / "localhost.key"
        subprocess.run(
            [
                "openssl",
                "req",
                "-x509",
                "-newkey",
                "rsa:2048",
                "-nodes",
                "-days",
                "1",
                "-subj",
                "/CN=localhost",
                "-addext",
                "subjectAltName=DNS:localhost",
                "-keyout",
                str(key),
                "-out",
                str(certificate),
            ],
            check=True,
            capture_output=True,
        )
        server_context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        server_context.load_cert_chain(certificate, key)
        client_context = ssl.create_default_context(cafile=str(certificate))
        with self.serve(tls=server_context) as port:
            self.assertEqual(request(port, "GET", "/bootstrap", host="localhost", tls=client_context)[0], 200)
            with self.assertRaises(ssl.SSLCertVerificationError):
                request(port, "GET", "/bootstrap", tls=client_context)
            with self.assertRaises(ssl.SSLCertVerificationError):
                request(port, "GET", "/bootstrap", host="localhost", tls=ssl.create_default_context())

    def test_scene_chat_requires_a_live_entered_session_and_keeps_recent_text_in_memory(self):
        """Reject invalid messages and keep only the latest in-process chat text."""
        route = "/world/chat"
        with self.serve() as port:
            self.assertEqual(request(port, "GET", route), (401, {"error": "session_required"}))
            token = self.login(port)
            self.assertEqual(request(port, "GET", route, token), (409, {"error": "enter_world_first"}))
            self.assertEqual(
                request(port, "POST", route, token, {"text": "Hello"}), (409, {"error": "enter_world_first"})
            )
            status, role = request(port, "POST", "/characters", token, {"name": "Chatter"})
            self.assertEqual(status, 201)
            entry = {"character_id": role["id"], "locale": "EN"}
            self.assertEqual(request(port, "POST", "/world/enter", token, entry)[0], 200)
            for value in (None, [], "  ", "Split\nline", "x" * 257, "\ud800"):
                with self.subTest(value=value):
                    self.assertEqual(
                        request(port, "POST", route, token, {"text": value}), (400, {"error": "invalid_chat_text"})
                    )
            self.assertEqual(request(port, "GET", route, token), (200, {"messages": []}))

            for index in range(65):
                self.assertEqual(request(port, "POST", route, token, {"text": f"Message {index}"})[0], 201)
            status, history = request(port, "GET", route, token)
            self.assertEqual(status, 200)
            self.assertEqual(
                [message["text"] for message in history["messages"]], [f"Message {index}" for index in range(1, 65)]
            )
            self.assertEqual(request(port, "DELETE", "/session", token)[0], 200)
            self.assertEqual(request(port, "GET", route, token), (401, {"error": "session_required"}))

        with self.serve() as port:
            token = self.login(port)
            self.assertEqual(request(port, "POST", "/world/enter", token, entry)[0], 200)
            self.assertEqual(request(port, "GET", route, token), (200, {"messages": []}))
