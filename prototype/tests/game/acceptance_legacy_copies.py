"""Settle mounted legacy copy objectives through the normal TCP handlers."""

import json
from collections import Counter
from unittest.mock import patch

import pytest
from acceptance_exorcism import inventory
from acceptance_late_progression import Clock, fields, selected
from acceptance_navigation import cache_route_searches
from acceptance_profile import load_profile, serve_profile
from quest_xp_supply import mission_numeric_gate

from pwm.db import missions
from pwm.db.roles import save_role_progression
from pwm.game.global_game import LEAVE_COPY_SCENE
from pwm.game.global_missions import (
    MISSION_ACCEPT,
    MISSION_ACCEPT_RESULT,
    MISSION_SPECIAL_OPERATE,
    MISSION_STATE_REQUEST,
)

KEYS = (
    142,
    190,
    596,
    759,
    762,
    787,
    964,
    1806,
    1827,
    1831,
    1855,
    1858,
    1866,
    2006,
    2014,
    2053,
    2219,
    2226,
    2316,
    2369,
    2503,
    2761,
    2765,
    2779,
    3113,
    3116,
    3120,
    3346,
    3347,
    3348,
    5011,
    5027,
    5029,
    5622,
    7340,
    7354,
    7357,
)
ACCOUNTS = {f"copy{key}": f"local-legacy-copy-fixture-{key}-native-check" for key in KEYS}


@pytest.fixture(scope="module")
def legacy_copy_world(tmp_path_factory: pytest.TempPathFactory):
    """Provide one mounted server and distinct local accounts for each isolated receipt.

    Args:
        tmp_path_factory: Allocates the SQLite directory for the batch.

    Yields:
        The running game server and adjustable simulation clock.
    """
    clock = Clock(2_000_000_000)
    database = tmp_path_factory.mktemp("legacy-copies") / "copies.sqlite"
    with (
        cache_route_searches(),
        patch("pwm.game.global_game.time_ns", side_effect=lambda: int(clock.value * 1_000_000_000)),
        serve_profile(load_profile(), database, ACCOUNTS, clock=clock) as (_, game),
    ):
        yield game, clock


def source_role(game, account, quest, opening):
    """Prepare a compatible role at the public contact with only its saved predecessors.

    Args:
        game: Mounted game with ordinary character creation and quest rules.
        account: Isolated account owning the new role.
        quest: Copy objective to be accepted later through the game socket.
        opening: Objective with the public contact that admits the itinerary.

    Returns:
        The ID of the new role, before admission to the objective.
    """
    key = quest.mission_id
    level, professions = mission_numeric_gate(quest)
    profession, sex = next((p, s) for p, s in sorted(game.creation_models) if professions is None or p in professions)
    role = game.create_role(account, f"CopyReview{key}", {2: sex, 3: profession, 4: 17, 5: 23, 6: 31}, [42, 131])
    source = game.scenes[quest.copy_source_scene_class]
    contact = opening.npc.area
    point = tuple(contact.position)
    if not source.accepts_entry_position(point, source.ground_profile):
        point = source.ground.resolve_entry(point, recovery=True)
    assert source.reaches_objective(point, contact)
    assert (
        game.save_position(account, role["id"], point, scene=source, ground_profile=source.ground_profile) is not None
    )
    with game.world.transaction(write=True) as db:
        save_role_progression(db, dict(role, level=level))
        for parent in opening.prerequisites:
            previous = missions.mission_stage(db, role["id"], parent)
            if previous is None:
                assert missions.accept(db, role["id"], parent, missions.TURNED_IN, None)
            elif previous != missions.TURNED_IN:
                assert missions.advance(db, role["id"], parent, previous, missions.TURNED_IN)
    return role["id"]


def enter_objective(career, quest):
    """Accept the public quest and verify its assigned copy instance.

    Args:
        career: New test character at the public entrance contact.
        quest: Configured copy and its acceptance policy.
    """
    key = quest.mission_id
    if career.stage(key) is None:
        packets = career.request(MISSION_ACCEPT, (1, key))
        assert fields(packets, MISSION_ACCEPT_RESULT)[0][2] == 1
    else:
        assert career.stage(key) == missions.ACCEPTED and not quest.copy_scene.enter_on_accept
    if not quest.copy_scene.enter_on_accept:
        packets = career.request(MISSION_SPECIAL_OPERATE, (1, key))
    (assignment,) = fields(packets, 10954)
    career.acknowledge(packets, quest.copy_scene.scene_class)
    assert career.stage(key) == missions.ACCEPTED
    assert career.role()["scene_instance"] == assignment[2]
    career.commit(key, False)


def finish_objective(career, quest):
    """Use configured event interactions or defeat each real actor in the owned room.

    Args:
        career: Active test character inside the accepted copy.
        quest: Copy specifying ordered events or opponent IDs.
    """
    game, room = career.game, career.scene()
    copy = quest.copy_scene
    if copy.events:
        for index, event in enumerate(copy.events):
            career.walk(event.interaction)
            packets = career.request(MISSION_STATE_REQUEST, (1, quest.mission_id), (2, 0), (3, missions.COMPLETED))
            if index < len(copy.events) - 1:
                assert career.stage(quest.mission_id) == missions.ACCEPTED
    else:
        actors = {npc.server_id: npc for npc in room.npcs}
        for index, target in enumerate(copy.defeat_targets):
            rule = game.combat_targets[room.class_id, target]
            packets = career.victory(actors[target], target, rule.hp)
            if index < len(copy.defeat_targets) - 1:
                assert career.stage(quest.mission_id) == missions.ACCEPTED

    origin = quest.copy_source_scene_class
    if fields(packets, 10954):
        career.acknowledge(packets, origin)
    elif career.scene().class_id == room.class_id:
        career.acknowledge(career.request(LEAVE_COPY_SCENE), origin)
    assert career.scene().class_id == origin
    assert career.stage(quest.mission_id) in (missions.COMPLETED, missions.TURNED_IN)


def pay_and_verify(career, quest, before, previous_goods):
    """Pay the quest once and check saved state, rewards and replay refusal.

    Args:
        career: Authenticated character returned from the completed objective.
        quest: Configured quest with its genuine payout.
        before: Balances immediately before accepting the objective.
        previous_goods: Inventory contents before accepting the objective.
    """
    key = quest.mission_id
    if career.stage(key) == missions.COMPLETED:
        career.walk(quest.turn_in_npc.area)
        career.commit(key)
    after = career.holdings()
    goods = inventory(career)
    assert career.stage(key) == missions.TURNED_IN
    career.commit(key, False)
    assert career.holdings() == after and inventory(career) == goods
    payout = tuple(new - old for new, old in zip(after, before, strict=True))
    assert payout == (quest.experience, quest.silver, quest.skill_soul)
    rewards = Counter(dict(quest.items))
    gear = quest.profession_items.get(str(career.role()["profession"])) if quest.profession_items else None
    if gear is not None:
        rewards[gear] += 1
    assert goods == previous_goods + rewards
    print(
        json.dumps(
            {
                "mission": key,
                "room": quest.copy_scene.scene_class,
                "profession": career.role()["profession"],
                "stage": "TURNED_IN",
                "payout": payout,
                "items": rewards,
                "duplicate_rejected": True,
            }
        )
    )


@pytest.mark.parametrize("key", KEYS)
def test_native_legacy_copy_pays_once(legacy_copy_world, key):
    """Check one mounted legacy copy receipt without pre-completing the tested quest.

    Args:
        legacy_copy_world: Running isolated profile and simulation clock for the batch.
        key: Objective ID with a mounted private copy.
    """
    game, clock = legacy_copy_world
    quest = game.missions[key]
    opening = quest
    if quest.npc is None:
        (opening,) = (
            game.missions[parent] for parent in quest.prerequisites if game.missions[parent].auto_accept_next == key
        )
    account = f"copy{key}"
    role = source_role(game, account, quest, opening)
    with selected(game, clock, role, account=account, ticket=ACCOUNTS[account]) as career:
        if opening is not quest:
            assert career.stage(key) is None
            career.finish(opening.mission_id)
            assert career.stage(key) == missions.ACCEPTED
        before, previous_goods = career.holdings(), inventory(career)
        enter_objective(career, quest)
        finish_objective(career, quest)
        pay_and_verify(career, quest, before, previous_goods)
