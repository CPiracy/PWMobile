"""Mount the anniversary letter and paired city fireworks from a local calendar."""

import argparse
import json
from collections import defaultdict
from contextlib import ExitStack
from pathlib import Path
from typing import Annotated, Self

import tomlkit
from acceptance_navigation import cache_route_searches
from attach_guild_commissions import check_approach, dictionary_point
from attach_quest_attuned import contact
from attach_quest_defeats import append_scene_actors, staged_toml
from attach_quest_dialogues import load_profile
from attach_quest_progression_levels import grounded_position, publish_profiles
from attach_quest_route_cases import route_awards, stage_companions
from audit_mission_limits import load_tables
from compile_quest_balance import BalancePlan
from prepare_quest_world import relocate_document
from pydantic import Field, model_validator

from pwm.config.base import Model, read_profile_document
from pwm.config.mission_catalog import (
    cache_catalog_reads,
    localized_rows,
    progress_counts,
    read_mission_contacts,
    read_mission_links,
    read_mission_server_rows,
)
from pwm.config.profile_fields import Id, Point
from pwm.game.global_fireworks import load_sites
from pwm.game.global_game import SceneNpc
from pwm.game.global_missions import parse_missions
from pwm.game.global_world_time import DAY_SECONDS

KINDS = {"letter": (19, 3), "launch": (19, 50), "watch": (19, 51)}
GOALS = {"letter": "read_message", "launch": "ignite_fireworks", "watch": "watch_fireworks"}


class Location(Model):
    """Match two assignments to one host and optional safe replacements for native markers."""

    scene: Id
    launch: Id
    watch: Id
    meeting: Point | None = None
    launcher: Point | None = None
    lookout: Point | None = None


class Anniversary(Model):
    """Configure a dated opening letter followed by daily shows in each city."""

    starts_at: Annotated[int, Field(gt=0)]
    days: Annotated[int, Field(gt=1)]
    letter_id: Id
    letter_scene: Id
    actor_base: Id
    locations: Annotated[list[Location], Field(min_length=1)]

    @model_validator(mode="after")
    def unique_routes(self) -> Self:
        """Reserve one action of each kind per scene.

        Returns:
            The schedule with distinct selectors.

        Raises:
            ValueError: A selector would resolve to more than one mission.
        """
        keys = {key for site in self.locations for key in (site.launch, site.watch)}
        if (
            len(keys) != 2 * len(self.locations)
            or self.letter_id in keys
            or len({site.scene for site in self.locations}) != len(self.locations)
        ):
            raise ValueError("Festival missions and cities must be unique")
        return self

    def windows(self):
        """Split the program at the second day.

        Returns:
            Two consecutive half-open UTC intervals for the letter and the shows.
        """
        second = self.starts_at + DAY_SECONDS
        return (
            {"starts_at": self.starts_at, "ends_at": second},
            {"starts_at": second, "ends_at": self.starts_at + self.days * DAY_SECONDS},
        )


def delivery(schedule, level, reward):
    """Form an independent letter delivered at a public destination.

    Args:
        schedule: Dated campaign.
        level: Minimum level from the native admission table.
        reward: Fixed or configured payout.

    Returns:
        One serializable server quest.
    """
    return {
        "scene_class": schedule.letter_scene,
        "mission_id": schedule.letter_id,
        "prerequisite_id": {"json_null": True},
        "can_abandon": False,
        "npc": {"json_null": True},
        "action": {"read_message": True, "recover_reading_after_turn_in": False, "deliver_on_arrival": True},
        "access": {"min_level": level},
        "offer_window": schedule.windows()[0],
        **reward,
    }


def catalog_rule(key, kind, city, source, link, rule, counts):
    """Check that the imported mission is an independent single-action assignment.

    Args:
        key: Numeric quest ID.
        kind: Letter, launch or observation.
        city: Scene selector for city actions.
        source: Numeric server definition.
        link: Client-side marker, successors and family.
        rule: Corresponding native admission data.
        counts: Required progress increments.

    Returns:
        Native minimum level.

    Raises:
        ValueError: Catalog links or admission constraints no longer match.
    """
    if (
        link != (False, {}, KINDS[kind])
        or counts != [1]
        or rule["m_LowLevel"] <= 0
        or rule["m_IsLoop"] != 1
        or any(
            parent > 0 for field in ("m_PreMisIDAnd", "m_PreMisIDOr", "m_PreMisIDNot") for parent in rule.get(field, ())
        )
        or any(int(source[field]) for field in ("IsCanAbandon", "AutoAccept", "AutoComit"))
        or (kind != "letter" and int(source["LogicID0"]) != city)
    ):
        raise ValueError(f"Festival admission changed for mission {key}")
    return rule["m_LowLevel"]


def show_effects(catalog):
    """Collect playable effects in predictable preview order.

    Args:
        catalog: Numeric CustomFireWorks records.

    Returns:
        Sorted native show IDs.

    Raises:
        ValueError: The catalog is empty or contains an incomplete effect.
    """
    if not catalog or any(key <= 0 or row["m_PlayTime"] <= 0 or row["m_EffectId"] <= 0 for key, row in catalog.items()):
        raise ValueError("Each firework requires an effect resource and a positive playback time")
    return sorted(catalog)


def festival_rewards(key, bonus, professions, fallback):
    """Preserve native item quantities when all supported professions share a bundle.

    Args:
        key: Native bonus ID.
        bonus: Numeric bonus definition.
        professions: Profession indices enabled by the world.
        fallback: Local balance payout when the native row is empty.

    Returns:
        Inventory and currency deltas for one completion.

    Raises:
        ValueError: A conditional selection cannot be attributed to every participant.
    """
    if bonus["m_ChoosedID"] > 0 or bonus["m_GoldIssueRandomId"] > 0:
        raise ValueError(f"Festival bonus {key} requires an explicit selection")
    fixed = route_awards(key, bonus, True)
    options = {(max(0, bonus["m_ProItemID"][i]), max(0, bonus["m_ProNum"][i])) for i in professions}
    if len(options) != 1:
        raise ValueError(f"Festival bonus {key} varies by profession")
    item, qty = options.pop()
    if item > 0 or qty > 0:
        if min(item, qty) <= 0:
            raise ValueError(f"Festival bonus {key} has a partial profession item")
        fixed.setdefault("items", []).append({"item_id": item, "quantity": qty})
    return fixed or fallback


def catalog(root, apk, schema, policy, pack, professions):
    """Read the numeric admission and bonus for the exact mission set.

    Args:
        root: Mounted CDN directory.
        apk: Local numeric table source.
        schema: Table field description.
        policy: Authored schedule path beside the balance profile.
        pack: Validated anniversary policy.
        professions: Enabled profession indices.

    Returns:
        Per-mission admission and rewards, site data and supported effect selectors.

    Raises:
        ValueError: A native or balance record does not match the configured kind.
    """
    balance = BalancePlan.model_validate(read_profile_document(policy.with_name("quest-balance.toml")))
    goals = {k: g for g in balance.goals for k in g.ids}
    kinds = {pack.letter_id: ("letter", pack.letter_scene)}
    for site in pack.locations:
        kinds[site.launch] = ("launch", site.scene)
        kinds[site.watch] = ("watch", site.scene)
    ids = set(kinds)
    links, rows = read_mission_links(root), read_mission_server_rows(root)
    counts = progress_counts(root, ids)
    tables = load_tables(apk, schema.read_text(encoding="utf-8-sig"), ("MisLimit", "MisBonus", "CustomFireWorks"))
    result = {}
    for key, (kind, city) in kinds.items():
        goal = goals[key]
        if goal.kind != GOALS[kind]:
            raise ValueError(f"Festival goal changed for mission {key}")
        source = rows[key]
        rule = tables["MisLimit"][0][int(source["LimitID"])]
        level = catalog_rule(key, kind, city, source, links[key], rule, counts[key])
        bonus_id = int(source["BonusID"])
        payout = festival_rewards(
            bonus_id,
            tables["MisBonus"][0][bonus_id],
            professions,
            balance.payouts[goal.pay].model_dump(exclude_none=True),
        )
        result[key] = (level, payout)
    return result, read_mission_contacts(root, ids - {pack.letter_id}), show_effects(tables["CustomFireWorks"][0])


def city_actors(site, scene, contacts, attributes, first, occupied):
    """Choose one host and two independently reachable viewing positions.

    Args:
        site: Authored pair and optional grounded substitutes.
        scene: Mounted public city.
        contacts: Numeric dictionary positions.
        attributes: Native NPC attributes.
        first: First author-assigned actor handle.
        occupied: Existing and reserved actor handles.

    Returns:
        Host, launch actor and observation actor with their respective radii.

    Raises:
        ValueError: A host, location, walk or command marker is inconsistent.
    """
    launch, watch = contacts[site.launch], contacts[site.watch]
    if any(launch[name] != watch[name] for name in launch if name.startswith("Comit")):
        raise ValueError(f"Different festival hosts for scene {site.scene}")
    points = []
    for row, prefix, slot, replacement in (
        (launch, "Comit", "", site.meeting),
        (launch, "Tar", "0", site.launcher),
        (watch, "Tar", "0", site.lookout),
    ):
        model = int(row[f"{prefix}NpcDataID{slot}"])
        if int(row[f"{prefix}NpcSceneID{slot}"]) != scene.class_id or any(a.data_id == model for a in scene.npcs):
            raise ValueError(f"Ambiguous festival marker {model} in city {site.scene}")
        point = grounded_position(scene, tuple(replacement) if replacement else dictionary_point(row, prefix, slot))
        radius = float(attributes[model]["DialogRadius"])
        if radius <= 0:
            raise ValueError(f"No contact radius for marker {model}")
        check_approach(scene, point, radius)
        handle = first + len(points)
        info = attributes[model]
        if handle in occupied or int(info["ForceId"]) != 1 or (slot and int(info["CombatNPC"])):
            raise ValueError(f"Festival actor {model} must be a friendly, distinct contact")
        occupied.add(handle)
        actor = SceneNpc(handle, model, point, int(info["Level"]), int(info["ForceId"]))
        points.append((actor, radius))
    return points


def routes(root, pack, scenes, admission, contacts, effects):
    """Build the city pairs from the same source as the active game world.

    Args:
        root: Mounted CDN directory.
        pack: Reviewed local schedule.
        scenes: Installed cities.
        admission: Validated levels and reward bundles.
        contacts: Native marker data.
        effects: Playable client selectors.

    Returns:
        Mission definitions and the additional actors per city.
    """
    models = {int(row[key]) for row in contacts.values() for key in ("ComitNpcDataID", "TarNpcDataID0")}
    attributes = localized_rows(root, "NpcAttr", models, ("Level", "CombatNPC", "ForceId", "DialogRadius"))
    occupied = {a.server_id for scene in scenes.values() for a in scene.npcs}
    actors = defaultdict(list)
    rows = [delivery(pack, *admission[pack.letter_id])]
    for i, site in enumerate(pack.locations):
        points = city_actors(site, scenes[site.scene], contacts, attributes, pack.actor_base + 3 * i, occupied)
        actors[site.scene].extend(a for a, _ in points)
        host = contact(*points[0])
        for kind, key, (marker, radius) in (("launch", site.launch, points[1]), ("watch", site.watch, points[2])):
            level, bonus = admission[key]
            rows.append(
                {
                    "mission_id": key,
                    "scene_class": site.scene,
                    "npc": host,
                    "turn_in_npc": host,
                    "access": {"min_level": level},
                    "prerequisite_id": {"json_null": True},
                    "repeat_daily": True,
                    "action": {
                        "fireworks": {"kind": kind, "npc_data_id": marker.data_id, "radius": radius, "effects": effects}
                    },
                    "offer_window": pack.windows()[1],
                    **bonus,
                }
            )
    return rows, actors


@cache_catalog_reads()
def attach(configs, policy, apk, schema, output, bag_output):
    """Stage both layers, reload against the server and preserve prior admissions.

    Args:
        configs: World owner followed by its support layers.
        policy: Authored schedule.
        apk: Local numeric table source.
        schema: Table field description.
        output: New world file.
        bag_output: New inventory catalog.

    Returns:
        Installed mission and site counts.

    Raises:
        ValueError: A duplicate assignment, binding conflict or destructive change was detected.
    """
    pack = Anniversary.model_validate(read_profile_document(policy))
    launch, primary, options = load_profile(configs)
    root = Path(launch["game_profession_cdn_root"])
    scenes = {s.class_id: s for s in (primary, *options["extra_scenes"])}
    before = parse_missions(options["quest"])
    admission, contacts, effects = catalog(root, apk, schema, policy, pack, {i for i, _ in options["creation_models"]})
    if pack.letter_scene not in scenes or admission.keys() & before.keys():
        raise ValueError("An anniversary requires its own assignments and an installed hub")
    with cache_route_searches():
        rows, actors = routes(root, pack, scenes, admission, contacts, effects)
    document = relocate_document(configs[0], output.parent, arguments=launch)
    profiles = document["scenario"]["profiles"]
    profiles["quest"].extend(tomlkit.item(row) for row in rows)
    append_scene_actors(document, actors)
    items = {item["item_id"] for row in rows for item in row.get("items", ())}
    with ExitStack() as stack:
        _, staged = stage_companions(stack, configs, {"bag": bag_output}, profiles, [], items)
        layer = stack.enter_context(staged_toml(output, document))
        _, primary, loaded = load_profile([layer, *configs[1:]])
        parsed = parse_missions(loaded["quest"])
        if parsed.keys() != before.keys() | admission.keys() or any(parsed[k] != v for k, v in before.items()):
            raise ValueError("A prior mission was lost or changed")
        sites = load_sites({s.class_id: s for s in (primary, *loaded["extra_scenes"])}, parsed)
        if items:
            profiles["bag"] = str(bag_output)
            layer = stack.enter_context(staged_toml(output, document))
        publish_profiles((*staged, (layer, output)))
    return {"added": sorted(admission), "loaded": len(parsed), "sites": len(sites)}


def main():
    """Compile the anniversary layer without changing any input file."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--config", type=Path, action="append", required=True, help="World first, followed by support layers"
    )
    for option in ("pack", "apk", "schema", "output", "bag-output"):
        parser.add_argument("--" + option, type=Path, required=True)
    args = parser.parse_args()
    print(json.dumps(attach(args.config, args.pack, args.apk, args.schema, args.output, args.bag_output)))


if __name__ == "__main__":
    main()
