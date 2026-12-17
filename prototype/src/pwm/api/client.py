"""Expose the local client's fixed HTTPS routes separately from diagnostic APIs."""

import sqlite3
import ssl
from pathlib import Path

from pwm.api.local_world import LocalWorldServer, WorldHandler
from pwm.api.signins import SignIns


def _public_certificate(pem):
    """Emit only the single public root supplied by the operator.

    Args:
        pem: Bytes of the standalone PEM certificate.

    Returns:
        The decoded and re-encoded public certificate, without file metadata.

    Raises:
        ValueError: The input is not a single self-issued CA certificate.
    """
    try:
        text = pem.decode("ascii").strip()
        der = ssl.PEM_cert_to_DER_cert(text)
        public = ssl.DER_cert_to_PEM_cert(der)
        if text.replace("\r\n", "\n") != public.strip():
            raise ValueError
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        context.load_verify_locations(cadata=public)
        (ca,) = context.get_ca_certs()
        if ca["subject"] != ca["issuer"]:
            raise ValueError
    except (ValueError, ssl.SSLError):
        raise ValueError("Expected one public root certificate in PEM format") from None
    return public.encode("ascii")


class ClientHandler(WorldHandler):
    """Route mobile requests without exposing the diagnostic world's login methods."""

    def do_GET(self):
        """Return the public name or the optional PEM certificate, never a redirect."""
        if self.path == "/server":
            self.reply(200, {"server_name": self.server.settings.server.client.name})
        elif self.path == "/server/ca" and self.server.public_ca is not None:
            certificate = self.server.public_ca
            self.send_response(200)
            self.send_header("Content-Type", "application/x-pem-file")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(certificate)))
            self.end_headers()
            self.wfile.write(certificate)
        else:
            self.reply(404, {"error": "unknown_route"})

    def do_POST(self):
        """Use a fixed request schema per operation without falling back to legacy login."""
        if self.path == "/session/ticket":
            if (
                "Content-Length" in self.headers and self.declared_body_size() != 0
            ) or "Transfer-Encoding" in self.headers:
                self.discard_denied_body()
                self.reply(400, {"error": "invalid_request"})
                return
            try:
                status, data = self.server.sign_ins.ticket(self.bearer())
            except sqlite3.Error:
                self.reply(503, {"error": "storage_unavailable"})
                return
            self.reply(status, data)
            return
        routes = {
            "/session": self.server.sign_ins.begin,
            "/session/totp": self.server.sign_ins.verify,
            "/session/refresh": self.server.sign_ins.refresh,
        }
        operation = routes.get(self.path)
        if operation is None or "Authorization" in self.headers:
            self.discard_denied_body()
            if operation is None:
                self.reply(404, {"error": "unknown_route"})
            else:
                self.reply(400, {"error": "invalid_request"})
            return
        body = self.read_body()
        if body is None:
            return
        try:
            status, data = operation(body)
        except sqlite3.Error:
            self.reply(503, {"error": "storage_unavailable"})
            return
        self.reply(status, data)

    def do_DELETE(self):
        """Sign out one device and return no body on success."""
        if self.path != "/session":
            self.reply(404, {"error": "unknown_route"})
            return
        try:
            logged_out = self.server.sign_ins.logout(self.bearer())
        except sqlite3.Error:
            self.reply(503, {"error": "storage_unavailable"})
            return
        if not logged_out:
            self.reply(401, {"error": "session_required"})
            return
        self.send_response(204)
        self.send_header("Cache-Control", "no-store")
        self.end_headers()


class ClientWorldServer(LocalWorldServer):
    """Host a single HTTPS client interface over an existing local account database."""

    handler = ClientHandler
    missing_accounts = "Client sign-in requires an existing SQLite file with a pre-registered account"

    def __init__(self, state, *, port=8060, tls=None, settings, public_ca=None, factors=None, **options):
        """Require a protected listener before opening a database or handling accounts.

        Args:
            state: SQLite world path.
            port: Loopback port, or zero to allocate a free port.
            tls: Server context with the configured identity.
            settings: Validated world settings with the client interface enabled.
            public_ca: Optional standalone public root certificate in PEM format.
            factors: Optional externally provisioned second factors.
            **options: World configuration shared with the diagnostic listener.

        Raises:
            ValueError: The client interface, TLS or account source is invalid.
        """
        if not isinstance(tls, ssl.SSLContext) or tls.protocol != ssl.PROTOCOL_TLS_SERVER:
            raise ValueError("Client sign-in requires a server TLS context")
        if settings.server.client is None:
            raise ValueError("Missing server.client configuration")
        if (
            options.get("allow_registration")
            or options.get("accounts") is not None
            or options.get("access_key") is not None
        ):
            raise ValueError("Client sign-in requires pre-registered accounts without diagnostic access keys")
        if not Path(state).is_file():
            raise ValueError(self.missing_accounts)
        self.public_ca = _public_certificate(public_ca) if public_ca is not None else None
        super().__init__(state, port=port, tls=tls, settings=settings, **options)
        try:
            self.sign_ins = SignIns(self, factors or {})
        except BaseException:
            self.server_close()
            raise
