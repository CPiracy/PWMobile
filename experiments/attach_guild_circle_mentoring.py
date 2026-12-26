"""Install the first guild circle, Lucky Star guide and result-based mentor assignment."""

import argparse
import json
from pathlib import Path

import tomlkit
from attach_quest_defeats import staged_toml
from attach_quest_dialogues import load_profile
from attach_quest_progression_levels import publish_profiles
from audit_mission_limits import load_tables
from compile_quest_balance import BalancePlan
from prepare_quest_world import relocate_document
from pwm.config.base import Model, read_profile_document
from pwm.config.mission_catalog import (
    cache_catalog_reads,
    progress_counts,
    read_mission_contacts,
    read_mission_links,
    read_mission_server_rows,
)
from pwm.config.profile_fields import Id
from pwm.game.global_craft import LUCKY_STAR
from pwm.game.global_missions import parse_missions


class GuidePack(Model):
    """Keep the original guide selectors and the local mentor contact reference."""

    guide: Id
    circle: Id
    skill_guide: Id
    mentor: Id
    mentor_contact_quest: Id
    skill_guide_scene: Id
    skill_id: Id
    skill_rank: Id


def fixed_story_bonus(row):
    """Retain the fixed ordinary reward when the source has no unresolved components.

    Args:
        row: Numeric bonus record of a story guide.

    Returns:
        Supported silver and spirit awards.

    Raises:
        ValueError: The current source adds a reward that this guide does not deliver.
    """
    if any(
        row[key] > 0
        for key in (
            "m_GoldIssueRandomId",
            "m_BindYuanBao",
            "m_Exp",
            "m_Sense",
            "m_TitleID",
        )
    ) or any(
        item > 0 for key in ("m_ItemID", "m_ToolID", "m_ProItemID") for item in row[key]
    ):
        raise ValueError(f"Story bonus {row['m_Id']} has additional effects")
    return {"silver": row["m_Money"], "skill_soul": row["m_SkillSoul"]}


def verify_source(root, apk, schema, policy, balance, quota):
    """Read the exact prerequisite, counted objective and life skill price rows.

    Args:
        root: Mounted numeric client resources.
        apk: Local numeric table source package.
        schema: Matching numeric declarations.
        policy: Source guide and mentor selectors.
        balance: Existing authored mentor payout tiers.
        quota: Number of ordinary commission payouts in a complete daily circle.

    Returns:
        Verified minimum levels, counts, payouts and Contribution values.

    Raises:
        ValueError: The current source disagrees with the linked guide or price.
    """
    keys = (policy.guide, policy.circle, policy.skill_guide, policy.mentor)
    guide, circle, skill, mentor = keys
    links, refs = read_mission_links(root), read_mission_server_rows(root)
    counts, contacts = (
        progress_counts(root, set(keys)),
        read_mission_contacts(root, set(keys)),
    )
    names = ("MisLimit", "MisBonus", "LifeSkillLevelUp", "GuildMisBonus")
    tables = load_tables(apk, schema.read_text(encoding="utf-8-sig"), names)
    limits, prizes, prices, guild = (tables[name][0] for name in names)
    minimums = {key: limits[int(refs[key]["LimitID"])]["m_LowLevel"] for key in keys}
    circle_site = contacts[circle]
    guide_site = contacts[guide]
    if (
        links[guide] != (True, {"NextMisID0": circle}, (12, 13))
        or links[circle] != (False, {"NextMisID0": skill}, (12, 13))
        or links[skill] != (False, {}, (12, 13))
        or links[mentor] != (False, {}, (17, 33))
        or counts != {guide: [1], circle: [1], skill: [1], mentor: [10]}
        or int(circle_site["TarNpcSceneID0"]) != 1000
        or int(circle_site["TarNpcDataID0"]) != 3373
        or guide_site["ComitNpcSceneID"] != circle_site["TarNpcSceneID0"]
        or guide_site["ComitNpcDataID"] != circle_site["TarNpcDataID0"]
        or policy.skill_id != LUCKY_STAR
        or policy.skill_rank != 1
        or any(
            {
                key
                for key in limits[int(refs[current]["LimitID"])]["m_PreMisIDOr"]
                if key > 0
            }
            != {before}
            for current, before in ((circle, guide), (skill, circle))
        )
        or limits[int(refs[mentor]["LimitID"])]["m_IsLoop"] != 1
    ):
        raise ValueError(
            "The introduction, guild circle, Lucky Star guide or mentor objective has changed"
        )
    price = prices[policy.skill_id * 1000 + policy.skill_rank]
    rewards = {guild[stage]["m_GuildContribute"] for stage in range(1, quota + 1)}
    if len(rewards) != 1 or next(iter(rewards)) < price["m_CostContribute"]:
        raise ValueError(
            "The local payout quota does not support one verified Lucky Star training"
        )
    goal = next(goal for goal in balance.goals if mentor in goal.ids)
    if goal.kind != "guild_job" or goal.counts != counts[mentor]:
        raise ValueError(
            "The local mentor balance requires ten separately paid guild jobs"
        )
    return {
        "minimum_circle": max(minimums[guide], minimums[circle]),
        "minimum_skill": minimums[skill],
        "minimum_mentor": minimums[mentor],
        "mentor_count": counts[mentor][0],
        "story_payout": fixed_story_bonus(prizes[int(refs[circle]["BonusID"])]),
        "skill_payout": fixed_story_bonus(prizes[int(refs[skill]["BonusID"])]),
        "mentor_payout": balance.payouts[goal.pay].model_dump(exclude_none=True),
        "rank_cost": {
            "player_level": price["m_NeedPlayerLevel"],
            "contribution": price["m_CostContribute"],
            "silver": price["m_CostSilver"],
        },
        "contribution": rewards.pop(),
    }


def mount_rules(world, policy, source):
    """Install three linked goals alongside the existing board and crafting policy.

    Args:
        world: Editable map owner containing complete mission and crafting tables.
        policy: Reviewed story selectors and mentor contact reference.
        source: Verified numeric objectives, prices and payout policy.

    Returns:
        IDs of modified ordinary commission definitions.

    Raises:
        ValueError: An existing quest or price conflicts with the guide pack.
    """
    profiles = world["scenario"]["profiles"]
    rows = profiles["quest"]
    existing = {row["mission_id"]: row for row in rows}
    keys = {policy.circle, policy.skill_guide, policy.mentor}
    if keys & existing.keys():
        raise ValueError(
            "The launch profile already contains one of the guild guide assignments"
        )
    commissions = [
        row
        for row in rows
        if (commission := row["action"].get("guild_commission"))
        and commission["kind"] != "clear"
    ]
    if not commissions:
        raise ValueError(
            "Install the guild commissions before their circle and mentor guide"
        )
    owner = commissions[0]
    mentor = existing[policy.mentor_contact_quest]
    nodes = [
        {
            "mission_id": policy.circle,
            "scene_class": owner["scene_class"],
            "npc": owner["npc"],
            "prerequisite_id": {"json_null": True},
            "access": {"min_level": source["minimum_circle"]},
            "action": {"guild_circle": {"guide_mission_id": policy.guide}},
            **source["story_payout"],
        },
        {
            "mission_id": policy.skill_guide,
            "scene_class": policy.skill_guide_scene,
            "npc": {"json_null": True},
            "prerequisite_id": policy.circle,
            "access": {"min_level": source["minimum_skill"]},
            "action": {
                "life_skill_rank": {
                    "skill_id": policy.skill_id,
                    "rank": policy.skill_rank,
                }
            },
            **source["skill_payout"],
        },
        {
            "mission_id": policy.mentor,
            "scene_class": mentor["scene_class"],
            "npc": mentor["npc"],
            "turn_in_npc": mentor["turn_in_npc"],
            "prerequisite_id": {"json_null": True},
            "access": {"min_level": source["minimum_mentor"]},
            "action": {
                "mentor_result": {
                    "kind": "guild_commission",
                    "count": source["mentor_count"],
                }
            },
            "repeat_daily": True,
            **source["mentor_payout"],
        },
    ]
    rows.extend(
        map(tomlkit.item, nodes) if isinstance(rows, tomlkit.items.AoT) else nodes
    )
    offers = world["game"]["mentor"]["missions"]
    if policy.mentor_contact_quest not in offers or policy.mentor in offers:
        raise ValueError(
            "The mentor contact no longer belongs to the selected teaching board"
        )
    offers.append(policy.mentor)
    craft = profiles["craft"]
    craft.setdefault("lucky_level", 0)
    rank_up = craft.setdefault("rank_up", {"starting_contribution": 0, "rows": {}})
    price = str(policy.skill_id * 1000 + policy.skill_rank)
    prices = rank_up["rows"]
    if price in prices and prices[price] != source["rank_cost"]:
        raise ValueError(
            "The selected world already defines a different Lucky Star price"
        )
    prices[price] = source["rank_cost"]
    for row in commissions:
        commission = row["action"]["guild_commission"]
        if commission.get("contribution", 0):
            raise ValueError(
                "The ordinary commission already pays a different Contribution policy"
            )
        commission["contribution"] = source["contribution"]
    return {row["mission_id"] for row in commissions}


@cache_catalog_reads()
def attach(configs, pack, apk, schema, output):
    """Create one relocated world layer containing the three confirmed assignments.

    Args:
        configs: Established launch layers after applying ordinary guild commissions.
        pack: Authored guide selectors beside the reviewed payout policy.
        apk: Local package containing numeric quest, skill and bonus records.
        schema: Matching local numeric field layout.
        output: New world file, leaving its input and other owners in place.

    Returns:
        Added quest IDs and the number of updated ordinary commission payouts.
    """
    if output in configs or output.exists():
        raise FileExistsError(output)
    owner = configs[0]
    launch, _, options = load_profile(configs)
    policy = GuidePack.model_validate(read_profile_document(pack))
    balance = BalancePlan.model_validate(
        read_profile_document(pack.with_name("quest-balance.toml"))
    )
    previous = parse_missions(options["quest"])
    (quota,) = {
        quest.guild_commission.daily_quota
        for quest in previous.values()
        if quest.guild_commission is not None and quest.guild_commission.kind != "clear"
    }
    source = verify_source(
        Path(launch["game_profession_cdn_root"]), apk, schema, policy, balance, quota
    )
    world = relocate_document(owner, output.parent, arguments=launch)
    changed = mount_rules(world, policy, source)
    added = {policy.circle, policy.skill_guide, policy.mentor}
    with staged_toml(output, world) as temporary:
        _, _, result = load_profile([temporary, *configs[1:]])
        current = parse_missions(result["quest"])
        if (
            current.keys() - previous.keys() != added
            or {key for key in previous if current[key] != previous[key]} != changed
        ):
            raise ValueError(
                "The guild guide unexpectedly changed a previous assignment"
            )
        publish_profiles(((temporary, output),))
    return {
        "added": sorted(added),
        "commission_contribution": len(changed),
        "loaded": len(current),
    }


def main():
    """Compile the guild guide and verified Lucky Star price into the launch world."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--config",
        type=Path,
        action="append",
        required=True,
        help="World, combat, and support layers",
    )
    for option in ("pack", "apk", "schema", "output"):
        parser.add_argument(f"--{option}", type=Path, required=True)
    args = parser.parse_args()
    print(
        json.dumps(
            attach(
                [path.resolve() for path in args.config],
                args.pack,
                args.apk,
                args.schema,
                args.output.resolve(),
            )
        )
    )


if __name__ == "__main__":
    main()
