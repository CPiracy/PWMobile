"""Serve resources from explicit directory mounts and file overrides."""

import mimetypes
import os
import re
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from io import BytesIO
from pathlib import Path
from urllib.parse import unquote

from pwm.events import record

CHUNK_SIZE = 256 * 1024
BYTE_RANGE = re.compile(r"bytes=([0-9]{0,19})-([0-9]{0,19})", re.IGNORECASE)


def path_parts(path):
    if path == "/":
        return ()
    parts = tuple(path.split("/")[1:])
    if (
        not path.startswith("/")
        or any(part in ("", ".", "..") for part in parts)
        or any(character in path for character in "\\:\x00\r\n")
    ):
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


def update_world_status(data, world_id, status):
    """Update a single display field without re-encoding localized names.

    Args:
        data: Main list bytes, including any language sections.
        world_id: Local world to update.
        status: One-digit display code selected in the server configuration.

    Returns:
        List bytes with the same offsets as the source for range requests.
    """
    lines = data.splitlines(keepends=True)
    in_servers = False
    for index, line in enumerate(lines):
        header = line.removeprefix(b"\xef\xbb\xbf").strip()
        if header.startswith(b"["):
            in_servers = header == b"[serverlist]"
        elif in_servers:
            fields = line.split(b"\t")
            if (
                len(fields) >= 7
                and fields[0].isdigit()
                and fields[1] == str(world_id).encode()
                and fields[5].isdigit()
                and len(fields[5]) == 1
            ):
                fields[5] = str(status).encode()
                lines[index] = b"\t".join(fields)
    return b"".join(lines)


class ResourceHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    timeout = 20
    prevent_caching = False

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
            parts = path_parts(unquote(self.path.partition("?")[0], errors="strict"))
        except ValueError:
            self.send_error(404)
            return
        notice = (
            len(parts) == 5
            and parts[:2] == ("1799", "res_zs")
            and parts[2].startswith("notice_")
            and parts[3:] == ("Android_Notice", "Android_Notice.txt")
        )
        world_list = parts[-3:] == ("conf", "serverlist", "Android_HW.txt")
        self.prevent_caching = notice or world_list
        if notice and self.server.notice is not None:
            self.serve_notice(parts[2].removeprefix("notice_"), send_body=send_body)
            return

        try:
            path = self.server.lookup(parts)
            stream = path.open("rb") if path is not None and path.is_file() else None
        except (OSError, RuntimeError, ValueError):
            stream = None
        if stream is None:
            self.send_error(404)
            return

        with stream:
            size = os.fstat(stream.fileno()).st_size
            if world_list and self.server.world_status is not None:
                stream = BytesIO(update_world_status(stream.read(), *self.server.world_status))
            content_type = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
            self.serve_stream(stream, size, content_type, send_body=send_body)

    def end_headers(self):
        """Keep notices and world lists fresh across retries and logins."""
        if self.prevent_caching:
            self.prevent_caching = False
            self.send_header("Cache-Control", "no-store")
        super().end_headers()

    def serve_notice(self, locale, *, send_body):
        """Generate one locale's notice or serve an explicit empty response.

        Args:
            locale: Locale from the requested notice resource path.
            send_body: Whether to include the notice body in the response.
        """
        notice = self.server.notice
        if re.fullmatch(r"[A-Z]{2,3}", locale) is None:
            self.send_error(404)
            return
        if notice.mode == "no-content":
            self.send_response(204)
            self.end_headers()
            return
        translation = notice.translations.get(locale)
        if translation is None:
            self.send_error(404)
            return
        data = f"<TextArea>{translation.title}^-1^-1^{translation.body}\r\n</TextArea>".encode()
        with BytesIO(data) as stream:
            self.serve_stream(stream, len(data), "text/plain; charset=utf-8", send_body=send_body)

    def serve_stream(self, stream, size, content_type, *, send_body):
        """Send an entire representation or its requested byte interval.

        Args:
            stream: Seekable byte stream supplying the response.
            size: Complete representation size in bytes.
            content_type: MIME type of the representation.
            send_body: Whether to include the response body.
        """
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
        self.resource_metadata = {"content_length": stop - start, "content_type": content_type}
        self.send_response(206 if interval is not None else 200)
        self.send_header("Content-Length", str(stop - start))
        self.send_header("Content-Type", content_type)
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
        """Log selected response headers without the request query or file contents.

        Args:
            code: Status passed by the HTTP handler when sending a response.
            size: Optional transfer size from the base handler, unavailable before transfer.
        """
        metadata = self.resource_metadata if code in (200, 206) else {}
        record("cdn_http", method=self.command, path=self.path.partition("?")[0], status=code, **metadata)

    def log_message(self, format, *args):
        return


class ResourceServer(ThreadingHTTPServer):
    world_status = None

    def __init__(self, address, host, mounts, files=(), *, notice=None):
        """Configure resource mounts and optional localized notice generation.

        Args:
            address: Network address and port for the listener.
            host: Accepted HTTP Host header without the port.
            mounts: URL prefixes and corresponding filesystem directories.
            files: Explicit URL and file overrides.
            notice: Optional validated configuration for generated notices.
        """
        self.host = host.lower()
        self.notice = notice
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
            if path[: len(prefix)] == prefix:
                root = self.mounts[prefix]
                candidate = root.joinpath(*path[len(prefix) :]).resolve()
                return candidate if candidate.is_relative_to(root) else None
        return None
