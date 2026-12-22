"""Readiness checks for the authored full-acceptance profile."""

import time
from collections import Counter, deque

from pwm.config.mission_catalog import localized_rows, read_mission_links
from pwm.config.mission_rules import SERVER_ACTION_TYPES
from pwm.config.quests import Immediate
from pwm.config.recovery import recovery_routes_enabled
from pwm.config.scene_sources import local_scene_sources, scene_route
from pwm.events import record
from pwm.game import global_currency_exchange, global_eidolons, global_fate_charms, global_jump, global_practice
from pwm.game.global_auction import parse_auction, validate_bid_settings
from pwm.game.global_character_names import read_name_table
from pwm.game.global_combat import copy_victory_gaps, mission_loot_gaps, parse_combat
from pwm.game.global_common_limit_shop import parse_common_limit_shop
from pwm.game.global_costumes import dye_depot_enabled
from pwm.game.global_exchange import parse_exchange
from pwm.game.global_game import (
    ManualLevelGate,
    grow_role,
    parse_starting_stats,
    progression_rules,
    starting_routes,
    validate_home,
)
from pwm.game.global_inventory import parse_bag
from pwm.game.global_limit_shop import parse_limit_shop
from pwm.game.global_mall import parse_mall
from pwm.game.global_market_profile import parse_market_lab
from pwm.game.global_missions import (
    has_prerequisite_route,
    parse_missions,
    register_copy_route,
    validate_mission_rewards,
)
from pwm.game.global_shop import GOLD_COIN, SILVER_COIN, SILVER_INGOTS, YUANBAO, parse_shop, store_balances
from pwm.game.global_token_shop import parse_token_shop
from pwm.game.system_market import parse_system_market


def report_scene_coverage(root, registered, home):
    """Compare local source rows with configured scenes without starting instances.

    Args:
        root: Mounted resource directory for profession and scene tables.
        registered: Configured scenes by class ID.
        home: Optional private template excluded from ordinary scene routes.

    Returns:
        Missing catalog or source scene diagnostics.

    Raises:
        ValueError: A mounted table is incomplete or disagrees across locales.
        OSError: A mounted scene table cannot be read.
    """
    if not any((root / "UpdateResPackage/ResData").glob("*/Table/SceneClass_JD.txt")):
        record("acceptance_scene_coverage", state="missing")
        return ["Missing SceneClass for mounted scene coverage"]
    rows, sources = local_scene_sources(root)
    missing = sorted(sources - registered.keys())
    configured = set(registered)
    if home is not None:
        configured.add(home.class_id)
    routes = {key: scene_route(key, row) for key, row in rows.items()}
    counts = Counter(routes.values())
    examples = {}
    for key in sorted(routes.keys() - configured):
        sample = examples.setdefault(routes[key], [])
        if len(sample) < 10:
            sample.append(key)
    record(
        "acceptance_scene_coverage",
        state="mounted",
        catalog_rows=len(rows),
        copy_rows=counts["copy"],
        routing_counts=counts,
        registered_by_route=Counter(routes[key] for key in registered.keys() & routes.keys()),
        unregistered_examples=examples,
        local_sources=len(sources),
        home_template=home.class_id if home is not None else None,
        unconfigured_sources=missing,
        outside_catalog=sorted(configured - rows.keys()),
    )
    return [f"Missing local source scene {key}" for key in missing]


def automatic_level_gaps(automatic, limit, professions, stats, models, *, manual_rule=None):
    """Report contiguous automatic levels and flag overflow before or at manual promotion.

    Use the same growth operation as a live award. The weakest enabled
    model limits the confirmed reach of its profession. Missing starting
    profiles are reported separately from the table's structural coverage.

    Args:
        automatic: Parsed profession-specific transitions, or None.
        limit: Effective automatic level limit.
        professions: Profession codes with configured starts.
        stats: Initial attributes keyed by profession and sex.
        models: Optional creation allowlist.
        manual_rule: Optional manual transition at the gate.

    Returns:
        Diagnostics for transitions whose resulting stats cannot be saved and
        the reachable level for each configured profession.
    """
    gaps = []
    through_level = {}
    for profession in sorted(professions):
        rules = automatic.rules.get(profession, {}) if automatic is not None else {}
        end = 1
        while end < limit and end in rules:
            end += 1
        through_level[profession] = end
        for (job, sex), values in stats.items():
            if job != profession or models is not None and (job, sex) not in models:
                continue
            role = dict(values, level=1)
            for level in range(1, end):
                rule = rules[level]
                role = grow_role(dict(role, experience=rule[0]), rule)
                if role is None:
                    through_level[job] = min(through_level[job], level)
                    gaps.append(f"Automatic level {level + 1} exceeds stat limit for {job}:{sex}")
                    break
            if (
                manual_rule is not None
                and role is not None
                and role["level"] == limit
                and grow_role(dict(role, experience=manual_rule[0]), manual_rule) is None
            ):
                gaps.append(f"Manual level {limit + 1} exceeds stat limit for {job}:{sex}")
    if automatic is not None:
        record("acceptance_automatic_levels", limit=limit, through_level=through_level)
    return gaps, through_level


def acceptance_gaps(scene, options, *, economy=None, loot=None, mission_root=None, scene_root=None):
    """Report missing authored components before opening the world.

    Args:
        scene: The resolved entry scene.
        options: Resolved game constructor options, including additional scenes.
        economy: Optional world rates and commission settings.
        loot: Optional world victory drop settings.
        mission_root: Mounted mission catalog, independent of the starter reward source.
        scene_root: Mounted source for the scene inventory, independent of mission loading.

    Returns:
        A list of diagnostics for missing data in the acceptance scope.

    Raises:
        ValueError: A provided profile cannot be parsed by the runtime.
        OSError: The selected name table is unavailable.
    """
    gaps = []
    if options.get("recharge_catalog"):
        gaps.append("--game-recharge-catalog is for isolated visibility checks only")
    if options.get("test_recharges") is not None:
        gaps.append("--game-test-recharges is for isolated checkout tests only")
    if options.get("random_names"):
        read_name_table(options["random_names"])
    scenes = (scene, *options.get("extra_scenes", ()))
    expected_roles = {key for profile in scenes for key in profile.player_data_ids}
    models = options.get("creation_models")
    expected_roles.update(f"{profession}:{sex}" for profession, sex in models or ())
    registered = {profile.class_id: profile for profile in scenes}
    if len(registered) != len(scenes):
        raise ValueError("Duplicate scene class")
    bag = parse_bag(options.get("bag"))
    home = options.get("home_scene")
    validate_home(home, options.get("home_min_level"), registered, bag)
    for profile in (*scenes, home):
        if profile is None:
            continue
        if not getattr(profile, "require_ground_contact", False):
            if scene_root is not None:
                gaps.append(f"Scene {profile.class_id}: unverified recovery without require_ground_contact")
        elif profile.recovery_point is None:
            gaps.append(f"Scene {profile.class_id}: missing usable SceneClass Safe or safe_point_fallback")
    if options.get("recovery_cast_ms") is None and recovery_routes_enabled(scenes):
        gaps.append("Missing SkillXmlBase 9009 LoadTime or recovery_cast_fallback_ms")
    if scene_root is not None:
        gaps.extend(report_scene_coverage(scene_root, registered, home))
    missions = parse_missions(options.get("quest") or None)
    automatic, transitions = progression_rules(options.get("progression"))
    gate = ManualLevelGate.parse(options.get("level_gate"), transitions, missions)
    starts = starting_routes(scene, registered, missions)
    for profession, _ in models or ():
        starts.setdefault(profession, scene)
    professions = starts.keys()
    starting_scenes = {profile.class_id for profile in starts.values()}
    stats = parse_starting_stats(options.get("starting_stats") or None)
    through_level = {profession: 1 for profession in professions}
    if automatic is not None or gate is not None:
        level_gaps, through_level = automatic_level_gaps(
            automatic,
            (gate or automatic).max_auto_level,
            professions,
            stats,
            models,
            manual_rule=transitions[gate.max_auto_level] if gate is not None else None,
        )
        gaps.extend(level_gaps)
    if gate is not None:
        for profession, level in sorted(through_level.items()):
            if level < gate.max_auto_level:
                gaps.append(
                    f"Level gate: profession {profession} cannot reach level {gate.max_auto_level} "
                    f"(automatic progression stops at level {level})"
                )
    copy_event_quests = {}
    copy_leave_positions = {
        profile.class_id: profile.exit_position
        for profile in scenes
        if getattr(profile, "exit_position", None) is not None
    }
    for mission in missions.values():
        destinations = {contact.scene_class for contact in (mission.npc, mission.turn_in_npc) if contact is not None}
        if mission.copy_scene is not None:
            destinations.add(mission.copy_scene.scene_class)
        if mission.enter_scene_on_turn_in is not None:
            destinations.add(mission.enter_scene_on_turn_in)
            destination = registered.get(mission.enter_scene_on_turn_in)
            if destination is not None and not destination.accepts_turn_in_from(mission.scene_class):
                gaps.append(
                    f"Mission {mission.mission_id}: interaction destination {destination.class_id} "
                    f"must return to scene {mission.scene_class} without solo admission"
                )
        for missing_scene in sorted(destinations - registered.keys()):
            gaps.append(f"Mission {mission.mission_id}: missing registered scene {missing_scene}")
        if (
            mission.copy_scene is not None
            and mission.copy_source_scene_class in registered
            and mission.copy_scene.scene_class in registered
        ):
            try:
                register_copy_route(mission, registered, copy_event_quests, copy_leave_positions)
            except ValueError as error:
                gaps.append(f"Mission {mission.mission_id}: {error}")
    for profile in scenes:
        exit_to = getattr(profile, "exit_to", None)
        if exit_to is not None and exit_to not in registered:
            gaps.append(f"Scene {profile.class_id}: missing exit destination {exit_to}")
        elif getattr(profile, "exit_position", None) is not None:
            profile.validate_exit(registered[exit_to])
        for portal in getattr(profile, "mission_portals", ()):
            label = f"Scene {profile.class_id} portal {portal.portal_id}"
            mission = missions.get(portal.mission_id)
            if mission is None:
                gaps.append(f"{label}: missing mission {portal.mission_id}")
            elif mission.complete_on_accept:
                gaps.append(f"{label}: mission {portal.mission_id} completes on acceptance")
        if issue := global_jump.landing_issue(
            getattr(profile, "jump_landing", None), missions, options.get("scene_players", False)
        ):
            gaps.append(f"Scene {profile.class_id} jump landing: {issue}")
        if profile.class_id in starting_scenes and profile.intro_cutscene is None:
            gaps.append(f"--game-scene: missing intro_cutscene for starting scene {profile.class_id}")
    configured_roles = {f"{profession}:{sex}" for profession, sex in stats}
    if not stats:
        gaps.append("--game-starting-stats: supply initial attributes by profession and sex")
    if missing := expected_roles - configured_roles:
        gaps.append("--game-starting-stats: missing profiles " + ", ".join(sorted(missing)))
    if missing := professions - {profession for profession, _ in stats}:
        gaps.append("--game-starting-stats: missing professions " + ", ".join(map(str, sorted(missing))))

    if mission_root is not None:
        gaps.extend(mission_chain_gaps(mission_root, missions))
    if not missions:
        gaps.append("--game-quest: supply authored missions")
    mission_professions = {profession for mission in missions.values() for profession in mission.start_professions}
    if missing := professions - mission_professions:
        gaps.append("--game-quest: missing starting missions for professions " + ", ".join(map(str, sorted(missing))))

    validate_mission_rewards(missions, bag, delivery=economy.delivery.get("reward", "bag") if economy else "bag")
    battles = [mission for mission in missions.values() if mission.copy_scene and mission.copy_scene.defeat_targets]
    loot_missions = [mission for mission in missions.values() if mission.loot is not None]
    attacks = {}
    tower = next((scene for scene in scenes if getattr(scene, "heavenfall_start", False)), None)
    if battles or loot_missions or tower is not None:
        combat = options.get("combat")
        if isinstance(combat, dict) and "auto_probe" in combat:
            combat = {key: value for key, value in combat.items() if key != "auto_probe"}
        attacks, targets, _ = parse_combat(combat, registered, missions, loot=loot)
        if tower is not None and not any(
            key == tower.class_id
            and target.requires_mission is None
            and target.shared_respawn_ms is None
            and target.available({})
            for (key, _), target in targets.items()
        ):
            gaps.append("Heavenfall needs a private opening opponent independent of mission state")
        unarmed = sorted(professions - attacks.keys())
        if unarmed:
            order = {key: index for index, key in enumerate(missions)}
            for mission in battles + loot_missions:
                gaps_by_job = [
                    str(job) for job in unarmed if has_prerequisite_route(mission, missions, order, profession=job)
                ]
                if gaps_by_job:
                    gaps.append(
                        f"--game-combat: mission {mission.mission_id} lacks a basic attack for professions "
                        + ", ".join(gaps_by_job)
                    )
        scripted_quests = {
            mission.copy_scene.scene_class: mission
            for mission in missions.values()
            if mission.copy_scene is not None and mission.copy_scene.events
        }
        for mission in battles:
            if destination := registered.get(mission.copy_scene.scene_class):
                gaps.extend(
                    copy_victory_gaps(
                        mission, destination, targets, scripted_quest=scripted_quests.get(destination.class_id)
                    )
                )
        if loot_missions:
            gaps.extend(mission_loot_gaps(missions, registered, targets))
    if gate is not None and gate.required_mission is not None:
        required = missions[gate.required_mission]
        order = {key: index for index, key in enumerate(missions)}
        needs_attack = {mission.mission_id for mission in battles + loot_missions}
        for profession, level in sorted(through_level.items()):
            locked = {
                mission.mission_id
                for mission in missions.values()
                for admission in (mission.client_accept, mission.copy_scene)
                if admission is not None and admission.min_level > level
            }
            attack = attacks.get(profession)
            unavailable = locked if attack and attack.min_level <= level else locked | needs_attack
            if not has_prerequisite_route(required, missions, order, profession=profession, unavailable=unavailable):
                gaps.append(
                    f"Level gate: mission {gate.required_mission} has no route at or below level "
                    f"{level} for profession {profession}"
                )
    conversions = global_currency_exchange.parse_profile(
        options.get("currency_exchange"), silver_per_ingot=economy.silver_per_ingot if economy else None
    )
    expected_pairs = {
        (GOLD_COIN, SILVER_COIN),
        (SILVER_INGOTS, SILVER_COIN),
        (YUANBAO, SILVER_COIN),
        (YUANBAO, GOLD_COIN),
        (YUANBAO, SILVER_INGOTS),
    }
    rates = conversions.rates if conversions else {}
    missing_pairs = sorted(expected_pairs - rates.keys())
    record(
        "acceptance_currency_exchange",
        pair_count=len(rates),
        target_count=len(conversions.targets) if conversions else 0,
        missing_pairs=missing_pairs,
    )
    for source, target in missing_pairs:
        gaps.append(f"--game-currency-exchange: missing virtual exchange {source} -> {target}")
    shop = parse_shop(options.get("shop"), bag, offers=economy.shop if economy else None)
    if shop is not None:
        shop.validate_vendor(registered)
    common_limit_shop = parse_common_limit_shop(options.get("common_limit_shop"), bag)
    catalog = options.get("limit_shop")
    limit_shop = parse_limit_shop(catalog, bag)
    state = "missing" if catalog is None else "disabled" if limit_shop is None else "configured"
    now = time.time()
    offers = limit_shop.offers.values() if limit_shop is not None else ()
    record(
        "acceptance_limit_shop",
        state=state,
        offer_count=len(catalog["offers"]) if catalog is not None else 0,
        active_by_type=Counter(offer.shop_type for offer in offers if offer.active_at(now)),
    )
    mall = parse_mall(options.get("mall"), bag)
    exchange = parse_exchange(options.get("exchange"), bag)
    token_shop = parse_token_shop(options.get("token_shop"), bag)
    if token_shop is None:
        record("acceptance_token_shop", state="missing")
    else:
        offer = token_shop.offer
        coins = min(token_shop.coin_limit, token_shop.starting_yuanbao // token_shop.coin_price)
        record(
            "acceptance_token_shop",
            state=token_shop.schedule_state(now),
            start=token_shop.start,
            end=token_shop.end,
            min_level=token_shop.min_level,
            offer_min_level=offer.min_level,
            count_limit=offer.count_limit,
            initial_budget_units=min(offer.count_limit, coins // offer.price)
            if offer.price <= token_shop.token_limit
            else 0,
        )
    if (charms := options.get("fate_charms")) is not None:
        companions = options.get("eidolon_missions")
        required = global_eidolons.parse(companions, missions)[0] if companions is not None else {}
        global_fate_charms.CharmProfile.parse(charms, bag, required, quests=missions)
    if options.get("practice") is not None:
        nodes, _ = global_practice.parse_profile(options["practice"])
        if bag is None or bag.physical_attack_base is None:
            attack_nodes = sorted(
                key
                for key, node in nodes.items()
                if node.bonus_for_rank(node.max_rank).keys() & {"physical_attack_min", "physical_attack_max"}
            )
            if attack_nodes:
                gaps.append(
                    "--game-bag: missing physical_attack_base for Practice nodes " + ", ".join(map(str, attack_nodes))
                )
        rules = [rule for node in nodes.values() for rule in node.breakthroughs]
        prerequisites = {node.mission_id for node in nodes.values()} | {rule.required_mission for rule in rules}
        if missing := prerequisites.difference(missions, {None}):
            gaps.append("--game-practice: missing quest prerequisites " + ", ".join(map(str, sorted(missing))))
        reserved = {bag.reward_box.item_id} if bag and bag.reward_box else set()
        global_practice.pill_rules(rules, bag.items if bag else {}, reserved)
    items = list(bag.items.values()) if bag else []
    if not items:
        gaps.append("--game-bag: supply a nonempty authored item catalogue")
    if not any(item.costume for item in items):
        gaps.append("--game-bag: missing costume items")
    if not dye_depot_enabled(bag):
        gaps.append("--game-bag: Dye Depot requires a supported costume visual and dye material")
    if not any(item.mount_skin for item in items):
        gaps.append("--game-mount-skins / --game-bag: missing mount skin items")
    if not any(item.mount_skin and item.mount_skin.color_count > 1 for item in items):
        gaps.append("--game-mount-skins / --game-bag: missing mount dye choices")
    auction = parse_auction(options.get("auction"), bag, tables=options.get("auction_tables"))
    credits = options.get("test_bid_credits")
    guild = bool(options.get("test_guild_auction"))
    membership_24h = bool(options.get("test_guild_auction_membership_24h"))
    validate_bid_settings(credits, guild, membership_24h)
    record(
        "acceptance_auction",
        world_state="missing" if auction is None else "configured",
        world_buyout_enabled=auction is not None and auction.buyout_starting_balance is not None,
        item_count=len(auction.items) if auction is not None else 0,
        world_bid_state="disabled" if credits is None else "test_only",
        guild_state="test_only" if guild else "disabled",
        guild_membership_24h=membership_24h,
    )
    system_market = parse_system_market(options.get("system_market"), bag)
    categories = system_market.categories if system_market is not None else {}
    stocked = sum(bool(items) for items in categories.values())
    record(
        "acceptance_system_market",
        state="missing" if system_market is None else "configured" if stocked else "empty",
        category_count=len(categories),
        stocked_categories=stocked,
        item_count=sum(map(len, categories.values())),
    )
    if system_market is None:
        gaps.append("--game-system-market: supply the system catalog")
    elif not stocked:
        gaps.append("--game-system-market: supply at least one stocked category")
    market = None
    if not options.get("market"):
        gaps.append("--game-market: supply the authored market profile")
    else:
        market = parse_market_lab(
            options["market"],
            bag,
            silver_per_ingot=economy.silver_per_ingot if economy else None,
            stall_commission=economy.stall_commission if economy else None,
        )
        market.validate_entrance(registered)
    store_balances(
        bag=bag,
        shop=shop,
        common_limit_shop=common_limit_shop,
        limit_shop=limit_shop,
        market=market,
        mall=mall,
        token_shop=token_shop,
        auction=auction,
        exchange=exchange,
    )
    return gaps


def starting_chain_frontiers(catalog, missions, *, by_profession=False, configured_routes=False):
    """Trace the first structural gaps for each authored starting mission.

    Traverse all published positive successor links in breadth-first order,
    including client-only rows. The examples describe catalog paths and do
    not establish branch activation conditions for any profession. When
    requested, trace each profession separately and skip configured missions
    with incompatible admission. Unconfigured client steps remain possible
    structural links and are identified in the examples. An additional trace
    can stop at an authored mission with no prerequisite route for that
    profession, without changing the structural coverage.

    Args:
        catalog: Validated mission links indexed by mission ID.
        missions: Resolved server missions indexed by ID.
        by_profession: Apply known profession restrictions along each path.
        configured_routes: Also identify unavailable authored prerequisite routes per profession.

    Returns:
        Per-start counts and up to ten shortest path examples, plus the
        combined sets of absent catalog rows and absent server profiles.
    """
    frontiers, missing_rows, missing_profiles = [], set(), set()
    by_profession = by_profession or configured_routes
    order = {key: index for index, key in enumerate(missions)} if configured_routes else {}
    starts = [
        (key, sorted(mission.start_professions))
        for key, mission in sorted(missions.items())
        if mission.start_professions
    ]
    if by_profession:
        starts = [(key, [profession]) for key, professions in starts for profession in professions]
    for start_id, professions in starts:
        pending = deque([start_id])
        previous = {start_id: None}
        counts = Counter()
        examples = []
        while pending:
            key = pending.popleft()
            configured = missions.get(key)
            if by_profession and configured is not None:
                restrictions = [configured.start_professions]
                restrictions.extend(
                    admission.allowed_professions
                    for admission in (
                        getattr(configured, "client_accept", None),
                        getattr(configured, "copy_scene", None),
                    )
                    if admission is not None
                )
                if any(allowed and professions[0] not in allowed for allowed in restrictions):
                    continue
            if key not in catalog:
                kind = "catalog_row"
                missing_rows.add(key)
            elif not catalog[key][0] and key not in missions:
                kind = "server_mission"
                missing_profiles.add(key)
            elif (
                configured_routes
                and configured is not None
                and getattr(configured, "prerequisites", None) is not None
                and not has_prerequisite_route(configured, missions, order, profession=professions[0])
            ):
                kind = "configured_route"
            else:
                _, targets, _ = catalog[key]
                for target in sorted(set(targets.values()) - previous.keys()):
                    previous[target] = key
                    pending.append(target)
                continue

            counts[kind] += 1
            if len(examples) < 10:
                path = [key]
                while previous[path[-1]] is not None:
                    path.append(previous[path[-1]])
                example = {"kind": kind, "mission_id": key, "path": list(reversed(path))}
                if key in catalog:
                    mis_type, logic_type = catalog[key][2]
                    if mis_type is not None:
                        example.update(mis_type=mis_type, logic_type=logic_type)
                if kind == "configured_route":
                    example["prerequisites"] = sorted(configured.prerequisites)
                if by_profession:
                    example["unconfigured_client_missions"] = [
                        entry
                        for entry in example["path"]
                        if entry in catalog and catalog[entry][0] and entry not in missions
                    ]
                examples.append(example)
        frontier = {
            "start_mission_id": start_id,
            "start_professions": professions,
            "missing_catalog_rows": counts["catalog_row"],
            "missing_server_missions": counts["server_mission"],
            "examples": examples,
        }
        if configured_routes:
            frontier["missing_configured_routes"] = counts["configured_route"]
        frontiers.append(frontier)
    return frontiers, missing_rows, missing_profiles


def continuation_modes(root, catalog, candidates):
    """Narrow type matches by trigger flags before operators author a route.

    This counts possible modes only. Even a matching interaction still
    needs placement, reward and admission checks in the profile loader.

    Args:
        root: Mounted resource directory.
        catalog: Validated mission links with type pairs.
        candidates: Missing server missions with a known action type.

    Returns:
        Possible mode by candidate ID in ascending order.
    """
    modes = {}
    if not candidates:
        return modes
    flags = localized_rows(root, "MisBase", candidates, ("AutoAccept", "AutoComit"), optional=True, integers=True)
    automatic = {key for key, row in flags.items() if row["AutoAccept"] == "1"}
    triggers = (
        localized_rows(root, "MisBase", automatic, ("AutoAcceptTrigerType",), optional=True, integers=True)
        if automatic
        else {}
    )
    for key in sorted(candidates):
        row = flags.get(key)
        pair = catalog[key][2]
        if not row or any(value not in ("0", "1") for value in row.values()):
            mode = "unknown"
        elif key in automatic and row["AutoComit"] == "1":
            mode = "automatic_both"
        elif key in automatic:
            if pair not in SERVER_ACTION_TYPES[Immediate]:
                mode = "unsupported_automatic"
            elif key not in triggers:
                mode = "unknown"
            elif triggers[key]["AutoAcceptTrigerType"] != "1":
                mode = "unsupported_trigger"
            else:
                mode = "automatic_delivery"
        elif row["AutoComit"] == "1":
            mode = "area_interaction" if pair == (2, 3) else "unsupported_turn_in"
        else:
            mode = "manual"
        modes[key] = mode
    return modes


def candidate_coverage(root, catalog, candidates, missions):
    """Compare direct predecessor links for authored missions and potential continuations.

    A link does not establish admission. Count an item only once even if
    several parents or branch columns refer to the same successor.

    Args:
        root: Mounted resource directory.
        catalog: Validated mission links.
        candidates: Unconfigured missions with known action types.
        missions: Resolved missions by ID.

    Returns:
        Counts and bounded examples grouped by trigger mode.
    """
    modes = continuation_modes(root, catalog, candidates)
    configured_ids = catalog.keys() & missions.keys()
    parents = {key: set() for key in candidates | configured_ids}
    for parent, (_, links, _) in catalog.items():
        for child in links.values():
            if child in parents:
                parents[child].add(parent)
    differences = []
    difference_count = 0
    for key in sorted(configured_ids):
        required = set(getattr(missions[key], "prerequisites", ()))
        if required != parents[key]:
            difference_count += 1
            if len(differences) < 10:
                differences.append(
                    {
                        "mission_id": key,
                        "profile_only": sorted(required - parents[key])[:10],
                        "catalog_only": sorted(parents[key] - required)[:10],
                    }
                )
    examples, counts, direct = {}, {}, {}
    for key, mode in modes.items():
        sample = examples.setdefault(mode, [])
        if len(sample) < 10:
            sample.append(key)
        configured = parents[key] & missions.keys()
        state = "configured" if configured else "unconfigured" if parents[key] else "none"
        counts.setdefault(mode, Counter())[state] += 1
        if configured and len(direct.setdefault(mode, [])) < 10:
            direct[mode].append({"mission_id": key, "parents": sorted(configured)[:10]})
    return {
        "prerequisite_difference_count": difference_count,
        "prerequisite_difference_examples": differences,
        "candidate_modes": Counter(modes.values()),
        "candidate_mode_examples": examples,
        "candidate_parent_counts": counts,
        "candidate_direct_examples": direct,
    }


def side_chain_frontier(catalog, missions, starting_gaps):
    """Find the first unconfigured server steps beyond the starting branches.

    Args:
        catalog: Validated mission links indexed by mission ID.
        missions: Configured server missions including independent side quests.
        starting_gaps: Missing steps already reported on starting branches.

    Returns:
        Count and bounded shortest catalog paths from configured missions,
        including intermediate client-only steps. Links do not prove admission.
    """
    pending = deque(sorted(catalog.keys() & missions.keys()))
    previous = dict.fromkeys(pending)
    examples = []
    count = 0
    while pending:
        parent = pending.popleft()
        for child in sorted(set(catalog[parent][1].values())):
            if child in previous or child not in catalog:
                continue
            previous[child] = parent
            if catalog[child][0]:
                pending.append(child)
            elif child not in starting_gaps:
                count += 1
                if len(examples) < 10:
                    path = [child]
                    while previous[path[-1]] is not None:
                        path.append(previous[path[-1]])
                    examples.append(path[::-1])
    return count, examples


def mission_chain_gaps(root, missions):
    """Identify broken starting branches and unconfigured server missions.

    Client-only links need no server entry but can lead back to a server task.
    Stop at a missing task so one broken link does not obscure other branches.

    Args:
        root: Mounted CDN directory used for the starting missions.
        missions: Resolved server missions indexed by ID.

    Returns:
        Diagnostics for absent source rows and missing server profiles.

    Raises:
        ValueError: Localized mission links disagree or have invalid identifiers.
        OSError: A mounted table cannot be read.
    """
    catalog = read_mission_links(root)
    client = {key for key, (client_only, _, _) in catalog.items() if client_only}
    server = catalog.keys() - client
    missing_targets = {target for _, links, _ in catalog.values() for target in links.values()} - catalog.keys()
    outside = missions.keys() - catalog.keys()
    configured_client = client.intersection(missions)
    missing = server.difference(missions)
    missing_by_type = Counter(catalog[key][2] for key in missing)
    server_types = {pair for pairs in SERVER_ACTION_TYPES.values() for pair in pairs}
    continuation_types = Counter()
    for pair, count in missing_by_type.items():
        if None in pair:
            continuation_types["unknown"] += count
        elif pair in server_types:
            continuation_types["candidate"] += count
        else:
            continuation_types["unsupported"] += count
    candidates = {key for key in missing if catalog[key][2] in server_types}
    frontiers, missing_rows, missing_profiles = starting_chain_frontiers(catalog, missions)
    side_count, side_paths = side_chain_frontier(catalog, missions, missing_profiles)
    profession_frontiers, _, _ = starting_chain_frontiers(catalog, missions, by_profession=True)
    configured_route_frontiers, _, _ = starting_chain_frontiers(
        catalog, missions, by_profession=True, configured_routes=True
    )
    record(
        "acceptance_mission_coverage",
        catalog_rows=len(catalog),
        missing_link_targets=len(missing_targets),
        client_only=len(client),
        server_configured=len(server.intersection(missions)),
        server_missing=len(missing),
        missing_server_continuation_types=continuation_types,
        **candidate_coverage(root, catalog, candidates, missions),
        server_missing_by_type=[
            {"mis_type": mis_type, "logic_type": logic_type, "count": count}
            for (mis_type, logic_type), count in sorted(missing_by_type.items())
        ],
        outside_catalog=len(outside),
        outside_catalog_examples=sorted(outside)[:10],
        configured_client_only=len(configured_client),
        configured_client_only_examples=sorted(configured_client)[:10],
        side_chain_missing=side_count,
        side_chain_examples=side_paths,
        starting_chain_frontiers=frontiers,
        starting_chain_profession_frontiers=profession_frontiers,
        starting_chain_configured_route_frontiers=configured_route_frontiers,
    )
    gaps = [
        f"CDN starting chains ({len(missions)} configured, {len(catalog)} catalog rows): missing {kind}: "
        + ", ".join(map(str, sorted(keys)))
        for kind, keys in (("catalog rows", missing_rows), ("server missions", missing_profiles))
        if keys
    ]
    for kind, additional in (
        ("catalog rows", missing_targets - missing_rows),
        ("server missions", server.difference(missions, missing_profiles)),
    ):
        if additional:
            sample = ", ".join(map(str, sorted(additional)[:10]))
            gaps.append(f"CDN additional missing {kind}: {len(additional)}, first IDs: {sample}")
    return gaps
