"""Validate and play a configured daily trade circuit in an isolated world."""

import argparse
import json
import math
from contextlib import contextmanager
from dataclasses import replace
from datetime import datetime, time, timezone
from pathlib import Path
from tempfile import TemporaryDirectory

from compile_quest_trade_plan import compile_trade_plan
from quest_trade_merchants import prepare_trade_merchants
from quest_trade_replay import ACCOUNT, run_trade_trials
from quest_trade_routes import audit_trade_routes

from pwm.api.local_world import LocalWorldServer
from pwm.config.base import Model, read_profile_document
from pwm.config.documents import ConfigFiles
from pwm.config.profile_fields import Id, Pair, Point
from pwm.config.scenario import resolve_scenario
from pwm.config.world import game_options, parse_options, world_options
from pwm.game.global_game import GlobalGameServer
from pwm.game.global_inventory import BagItem, BagProfile
from pwm.game.mission_trade import TradeOffice
from pwm.game.mission_trade_travel import depart, safe_stop


class TradeStop(Model):
    """Explicit local landing for one scheduled courier leg."""

    giver: Id
    recipient: Id
    position: Point


class TradeWorld(Model):
    """Authorized public transport and local stops for the exchange trial."""

    first_server_id: Id
    public_routes: list[Pair]
    stop: list[TradeStop] = []

    def resolve(self, cycle, scenes):
        """Check directed journeys and disallow landing inside an active contact.

        Args:
            cycle: Validated schedule with equivalent variants.
            scenes: Public map registry with the selected merchants.

        Returns:
            Directed scene pairs and landing coordinates keyed by merchant pair.

        Raises:
            ValueError: A declaration is ambiguous, disconnected or unsafe.
        """
        legs = {(s.giver.npc_id, s.recipient.npc_id): s for s in cycle.variants[0].steps}
        allowed = {
            (s.giver.scene_id, s.recipient.scene_id) for s in legs.values() if s.giver.scene_id != s.recipient.scene_id
        }
        routes = frozenset(map(tuple, self.public_routes))
        if not routes <= allowed or len(routes) != len(self.public_routes):
            raise ValueError("Unverified or duplicate public trade route")
        stops = {}
        for landing in self.stop:
            key = (landing.giver, landing.recipient)
            if key not in legs or key in stops:
                raise ValueError(f"Unknown or duplicate trade stop {key}")
            leg = legs[key]
            source, target = leg.giver.scene_id, leg.recipient.scene_id
            city = scenes.get(target)
            same = source == target
            point = tuple(landing.position)
            if (
                not same
                and (source, target) not in routes
                or source not in scenes
                or city is None
                or city.arrival_only
                or not city.supports_public_return
                or not city.require_ground_contact
                or not city.ground
                or not all(math.isfinite(x) for x in point)
                or not safe_stop(city, point, (leg.giver, leg.recipient) if same else (leg.recipient,))
            ):
                raise ValueError(f"Unverified public arrival for trade stop {key}")
            stops[key] = point
        return routes, stops


def trade_cities(plan, scenes):
    """Select public courier stops without stripping other services from the cities.

    Args:
        plan: Validated rotations sharing the same merchant circuit.
        scenes: Mounted cities and injected test merchants.

    Returns:
        Original public city definitions keyed by map ID.

    Raises:
        ValueError: A city is missing, private or lacks authoritative ground.
    """
    result = {}
    for key in sorted({step.giver.scene_id for step in plan.variants[0].steps}):
        city = scenes.get(key)
        if (
            city is None
            or city.class_id != key
            or city.arrival_only
            or not city.supports_public_return
            or not city.require_ground_contact
            or city.ground is None
        ):
            raise ValueError(f"Unverified public trade city {key}")
        result[key] = city
    return result


def trade_inventory(cycle, bag):
    """Add the local bound tokens to a copy of the complete equipment catalog.

    Args:
        cycle: Daily rotation with reviewed item identities.
        bag: Configured inventory before adding the trade test.

    Returns:
        A new inventory profile preserving the existing items and services.

    Raises:
        ValueError: No inventory is mounted or an item ID is already in use.
    """
    tokens = {leg.debit.item_id: BagItem(1, True) for leg in cycle.variants[0].steps}
    if not isinstance(bag, BagProfile) or tokens.keys() & bag.items.keys():
        raise ValueError("Trade tokens require a separate item range in a mounted inventory")
    return replace(bag, items=bag.items | tokens)


def verify_trade(profiles, policy_dir):
    """Audit the original map registry and replay the authored rotations in temporary worlds.

    Args:
        profiles: Ordered server profile paths with the mounted table root.
        policy_dir: Directory containing balance, token and travel policies.

    Returns:
        Original contact coverage, fixture conditions and per-rotation proofs.

    Raises:
        ValueError: Required profile, actor or route evidence is missing or inconsistent.
    """
    files = ConfigFiles.load(profiles)
    scenario = resolve_scenario(files)
    _, args = parse_options(
        [], database=":memory:", api_port=0, game_port=0, allow_registration=False, require_game=True, scenario=scenario
    )
    if not args.game_profession_cdn_root:
        raise ValueError("Trade verification requires a mounted catalog")
    root = Path(args.game_profession_cdn_root)
    primary, options = game_options(args)
    scenes = {city.class_id: city for city in (primary, *options["extra_scenes"])}
    plan = compile_trade_plan(root, policy_dir / "quest-balance.toml", policy_dir / "quest-trade-plan.toml")
    initial = audit_trade_routes(plan, scenes)
    policy = TradeWorld.model_validate(read_profile_document(policy_dir / "quest-trade-world.toml"))
    cycle, actors = prepare_trade_merchants(root, plan, scenes, first_server_id=policy.first_server_id)
    cities = trade_cities(cycle, actors)
    routes, stops = policy.resolve(cycle, cities)
    args.accounts_file = args.tls_cert = args.tls_key = None
    settings = world_options(args) | {"accounts": {ACCOUNT: "x" * 32}}
    options.update(
        extra_scenes=tuple(actors[city.class_id] for city in options["extra_scenes"]),
        bag=trade_inventory(cycle, options["bag"]),
        send_mask=b"synthetic-trade",
    )

    def start_game(web, *, startup_database):
        """Construct the normal game listener with the merchant overlay.

        Args:
            web: Disposable world using the mounted service configuration.
            startup_database: Existing startup transaction.

        Returns:
            Unpublished, local game server.
        """
        return GlobalGameServer(web, 0, actors[primary.class_id], startup_database=startup_database, **options)

    @contextmanager
    def open_world(path, schedule, registry, source, day):
        """Reopen all services in isolation without importing operator accounts.

        Args:
            path: Fresh or restarting database for one daily variant.
            schedule: Checked exchange cycle.
            registry: Public cities serving the circuit.
            source: First merchant's city.
            day: Simulated UTC day.

        Yields:
            Trade office for the configured game server.

        Raises:
            ValueError: The starting city differs from the checked registry.
        """
        clock = datetime.combine(day, time(), tzinfo=timezone.utc).timestamp()
        with (
            LocalWorldServer(path, port=0, settings=files.model, start_game=start_game, **settings) as web,
            web.game as game,
        ):
            if game.scenes.get(source) is not registry[source]:
                raise ValueError("Trade source is not the verified city")
            web.clock = lambda: clock
            yield TradeOffice(game, schedule)

    with TemporaryDirectory(prefix="trade-cycle-") as work:
        result = run_trade_trials(cycle, cities, routes, Path(work), depart=depart, stops=stops, open_world=open_world)
    result["original_routes"] = initial["summary"]
    result["original_route_audit"] = initial
    result["fixture"] = {
        "scene_ids": sorted(cities),
        "added_merchants": sum(len(city.npcs) - len(scenes[key].npcs) for key, city in cities.items()),
        "public_routes": len(routes),
        "authored_stops": len(stops),
        "synthetic_scene_ack": True,
    }
    return result


def main(argv=None):
    """Write a new local exchange report, including any incomplete rotations.

    Args:
        argv: Optional command line arguments.

    Returns:
        One if a rotation was blocked, zero if every rotation finished.

    Raises:
        FileExistsError: An earlier report already uses this path.
        ValueError: A mounted profile or authored policy is invalid.
    """
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--profile", type=Path, action="append", required=True, help="Profile layer in server order")
    parser.add_argument("--policy-dir", required=True, type=Path, help="Directory of local trade policies")
    parser.add_argument("--output", required=True, type=Path, help="Unused path for the JSON report")
    args = parser.parse_args(argv)
    if args.output.exists():
        raise FileExistsError(args.output)
    result = verify_trade(args.profile, args.policy_dir)
    with args.output.open("x", encoding="utf-8") as stream:
        json.dump(result, stream, allow_nan=False, sort_keys=True, indent=2)
        stream.write("\n")
    print(
        json.dumps(
            result["summary"] | {"blocked_roots": result["blocked_roots"], "scope": result["scope"]}, sort_keys=True
        )
    )
    return int(bool(result["blocked_roots"]))


if __name__ == "__main__":
    raise SystemExit(main())
