"""Read the local world and game profiles before starting any listeners."""

import argparse
import ssl
from pathlib import Path

from pwm.api.local_world import read_account_file
from pwm.config.base import read_json_profile, read_profile_document
from pwm.config.mission_catalog import cache_catalog_reads
from pwm.config.mission_trade_cycle import TradeCycle
from pwm.config.progress import ChatEnergy
from pwm.protocol.global_wire import load_send_mask
from pwm.protocol.registry import load_registry


def option_parser(*, database=None, api_port=8060, game_port=None, allow_registration=False):
    """Build the original command parser with optional management defaults.

    Args:
        database: External database path for the managed launcher.
        api_port: HTTP port supplied by the management command.
        game_port: Optional game port.
        allow_registration: Whether to allow local registration.

    Returns:
        Parser for the standalone or managed scenario command.
    """
    parser = argparse.ArgumentParser(description=__doc__)
    if database is None:
        parser.add_argument("--state", required=True, type=Path, help="SQLite database file")
        parser.add_argument("--port", type=int, default=8060, help="loopback TCP port")
        parser.add_argument(
            "--allow-registration", action="store_true", help="accept new local password-based accounts"
        )
        parser.add_argument("--game-port", type=int, help="loopback game TCP port for Global 1.799.0")
    else:
        parser.set_defaults(state=database, port=api_port, game_port=game_port, allow_registration=allow_registration)
    parser.add_argument("--story-timing", type=Path, help="JSON profile for the tutorial's route-note response window")
    parser.add_argument("--accounts-file", type=Path, help="JSON file with local account ids and keys")
    parser.add_argument(
        "--party-follow", action="store_true", help="enable explicit party follow steps in the HTTP world"
    )
    parser.add_argument("--plot-presence", action="store_true", help="include present guests in local plot snapshots")
    parser.add_argument(
        "--partnership-proposal-seconds", type=int, help="lifetime in seconds of new local partnership proposals"
    )
    parser.add_argument(
        "--partnership-appointment",
        type=Path,
        help="JSON file with the UTC start and end of one local partnership appointment",
    )
    parser.add_argument("--round-seasons", type=Path, help="JSON file with UTC windows for seasonal tutorial rounds")
    parser.add_argument("--tls-cert", type=Path, help="certificate for the local service")
    parser.add_argument("--tls-key", type=Path, help="private key for the local service")
    parser.add_argument(
        "--game-schemas",
        type=Path,
        help="check incoming gameplay commands against a local Global 17990 schema directory",
    )
    parser.add_argument(
        "--game-request-diagnostics", action="store_true", help="log bounded, anonymous request outcome details"
    )
    parser.add_argument("--game-random-names", type=Path, help="localized RandomNames_JD table for role creation")
    parser.add_argument("--game-profession-cdn-root", type=Path, help="mounted resource root for profession starts")
    parser.add_argument("--game-local-derivatives", type=int, nargs="+", help="reviewed local derived scene IDs")
    parser.add_argument(
        "--game-authored-scenes-only", action="store_true", help="skip mounted map discovery for isolated tests"
    )
    parser.add_argument(
        "--game-recovery-cast-fallback-ms", type=int, help="recovery duration when the mounted skill is absent"
    )
    parser.add_argument("--game-scene", type=Path, help="scene profile for the game listener")
    parser.add_argument(
        "--game-extra-scene", type=Path, action="append", help="additional scene profile for the game listener"
    )
    parser.add_argument(
        "--game-scene-players", action="store_true", help="make ready roles visible in the same scene instance"
    )
    parser.add_argument("--game-send-mask-file", type=Path, help="receive-mask bytes from the local client")
    parser.add_argument("--game-world-id", type=int, help="world ID from the local list")
    parser.add_argument(
        "--game-lab-login",
        action="store_true",
        help="admit CG_LOGIN by the debug account name instead of a 32-byte ticket",
    )
    parser.add_argument(
        "--game-bind-host",
        type=str,
        default="127.0.0.1",
        help="Interface to bind the game TCP listener on (use 0.0.0.0 to reach it from another host).",
    )
    parser.add_argument(
        "--game-progression", type=Path, help="JSON file with local experience thresholds and stat increases"
    )
    parser.add_argument("--game-level-gate", type=Path, help="JSON file with the local manual promotion gate")
    parser.add_argument("--game-starting-stats", type=Path, help="JSON file with initial stats by profession and sex")
    parser.add_argument("--game-title-luck-bonuses", type=Path, help="JSON file with authored luck bonuses by title ID")
    parser.add_argument("--game-practice", type=Path, help="JSON file with a Practice rank or a list of rank profiles")
    parser.add_argument("--game-cultivation", type=Path, help="JSON file defining trial-backed cultivation progression")
    parser.add_argument("--game-starter-rewards", type=Path, help="fixed rewards for CDN starter missions by bonus ID")
    parser.add_argument(
        "--game-guide-delivery-limits", type=int, nargs="+", help="reviewed predecessor-only delivery limit IDs"
    )
    parser.add_argument("--game-mission-rules", type=Path, help="authored rules for mounted mission continuations")
    parser.add_argument("--game-quest", type=Path, help="JSON file with an authored mission or ordered mission chain")
    parser.add_argument("--game-mission-trade", type=Path, help="explicit recurring mission trade profile")
    parser.add_argument("--game-combat", type=Path, help="JSON file with local basic attacks and combat targets")
    parser.add_argument("--game-bag", type=Path, help="JSON file with backpack capacity and grantable items")
    parser.add_argument("--game-bag-data", type=Path, help="directory with Global JD item parameter tables")
    parser.add_argument("--game-item-combine", type=Path, help="JSON profile for bound-material Item Combine")
    parser.add_argument(
        "--game-meridians", type=Path, help="JSON profile for meridian node activation and manual upgrades"
    )
    parser.add_argument("--game-sacred-books", type=Path, help="JSON profile for authored Sacred Book activations")
    parser.add_argument("--game-class-training", type=Path, help="Class skill ranks and their training costs")
    parser.add_argument(
        "--game-sacred-book-first-slot-level",
        type=int,
        help="authored player level for the first Unformed Sacred Book slot",
    )
    parser.add_argument(
        "--game-mount-skins", type=Path, help="Global export of mount skin color arrays by FashionBase ID"
    )
    parser.add_argument(
        "--game-knapsack-catalog",
        type=Path,
        help="APK row-identifiers.tsv.gz for displaying prepared personal Knapsack stacks",
    )
    parser.add_argument("--game-depot-slots", type=int, help="enable a personal Depot at NPCs with a Depot dialogue")
    parser.add_argument("--game-guild-storage-slots", type=int, help="enable unbound guild stacks over the local API")
    parser.add_argument("--game-account-storage-slots", type=int, help="enable account storage over the local JSON API")
    parser.add_argument("--game-shop", type=Path, help="JSON file with a local NPC shop and prices")
    parser.add_argument("--game-mall", type=Path, help="JSON file with static Global YuanBaoShop offers")
    parser.add_argument("--game-exchange", type=Path, help="JSON file with daily reward exchanges")
    parser.add_argument(
        "--game-currency-exchange", type=Path, help="JSON file with the local coin exchange rate and fee"
    )
    parser.add_argument("--game-token-shop", type=Path, help="JSON file with a saved Global Token Exchange event")
    parser.add_argument("--game-common-limit-shop", type=Path, help="JSON file with limited offers and per-role quotas")
    parser.add_argument("--game-limit-shop", type=Path, help="JSON file with a versioned bound-ingot catalogue")
    parser.add_argument("--game-craft", type=Path, help="JSON file with one lab gather point and crafting recipe")
    parser.add_argument("--game-constellation", type=Path, help="JSON profile for authored Constellation slots")
    parser.add_argument("--game-activeness", type=Path, help="JSON file with a combat-earned Activeness milestone")
    parser.add_argument("--game-starplate", type=Path, help="JSON file with equipment-gated trait selection")
    parser.add_argument(
        "--game-new-server-gift", type=Path, help="JSON file with sequential login gifts and an optional UTC offset"
    )
    daily_sign_in_options = parser.add_mutually_exclusive_group()
    daily_sign_in_options.add_argument(
        "--game-daily-sign-in", action="store_true", help="Enable the fixed first-day Daily Sign-In lab reward"
    )
    daily_sign_in_options.add_argument(
        "--game-daily-sign-in-calendar",
        type=Path,
        help="JSON file with a local Daily Sign-In start time and per-day rewards",
    )
    parser.add_argument("--game-recharge-catalog", action="store_true", help="show the built-in recharge catalogue")
    parser.add_argument("--game-vouchers", type=Path, help="JSON file with one-time test wallet credits")
    parser.add_argument("--game-test-recharges", type=Path, help="JSON file with local test checkout products")
    parser.add_argument(
        "--game-airbus", type=Path, help="JSON list of AirBus boarding points and their unlock missions"
    )
    parser.add_argument(
        "--game-tournament-lottery", type=Path, help="JSON object with Conrad's scene, radius and pearl ID"
    )
    parser.add_argument("--game-homestead-map", action="store_true", help="enable the empty Homestead Tribe map")
    parser.add_argument(
        "--game-guild-alliance-accept",
        action="store_true",
        help="enable TCP acceptance of existing authored guild proposals",
    )
    parser.add_argument(
        "--game-guild-alliance-propose", action="store_true", help="enable TCP submission of authored guild proposals"
    )
    parser.add_argument(
        "--game-league-rankings",
        action="store_true",
        help="open the native Guild and Ranking menus for authored leagues",
    )
    parser.add_argument("--game-card-formations", type=Path, help="JSON profile for a prepared card and its slots")
    parser.add_argument("--game-mount-spirit-mission", type=int, help="Quest granting Mount Spirit at level 30")
    parser.add_argument("--game-eidolon-missions", type=Path, help="Quest unlocks keyed by companion GUID")
    parser.add_argument("--game-fate-charms", type=Path, help="Local slot, strength and material profile")
    parser.add_argument(
        "--game-fate-presets", action="store_true", help="enable selection of saved local Fate Chart presets"
    )
    parser.add_argument(
        "--game-fate-min-level", type=int, help="minimum character level for Fate Chart presets (239 for Global JD)"
    )
    parser.add_argument(
        "--game-partnership-snapshots",
        action="store_true",
        help="restore accepted local partner identity after scene entry",
    )
    parser.add_argument(
        "--game-partnership-share",
        action="store_true",
        help="restore local partner identity and enable certificate export",
    )
    parser.add_argument("--game-guild-training", type=Path, help="authored guild rank costs and limits")
    parser.add_argument("--game-home-scene", type=Path, help="authored scene profile for private TCP homes")
    parser.add_argument("--game-home-min-level", type=int, help="minimum role level for an authored private home")
    parser.add_argument("--game-mail", type=Path, help="JSON list of system mail deliveries for existing roles")
    parser.add_argument("--game-market", type=Path, help="JSON profile for the local Riverside Market lab")
    parser.add_argument("--game-system-market", type=Path, help="JSON profile for system market categories")
    parser.add_argument("--game-auction", type=Path, help="JSON profile for local World Auction listings")
    parser.add_argument("--game-test-bid-credits", type=int, help="initial credits for local synthetic auction bids")
    parser.add_argument(
        "--game-test-guild-auction", action="store_true", help="enable local Guild League listings and bids"
    )
    parser.add_argument(
        "--game-test-guild-auction-membership-24h",
        action="store_true",
        help="require 24 hours of accepted membership to bid in the local Guild League",
    )
    parser.add_argument(
        "--game-world-chat-cooldown",
        type=int,
        help="enable local World chat with an interval in seconds (0 for no interval)",
    )
    parser.add_argument("--game-bigworld-chat", type=Path, help="JSON profile for local BigWorld text chat")
    parser.add_argument("--game-chat-energy", type=Path, help="JSON profile for World and BigWorld energy rules")
    parser.add_argument(
        "--game-voice-input",
        action="store_true",
        help="show the microphone and relay World, Party and Guild voice references without speech recognition",
    )
    parser.add_argument(
        "--game-nearby-chat-radius",
        type=float,
        help="enable local Nearby chat within this distance (requires --game-scene-players)",
    )
    parser.add_argument("--game-talismans", type=Path, help="JSON roster of talisman costs and salvage rewards")
    parser.add_argument("--game-artifacts", type=Path, help="JSON catalog for the authored artifact pack")
    parser.add_argument(
        "--game-guild-horn",
        action="store_true",
        help="enable free authored Guild Horn text (requires --game-scene-players)",
    )
    parser.add_argument(
        "--game-guild-horn-item-id",
        type=int,
        help="charge one configured backpack item per accepted Guild Horn message",
    )
    parser.add_argument(
        "--game-loudspeaker-item-id",
        type=int,
        help="charge this backpack item for authored local channel 6 (requires bag, scene players and World cooldown)",
    )
    parser.set_defaults(game_recovery_points=None)
    return parser


def parse_options(argv, *, database, api_port, game_port, allow_registration, require_game, scenario=None):
    """Apply explicit command values before checking cross-profile requirements.

    Args:
        argv: Original flags or arguments after the management separator.
        database: Database path for the managed launcher.
        api_port: HTTP port.
        game_port: Optional TCP port.
        allow_registration: Whether to allow local registration.
        require_game: Whether the caller requires the game listener.
        scenario: Optional TOML defaults with resolved paths.

    Returns:
        Parser and checked launch arguments.
    """
    parser = option_parser(
        database=database, api_port=api_port, game_port=game_port, allow_registration=allow_registration
    )
    args = parser.parse_args(argv)
    explicit_calendar = args.game_daily_sign_in or args.game_daily_sign_in_calendar is not None
    for name, value in (scenario or {}).items():
        if explicit_calendar and name in ("game_daily_sign_in", "game_daily_sign_in_calendar"):
            continue
        if getattr(args, name) is None or getattr(args, name) is False:
            setattr(args, name, value)
    if args.game_daily_sign_in and args.game_daily_sign_in_calendar is not None:
        parser.error("--game-daily-sign-in and --game-daily-sign-in-calendar cannot be combined")
    if not 0 <= args.port <= 65535:
        parser.error("--port must be between 0 and 65535")
    if args.game_constellation is not None and args.game_bag is None:
        parser.error("--game-constellation requires --game-bag with the slot materials")
    if bool(args.tls_cert) != bool(args.tls_key):
        parser.error("--tls-cert and --tls-key are required together")
    if args.game_bag_data is not None and args.game_bag is None:
        parser.error("--game-bag-data requires --game-bag with backpack capacity and item selection")
    if args.game_item_combine is not None and args.game_bag is None:
        parser.error("--game-item-combine requires --game-bag with the material and product items")
    if args.game_test_guild_auction_membership_24h and not args.game_test_guild_auction:
        parser.error("--game-test-guild-auction-membership-24h requires --game-test-guild-auction")
    if args.game_fate_charms is not None and not args.game_fate_presets:
        parser.error("--game-fate-charms requires --game-fate-presets")
    if args.game_fate_min_level is not None and (not args.game_fate_presets or args.game_fate_min_level < 1):
        parser.error("--game-fate-min-level requires --game-fate-presets and a positive level")
    if args.game_home_min_level is not None and args.game_home_scene is None:
        parser.error("--game-home-min-level requires --game-home-scene")
    if args.game_talismans is not None and args.game_bag is None:
        parser.error("--game-talismans requires --game-bag")
    if args.game_meridians is not None and args.game_bag is None:
        parser.error("--game-meridians requires --game-bag with the authored material")
    if args.game_sacred_books is not None and args.game_bag is None:
        parser.error("--game-sacred-books requires --game-bag with the activation items")
    if args.game_loudspeaker_item_id is not None and args.game_bag is None:
        parser.error("--game-loudspeaker-item-id requires --game-bag with the configured Horn item")
    if args.game_loudspeaker_item_id is not None and args.game_world_chat_cooldown is None:
        parser.error("--game-loudspeaker-item-id requires --game-world-chat-cooldown")
    if args.game_loudspeaker_item_id is not None and not args.game_scene_players:
        parser.error("--game-loudspeaker-item-id requires --game-scene-players")
    if args.game_guild_horn_item_id is not None and args.game_bag is None:
        parser.error("--game-guild-horn-item-id requires --game-bag with the configured item")
    if args.game_guild_horn_item_id is not None and not args.game_scene_players:
        parser.error("--game-guild-horn-item-id requires --game-scene-players")
    if args.game_mount_skins is not None and args.game_bag_data is None:
        parser.error("--game-mount-skins requires --game-bag-data for item eligibility")
    if args.game_knapsack_catalog is not None and args.game_bag is None:
        parser.error("--game-knapsack-catalog requires --game-bag with backpack capacity and item selection")
    if args.game_depot_slots is not None and args.game_bag_data is None:
        parser.error("--game-depot-slots requires --game-bag-data for item eligibility")
    if args.game_guild_storage_slots is not None and args.game_bag is None:
        parser.error("--game-guild-storage-slots requires --game-bag")
    if args.game_account_storage_slots is not None and args.game_bag is None:
        parser.error("--game-account-storage-slots requires --game-bag")
    if args.game_mount_spirit_mission is not None and args.game_quest is None:
        parser.error("--game-mount-spirit-mission requires --game-quest")
    if args.game_auction is not None and args.game_bag_data is None:
        parser.error("--game-auction requires --game-bag-data for item eligibility")
    game_options = (args.game_port, args.game_scene, args.game_send_mask_file)
    game_requested = any(
        name.startswith("game_") and value is not None and value is not False for name, value in vars(args).items()
    )
    if (require_game or game_requested) and None in game_options:
        parser.error("--game-port, --game-scene and --game-send-mask-file are required together")
    if args.game_port is not None and not 0 <= args.game_port <= 65535:
        parser.error("--game-port must be between 0 and 65535")
    if args.game_world_id is None:
        args.game_world_id = 9999
    return parser, args


def read_profile(source, *, encoding):
    """Read inline, TOML and legacy JSON profiles with consistent null handling.

    Args:
        source: Resolved profile path or an already decoded exercise.
        encoding: Encoding historically used for this profile.

    Returns:
        The decoded profile.

    Raises:
        ValueError: The profile encoding, syntax or explicit null markers are invalid.
        OSError: An external profile cannot be read.
    """
    if not isinstance(source, Path):
        return source
    if source.suffix.lower() == ".toml":
        from pwm.config.scenario import decode_nulls

        return decode_nulls(read_profile_document(source))
    return read_json_profile(source, encoding=encoding)


def read_quest_profile(source):
    """Load separate JSON quest chains while preserving their boundaries.

    Only the first quest of a separate document receives an explicit empty
    prerequisite when none was authored. Existing inline profiles and single
    JSON references retain their previous shape and interpretation.

    Args:
        source: Inline quest, list of quests, JSON path or list of JSON paths.

    Returns:
        The decoded profile or one combined list of independent chains.

    Raises:
        ValueError: A list of paths contains duplicates or an invalid document.
        OSError: A referenced document cannot be read.
    """
    if not isinstance(source, list) or not any(isinstance(item, Path) for item in source):
        return read_profile(source, encoding="utf-8")
    if not all(isinstance(item, Path) for item in source):
        raise ValueError("Quest profile paths cannot be mixed with inline quests")
    seen_paths, seen_ids = set(), set()
    quests = []
    for path in source:
        resolved = path.resolve()
        if resolved in seen_paths:
            raise ValueError(f"{path}: Duplicate quest profile file")
        seen_paths.add(resolved)
        document = read_json_profile(path)
        chain = document if isinstance(document, list) else [document]
        if not chain or any(not isinstance(item, dict) or not item for item in chain):
            raise ValueError(f"{path}: Expected a nonempty quest object or array of objects")
        first, *rest = chain
        if not {"prerequisite_id", "prerequisite_any_of"} & first.keys():
            first = dict(first, prerequisite_id=None)
        for mission in (first, *rest):
            mission_id = mission.get("mission_id")
            if type(mission_id) is int:
                if mission_id in seen_ids:
                    raise ValueError(f"{path}: Duplicate quest mission ID {mission_id}")
                seen_ids.add(mission_id)
            quests.append(mission)
    return quests


def world_options(args):
    """Validate HTTP, account and calendar inputs before opening the world database.

    Args:
        args: Resolved launch arguments.

    Returns:
        HTTP world constructor settings.

    Raises:
        ValueError: A provided profile is missing required data.
    """
    context = None
    if args.tls_cert:
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.load_cert_chain(args.tls_cert, args.tls_key)
    accounts = read_account_file(args.accounts_file) if args.accounts_file else None
    round_seasons = None
    if args.round_seasons is not None:
        round_seasons = read_profile(args.round_seasons, encoding="utf-8-sig")
        if round_seasons is None:
            raise ValueError("--round-seasons requires a nonempty JSON array")
    appointment = None
    if args.partnership_appointment is not None:
        appointment = read_profile(args.partnership_appointment, encoding="utf-8-sig")
        if appointment is None:
            raise ValueError("--partnership-appointment requires a JSON object")
    return dict(
        tls=context,
        accounts=accounts,
        allow_registration=args.allow_registration,
        round_seasons=round_seasons,
        party_follow=args.party_follow,
        plot_presence=args.plot_presence,
        partnership_proposal_seconds=args.partnership_proposal_seconds,
        partnership_appointment=appointment,
        story_timing=read_profile(args.story_timing, encoding="utf-8") if args.story_timing else None,
    )


def load_object(path, option, *, encoding):
    """Load an optional object from TOML or JSON.

    Args:
        path: Profile, source path or None.
        option: Original CLI name used in diagnostic messages.
        encoding: Optional JSON source encoding.

    Returns:
        Profile object or None.

    Raises:
        ValueError: The profile is not an object.
    """
    if path is None:
        return None
    data = read_profile(path, encoding=encoding)
    if not isinstance(data, dict):
        raise ValueError(f"{option} requires a JSON object")
    return data


def scenario_scene(source, *, grids=None):
    """Load an external or inline scene.

    Args:
        source: Existing file or decoded scene with resolved terrain paths.
        grids: Optional terrain cache scoped to one world load.

    Returns:
        An initialized scene.
    """
    from pwm.game.global_game import load_scene, parse_scene

    return load_scene(source, grids=grids) if isinstance(source, Path) else parse_scene(source, grids=grids)


@cache_catalog_reads()
def game_options(args, *, report_recovery=False):
    """Load the entry scene and selected game profiles.

    Args:
        args: Resolved launch arguments.
        report_recovery: Emit recovery source diagnostics for checked scenes.

    Returns:
        Initial scene and game constructor settings.

    Raises:
        ValueError: A selected profile has an invalid shape.
    """
    talismans = load_object(args.game_talismans, "--game-talismans", encoding="utf-8-sig")
    artifacts = load_object(args.game_artifacts, "--game-artifacts", encoding="utf-8-sig")
    progression = None
    if args.game_progression is not None:
        progression = read_profile(args.game_progression, encoding="utf-8")
        if progression is None:
            raise ValueError("--game-progression requires a JSON object")
    level_gate = None
    if args.game_level_gate is not None:
        level_gate = read_profile(args.game_level_gate, encoding="utf-8")
        if level_gate is None:
            raise ValueError("--game-level-gate requires a JSON object")
    starting_stats = None
    if args.game_starting_stats is not None:
        starting_stats = read_profile(args.game_starting_stats, encoding="utf-8")
        if starting_stats is None:
            raise ValueError("--game-starting-stats requires a JSON object")
    title_luck_bonuses = None
    if args.game_title_luck_bonuses is not None:
        title_luck_bonuses = read_profile(args.game_title_luck_bonuses, encoding="utf-8")
        if title_luck_bonuses is None:
            raise ValueError("--game-title-luck-bonuses requires a JSON object")
    practice = None
    if args.game_practice is not None:
        practice = read_profile(args.game_practice, encoding="utf-8")
        if not isinstance(practice, (dict, list)):
            raise ValueError("--game-practice requires a JSON object or list of Practice ranks")
    cultivation = load_object(args.game_cultivation, "--game-cultivation", encoding="utf-8-sig")
    quest = None
    if args.game_quest is not None:
        quest = read_quest_profile(args.game_quest)
        if quest is None:
            raise ValueError("--game-quest requires a JSON mission object or array")
    combat = None
    if args.game_combat is not None:
        combat = read_profile(args.game_combat, encoding="utf-8")
        if combat is None:
            raise ValueError("--game-combat requires a JSON object")
    constellation = load_object(args.game_constellation, "--game-constellation", encoding="utf-8-sig")
    bag = None
    if args.game_bag is not None:
        bag = read_profile(args.game_bag, encoding="utf-8")
        if bag is None:
            raise ValueError("--game-bag requires a JSON object")
        if args.game_bag_data is not None:
            from pwm.game.global_item_data import backpack_from_tables

            mount_skins = (
                None if args.game_mount_skins is None else read_profile(args.game_mount_skins, encoding="utf-8-sig")
            )
            if args.game_mount_skins is not None and mount_skins is None:
                raise ValueError("--game-mount-skins requires a JSON object")
            bag = backpack_from_tables(args.game_bag_data, bag, mount_skins=mount_skins)
    meridians = load_object(args.game_meridians, "--game-meridians", encoding="utf-8-sig")
    item_combine = load_object(args.game_item_combine, "--game-item-combine", encoding="utf-8-sig")
    sacred_books = load_object(args.game_sacred_books, "--game-sacred-books", encoding="utf-8-sig")
    class_training = load_object(args.game_class_training, "--game-class-training", encoding="utf-8-sig")
    shop = None
    if args.game_shop is not None:
        shop = read_profile(args.game_shop, encoding="utf-8")
        if shop is None:
            raise ValueError("--game-shop requires a JSON object")
    mall = load_object(args.game_mall, "--game-mall", encoding="utf-8")
    exchange = load_object(args.game_exchange, "--game-exchange", encoding="utf-8")
    currency_exchange = load_object(args.game_currency_exchange, "--game-currency-exchange", encoding="utf-8")
    token_shop = load_object(args.game_token_shop, "--game-token-shop", encoding="utf-8")
    common_limit_shop = load_object(args.game_common_limit_shop, "--game-common-limit-shop", encoding="utf-8")
    limit_shop = load_object(args.game_limit_shop, "--game-limit-shop", encoding="utf-8")
    vouchers = load_object(args.game_vouchers, "--game-vouchers", encoding="utf-8")
    test_recharges = load_object(args.game_test_recharges, "--game-test-recharges", encoding="utf-8")
    craft = load_object(args.game_craft, "--game-craft", encoding="utf-8")
    activeness = load_object(args.game_activeness, "--game-activeness", encoding="utf-8")
    starplate = load_object(args.game_starplate, "--game-starplate", encoding="utf-8")
    new_server_gift = load_object(args.game_new_server_gift, "--game-new-server-gift", encoding="utf-8")
    daily_sign_in = args.game_daily_sign_in
    if args.game_daily_sign_in_calendar is not None:
        daily_sign_in = read_profile(args.game_daily_sign_in_calendar, encoding="utf-8")
        if not isinstance(daily_sign_in, dict):
            raise ValueError("--game-daily-sign-in-calendar requires a JSON object")
    airbus = None
    if args.game_airbus is not None:
        airbus = read_profile(args.game_airbus, encoding="utf-8")
        if not isinstance(airbus, list):
            raise ValueError("--game-airbus requires a JSON list")
    tournament_lottery = load_object(args.game_tournament_lottery, "--game-tournament-lottery", encoding="utf-8")
    mail = None
    if args.game_mail is not None:
        mail = read_profile(args.game_mail, encoding="utf-8")
        if not isinstance(mail, list):
            raise ValueError("--game-mail requires a JSON list")
    market = load_object(args.game_market, "--game-market", encoding="utf-8")
    system_market = load_object(args.game_system_market, "--game-system-market", encoding="utf-8")
    auction = load_object(args.game_auction, "--game-auction", encoding="utf-8-sig")
    profiles = [args.game_scene, *(args.game_extra_scene or ())]
    creation_models = None
    if args.game_profession_cdn_root is not None:
        from pwm.config.profession_starts import profession_scenes

        profiles, creation_models = profession_scenes(args.game_profession_cdn_root, profiles)
    from pwm.config.recovery import recovery_cast_time, resolve_recovery_points

    grids = {}
    if args.game_home_scene is not None:
        profiles = [*profiles, args.game_home_scene]
    scenes = [scenario_scene(profile, grids=grids) for profile in profiles]
    if args.game_local_derivatives and (args.game_profession_cdn_root is None or args.game_authored_scenes_only):
        raise ValueError("Local derivatives require mounted scene discovery")
    if args.game_profession_cdn_root is not None and not args.game_authored_scenes_only:
        from pwm.config.scene_sources import discover_scenes

        scenes.extend(
            discover_scenes(args.game_profession_cdn_root, scenes, grids, derivatives=args.game_local_derivatives or ())
        )
    scenes = resolve_recovery_points(
        args.game_profession_cdn_root, scenes, overrides=args.game_recovery_points, report_recovery=report_recovery
    )
    recovery_cast_ms = recovery_cast_time(
        args.game_profession_cdn_root, scenes, fallback=args.game_recovery_cast_fallback_ms
    )
    if args.game_home_scene is not None:
        home_scene = scenes.pop(len(profiles) - 1)
    if args.game_mission_rules is not None and args.game_starter_rewards is None:
        raise ValueError("Mission rules require --game-starter-rewards")
    if args.game_guide_delivery_limits is not None and args.game_starter_rewards is None:
        raise ValueError("Guide deliveries require --game-starter-rewards")
    if args.game_starter_rewards is not None:
        from pwm.config.starter_missions import starter_missions

        rules = None
        if args.game_mission_rules is not None:
            from pwm.config.mission_rules import read_mission_rules

            rules = read_mission_rules(args.game_mission_rules)
            client_steps = {step for rule in rules.values() for step in rule.client_steps or ()}
            authored = quest if isinstance(quest, list) else [quest]
            conflict = client_steps.intersection(
                row["mission_id"] for row in authored if isinstance(row, dict) and type(row.get("mission_id")) is int
            )
            if conflict:
                raise ValueError(f"Client steps already configured as quests: {sorted(conflict)}")
        starters, scenes = starter_missions(
            args.game_profession_cdn_root,
            scenes,
            args.game_starter_rewards,
            delivery_limits=args.game_guide_delivery_limits,
            continuation_rules=rules,
        )
        if quest is not None:
            chain = quest if isinstance(quest, list) else [quest]
            if not chain or not isinstance(chain[0], dict):
                raise ValueError("Expected a nonempty authored quest chain")
            first, *rest = chain
            if not {"prerequisite_id", "prerequisite_any_of"} & first.keys():
                first = dict(first, prerequisite_id=None)
            starters.extend((first, *rest))
        if quest is not None or args.game_guide_delivery_limits is not None or args.game_mission_rules is not None:
            from pwm.game.global_missions import parse_missions

            parse_missions(starters)
        quest = starters
    scene, *extra_scenes = scenes
    depot = None
    if args.game_depot_slots is not None:
        from pwm.game.global_depot import depot_from_tables

        npc_data_ids = {npc.data_id for profile in (scene, *extra_scenes) for npc in profile.npcs}
        depot = depot_from_tables(args.game_bag_data, bag, args.game_depot_slots, npc_data_ids=npc_data_ids)
    kitbag_items = None
    if args.game_knapsack_catalog is not None:
        from pwm.game.global_inventory import kitbag_items_from_catalog

        kitbag_items = kitbag_items_from_catalog(args.game_knapsack_catalog)
    guild_training = load_object(args.game_guild_training, "--game-guild-training", encoding="utf-8-sig")
    charms = load_object(args.game_fate_charms, "--game-fate-charms", encoding="utf-8-sig")
    cards = load_object(args.game_card_formations, "--game-card-formations", encoding="utf-8-sig")
    bigworld_chat = load_object(args.game_bigworld_chat, "--game-bigworld-chat", encoding="utf-8-sig")
    chat_energy = load_object(args.game_chat_energy, "--game-chat-energy", encoding="utf-8-sig")
    mission_trade = None
    if args.game_mission_trade is not None:
        profile = load_object(args.game_mission_trade, "--game-mission-trade", encoding="utf-8-sig")
        mission_trade = TradeCycle.model_validate(profile)
    return scene, dict(
        world_id=args.game_world_id,
        **({"random_names": args.game_random_names} if args.game_random_names else {}),
        send_mask=load_send_mask(args.game_send_mask_file),
        bind_host=args.game_bind_host,
        **({"registry": load_registry(args.game_schemas)} if args.game_schemas else {}),
        **({"request_diagnostics": True} if args.game_request_diagnostics else {}),
        extra_scenes=extra_scenes,
        **({"recovery_cast_ms": recovery_cast_ms} if recovery_cast_ms is not None else {}),
        **({"creation_models": creation_models} if creation_models is not None else {}),
        progression=progression,
        quest=quest,
        **({"mission_trade": mission_trade} if mission_trade is not None else {}),
        starting_stats=starting_stats,
        world_chat_cooldown=args.game_world_chat_cooldown,
        bag=bag,
        **({"bigworld_chat": bigworld_chat} if bigworld_chat is not None else {}),
        **({"chat_energy": ChatEnergy.model_validate(chat_energy).model_dump()} if chat_energy is not None else {}),
        **({"title_luck_bonuses": title_luck_bonuses} if title_luck_bonuses is not None else {}),
        **({"practice": practice} if practice is not None else {}),
        **({"cultivation": cultivation} if cultivation is not None else {}),
        **({"voice_input": True} if args.game_voice_input else {}),
        **({"nearby_chat_radius": args.game_nearby_chat_radius} if args.game_nearby_chat_radius is not None else {}),
        **({"guild_horn": True} if args.game_guild_horn or args.game_guild_horn_item_id is not None else {}),
        **({"guild_horn_item_id": args.game_guild_horn_item_id} if args.game_guild_horn_item_id is not None else {}),
        **({"loudspeaker_item_id": args.game_loudspeaker_item_id} if args.game_loudspeaker_item_id is not None else {}),
        **({"item_combine": item_combine} if item_combine is not None else {}),
        **({"meridians": meridians} if meridians is not None else {}),
        **({"sacred_books": sacred_books} if sacred_books is not None else {}),
        **({"class_training": class_training} if class_training is not None else {}),
        **(
            {"sacred_book_first_slot_level": args.game_sacred_book_first_slot_level}
            if args.game_sacred_book_first_slot_level is not None
            else {}
        ),
        **({"shop": shop} if shop is not None else {}),
        **({"level_gate": level_gate} if level_gate is not None else {}),
        **({"combat": combat} if combat is not None else {}),
        **({"constellation": constellation} if constellation is not None else {}),
        **({"mail": mail} if mail is not None else {}),
        **({"market": market} if market is not None else {}),
        **({"system_market": system_market} if system_market is not None else {}),
        **({"auction": auction, "auction_tables": args.game_bag_data} if auction is not None else {}),
        **({"test_bid_credits": args.game_test_bid_credits} if args.game_test_bid_credits is not None else {}),
        **({"test_guild_auction": True} if args.game_test_guild_auction else {}),
        **({"test_guild_auction_membership_24h": True} if args.game_test_guild_auction_membership_24h else {}),
        **({"mall": mall} if mall is not None else {}),
        **({"exchange": exchange} if exchange is not None else {}),
        **({"currency_exchange": currency_exchange} if currency_exchange is not None else {}),
        **({"token_shop": token_shop} if token_shop is not None else {}),
        **({"common_limit_shop": common_limit_shop} if common_limit_shop is not None else {}),
        **({"limit_shop": limit_shop} if limit_shop is not None else {}),
        **({"craft": craft} if craft is not None else {}),
        **({"activeness": activeness} if activeness is not None else {}),
        **({"starplate": starplate} if starplate is not None else {}),
        **({"new_server_gift": new_server_gift} if new_server_gift is not None else {}),
        **({"daily_sign_in": daily_sign_in} if daily_sign_in is not False else {}),
        **({"recharge_catalog": True} if args.game_recharge_catalog else {}),
        **({"vouchers": vouchers} if vouchers is not None else {}),
        **({"test_recharges": test_recharges} if test_recharges is not None else {}),
        **({"depot": depot} if depot is not None else {}),
        **({"guild_storage_slots": args.game_guild_storage_slots} if args.game_guild_storage_slots is not None else {}),
        **(
            {"account_storage_slots": args.game_account_storage_slots}
            if args.game_account_storage_slots is not None
            else {}
        ),
        **({"kitbag_items": kitbag_items} if kitbag_items is not None else {}),
        **({"talismans": talismans} if talismans is not None else {}),
        **({"artifacts": artifacts} if artifacts is not None else {}),
        **({"airbus": airbus} if airbus is not None else {}),
        **({"tournament_lottery": tournament_lottery} if tournament_lottery is not None else {}),
        **({"homestead_map": True} if args.game_homestead_map else {}),
        **({"guild_training": guild_training} if guild_training is not None else {}),
        **({"partnership_snapshots": True} if args.game_partnership_snapshots else {}),
        **({"partnership_share": True} if args.game_partnership_share else {}),
        **({"fate_presets": True, "fate_min_level": args.game_fate_min_level} if args.game_fate_presets else {}),
        **(
            {"mount_spirit_mission": args.game_mount_spirit_mission}
            if args.game_mount_spirit_mission is not None
            else {}
        ),
        **(
            {"eidolon_missions": read_profile(args.game_eidolon_missions, encoding="utf-8-sig")}
            if args.game_eidolon_missions is not None
            else {}
        ),
        **({"fate_charms": charms} if charms is not None else {}),
        **({"card_formations": cards} if cards is not None else {}),
        **({"guild_alliance_accept": True} if args.game_guild_alliance_accept else {}),
        **({"guild_alliance_propose": True} if args.game_guild_alliance_propose else {}),
        **({"league_ranking_ui": True} if args.game_league_rankings else {}),
        **(
            {
                "home_scene": home_scene,
                "home_min_level": args.game_home_min_level,
            }
            if args.game_home_scene is not None
            else {}
        ),
        **({"scene_players": True} if args.game_scene_players else {}),
        **({"lab_login": True} if args.game_lab_login else {}),
    )
