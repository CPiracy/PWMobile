#!/usr/bin/env python3
"""DNS and HTTP/TLS controls for the disconnected Android experiment."""

import argparse
import datetime
import http.server
import json
from pathlib import Path
import socket
import socketserver
import ssl
import struct
import threading
from urllib.parse import urlsplit


def record(kind, **fields):
    now = datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")
    print(json.dumps({"time": now, "event": kind, **fields}, ensure_ascii=True), flush=True)


class DnsHandler(socketserver.BaseRequestHandler):
    def handle(self):
        data, connection = self.request
        if len(data) < 17 or data[4:6] != b"\x00\x01":
            return

        offset = 12
        labels = []
        while offset < len(data) and data[offset]:
            size = data[offset]
            if size > 63 or offset + 1 + size >= len(data):
                return
            try:
                labels.append(data[offset + 1:offset + 1 + size].decode("ascii"))
            except UnicodeDecodeError:
                return
            offset += size + 1
        question_end = offset + 5
        if not labels or question_end > len(data):
            return

        host = ".".join(labels).lower()
        kind, query_class = struct.unpack_from("!HH", data, offset + 1)
        names = self.server.mapping.read_text(encoding="ascii").split()
        within_lab = host == "pwm-lab.test" or any(
            host == name or host.endswith("." + name) for name in names
        )
        answer = b""
        if within_lab and kind == 1 and query_class == 1:
            answer = b"\xc0\x0c" + struct.pack("!HHIH", 1, 1, 1, 4)
            answer += socket.inet_aton("10.0.2.2")

        flags = 0x8180 if within_lab else 0x8183
        header = data[:2] + struct.pack("!5H", flags, 1, int(bool(answer)), 0, 0)
        connection.sendto(header + data[12:question_end] + answer, self.client_address)
        record("dns", host=host, qtype=kind, result="local" if answer else
               ("empty" if within_lab else "nxdomain"))


class HttpHandler(http.server.BaseHTTPRequestHandler):
    def reply(self):
        path = urlsplit(self.path).path
        host = self.headers.get("Host", "")
        code = 200 if host.split(":", 1)[0] == "pwm-lab.test" and path == "/healthz" else 503
        record("http", host=host, method=self.command, path=path, status=code)
        self.send_response(code)
        self.send_header("Content-Length", "0")
        self.send_header("Connection", "close")
        self.end_headers()

    do_GET = reply
    do_HEAD = reply
    do_POST = reply

    def log_message(self, format, *args):
        return


class TlsHandler(socketserver.BaseRequestHandler):
    def handle(self):
        self.request.settimeout(5)
        try:
            with self.server.tls_context.wrap_socket(self.request, server_side=True):
                record("tls_handshake", result="accepted")
        except (ssl.SSLError, OSError) as exc:
            record("tls_handshake", result="rejected", reason=str(exc))


class WorldHandler(socketserver.BaseRequestHandler):
    def handle(self):
        record("world_tcp", result="connected", port=3341)
        self.request.settimeout(4)
        try:
            data = self.request.recv(14)
            record("world_tcp", result="closed" if not data else "received", bytes=len(data))
        except TimeoutError:
            record("world_tcp", result="idle")


class TcpServer(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mapping", type=Path, required=True)
    parser.add_argument("--certificate", type=Path, required=True)
    parser.add_argument("--key", type=Path, required=True)
    parser.add_argument("--without-tls", action="store_true")
    args = parser.parse_args()

    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(args.certificate, args.key)
    context.set_servername_callback(
        lambda _socket, host, _context: record("tls_client_hello", sni=host)
    )
    dns = socketserver.ThreadingUDPServer(("127.0.0.1", 53), DnsHandler)
    dns.mapping = args.mapping
    http_server = http.server.ThreadingHTTPServer(("127.0.0.1", 80), HttpHandler)
    world = TcpServer(("127.0.0.1", 3341), WorldHandler)
    servers = [dns, http_server, world]
    if not args.without_tls:
        tls = TcpServer(("127.0.0.1", 443), TlsHandler)
        tls.tls_context = context
        servers.append(tls)

    for server in servers:
        threading.Thread(target=server.serve_forever, daemon=True).start()
    record("ready", ports=sorted(server.server_address[1] for server in servers))
    threading.Event().wait()


if __name__ == "__main__":
    main()
