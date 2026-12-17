"""Run a disposable first-party Android lesson on loopback with a private SQLite file."""

import argparse
import base64
import signal
import ssl
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from time import monotonic

from pwm.api.client import ClientHandler, ClientWorldServer
from pwm.api.local_world import LocalWorldServer
from pwm.config.models import Settings
from pwm.game.global_game import GlobalGameServer, Scene


def seed_roles(game):
    """Populate only the disposable account through ordinary character transactions.

    Args:
        game: Freshly initialized local game service.

    Raises:
        ValueError: The initial roster is not empty or persistence changed its order.
    """
    if game.roles("lesson"):
        raise ValueError("Expected an empty lesson roster")
    for name, sex, profession in (("LumenFox", 0, 4), ("AsterOwl", 1, 2)):
        game.create_role("lesson", name, {2: sex, 3: profession}, ())
    if [(role["id"], role["name"]) for role in game.roles("lesson")] != [(1, "LumenFox"), (2, "AsterOwl")]:
        raise ValueError("Unexpected lesson roster")


def install_pair_clock(world):
    """Use exactly two public test steps without changing either machine's clock.

    Args:
        world: Fresh HTTPS server, before its listener starts serving requests.
    """
    next_step = None

    def now():
        """Return the first or second synthetic timestamp after a real 30-second delay."""
        return 60 if next_step is not None and monotonic() >= next_step else 30

    class PairHandler(ClientHandler):
        """Start the delay only when the first second-factor confirmation commits."""

        def reply(self, status, value):
            """Send the normal response and schedule the second test step once.

            Args:
                status: HTTP result produced by the regular sign-in service.
                value: Unmodified JSON response body.
            """
            nonlocal next_step
            if self.path == "/session/totp" and status == 201 and next_step is None:
                next_step = monotonic() + 30
            super().reply(status, value)

    world.RequestHandlerClass = PairHandler
    world.clock = now


def run(folder, mode, *, roster=False, expire=None, handler=ClientHandler):
    """Offer the exercise routes to a local Android test instance.

    Both TOTP modes use a synthetic application clock. The test seed is the
    public reference value from RFC 6238, never a user's authenticator.

    Args:
        folder: Private directory with the one-use TLS certificate and key.
        mode: Plain sign-in, a single TOTP step or two timed TOTP steps.
        roster: Initialize two fictional characters in creation order.
        expire: Shorten access or both lifetimes for explicit-action tests only.
        handler: Optional HTTP handler for the isolated response-loss lesson.

    Raises:
        OSError: Certificate files, TLS setup or local listeners are unavailable.
    """
    tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    tls.load_cert_chain(folder / "server.pem", folder / "server.key")
    ca = (folder / "ca.pem").read_bytes()
    client = {"name": "Offline Lab"}
    if expire:
        client["access_seconds"] = 10
        if expire == "both":
            client["refresh_seconds"] = 10
    settings = Settings(server={"client": client})
    factors = (
        {"lesson": base64.b32encode(b"12345678901234567890").decode("ascii")} if mode in {"totp", "totp-pair"} else {}
    )
    with TemporaryDirectory(prefix="pwm-lesson-") as directory:
        path = Path(directory) / "world.db"
        with LocalWorldServer(path, port=0, allow_registration=True) as setup:
            if not setup.create_account("lesson", "only-a-lab-example"):
                raise RuntimeError("Could not create the disposable lesson profile")
        with ClientWorldServer(path, port=19545, settings=settings, tls=tls, public_ca=ca, factors=factors) as world:
            world.RequestHandlerClass = handler
            if mode == "totp":
                world.clock = lambda: 59
            elif mode == "totp-pair":
                install_pair_clock(world)
            if expire:

                class ExpiryHandler(world.RequestHandlerClass):
                    """Show status codes for known operations only, without any request payload."""

                    def log_request(self, code="-", size="-"):
                        """Report a fixed route and result for the short-lifetime lesson.

                        Args:
                            code: Response status.
                            size: Ignored standard handler argument.
                        """
                        if self.path in {"/session", "/session/totp", "/session/refresh", "/session/ticket"}:
                            print(self.path, int(code), flush=True)

                world.RequestHandlerClass = ExpiryHandler
            with GlobalGameServer(
                world, 19546, Scene(11, (206.42, 323.463, 201.0)), send_mask=b"local-lesson-only"
            ) as game:
                if roster:
                    seed_roles(game)
                world.game = game
                listener = Thread(target=game.serve_forever, kwargs={"poll_interval": 0.1})
                listener.start()
                try:
                    print(f"READY {mode} https://127.0.0.1:19545", flush=True)
                    world.serve_forever(poll_interval=0.1)
                finally:
                    game.shutdown()
                    listener.join()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--folder", required=True, type=Path, help="private loopback TLS directory from issue.sh")
    parser.add_argument("--mode", required=True, choices=("plain", "totp", "totp-pair"))
    parser.add_argument("--roster", action="store_true", help="show two fictional characters before selection")
    parser.add_argument("--expire", choices=("access", "both"), help="use 10-second lesson deadlines")
    options = parser.parse_args()
    if options.expire and options.mode == "totp":
        parser.error("Use totp-pair or plain for expiry because the single-code clock is fixed")
    signal.signal(signal.SIGTERM, signal.default_int_handler)
    try:
        run(options.folder, options.mode, roster=options.roster, expire=options.expire)
    except KeyboardInterrupt:
        pass
