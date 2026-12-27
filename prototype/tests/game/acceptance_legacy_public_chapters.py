"""Exercise older public chapters on the latest composed world over TCP."""

from unittest.mock import patch

import pytest
from acceptance_late_progression import Clock, selected
from acceptance_middle_reports import collect_drops, inventory_count, private_patrol
from acceptance_navigation import cache_route_searches
from acceptance_profile import load_profile, serve_profile
from protocol.fixture_fields import integer
from test_read_message_quest import packets_through_heartbeat, state_updates

from pwm.db import missions, roles
from pwm.game.global_missions import MISSION_STATE_REQUEST

WALKS = (4311, 4580, 4615, 4818, 4860, 4882, 8151)
VIEWS = (3290, 4946, 4956, 4985)
VISITS = (5640, 5644, 5645)
ITEMS = (1802, 2452, 5087, 7708)
CHOICES = (720, 726, 732, 738)
ACCOUNTS = {
    f"hand{key}": f"local-quest-receipt-account-{key}-key" for key in (*WALKS, *VIEWS, *VISITS, *CHOICES, *ITEMS, 7365)
}


@pytest.fixture(scope="module")
def world(tmp_path_factory):
    """Serve isolated accounts on the same loaded world.

    Args:
        tmp_path_factory: Pytest provider of unique empty campaign directories.

    Yields:
        Running server and its controllable clock.
    """
    clock = Clock(2_000_000_000.0)
    database = tmp_path_factory.mktemp("chapters") / "world.sqlite3"
    with (
        cache_route_searches(),
        patch("pwm.game.global_game.time_ns", side_effect=lambda: int(clock.value * 1_000_000_000)),
        serve_profile(load_profile(), database, ACCOUNTS, clock=clock) as (_, game),
    ):
        yield game, clock


def before_offer(game, account, key):
    """Restore a distinct visitor at their initial scene with only the prior receipt.

    Args:
        game: Mounted game listener.
        account: One fresh account per case.
        key: First assignment to accept through the client socket.

    Returns:
        The ID of a role allowed to try this path.
    """
    quest = game.missions[key]
    scene = game.scenes[quest.scene_class]
    profession = quest.access.professions[0] if quest.access and quest.access.professions else 4
    sex = next(v for v in (0, 1) if (profession, v) in game.creation_models)
    role = game.create_role(account, f"Ridge{key}", {2: sex, 3: profession, 4: 17, 5: 23, 6: 31}, [42, 131])
    with game.world.transaction(write=True) as db:
        roles.save_role_progression(db, dict(role, level=9))
        assert roles.update_role_position(db, account, role["id"], scene.spawn, scene, scene.ground_profile)
        if quest.prerequisites:
            assert missions.accept(db, role["id"], quest.prerequisites[0], missions.TURNED_IN, None)
        assert missions.mission_stage(db, role["id"], key) is None
    return role["id"]


def choose_story(career, quest):
    """Select a profession branch and make a second conflicting selection.

    Args:
        career: Logged-in visitor at the original giver.
        quest: Offered menu with two playable alternatives.
    """
    key = quest.mission_id
    option = career.role()["profession"] % 2
    for index in (option, 1 - option):
        career.request(MISSION_STATE_REQUEST, (1, key), (2, index), (3, missions.COMPLETED))
        with career.game.world.transaction() as db:
            assert missions.selected_successor(db, career.role_id, key) == quest.choice[option]
    assert career.stage(quest.choice[option]) == missions.ACCEPTED
    assert career.stage(quest.choice[1 - option]) is None


def observe(career, quest):
    """Pay only after both stations have been visited for the full dwell time.

    Args:
        career: Logged-in visitor with the active observation.
        quest: Ordered observation with at least two stations.
    """
    assert len(quest.observe_sequence) == 2
    for stop in quest.observe_sequence:
        career.walk(stop)
        career.clock.value += stop.seconds - 1
        packets_through_heartbeat(career.client)
        assert career.stage(quest.mission_id) == missions.ACCEPTED
        career.clock.value += 1
        packets_through_heartbeat(career.client)
        packets_through_heartbeat(career.client)
    assert career.stage(quest.mission_id) == missions.COMPLETED


@pytest.mark.parametrize("key", [*WALKS, *VIEWS, *VISITS, *CHOICES, *ITEMS])
def test_mounted_public_chapter_pays_once(world, key):
    """Complete one older objective through its original on-wire action.

    Args:
        world: World and test clock shared between independent visitors.
        key: Objective with a real predecessor and its own expected payout.
    """
    game, clock = world
    quest = game.missions[key]
    account = f"hand{key}"
    role = before_offer(game, account, key)
    with selected(game, clock, role, account=account, ticket=ACCOUNTS[account]) as career:
        assert career.scene().class_id == quest.scene_class
        career.walk(quest.npc.area)
        before = career.holdings()
        career.accept(key)
        career.commit(key, False)
        if quest.choice:
            choose_story(career, quest)
        else:
            if quest.observe_sequence:
                observe(career, quest)
            elif source := quest.item_operation:
                if source.kind == "pickup":
                    collect_drops(career, quest)
                else:
                    assert source.kind == "deliver"
                    assert inventory_count(career, source.item_id) == source.count
            else:
                if quest.visit_before_speech:
                    career.walk(quest.visit_before_speech, require_step=True)
                career.finish_objective(quest)
            career.walk(quest.turn_in_npc.area)
            career.commit(key)
            if quest.item_operation and quest.item_operation.kind == "deliver":
                assert inventory_count(career, quest.item_operation.item_id) == 0
        assert career.stage(key) == missions.TURNED_IN
        paid = career.holdings()
        assert tuple(new - old for new, old in zip(paid, before, strict=True)) == (
            quest.experience,
            quest.silver,
            quest.skill_soul,
        )
        career.commit(key, False)
        career.accept(key, False)
        assert career.holdings() == paid
        print(f"paid-once={key} role={role} scene={quest.scene_class}", flush=True)


def test_poem_requires_reading_after_the_earned_hunt(world):
    """Earn the poem and pay it once even if the client repeats its read event.

    Args:
        world: World and test clock shared between independent visitors.
    """
    game, clock = world
    parent, key = 7364, 7365
    account = f"hand{key}"
    role = before_offer(game, account, parent)
    quest = game.missions[key]
    with selected(game, clock, role, account=account, ticket=ACCOUNTS[account]) as career:
        assert career.stage(key) is None
        career.accept(key, False)
        private_patrol(career, parent)
        assert career.stage(key) == missions.ACCEPTED
        before = career.holdings()
        career.commit(key, False)
        state = integer(1, key) + integer(2, 0) + integer(3, missions.COMPLETED)
        assert state_updates(career.client, state, state) == [{1: key, 2: 0, 3: missions.COMPLETED}]
        assert career.holdings() == before
        career.commit(key)
        career.commit(key, False)
        assert career.stage(key) == missions.TURNED_IN
        assert tuple(new - old for new, old in zip(career.holdings(), before, strict=True)) == (
            quest.experience,
            quest.silver,
            quest.skill_soul,
        )
        print(f"paid-once={key} role={role} scene={quest.scene_class}", flush=True)
