#!/usr/bin/env python3
"""Exercise Global 1.799.0 login and role creation in an isolated Android lab."""

import argparse
import http.client
import json
from pathlib import Path
import secrets
import socket
from socketserver import BaseRequestHandler, TCPServer
import ssl
import struct
from tempfile import TemporaryDirectory
from threading import Thread
from time import monotonic
import zlib

from local_world import LocalWorldServer


HEADER = struct.Struct("!IH")
SESSION = 10001
LOGIN = 10002
LOGIN_RESULT = 10003
CREATE_ROLE = 10004
CREATE_ROLE_RESULT = 10005
MAX_FRAME = 256 * 1024


def report(event, **details):
    print(json.dumps({"event": event, **details}), flush=True)


class LoopbackHTTPS(http.client.HTTPSConnection):
    def connect(self):
        connection = socket.create_connection(("127.0.0.1", self.port), self.timeout)
        try:
            self.sock = self._context.wrap_socket(connection, server_hostname=self.host)
        except OSError:
            connection.close()
            raise


def request(port, tls, host, method, path, status, *, data=None, token=None):
    connection = LoopbackHTTPS(host, port, context=tls, timeout=5)
    headers = {"Content-Type": "application/json"} if data is not None else {}
    if token is not None:
        headers["Authorization"] = f"Bearer {token}"
    try:
        connection.request(method, path, json.dumps(data) if data is not None else None, headers)
        response = connection.getresponse()
        if response.status != status:
            raise ValueError(f"{method} {path} returned {response.status}")
        return json.load(response)
    finally:
        connection.close()


def varint(number):
    buffer = bytearray()
    while number >= 128:
        buffer.append((number & 127) | 128)
        number >>= 7
    buffer.append(number)
    return bytes(buffer)


def read_varint(payload, offset):
    result = 0
    for shift in range(0, 70, 7):
        byte = payload[offset]
        offset += 1
        result |= (byte & 127) << shift
        if byte < 128 and result < 2**64:
            return result, offset
    raise ValueError("Invalid varint")


def scalar_fields(payload):
    offset = 0
    while offset < len(payload):
        key, offset = read_varint(payload, offset)
        field, wire = divmod(key, 8)
        if not field:
            raise ValueError("Invalid field number")
        if wire == 0:
            value, offset = read_varint(payload, offset)
        elif wire in (1, 2, 5):
            if wire == 2:
                size, offset = read_varint(payload, offset)
            else:
                size = 8 if wire == 1 else 4
            end = offset + size
            if end > len(payload):
                raise ValueError("Invalid field length")
            value, offset = payload[offset:end], end
        else:
            raise ValueError("Unsupported field encoding")
        yield field, value


def read_frame(stream):
    header = stream.read(HEADER.size)
    if not header:
        return None
    length, message = HEADER.unpack(header)
    if not 14 <= length <= MAX_FRAME:
        raise ValueError("Invalid frame length")
    data = stream.read(length - HEADER.size)
    if len(data) != length - HEADER.size:
        raise ValueError("Incomplete frame")
    body = data[8:]
    if zlib.crc32(body) != int.from_bytes(data[4:8], "big"):
        raise ValueError("Invalid frame checksum")
    return message, body


def send_frame(connection, message, body):
    connection.sendall(HEADER.pack(HEADER.size + len(body), message) + body)


def transform(body, nonce):
    key = str(nonce).encode("ascii")
    return bytes(byte ^ key[index % len(key)] for index, byte in enumerate(body))


def creation_result(role, fields):
    name = role["name"].encode("utf-8")
    result = bytearray(b"\x08\x00\x12" + varint(len(name)) + name)
    result.extend(b"\x28" + varint(role["id"]))
    for source, target in ((2, 3), (3, 4), (4, 6), (5, 7), (6, 8)):
        if source in fields:
            result.extend(varint(target << 3) + varint(fields[source]))
    return result


class GlobalControl(BaseRequestHandler):
    def handle(self):
        server = self.server
        self.request.settimeout(8)
        nonce = secrets.randbelow(2**30 - 1) + 1
        send_frame(self.request, SESSION, b"\x08" + varint(nonce) + b"\x10" + varint(server.world_id))
        try:
            with self.request.makefile("rb") as stream:
                frame = read_frame(stream)
                if frame is None or frame[0] != LOGIN or not self.accept_login(frame[1]):
                    report("native_login_rejected")
                    return
                self.serve_creation(stream, nonce)
        except (IndexError, ValueError, OSError, struct.error) as error:
            report("native_control_closed", reason=type(error).__name__)

    def accept_login(self, body):
        server = self.server
        name = next((value for field, value in scalar_fields(body) if field == 6), None)
        if not (
            server.code is not None and monotonic() < server.deadline
            and isinstance(name, bytes) and secrets.compare_digest(name, server.code)
        ):
            return False
        roles = server.api("GET", "/characters", 200)["characters"]
        if roles:
            raise ValueError("The control account must start with an empty role list")
        server.code = None
        send_frame(self.request, LOGIN_RESULT, b"\x08\x00")
        report("native_login_accepted", characters=0, response=LOGIN_RESULT)
        return True

    def serve_creation(self, stream, nonce):
        server = self.server
        while monotonic() < server.deadline:
            self.request.settimeout(max(0.1, server.deadline - monotonic()))
            frame = read_frame(stream)
            if frame is None:
                return
            message, body = frame
            if message != CREATE_ROLE:
                continue
            fields = {field: value for field, value in scalar_fields(transform(body, nonce)) if field <= 6}
            name = fields.get(1)
            if not isinstance(name, bytes) or len(name) > 128:
                raise ValueError("Invalid character name")
            if any(
                type(value) is not int or 2**31 <= value < 2**64 - 2**31
                for field, value in fields.items() if field != 1
            ):
                raise ValueError("Invalid character attributes")
            role = server.api("POST", "/characters", 201, data={"name": name.decode("utf-8")})
            roles = server.api("GET", "/characters", 200)["characters"]
            if role not in roles:
                raise ValueError("The created role is missing from this account")
            server.role_created = True
            send_frame(self.request, CREATE_ROLE_RESULT, transform(creation_result(role, fields), nonce))
            report("character_created_and_read_back", roles=len(roles), response=CREATE_ROLE_RESULT)
            self.request.settimeout(8)
            try:
                read_frame(stream)
            except TimeoutError:
                pass
            return


class GamePort(TCPServer):
    allow_reuse_address = True
    role_created = False
    timeout = 0.5


def run_probe(args, code):
    server_tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    server_tls.load_cert_chain(args.tls_cert, args.tls_key)
    client_tls = ssl.create_default_context(cafile=args.tls_ca)
    with TemporaryDirectory(prefix="pwm-native-account-") as directory:
        with LocalWorldServer(
            Path(directory) / "control.sqlite3", port=0, tls=server_tls, allow_registration=True,
        ) as web:
            worker = Thread(target=web.serve_forever)
            worker.start()
            try:
                def api(method, path, status, **body):
                    return request(web.server_port, client_tls, args.tls_name, method, path, status, **body)

                credentials = {"account_id": "native-control", "password": secrets.token_urlsafe(24)}
                api("POST", "/accounts", 201, data=credentials)
                session = api("POST", "/session", 201, data=credentials)
                report("local_account_registered_and_signed_in")
                with GamePort(("127.0.0.1", args.port), GlobalControl) as game:
                    game.code = code
                    game.world_id = args.world_id
                    game.deadline = monotonic() + args.wait_seconds
                    game.api = lambda method, path, status, **body: api(
                        method, path, status, token=session["token"], **body,
                    )
                    report("ready")
                    while game.code is not None and monotonic() < game.deadline:
                        game.handle_request()
                api("DELETE", "/session", 200, token=session["token"])
                if not game.role_created:
                    raise ValueError("No character creation was confirmed")
            finally:
                web.shutdown()
                worker.join()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--code-file", type=Path, required=True, help="temporary test code set in the APK profile")
    parser.add_argument("--tls-ca", type=Path, required=True, help="CA certificate for the local HTTPS service")
    parser.add_argument("--tls-cert", type=Path, required=True, help="local HTTPS leaf and intermediate certificates")
    parser.add_argument("--tls-key", type=Path, required=True, help="private key for the local HTTPS service")
    parser.add_argument("--tls-name", required=True, help="DNS name in the local HTTPS certificate")
    parser.add_argument("--port", type=int, default=3341, help="loopback game port")
    parser.add_argument("--world-id", type=int, default=9999, help="world ID from the local list")
    parser.add_argument("--wait-seconds", type=int, default=180, help="lifetime of the one-use test code")
    args = parser.parse_args()
    code = args.code_file.read_bytes().strip()
    if not code.isalnum() or not 24 <= len(code) <= 64:
        parser.error("Use a fresh random alphanumeric code between 24 and 64 characters")
    if not (1 <= args.port <= 65535 and 1 <= args.world_id < 2**31 and 1 <= args.wait_seconds <= 600):
        parser.error("Port, world ID or duration out of range")
    try:
        run_probe(args, code)
    except (OSError, ValueError) as error:
        parser.exit(1, f"Local probe failed: {error}\n")


if __name__ == "__main__":
    main()
