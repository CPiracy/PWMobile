from contextlib import closing, contextmanager
from email.message import Message
import http.client
from io import BytesIO
import json
from pathlib import Path
import shutil
import sqlite3
import ssl
import subprocess
from tempfile import TemporaryDirectory
from threading import Thread
import unittest
from unittest.mock import patch

from local_world import LocalWorldServer, WorldHandler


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


class LocalWorldTest(unittest.TestCase):
    def setUp(self):
        self.directory = Path(self.enterContext(TemporaryDirectory()))
        self.database = self.directory / "local.sqlite3"

    @contextmanager
    def serve(self, tls=None):
        with LocalWorldServer(self.database, TEST_KEY, port=0, tls=tls) as server:
            thread = Thread(target=server.serve_forever)
            thread.start()
            try:
                yield server.server_port
            finally:
                server.shutdown()
                thread.join()

    def login(self, port):
        status, response = request(port, "POST", "/session", TEST_KEY)
        self.assertEqual(status, 201)
        self.assertEqual(response["expires_in"], 3600)
        token = response["token"]
        self.assertNotEqual(token, TEST_KEY)
        return token

    def test_enters_world_and_retains_character_after_restart(self):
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
            status, entry = request(port, "POST", "/world/enter", token, {"character_id": character["id"], "locale": "ES"})
            self.assertEqual(status, 200)
            self.assertEqual(entry["character"], character)
            self.assertEqual(entry["locale"], "ES")
            self.assertEqual(entry["world"], "lab")
            self.assertEqual(entry.get("scene"), "lab-entry")
            self.assertEqual(entry.get("spawn"), [0, 0, 0])

        with self.serve() as port:
            self.assertEqual(request(port, "GET", "/characters", token)[0], 401)
            token = self.login(port)
            self.assertEqual(request(port, "GET", "/characters", token), (200, {"characters": [character]}))
            status, entry = request(port, "POST", "/world/enter", token, {"character_id": character["id"], "locale": "EN"})
            self.assertEqual(status, 200)
            self.assertEqual(entry["character"], character)
            self.assertEqual(entry["locale"], "EN")

    def test_rejects_bad_credentials_and_replaced_session(self):
        with self.serve() as port:
            self.assertEqual(request(port, "POST", "/session", "wrong-key")[0], 401)
            self.assertEqual(request(port, "GET", "/characters", TEST_KEY)[0], 401)
            first = self.login(port)
            second = self.login(port)
            self.assertNotEqual(first, second)
            self.assertEqual(request(port, "GET", "/characters", first)[0], 401)
            self.assertEqual(request(port, "GET", "/characters", second)[0], 200)
            with patch("local_world.monotonic", return_value=float("inf")):
                self.assertEqual(request(port, "GET", "/characters", second)[0], 401)

    def test_validates_character_and_world_requests(self):
        with self.serve() as port:
            token = self.login(port)
            status, character = request(port, "POST", "/characters", token, {"name": "First"})
            self.assertEqual(status, 201)
            cases = (
                ("/characters", {"name": "fIRST"}, 409),
                ("/characters", {"name": ""}, 400),
                ("/characters", {"name": "x" * 5000}, 413),
                ("/world/enter", {"character_id": True, "locale": "EN"}, 400),
                ("/world/enter", {"character_id": 2**64, "locale": "EN"}, 400),
                ("/world/enter", {"character_id": character["id"], "locale": "ZZ"}, 400),
                ("/world/enter", {"character_id": character["id"] + 1, "locale": "EN"}, 404),
            )
            for path, body, expected in cases:
                with self.subTest(path=path, expected=expected):
                    self.assertEqual(request(port, "POST", path, token, body)[0], expected)
            self.assertEqual(request(port, "GET", "/characters", token), (200, {"characters": [character]}))

    def test_parser_rejects_incomplete_body(self):
        handler = object.__new__(WorldHandler)
        handler.headers = Message()
        handler.headers["Content-Type"] = "application/json"
        handler.headers["Content-Length"] = "3"
        handler.rfile = BytesIO(b"{}")
        with patch.object(handler, "reply") as reply:
            self.assertIsNone(handler.read_body())
            reply.assert_called_once_with(400, {"error": "incomplete_body"})

    def test_locked_database_returns_json_and_allows_retry(self):
        with self.serve() as port:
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
            ["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1",
             "-subj", "/CN=localhost", "-addext", "subjectAltName=DNS:localhost",
             "-keyout", str(key), "-out", str(certificate)],
            check=True, capture_output=True,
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
