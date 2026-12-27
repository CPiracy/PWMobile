"""Resolve the selected local integration profile for disposable worlds."""

import os
from contextlib import ExitStack, contextmanager
from pathlib import Path

import test_global_game as fixture
from test_local_world import request

from pwm.api.client import ClientWorldServer
from pwm.api.local_world import LocalWorldServer
from pwm.config.documents import ConfigFiles
from pwm.config.models import ClientSettings
from pwm.config.scenario import resolve_scenario
from pwm.config.world import game_options, parse_options, world_options
from pwm.game.global_game import GlobalGameServer
from pwm.runtime import _reserve_worker


def game_ticket(web, credentials):
    """Request a fresh session and a one-use ticket from the loopback API.

    Args:
        web: Test world with the local account API.
        credentials: Diagnostic access key or a registered account's login body.

    Returns:
        The API session token and the game ticket for the next socket.
    """
    login = {"body": credentials} if isinstance(credentials, dict) else {"token": credentials}
    status, session = request(web.server_port, "POST", "/session", **login)
    assert status == 201
    status, entry = request(web.server_port, "POST", "/game/tickets", session["token"], {})
    assert status == 201
    return session["token"], entry["ticket"]


def load_profile(*, argv=()):
    """Load the operator's selected files without inheriting accounts or TLS settings.

    Args:
        argv: Explicit game options for the isolated launch.

    Returns:
        Configuration documents, isolated world arguments, primary scene and
        game settings for a loopback test with its own accounts and database.

    Raises:
        KeyError: The acceptance profile was not selected.
        ValueError: A profile or referenced game definition is invalid.
        OSError: A required local input cannot be read.
    """
    paths = os.environ["PWM_ACCEPTANCE_PROFILE"].split(os.pathsep)
    files = ConfigFiles.load([Path(path).resolve() for path in paths])
    _, args = parse_options(
        argv,
        database=":memory:",
        api_port=0,
        game_port=0,
        allow_registration=False,
        require_game=True,
        scenario=resolve_scenario(files),
    )
    args.accounts_file = args.tls_cert = args.tls_key = None
    primary, options = game_options(args)
    return files, args, primary, options


@contextmanager
def serve_profile(profile, database, accounts, *, clock=None, client_tls=None, send_mask=fixture.SERVER_MASK):
    """Start the selected profile on isolated loopback listeners and accounts.

    Args:
        database: Disposable SQLite database to reuse across restarts.
        profile: Documents and settings returned by load_profile.
        accounts: Synthetic diagnostic credentials, or None for pre-registered accounts.
        clock: Controlled time for the test world.
        client_tls: Disposable server TLS context enabling the restricted client API.
        send_mask: Response mask to use on the isolated listener.

    Yields:
        The web and TCP listeners sharing the same database.
    """

    files, args, primary, options = profile

    def start_game(web, *, startup_database):
        """Construct the configured listener within the world startup transaction.

        Args:
            web: Test world owning the configuration and accounts.
            startup_database: Existing startup transaction.

        Returns:
            Configured TCP listener.
        """
        return GlobalGameServer(
            web, 0, primary, startup_database=startup_database, **(options | {"send_mask": send_mask})
        )

    with ExitStack() as stack:
        start_web, start_tcp = _reserve_worker(stack), _reserve_worker(stack)
        settings = files.model
        server = LocalWorldServer
        launch = world_options(args) | {"accounts": accounts}
        if client_tls is not None:
            server = ClientWorldServer
            client = settings.server.client or ClientSettings(name="Local Lab")
            settings = settings.model_copy(update={"server": settings.server.model_copy(update={"client": client})})
            launch["tls"] = client_tls
        web = stack.enter_context(server(database, port=0, settings=settings, start_game=start_game, **launch))
        game = stack.enter_context(web.game)
        assert web.party_follow == args.party_follow
        assert web.settings.game == files.model.game
        if clock is not None:
            web.clock = clock
        start_web(web)
        start_tcp(game)
        yield web, game
