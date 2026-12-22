"""Coordinate the local HTTP, game and resource listeners."""

import os
from contextlib import ExitStack
from functools import partial
from pathlib import Path
from threading import Event, Thread

from pwm.api.local_world import LocalWorldServer
from pwm.cdn.server import ResourceServer
from pwm.config.world import game_options, parse_options, world_options
from pwm.db import errors as storage_errors
from pwm.events import record


def _reserve_worker(stack):
    """Start an idle worker before upgrading a database or serving any requests.

    Args:
        stack: World lifetime, including startup failure cleanup.

    Returns:
        A function that hands the listener to the waiting worker after commit.
    """
    ready = Event()
    listener = None

    def serve():
        """Exit without serving when another startup step failed."""
        ready.wait()
        if listener is not None:
            listener.serve_forever()

    def activate(server):
        """Start the listener and arrange shutdown before closing its socket.

        Args:
            server: A bound service belonging to the committed world.
        """
        nonlocal listener
        stack.callback(stop)
        listener = server
        ready.set()

    def stop():
        """Wake an interrupted handoff and shut down before the socket closes."""
        if listener is not None:
            ready.set()
            listener.shutdown()

    def join():
        """Release idle workers even if a different service failed to start."""
        ready.set()
        if worker.is_alive():
            worker.join()

    worker = Thread(target=serve)
    stack.callback(join)
    worker.start()
    return activate


def start_world(
    arguments: list[str] | None = None,
    *,
    database: Path | None = None,
    api_port: int = 8060,
    game_port: int | None = None,
    allow_registration: bool = False,
    cdn_root: Path | None = None,
    cdn_port: int | None = None,
    settings=None,
    scenario=None,
    game_factory=None,
    check_acceptance_profile=False,
    check_trade_catalogs=False,
) -> None:
    """Start the configured listeners together and close them in reverse order.

    Args:
        arguments: Scenario settings or the original standalone command arguments.
        database: SQLite file. The standalone command reads this from its own arguments.
        api_port: World API port.
        game_port: Optional game TCP listener port.
        allow_registration: Enable local account creation for this run.
        cdn_root: Public resource directory, or None to disable file serving.
        cdn_port: Resource listener port, or zero to allocate a free port.
        settings: Validated TOML settings for the running world.
        scenario: Independent local exercise settings from TOML.
        game_factory: Alternate game server constructor for laboratory scenarios.
        check_acceptance_profile: Check authored acceptance data and exit without starting the world.
        check_trade_catalogs: Independently check virtual shop data and exit without starting the world.
    """
    require_profile = settings is not None and settings.server.require_acceptance_profile
    parser, args = parse_options(
        arguments,
        database=database,
        api_port=api_port,
        game_port=game_port,
        allow_registration=allow_registration,
        require_game=game_factory is not None or check_acceptance_profile or check_trade_catalogs or require_profile,
        scenario=scenario,
    )
    if cdn_root is not None:
        for option in ("accounts_file", "tls_key"):
            path = getattr(args, option)
            if path is not None and path.resolve().is_relative_to(cdn_root.resolve()):
                parser.error(f"Keep --{option.replace('_', '-')} outside --cdn-root.")
    with ExitStack() as stack:
        try:
            world_settings = world_options(args)
            if settings is not None:
                world_settings["settings"] = settings
            check_profile = check_acceptance_profile or require_profile
            game_settings = game_options(args, report_recovery=check_profile) if args.game_port is not None else None
            if check_trade_catalogs:
                from pwm.config.trade_acceptance import trade_catalog_gaps

                gaps = trade_catalog_gaps(*game_settings, economy=settings.economy if settings else None)
                if gaps:
                    parser.error("Trade catalogues incomplete:\n  " + "\n  ".join(gaps))
                print("Authored virtual trade catalogue requirements present.")
                if not check_acceptance_profile:
                    return
            if check_profile:
                from pwm.config.acceptance import acceptance_gaps

                _, options = game_settings
                quests = options.get("quest")
                record(
                    "acceptance_inputs",
                    scene_count=1 + len(options.get("extra_scenes", ())),
                    mission_count=len(quests) if isinstance(quests, list) else int(quests is not None),
                    **{
                        name: options.get(name) is not None
                        for name in (
                            "market",
                            "system_market",
                            "shop",
                            "mall",
                            "token_shop",
                            "exchange",
                            "activeness",
                            "currency_exchange",
                            "limit_shop",
                            "common_limit_shop",
                            "test_recharges",
                            "progression",
                            "practice",
                            "level_gate",
                        )
                    },
                    recharge_catalog=bool(options.get("recharge_catalog")),
                )
                gaps = acceptance_gaps(
                    *game_settings,
                    economy=settings.economy if settings else None,
                    loot=settings.loot if settings else None,
                    mission_root=args.game_profession_cdn_root,
                    scene_root=args.game_profession_cdn_root,
                    require_trade_catalogs=True,
                )
                if gaps:
                    parser.error("Acceptance profile incomplete:\n  " + "\n  ".join(gaps))
                if check_acceptance_profile:
                    print("Authored acceptance profile requirements present.")
                    return
            cdn = None
            if cdn_root is not None:
                cdn = stack.enter_context(
                    ResourceServer(
                        ("127.0.0.1", cdn_port),
                        "localhost",
                        [("/", cdn_root)],
                        notice=settings.server.notice if settings is not None else None,
                    )
                )
            factory = LocalWorldServer
            if settings is not None and settings.server.client is not None:
                from pwm.api.client import ClientWorldServer
                from pwm.config.client_inputs import client_inputs

                factory = ClientWorldServer
                world_settings.update(client_inputs(cdn_root))
            if game_settings is not None:
                from pwm.game.global_game import GlobalGameServer

                scene, options = game_settings
                world_settings["start_game"] = partial(
                    game_factory or GlobalGameServer, port=args.game_port, scene=scene, **options
                )
            start_cdn = _reserve_worker(stack) if cdn is not None else None
            start_game = _reserve_worker(stack) if game_settings is not None else None
            world = stack.enter_context(
                factory(args.state, access_key=os.environ.get("PWM_LAB_ACCESS_KEY"), port=args.port, **world_settings)
            )
            if world.game is not None:
                stack.enter_context(world.game)
                if cdn is not None and settings is not None and settings.server.world_status is not None:
                    codes = {"unlabeled": 0, "smooth": 1, "full": 2, "offline": 3}
                    cdn.world_status = (world.game.world_id, codes[settings.server.world_status])
        except (OSError, ValueError, storage_errors.Error) as error:
            parser.error("\n".join((str(error), *getattr(error, "__notes__", ()))))

        if start_game is not None:
            start_game(world.game)
        if start_cdn is not None:
            start_cdn(cdn)

        if cdn is not None:
            print(f"http://localhost:{cdn.server_port}", flush=True)
        scheme = "https" if world.tls else "http"
        print(f"{scheme}://localhost:{world.server_port}", flush=True)
        if world.game is not None:
            print(f"tcp://127.0.0.1:{world.game.server_address[1]}", flush=True)
        try:
            world.serve_forever()
        except KeyboardInterrupt:
            pass
