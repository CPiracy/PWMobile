"""Readiness checks for the authored full-acceptance profile."""

from pwm.game import global_eidolons, global_fate_charms, global_practice
from pwm.game.global_auction import parse_auction
from pwm.game.global_character_names import read_name_table
from pwm.game.global_costumes import dye_depot_enabled
from pwm.game.global_game import parse_starting_stats, starting_routes
from pwm.game.global_inventory import parse_bag
from pwm.game.global_market_profile import parse_market_lab
from pwm.game.global_missions import parse_missions


def acceptance_gaps(scene, options, *, economy=None):
    """Report missing authored components before opening the world.

    Args:
        scene: The resolved entry scene.
        options: Resolved game constructor options, including additional scenes.
        economy: Optional world rates and commission settings.

    Returns:
        A list of diagnostics for missing data in the acceptance scope.

    Raises:
        ValueError: A provided profile cannot be parsed by the runtime.
        OSError: The selected name table is unavailable.
    """
    gaps = []
    if options.get("random_names"):
        read_name_table(options["random_names"])
    scenes = (scene, *options.get("extra_scenes", ()))
    expected_roles = {key for profile in scenes for key in profile.player_data_ids}
    registered = {profile.class_id: profile for profile in scenes}
    if len(registered) != len(scenes):
        raise ValueError("Duplicate scene class")
    missions = parse_missions(options.get("quest") or None)
    professions = starting_routes(scene, registered, missions).keys()
    for profile in scenes:
        if profile.start_professions and profile.intro_cutscene is None:
            gaps.append(f"--game-scene: missing intro_cutscene for starting scene {profile.class_id}")
    stats = parse_starting_stats(options.get("starting_stats") or None)
    configured_roles = {f"{profession}:{sex}" for profession, sex in stats}
    if not stats:
        gaps.append("--game-starting-stats: supply initial attributes by profession and sex")
    if missing := expected_roles - configured_roles:
        gaps.append("--game-starting-stats: missing profiles " + ", ".join(sorted(missing)))
    if missing := professions - {profession for profession, _ in stats}:
        gaps.append("--game-starting-stats: missing professions " + ", ".join(map(str, sorted(missing))))

    if not missions:
        gaps.append("--game-quest: supply authored missions")
    mission_professions = {profession for mission in missions.values() for profession in mission.start_professions}
    if missing := professions - mission_professions:
        gaps.append("--game-quest: missing starting missions for professions " + ", ".join(map(str, sorted(missing))))

    bag = parse_bag(options.get("bag"))
    if (charms := options.get("fate_charms")) is not None:
        companions = options.get("eidolon_missions")
        required = global_eidolons.parse(companions, missions)[0] if companions is not None else {}
        global_fate_charms.CharmProfile.parse(charms, bag, required, quests=missions)
    if options.get("practice") is not None:
        nodes, _ = global_practice.parse_profile(options["practice"])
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
        if auction is not None:
            auction.apply_starting_balances(dict(market.catalog.starting_balances))
    if not options.get("recharge_catalog"):
        gaps.append("--game-recharge-catalog: enable the local catalogue for visibility checks")
    return gaps
