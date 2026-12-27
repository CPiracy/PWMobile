"""Readiness checks for the authored full-acceptance profile."""

import time
from collections import Counter, deque

from pwm.config.mission_catalog import localized_rows, predecessor_links, read_mission_links
from pwm.config.mission_rules import SERVER_ACTION_TYPES
from pwm.config.quests import Immediate
from pwm.config.recovery import recovery_routes_enabled
from pwm.config.scene_sources import derivative_selection_reason, local_scene_sources, scene_route
from pwm.config.trade_acceptance import limit_shop_coverage, storefront_gaps, system_market_coverage
from pwm.config.trade_profiles import missing_currency_pairs, parse_trade_profiles, validate_trade_balances
from pwm.events import record
from pwm.game import global_eidolons, global_fate_charms, global_jump, global_practice
from pwm.game.global_character_names import read_name_table
from pwm.game.global_combat import copy_victory_gaps, mission_loot_gaps, parse_combat
from pwm.game.global_costumes import dye_depot_enabled
from pwm.game.global_game import (
    ManualLevelGate,
    grow_role,
    parse_cultivation,
    parse_starting_stats,
    phoenix_floor_conflicts,
    practice_group_route_issues,
    progression_rules,
    scene_instance_routes,
    starting_routes,
    validate_home,
)
from pwm.game.global_inventory import parse_bag
from pwm.game.global_missions import (
    MAX_MISSION_ID,
    has_prerequisite_route,
    mount_ride_issues,
    parse_missions,
    register_copy_route,
    validate_arrival_defeat,
    validate_arrival_scene,
    validate_arrival_walk,
    validate_mission_rewards,
    validate_public_walk,
)
from pwm.game.movement_routes import movement_routes


def report_scene_coverage(root, registered, home, missions):
    """Compare local source rows with configured scenes without starting instances.

    Args:
        root: Mounted resource directory for profession and scene tables.
        registered: Configured scenes by class ID.
        home: Optional private template excluded from ordinary scene routes.
        missions: Parsed mission profiles keyed by ID.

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
    admissions, copy_destinations, visit_maps = scene_instance_routes(registered, missions)
    copy_templates = registered.keys() & copy_destinations
    practice_templates = registered.keys() & {admission.scene_class for admission in admissions.values()}
    visit_templates = registered.keys() & visit_maps
    conflicting_sources = sorted(sources & copy_templates)
    conflicting_admissions = sorted(sources & (practice_templates | visit_templates))
    configured = set(registered)
    if home is not None:
        configured.add(home.class_id)
    routes = {key: scene_route(key, row) for key, row in rows.items()}
    counts = Counter(routes.values())
    examples = {}
    unselected_derivatives = []
    for key in sorted(routes.keys() - configured):
        sample = examples.setdefault(routes[key], [])
        if len(sample) < 10:
            sample.append(key)
        if routes[key] == "derived":
            source = int(rows[key]["SourceSceneClass"])
            unselected_derivatives.append(
                {
                    "class_id": key,
                    "source_class_id": source,
                    "source_route": routes.get(source),
                    "selection_reason": derivative_selection_reason(key, rows, sources),
                    "source_registered": source in registered,
                }
            )
    record(
        "acceptance_scene_coverage",
        state="mounted",
        catalog_rows=len(rows),
        copy_rows=counts["copy"],
        routing_counts=counts,
        registered_by_route=Counter(routes[key] for key in registered.keys() & routes.keys()),
        unregistered_examples=examples,
        unselected_derivatives=unselected_derivatives,
        local_sources=len(sources),
        home_template=home.class_id if home is not None else None,
        mission_copy_templates=sorted(copy_templates),
        local_sources_as_copy_templates=conflicting_sources,
        practice_admission_templates=sorted(practice_templates),
        group_visit_templates=sorted(visit_templates),
        local_sources_as_admission_templates=conflicting_admissions,
        unconfigured_sources=missing,
        outside_catalog=sorted(configured - rows.keys()),
    )
    return (
        [f"Missing local source scene {key}" for key in missing]
        + [f"Local source scene {key} is configured as a mission copy template" for key in conflicting_sources]
        + [
            f"Local source scene {key} is configured as a {label} template"
            for label, templates in (("practice admission", practice_templates), ("group visit", visit_templates))
            for key in sorted(sources & templates)
        ]
    )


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


def fresh_mission_admission_gaps(missions, professions, scenes):
    """Check mandatory direct mission admission for professions without first-level growth.

    Starter and automatically accepted copies have other acceptance routes.
    Returning characters may already meet a higher level requirement.

    Args:
        missions: Parsed mission profiles keyed by ID.
        professions: Creation professions with no configured first-level transition.
        scenes: Registered scenes, including training ride permissions.

    Returns:
        Diagnostics for unreachable direct admission levels of fresh characters.
    """
    gaps = []
    if not professions:
        return gaps
    automatic = {mission.auto_accept_next for mission in missions.values()}
    order = {key: index for index, key in enumerate(missions)}
    for mission in missions.values():
        level = mission.client_accept.min_level if mission.client_accept is not None else 1
        if (
            mission.copy_scene is not None
            and (mission.npc is not None or mission.client_accept is not None)
            and not mission.start_professions
            and mission.mission_id not in automatic
        ):
            level = max(level, mission.copy_scene.min_level)
        if mission.mount_ride is not None and (scene := scenes.get(mission.scene_class)) is not None:
            level = max(level, scene.mount_min_level or 1)
        if level <= 1:
            continue
        jobs = [
            str(job) for job in sorted(professions) if has_prerequisite_route(mission, missions, order, profession=job)
        ]
        if jobs:
            gaps.append(
                f"Mission {mission.mission_id}: fresh-character admission requires level {level} "
                "with no level-1 transition for professions " + ", ".join(jobs)
            )
    return gaps


def acceptance_gaps(
    scene, options, *, economy=None, loot=None, mission_root=None, scene_root=None, require_trade_catalogs=False
):
    """Report missing authored components before opening the world.

    Args:
        scene: The resolved entry scene.
        options: Resolved game constructor options, including additional scenes.
        economy: Optional world rates and commission settings.
        loot: Optional world victory drop settings.
        mission_root: Mounted mission catalog, independent of the starter reward source.
        require_trade_catalogs: Require virtual storefronts for the full world check.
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
    missions = parse_missions(options.get("quest") or None)
    movement_routes(missions, registered, scene_players=options.get("scene_players", False))
    gaps.extend(mount_ride_issues(missions, bag, registered))
    parse_cultivation(options.get("cultivation"), missions)
    admissions, copy_maps, visit_maps = scene_instance_routes(registered, missions)
    gaps.extend(phoenix_floor_conflicts(registered))
    gaps.extend(practice_group_route_issues(registered, admissions, visit_maps))
    if scene_root is not None:
        gaps.extend(report_scene_coverage(scene_root, registered, home, missions))
    automatic, transitions = progression_rules(options.get("progression"))
    gate = ManualLevelGate.parse(options.get("level_gate"), transitions, missions)
    starts = starting_routes(scene, registered, missions, home_scene=home)
    for profession, _ in models or ():
        starts.setdefault(profession, scene)
    professions = starts.keys()
    no_first_transition = {
        job
        for job in professions
        if 1 not in transitions and (automatic is None or 1 not in automatic.rules.get(job, {}))
    }
    starting_scenes = {profile.class_id for profile in starts.values()}
    stats = parse_starting_stats(options.get("starting_stats") or None)
    level_professions = professions if models is None else {profession for profession, _ in models}
    through_level = {profession: 1 for profession in level_professions}
    if (level_limit := gate or automatic) is not None:
        level_gaps, through_level = automatic_level_gaps(
            automatic,
            level_limit.max_auto_level,
            level_professions,
            stats,
            models,
            manual_rule=transitions[gate.max_auto_level] if gate is not None else None,
        )
        gaps.extend(level_gaps)
        label = "Level gate" if gate is not None else "Automatic progression"
        for profession, level in sorted(through_level.items()):
            if level < level_limit.max_auto_level:
                gaps.append(
                    f"{label}: profession {profession} cannot reach level {level_limit.max_auto_level} "
                    f"(automatic progression stops at level {level})"
                )
    gaps.extend(fresh_mission_admission_gaps(missions, no_first_transition & level_professions, registered))
    trade_cycle = options.get("mission_trade")
    thresholds = {}
    for key, mission in missions.items():
        minimum = mission.access.min_level if mission.access else 1
        if mission.reach_level and mission.reach_level >= minimum:
            thresholds[key] = ("objective", mission.reach_level)
        elif minimum > 1:
            thresholds[key] = ("admission", minimum)
    completion_levels = {}
    if thresholds or trade_cycle is not None:
        for profession, level in through_level.items():
            if gate is not None:
                if level == gate.max_auto_level:
                    level += 1
            else:
                while level in transitions and (automatic is None or level < automatic.server_level):
                    level += 1
            completion_levels[profession] = level
    if thresholds:
        order = {key: index for index, key in enumerate(missions)}
        for key, (kind, threshold) in thresholds.items():
            for profession, level in sorted(completion_levels.items()):
                if threshold > level and has_prerequisite_route(missions[key], missions, order, profession=profession):
                    gaps.append(
                        f"Mission {key}: {kind} requires level {threshold} "
                        f"but profession {profession} reaches only level {level}"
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
        if mission.arrival_scene is not None:
            destinations.add(mission.arrival_scene)
            try:
                validate_arrival_scene(mission, registered)
            except ValueError as error:
                gaps.append(f"Mission {mission.mission_id}: {error}")
        if mission.private_hunt:
            try:
                validate_arrival_defeat(mission, registered)
            except ValueError as error:
                gaps.append(f"Mission {mission.mission_id}: {error}")
        if mission.turn_in_on_move or mission.arrival_report:
            try:
                validate_arrival_walk(mission, registered)
            except ValueError as error:
                gaps.append(f"Mission {mission.mission_id}: {error}")
        if mission.turn_in_on_public_move:
            try:
                validate_public_walk(mission, registered)
            except ValueError as error:
                gaps.append(f"Mission {mission.mission_id}: {error}")
        if mission.enter_scene_on_turn_in is not None:
            destinations.add(mission.enter_scene_on_turn_in)
            destination = registered.get(mission.enter_scene_on_turn_in)
            if destination is not None and not destination.accepts_turn_in_from(mission.scene_class):
                gaps.append(
                    f"Mission {mission.mission_id}: interaction destination {destination.class_id} "
                    f"must return to scene {mission.scene_class} without solo admission"
                )
        if mission.copy_scene is None:
            centers = []
            if mission.npc is not None:
                centers.append(("acceptance", mission.npc.scene_class, mission.npc.area))
            if mission.action is not None:
                objective_scene = (
                    mission.private_walk_scene
                    or mission.public_walk_scene
                    or (mission.arrival_scene if mission.arrival_dialogue else mission.scene_class)
                )
                if mission.airborne_survey:
                    target_scene = registered.get(objective_scene)
                    if target_scene is not None and not target_scene.supports_air_objective(mission.action.position):
                        gaps.append(
                            f"Mission {mission.mission_id}: unsupported objective center in scene {objective_scene}"
                        )
                else:
                    centers.append(("objective", objective_scene, mission.action))
                destinations.add(objective_scene)
            if mission.visit_before_speech is not None:
                centers.append(("dialogue waypoint", mission.scene_class, mission.visit_before_speech))
            delivery = mission.turn_in_npc
            if delivery is not None and delivery != mission.npc and not mission.turn_in_on_interaction:
                centers.append(("delivery", delivery.scene_class, delivery.area))
            for label, key, area in centers:
                profile = registered.get(key)
                if getattr(profile, "require_ground_contact", False) and not profile.reaches_objective(
                    area.position, area
                ):
                    gaps.append(f"Mission {mission.mission_id}: unsupported {label} center in scene {key}")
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

    recurring_ids = trade_cycle.mission_ids if trade_cycle is not None else set()
    if recurring_ids & missions.keys():
        raise ValueError("An exchange must not share a payable ordinary mission")
    if any(key > MAX_MISSION_ID for key in recurring_ids):
        raise ValueError("A trade mission ID must fit the native quest commands")
    if trade_cycle is not None and completion_levels:
        highest = max(completion_levels.values())
        minimum = trade_cycle.activity.minimum_level
        if highest < minimum:
            gaps.append(
                f"Recurring mission family {trade_cycle.statistics_id} requires level {minimum} "
                f"but configured progression reaches only level {highest}"
            )
    if mission_root is not None:
        gaps.extend(mission_chain_gaps(mission_root, missions, recurring_ids=recurring_ids))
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
        attack_gaps = {
            "lacks a basic attack": professions - attacks.keys(),
            "has a basic attack above level 1 with no level-1 transition": {
                job for job in no_first_transition & attacks.keys() if attacks[job].min_level > 1
            },
        }
        if any(attack_gaps.values()):
            order = {key: index for index, key in enumerate(missions)}
            for mission in battles + loot_missions:
                for reason, jobs in attack_gaps.items():
                    gaps_by_job = [
                        str(job)
                        for job in sorted(jobs)
                        if has_prerequisite_route(mission, missions, order, profession=job)
                    ]
                    if gaps_by_job:
                        gaps.append(
                            f"--game-combat: mission {mission.mission_id} {reason} for professions "
                            + ", ".join(gaps_by_job)
                        )
        for mission in battles:
            if destination := registered.get(mission.copy_scene.scene_class):
                gaps.extend(
                    copy_victory_gaps(
                        mission, destination, targets, scripted_quests=copy_event_quests.get(destination.class_id, ())
                    )
                )
        if loot_missions:
            instance_maps = copy_maps | visit_maps | {admission.scene_class for admission in admissions.values()}
            fixed_instances = {
                key
                for key, profile in registered.items()
                if key not in instance_maps
                and (getattr(profile, "supports_public_lines", False) or profile.arrival_only)
                and not getattr(profile, "extra_lines", 0)
            }
            gaps.extend(mission_loot_gaps(missions, registered, targets, fixed_instance_scenes=fixed_instances))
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
            locked.update(key for key, (_, threshold) in thresholds.items() if threshold > level)
            attack = attacks.get(profession)
            unavailable = locked if attack and attack.min_level <= level else locked | needs_attack
            if not has_prerequisite_route(required, missions, order, profession=profession, unavailable=unavailable):
                gaps.append(
                    f"Level gate: mission {gate.required_mission} has no route at or below level "
                    f"{level} for profession {profession}"
                )
    trade = parse_trade_profiles(bag, registered, options, economy=economy)
    if require_trade_catalogs:
        missing, _ = storefront_gaps(options, trade)
        gaps.extend(missing)
    conversions = trade["currency_exchange"]
    rates = conversions.rates if conversions else {}
    missing_pairs = missing_currency_pairs(conversions)
    record(
        "acceptance_currency_exchange",
        pair_count=len(rates),
        target_count=len(conversions.targets) if conversions else 0,
        missing_pairs=missing_pairs,
    )
    for source, target in missing_pairs:
        gaps.append(f"--game-currency-exchange: missing virtual exchange {source} -> {target}")
    now = time.time()
    record("acceptance_limit_shop", **limit_shop_coverage(options.get("limit_shop"), trade["limit_shop"], now))
    token_shop = trade["token_shop"]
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
    auction = trade["auction"]
    credits = options.get("test_bid_credits")
    guild = bool(options.get("test_guild_auction"))
    membership_24h = bool(options.get("test_guild_auction_membership_24h"))
    record(
        "acceptance_auction",
        world_state="missing" if auction is None else "configured",
        world_buyout_enabled=auction is not None and auction.buyout_starting_balance is not None,
        item_count=len(auction.items) if auction is not None else 0,
        world_bid_state="disabled" if credits is None else "test_only",
        guild_state="test_only" if guild else "disabled",
        guild_membership_24h=membership_24h,
    )
    system_market = trade["system_market"]
    coverage = system_market_coverage(system_market)
    stocked = coverage["stocked_categories"]
    record(
        "acceptance_system_market",
        state="missing" if system_market is None else "configured" if stocked else "empty",
        item_count=sum(coverage["items_by_category"].values()),
        **coverage,
    )
    if system_market is None:
        gaps.append("--game-system-market: supply the system catalog")
    elif not stocked:
        gaps.append("--game-system-market: supply at least one stocked category")
    if trade["market"] is None:
        gaps.append("--game-market: supply the authored market profile")
    validate_trade_balances(bag, trade)
    return gaps


def starting_chain_frontiers(catalog, missions, *, by_profession=False, configured_routes=False, recurring_ids=()):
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
        recurring_ids: Configured rotation steps, without presuming per-role availability.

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
            elif not catalog[key][0] and key not in missions and key not in recurring_ids:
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
            if pair[0] == 4 or pair not in SERVER_ACTION_TYPES[Immediate]:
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


def candidate_coverage(root, catalog, candidates, missions, *, recurring_ids=()):
    """Compare direct predecessor links for authored missions and potential continuations.

    A link does not establish admission. Count an item only once even if
    several parents or branch columns refer to the same successor.

    Args:
        root: Mounted resource directory.
        catalog: Validated mission links.
        candidates: Unconfigured missions with known action types.
        missions: Resolved missions by ID.
        recurring_ids: Quest IDs in configured rotations.

    Returns:
        Counts and bounded examples grouped by trigger mode.
    """
    modes = continuation_modes(root, catalog, candidates)
    configured_ids = catalog.keys() & missions.keys()
    present = missions.keys() | recurring_ids
    parents = {key: set(links) for key, links in predecessor_links(catalog, candidates | configured_ids).items()}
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
        configured = parents[key] & present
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


def side_chain_frontier(catalog, configured_ids, starting_gaps):
    """Find the first unconfigured server steps beyond the starting branches.

    Args:
        catalog: Validated mission links indexed by mission ID.
        configured_ids: Configured quest IDs including independent side quests.
        starting_gaps: Missing steps already reported on starting branches.

    Returns:
        Count and bounded shortest catalog paths from configured missions,
        including intermediate client-only steps. Links do not prove admission.
    """
    pending = deque(sorted(catalog.keys() & configured_ids))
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


def mission_chain_gaps(root, missions, *, recurring_ids=()):
    """Identify broken starting branches and unconfigured server missions.

    Client-only links need no server entry but can lead back to a server task.
    Stop at a missing task so one broken link does not obscure other branches.

    Args:
        root: Mounted CDN directory used for the starting missions.
        missions: Resolved server missions indexed by ID.
        recurring_ids: Validated rotation steps with separate per-role admission.

    Returns:
        Diagnostics for absent source rows and missing server profiles.

    Raises:
        ValueError: Localized mission links disagree or have invalid identifiers.
        OSError: A mounted table cannot be read.
    """
    catalog = read_mission_links(root)
    client = {key for key, (client_only, _, _) in catalog.items() if client_only}
    server = catalog.keys() - client
    configured_ids = missions.keys() | recurring_ids
    missing_targets = {target for _, links, _ in catalog.values() for target in links.values()} - catalog.keys()
    outside = configured_ids - catalog.keys()
    configured_client = client & configured_ids
    missing = server - configured_ids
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
    frontiers, missing_rows, missing_profiles = starting_chain_frontiers(catalog, missions, recurring_ids=recurring_ids)
    side_count, side_paths = side_chain_frontier(catalog, configured_ids, missing_profiles)
    profession_frontiers, _, _ = starting_chain_frontiers(
        catalog, missions, by_profession=True, recurring_ids=recurring_ids
    )
    configured_route_frontiers, _, _ = starting_chain_frontiers(
        catalog, missions, by_profession=True, configured_routes=True, recurring_ids=recurring_ids
    )
    record(
        "acceptance_mission_coverage",
        catalog_rows=len(catalog),
        missing_link_targets=len(missing_targets),
        client_only=len(client),
        server_configured=len(server & configured_ids),
        recurring_server_configured=len(server.intersection(recurring_ids)),
        server_missing=len(missing),
        missing_server_continuation_types=continuation_types,
        **candidate_coverage(root, catalog, candidates, missions, recurring_ids=recurring_ids),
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
        f"CDN starting chains ({len(configured_ids)} configured, {len(catalog)} catalog rows): missing {kind}: "
        + ", ".join(map(str, sorted(keys)))
        for kind, keys in (("catalog rows", missing_rows), ("server missions", missing_profiles))
        if keys
    ]
    for kind, additional in (
        ("catalog rows", missing_targets - missing_rows),
        ("server missions", missing - missing_profiles),
    ):
        if additional:
            sample = ", ".join(map(str, sorted(additional)[:10]))
            gaps.append(f"CDN additional missing {kind}: {len(additional)}, first IDs: {sample}")
    return gaps
