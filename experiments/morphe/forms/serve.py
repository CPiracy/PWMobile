"""Start the real client HTTPS API with disposable accounts for the authentication forms."""

import argparse
import base64
import signal
import ssl
from pathlib import Path
from tempfile import TemporaryDirectory

from pwm.api.client import ClientHandler, ClientWorldServer
from pwm.api.local_world import LocalWorldServer
from pwm.config.models import Settings


class FormHandler(ClientHandler):
    """Record only the requests and statuses needed to verify the forms."""

    def log_request(self, code="-", size="-"):
        """Record a known request without printing credentials or response data.

        Args:
            code: HTTP response status.
            size: Ignored standard handler argument.
        """
        if self.path in {"/server", "/session", "/session/totp", "/session/refresh", "/session/ticket"}:
            print(self.command, self.path, code, flush=True)


def serve(folder, port, name):
    """Run one private HTTPS listener using the ordinary server's session service.

    Args:
        folder: Directory containing the disposable server and public root certificates.
        port: Local HTTPS port.
        name: Display name returned by the client API.
    """
    tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    tls.load_cert_chain(folder / "server.pem", folder / "server.key")
    settings = Settings(server={"client": {"name": name}})
    factors = {"second-factor": base64.b32encode(b"12345678901234567890").decode("ascii")}
    with TemporaryDirectory(prefix="pwm-forms-") as directory:
        state = Path(directory) / "forms.db"
        with LocalWorldServer(state, port=0, allow_registration=True) as setup:
            if not all(setup.create_account(account, password) for account, password in (
                ("alpha", "local-example-alpha"),
                ("second-factor", "local-example-code"),
                ("beta", "local-example-beta"),
            )):
                raise RuntimeError("Cannot create the disposable profiles")
        with ClientWorldServer(state, port=port, settings=settings, tls=tls, factors=factors) as server:
            server.RequestHandlerClass = FormHandler
            server.clock = lambda: 59
            print("READY", port, name, flush=True)
            server.serve_forever(poll_interval=0.1)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--folder", required=True, type=Path, help="directory produced by api/issue.sh")
    parser.add_argument("--port", required=True, type=int, help="local HTTPS port")
    parser.add_argument("--name", required=True, help="display name of the lesson server")
    args = parser.parse_args()
    signal.signal(signal.SIGTERM, signal.default_int_handler)
    try:
        serve(args.folder, args.port, args.name)
    except KeyboardInterrupt:
        pass
