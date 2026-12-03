#!/usr/bin/env python3
"""Run the local world prototype over its loopback JSON API."""

import argparse
from contextlib import closing
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import os
from pathlib import Path
import re
import secrets
import sqlite3
import ssl
from time import monotonic
from unicodedata import normalize


LOCALES = ("CN", "EN", "ES", "FR", "GER", "KR", "PT")
SESSION_SECONDS = 3600
BODY_LIMIT = 4096
GUIDE_ID = "lab-guide"
INTRO_QUEST_ID = "lab-meet-guide"


class WorldHandler(BaseHTTPRequestHandler):
    def log_message(self, format, *args):
        pass

    def reply(self, status, value):
        body = json.dumps(value, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def bearer(self):
        values = self.headers.get_all("Authorization", [])
        if len(values) != 1 or not values[0].isascii():
            return ""
        scheme, _, token = values[0].partition(" ")
        return token if scheme.lower() == "bearer" else ""

    def require_session(self):
        issued = self.server.session
        if (issued and monotonic() < self.server.session_deadline
                and secrets.compare_digest(self.bearer(), issued)):
            return True
        self.reply(401, {"error": "session_required"})
        return False

    def read_body(self):
        lengths = self.headers.get_all("Content-Length", [])
        if len(lengths) != 1 or not re.fullmatch(r"[0-9]{1,10}", lengths[0]):
            self.reply(400, {"error": "invalid_length"})
            return None
        size = int(lengths[0])
        if size > BODY_LIMIT:
            self.reply(413, {"error": "request_too_large"})
            return None
        if self.headers.get("Transfer-Encoding") or self.headers.get_content_type() != "application/json":
            self.reply(415, {"error": "expected_json"})
            return None
        raw = self.rfile.read(size)
        if len(raw) != size:
            self.reply(400, {"error": "incomplete_body"})
            return None
        try:
            body = json.loads(raw.decode("utf-8"))
        except (ValueError, RecursionError):
            body = None
        if not isinstance(body, dict):
            self.reply(400, {"error": "expected_json_object"})
            return None
        return body

    def do_GET(self):
        if self.path == "/bootstrap":
            self.reply(200, {"api_version": 1, "locales": LOCALES, "world": "lab"})
        elif self.path == "/characters":
            if not self.require_session():
                return
            try:
                with closing(self.server.connect()) as database:
                    rows = database.execute("SELECT id, name FROM characters ORDER BY id")
                    characters = [dict(row) for row in rows]
            except sqlite3.Error:
                self.reply(503, {"error": "storage_unavailable"})
                return
            self.reply(200, {"characters": characters})
        else:
            self.reply(404, {"error": "unknown_route"})

    def do_POST(self):
        if self.path == "/session":
            if not secrets.compare_digest(self.bearer(), self.server.access_key):
                self.reply(401, {"error": "invalid_access_key"})
                return
            self.server.session = secrets.token_urlsafe(32)
            self.server.session_deadline = monotonic() + SESSION_SECONDS
            self.server.active_character_id = None
            self.reply(201, {"token": self.server.session, "expires_in": SESSION_SECONDS})
            return
        if self.path not in {"/characters", "/world/enter", "/world/interact"}:
            self.reply(404, {"error": "unknown_route"})
            return
        if not self.require_session():
            return
        body = self.read_body()
        if body is None:
            return
        try:
            if self.path == "/characters":
                self.create_character(body.get("name"))
                return
            character_id = body.get("character_id")
            if type(character_id) is not int or not 0 < character_id < 2**63:
                self.reply(400, {"error": "invalid_character_id"})
            elif self.path == "/world/enter":
                self.enter_world(character_id, body.get("locale"))
            else:
                self.interact(character_id, body.get("npc_id"))
        except sqlite3.Error:
            self.reply(503, {"error": "storage_unavailable"})

    def create_character(self, name):
        if isinstance(name, str):
            name = normalize("NFC", name.strip())
        if not isinstance(name, str) or not 1 <= len(name) <= 32 or not name.isprintable():
            self.reply(400, {"error": "invalid_name"})
            return
        with closing(self.server.connect()) as database:
            try:
                cursor = database.execute(
                    "INSERT INTO characters (name, name_key) VALUES (?, ?)",
                    (name, normalize("NFC", name.casefold())),
                )
            except sqlite3.IntegrityError:
                self.reply(409, {"error": "name_in_use"})
                return
        self.reply(201, {"id": cursor.lastrowid, "name": name})

    def enter_world(self, character_id, locale):
        if locale not in LOCALES:
            self.reply(400, {"error": "unsupported_locale"})
            return
        with closing(self.server.connect()) as database:
            character = database.execute(
                """
                SELECT id, name, EXISTS (
                    SELECT 1 FROM met_guide WHERE character_id = characters.id
                ) AS met_guide
                FROM characters WHERE id = ?
                """,
                (character_id,),
            ).fetchone()
        if character is None:
            self.reply(404, {"error": "character_not_found"})
            return
        self.server.active_character_id = character_id
        self.reply(200, {
            "character": {"id": character["id"], "name": character["name"]},
            "locale": locale,
            "world": "lab",
            "scene": "lab-entry",
            "spawn": [0, 0, 0],
            "npcs": [{"id": GUIDE_ID, "position": [2, 0, 0]}],
            "quest": {"id": INTRO_QUEST_ID, "complete": bool(character["met_guide"])},
        })

    def interact(self, character_id, npc_id):
        if self.server.active_character_id != character_id:
            self.reply(409, {"error": "enter_world_first"})
            return
        if npc_id != GUIDE_ID:
            self.reply(404, {"error": "npc_not_found"})
            return
        with closing(self.server.connect()) as database:
            database.execute("INSERT OR IGNORE INTO met_guide (character_id) VALUES (?)", (character_id,))
        self.reply(200, {"quest": {"id": INTRO_QUEST_ID, "complete": True}})


class LocalWorldServer(HTTPServer):
    def __init__(self, state, access_key, port=8060, tls=None):
        if not re.fullmatch(r"[A-Za-z0-9_-]{32,128}", access_key):
            raise ValueError("PWM_LAB_ACCESS_KEY must contain 32 to 128 URL-safe characters")
        self.state = state
        self.access_key = access_key
        self.tls = tls
        self.session = ""
        self.session_deadline = 0
        self.active_character_id = None
        with closing(self.connect()) as database:
            database.execute("""
                CREATE TABLE IF NOT EXISTS characters (
                    id INTEGER PRIMARY KEY,
                    name TEXT NOT NULL,
                    name_key TEXT NOT NULL UNIQUE
                )
            """)
            database.execute("""
                CREATE TABLE IF NOT EXISTS met_guide (
                    character_id INTEGER PRIMARY KEY REFERENCES characters (id)
                )
            """)
        super().__init__(("127.0.0.1", port), WorldHandler)

    def connect(self):
        database = sqlite3.connect(self.state, timeout=1, isolation_level=None)
        database.row_factory = sqlite3.Row
        database.execute("PRAGMA foreign_keys=ON")
        return database

    def get_request(self):
        client, address = super().get_request()
        client.settimeout(4)
        if self.tls is not None:
            try:
                client = self.tls.wrap_socket(client, server_side=True)
            except OSError:
                client.close()
                raise
        return client, address


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--state", required=True, type=Path, help="SQLite database file")
    parser.add_argument("--port", type=int, default=8060, help="loopback TCP port")
    parser.add_argument("--tls-cert", type=Path, help="certificate for the local service")
    parser.add_argument("--tls-key", type=Path, help="private key for the local service")
    args = parser.parse_args()
    if not 0 <= args.port <= 65535:
        parser.error("--port must be between 0 and 65535")
    if bool(args.tls_cert) != bool(args.tls_key):
        parser.error("--tls-cert and --tls-key are required together")
    context = None
    try:
        if args.tls_cert:
            context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            context.load_cert_chain(args.tls_cert, args.tls_key)
        server = LocalWorldServer(args.state, os.environ.get("PWM_LAB_ACCESS_KEY", ""), args.port, context)
    except (OSError, ValueError, sqlite3.Error) as error:
        parser.error(str(error))
    with server:
        scheme = "https" if context else "http"
        print(f"{scheme}://localhost:{server.server_port}", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
