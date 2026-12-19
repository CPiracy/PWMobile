"""Run a first-party Android lesson on loopback with a private SQLite file."""

import argparse
import base64
import signal
import ssl
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from time import monotonic, time_ns

from pwm.api.client import ClientHandler, ClientWorldServer
from pwm.api.local_world import LocalWorldServer
from pwm.config.documents import ConfigFiles
from pwm.config.models import Settings
from pwm.config.scenario import resolve_scenario
from pwm.config.world import scenario_scene
from pwm.game.global_game import GlobalGameServer
from pwm.protocol.global_wire import load_send_mask


class LessonHandler(ClientHandler):
    """Emit the time and status of known operations in the disposable exercise."""

    def log_request(self, code="-", size="-"):
        """Report fixed paths only, excluding request parameters and response data.

        Args:
            code: HTTP status of the response.
            size: Ignored standard handler argument.
        """
        if self.path in {"/server", "/session", "/session/ticket", "/session/refresh", "/session/totp"}:
            print("REPLY", time_ns(), self.path, int(code), flush=True)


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

    class PairHandler(LessonHandler):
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


@contextmanager
def lesson_world(config):
    """Load a lesson's scenes and keep a private world database for its lifetime.

    Args:
        config: Path to the dedicated lesson TOML profile.

    Yields:
        The database path, primary scene, extra scenes and creation flag.
    """
    files = ConfigFiles.load([config])
    options = resolve_scenario(files)
    if "game_scene" not in options:
        raise ValueError("A lesson requires scenario.profiles.scene")
    scene = scenario_scene(options["game_scene"])
    extras = tuple(map(scenario_scene, options.get("game_extra_scene", ())))
    database = files.model.server.database
    with TemporaryDirectory(prefix="pwm-lesson-") as directory:
        path = (config.parent / database).resolve() if database else Path(directory) / "world.db"
        created = not path.exists()
        with LocalWorldServer(path, port=0, allow_registration=True) as setup:
            if created and not setup.create_account("lesson", "only-a-lab-example"):
                raise RuntimeError("Could not create the lesson profile")
        yield path, scene, extras, created


def run(folder, mode, *, config=None, roster=False, expire=None, handler=LessonHandler, mask_file):
    """Offer the exercise routes to a local Android test instance.

    Both TOTP modes use a synthetic application clock. The test seed is the
    public reference value from RFC 6238, never a user's authenticator.

    Args:
        folder: Private directory with the one-use TLS certificate and key.
        mode: Plain sign-in, a single TOTP step or two timed TOTP steps.
        config: Dedicated world profile, defaulting to world.toml in the lesson folder.
        roster: Seed fictional characters only when creating the world.
        expire: Shorten access or both lifetimes for explicit-action tests only.
        handler: Optional HTTP handler for the isolated response-loss lesson.
        mask_file: Client inbound XOR mask extracted from the target APK by
            experiments/inspect_global_receive_mask.py; game frames must use it
            or the client decodes garbage and falls back to the launch scene.

    Raises:
        OSError: Certificate files, TLS setup or local listeners are unavailable.
        ValueError: The mask file is missing or has an invalid byte length.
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
    with (
        lesson_world(config or folder / "world.toml") as (path, scene, extras, created),
        ClientWorldServer(path, port=19545, settings=settings, tls=tls, public_ca=ca, factors=factors) as world,
    ):
        world.RequestHandlerClass = handler
        if mode == "totp":
            world.clock = lambda: 59
        elif mode == "totp-pair":
            install_pair_clock(world)
        with GlobalGameServer(
            world,
            19546,
            scene,
            extra_scenes=extras,
            send_mask=load_send_mask(mask_file)
        ) as game:
            if roster and created:
                seed_roles(game)
            world.game = game
            game.cdn_address = "http://127.0.0.1:19544"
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
    parser.add_argument("--config", type=Path, help="lesson world TOML, default: world.toml in --folder")
    parser.add_argument("--roster", action="store_true", help="show two fictional characters before selection")
    parser.add_argument("--expire", choices=("access", "both"), help="use 10-second lesson deadlines")
    parser.add_argument("--mask-file", required=True, type=Path,
                        help="client inbound XOR mask from experiments/inspect_global_receive_mask.py")
    options = parser.parse_args()
    if options.expire and options.mode == "totp":
        parser.error("Use totp-pair or plain for expiry because the single-code clock is fixed")
    signal.signal(signal.SIGTERM, signal.default_int_handler)
    try:
        run(options.folder, options.mode, config=options.config, roster=options.roster, expire=options.expire, mask_file=options.mask_file)
    except KeyboardInterrupt:
        pass
