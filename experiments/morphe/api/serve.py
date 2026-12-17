"""Run a disposable first-party Android lesson on loopback with a private SQLite file."""

import argparse
import base64
import signal
import ssl
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread

from pwm.api.client import ClientWorldServer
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


def run(folder, mode, *, roster=False):
    """Offer the exercise routes to a local Android test instance.

    Only the TOTP exercise freezes the application clock. Its secret is the
    public reference value from RFC 6238, never a user's authenticator.

    Args:
        folder: Private directory with the one-use TLS certificate and key.
        mode: Plain sign-in or the fixed TOTP lesson.
        roster: Initialize two fictional characters in creation order.

    Raises:
        OSError: Certificate files, TLS setup or local listeners are unavailable.
    """
    tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    tls.load_cert_chain(folder / "server.pem", folder / "server.key")
    ca = (folder / "ca.pem").read_bytes()
    settings = Settings(server={"client": {"name": "Offline Lab"}})
    factors = {"lesson": base64.b32encode(b"12345678901234567890").decode("ascii")} if mode == "totp" else {}
    with TemporaryDirectory(prefix="pwm-lesson-") as directory:
        path = Path(directory) / "world.db"
        with LocalWorldServer(path, port=0, allow_registration=True) as setup:
            if not setup.create_account("lesson", "only-a-lab-example"):
                raise RuntimeError("Could not create the disposable lesson profile")
        with ClientWorldServer(path, port=19545, settings=settings, tls=tls, public_ca=ca, factors=factors) as world:
            if mode == "totp":
                world.clock = lambda: 59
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
    parser.add_argument("--mode", required=True, choices=("plain", "totp"))
    parser.add_argument("--roster", action="store_true", help="show two fictional characters before selection")
    options = parser.parse_args()
    signal.signal(signal.SIGTERM, signal.default_int_handler)
    try:
        run(options.folder, options.mode, roster=options.roster)
    except KeyboardInterrupt:
        pass
