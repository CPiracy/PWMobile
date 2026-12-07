#!/usr/bin/env python3
"""Serve saved Android client resources from explicit local mounts."""

import argparse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import mimetypes
import os
from pathlib import Path
import re
import ssl
from urllib.parse import unquote

from local_endpoints import record


CHUNK_SIZE = 256 * 1024
BYTE_RANGE = re.compile(r"bytes=([0-9]{0,19})-([0-9]{0,19})", re.IGNORECASE)


def path_parts(path):
    if path == "/":
        return ()
    parts = tuple(path.split("/")[1:])
    if (not path.startswith("/") or any(part in ("", ".", "..") for part in parts)
            or any(character in path for character in "\\:\x00\r\n")):
        raise ValueError(f"Invalid resource path: {path!r}")
    return parts


def byte_interval(header, size):
    match = BYTE_RANGE.fullmatch(header)
    if match is None:
        return None
    before, after = match.groups()
    if not before and not after:
        return None
    start = int(before) if before else max(0, size - int(after))
    stop = min(size, int(after) + 1) if before and after else size
    if start >= stop:
        raise ValueError("Unsatisfiable range")
    return start, stop


class ResourceHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    timeout = 20

    def do_GET(self):
        self.serve_resource(send_body=True)

    def do_HEAD(self):
        self.serve_resource(send_body=False)

    def serve_resource(self, *, send_body):
        """Serve the current file, with an optional unconditional byte range.

        A conditional range requires a matching representation validator.
        This server sends the complete file for requests containing If-Range.

        Args:
            send_body: Whether to include the file body in the response.
        """
        if self.headers.get("Host", "").partition(":")[0].lower() != self.server.host:
            self.send_error(421)
            return

        try:
            path = self.server.lookup(path_parts(unquote(self.path.partition("?")[0], errors="strict")))
            stream = path.open("rb") if path is not None and path.is_file() else None
        except (OSError, RuntimeError, ValueError):
            stream = None
        if stream is None:
            self.send_error(404)
            return

        with stream:
            size = os.fstat(stream.fileno()).st_size
            use_range = send_body and "If-Range" not in self.headers
            range_header = self.headers.get("Range", "") if use_range else ""
            try:
                interval = byte_interval(range_header, size)
            except ValueError:
                self.send_response(416)
                self.send_header("Content-Range", f"bytes */{size}")
                self.send_header("Content-Length", "0")
                self.end_headers()
                return

            start, stop = interval if interval is not None else (0, size)
            self.send_response(206 if interval is not None else 200)
            self.send_header("Content-Length", str(stop - start))
            self.send_header("Content-Type", mimetypes.guess_type(path.name)[0] or "application/octet-stream")
            self.send_header("Accept-Ranges", "bytes")
            if interval is not None:
                self.send_header("Content-Range", f"bytes {start}-{stop - 1}/{size}")
            self.end_headers()
            if send_body:
                self.send_bytes(stream, start, stop)

    def send_bytes(self, stream, start, stop):
        try:
            stream.seek(start)
            remaining = stop - start
            while remaining:
                data = stream.read(min(CHUNK_SIZE, remaining))
                if not data:
                    self.close_connection = True
                    return
                self.wfile.write(data)
                remaining -= len(data)
        except OSError:
            self.close_connection = True

    def log_request(self, code="-", size="-"):
        record("cdn_http", method=self.command, path=self.path.partition("?")[0], status=code)

    def log_message(self, format, *args):
        return


class ResourceServer(ThreadingHTTPServer):
    def __init__(self, address, host, mounts, files=()):
        self.host = host.lower()
        self.mounts = {}
        self.files = {}
        for prefix, root in mounts:
            key = path_parts(prefix)
            path = Path(root).resolve(strict=True)
            if key in self.mounts or not path.is_dir():
                raise ValueError(f"Duplicate mount or invalid directory: {prefix}")
            self.mounts[key] = path
        for name, file in files:
            key = path_parts(name)
            path = Path(file).resolve(strict=True)
            if key in self.files or not path.is_file():
                raise ValueError(f"Duplicate override or invalid file: {name}")
            self.files[key] = path
        self.prefixes = sorted(self.mounts, key=len, reverse=True)
        super().__init__(address, ResourceHandler)

    def lookup(self, path):
        if path in self.files:
            return self.files[path]
        for prefix in self.prefixes:
            if path[:len(prefix)] == prefix:
                root = self.mounts[prefix]
                candidate = root.joinpath(*path[len(prefix):]).resolve()
                return candidate if candidate.is_relative_to(root) else None
        return None


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", required=True, help="host name used by the local client")
    parser.add_argument("--port", type=int, default=8080, help="loopback HTTP or HTTPS port")
    parser.add_argument("--mount", nargs=2, action="append", default=[], metavar=("PREFIX", "DIRECTORY"),
                        help="map a URL prefix to a snapshot directory")
    parser.add_argument("--file", nargs=2, action="append", default=[], metavar=("URL", "FILE"),
                        help="map one URL to a local file ahead of directory mounts")
    parser.add_argument("--tls-cert", type=Path, help="certificate chain for the local host")
    parser.add_argument("--tls-key", type=Path, help="private key for the local HTTPS listener")
    args = parser.parse_args()
    if not (args.mount or args.file):
        parser.error("Provide at least one --mount or --file")
    if bool(args.tls_cert) != bool(args.tls_key):
        parser.error("--tls-cert and --tls-key are required together")
    if not 0 <= args.port <= 65535:
        parser.error("--port must be between 0 and 65535")
    try:
        with ResourceServer(("127.0.0.1", args.port), args.host, args.mount, args.file) as server:
            if args.tls_cert:
                context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
                context.load_cert_chain(args.tls_cert, args.tls_key)
                server.socket = context.wrap_socket(
                    server.socket, server_side=True, do_handshake_on_connect=False,
                )
            record("ready", host=args.host, port=server.server_port, tls=bool(args.tls_cert))
            server.serve_forever()
    except KeyboardInterrupt:
        pass
    except (OSError, ValueError) as error:
        parser.exit(1, f"Resource server failed: {error}\n")


if __name__ == "__main__":
    main()
