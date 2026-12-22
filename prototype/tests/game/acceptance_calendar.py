"""Exercise a daily reset on the configured Ascend mission and its activity."""

from contextlib import contextmanager
from unittest.mock import Mock, patch

import test_heavenfall as fixture
from acceptance_profile import load_profile, serve_profile
from protocol.fixture_fields import integer, scalar_fields
from test_global_game import TEST_KEY

from pwm.db import combat, floors, missions, roles
from pwm.game import global_heavenfall, global_world_time
from pwm.game.global_activeness import ACTIVENESS_CLAIM, ACTIVENESS_REQUEST, ACTIVENESS_UPDATE
from pwm.game.global_inventory import load_bag
from pwm.game.global_shop import SILVER_COIN, wallet_balance


def test_profile_calendar_reset(tmp_path):
    """Preserve unclaimed victory across the world reset and credit a new day once.

    Args:
        tmp_path: Private directory for the disposable acceptance database.
    """
    profile = load_profile()
    files, _, primary, options = profile
    scenes = {scene.class_id: scene for scene in (primary, *options["extra_scenes"])}
    tower = scenes[global_heavenfall.SCENE]
    city = scenes[tower.exit_to]
    case = fixture.HeavenfallEntry()
    mission_id = 299
    mission = integer(1, mission_id)
    challenge = integer(1, global_heavenfall.FIRST_FLOOR)
    with global_world_time.calendar(files.model.game):
        boundary = global_world_time.next_world_reset(20_000 * global_world_time.DAY_SECONDS)
        previous_day = global_world_time.world_day(boundary - 1)
        current_day = global_world_time.world_day(boundary)
    assert current_day == previous_day + 1
    clock = Mock(return_value=boundary - 1)

    @contextmanager
    def serve():
        """Reopen the same disposable storage with the assembled world profile."""
        with serve_profile(profile, tmp_path / "calendar.sqlite3", {"local": TEST_KEY}, clock=clock) as (web, game):
            game.next_heartbeat = float("inf")
            yield web, game

    def send(client, command, payload=b""):
        """Send a local game request and collect its complete response."""
        client.send(command, payload)
        return dict(case.replies(client))

    def select(client, role, scene, attempts):
        """Restore the selected character on the expected map and check its daily limit."""
        case.take(client, 10003)
        packets = send(client, 11271, integer(1, role))
        assert dict(scalar_fields(packets[12354])) == {1: 0, 2: role}
        assert dict(scalar_fields(packets[10954]))[1] == scene.class_id
        check_attempts(send(client, 10276, integer(1, 1)), attempts)

    def check_attempts(packets, attempts):
        """Verify the client's remaining daily attempts."""
        assert dict(scalar_fields(packets[global_heavenfall.SYNC])) == {
            1: global_heavenfall.FIRST_FLOOR,
            2: attempts,
        }

    def check_points(client, points, count):
        """Verify both the activity score and its single objective counter."""
        fields = list(scalar_fields(send(client, ACTIVENESS_REQUEST)[ACTIVENESS_UPDATE]))
        assert dict(fields).get(1, 0) == points
        counters = [value for tag, value in fields if tag == 3]
        assert counters[activity.rule.activity_id] == count
        assert sum(counters) == count

    def enter_floor(client, attempts, *, credited):
        """Charge one entry and check whether it credits the daily objective."""
        packets = send(client, global_heavenfall.CHALLENGE, challenge)
        assert dict(scalar_fields(packets[10954]))[1] == tower.class_id
        assert (ACTIVENESS_UPDATE in packets) == credited
        client.send(10276, integer(1, 1))
        entry = list(case.replies(client))
        check_attempts(dict(entry), attempts)
        actors = [dict(scalar_fields(dict(scalar_fields(body))[1])) for command, body in entry if command == 10870]
        opponents = [actor for actor in actors if actor[1] == target]
        assert len(opponents) == 1, (target, opponents)
        hp = game.combat_targets[tower.class_id, target].hp
        assert (opponents[0][12], opponents[0][15]) == (hp, hp)

    def defeat(client):
        """Use two confirmed hits, respecting the persisted cooldown across restarts."""
        with patch("pwm.game.global_game.time_ns", attack_clock):
            initial = game.combat_targets[tower.class_id, target].hp
            damage = attack_profile.effect.damage
            assert damage < initial <= 2 * damage
            for expected_hp in (initial - damage, 0):
                attack_clock.return_value += attack_profile.effect.cooldown_ms * 1_000_000
                hit = send(client, 12890, attack)
                assert dict(scalar_fields(hit[10672])) == {1: target, 2: expected_hp}

    def leave_floor(client, attempts):
        """Return to the mission's source and check the same daily limit."""
        assert dict(scalar_fields(send(client, 10449)[10954]))[1] == city.class_id
        check_attempts(send(client, 10276, integer(1, 1)), attempts)

    def holdings(web, game, role):
        """Read the persistent currency and skill soul used to verify one quest reward."""
        with web.transaction() as database:
            silver = wallet_balance(database, role, SILVER_COIN, game.wallet_defaults.get(SILVER_COIN, 0))
        return silver, game.role("local", role)["skill_soul"] or 0

    def activity_items(database, role):
        """Count the configured milestone's item in the character backpack."""
        return sum(
            stack.quantity for stack in load_bag(database, role).values() if stack.item_id == activity.reward.item_id
        )

    limit = global_heavenfall.DAILY_ATTEMPTS
    with serve() as (web, game):
        activity = game.activeness
        assert activity.rule.scene_class == tower.class_id and activity.rule.limit == 1
        with global_world_time.calendar(files.model.game):
            assert (activity.day(boundary - 1), activity.day(boundary)) == (previous_day, current_day)
        quest = game.missions[mission_id]
        (target,) = quest.copy_scene.defeat_targets
        role = game.create_role("local", "CalendarReset", {2: 0, 3: 1}, [])["id"]
        with web.transaction(write=True) as database:
            roles.save_stats(database, role, level=max(activity.minimum_level, global_heavenfall.MIN_LEVEL))
            assert roles.update_role_position(database, "local", role, city.spawn, city, city.ground_profile)
        before = holdings(web, game, role)
        attack_profile = game.basic_attack_for(game.role("local", role))
        attack_clock = Mock(return_value=1_000_000_000)
        attack = integer(1, attack_profile.skill_id) + integer(2, target)
        with case.connect(game, case.ticket(web, TEST_KEY)[1]) as client:
            select(client, role, city, limit)
            check_points(client, 0, 0)
            assert 10482 in send(client, 11257, mission)
            enter_floor(client, limit - 1, credited=True)
            check_points(client, activity.rule.points, 1)
            defeat(client)
            with web.transaction() as database:
                assert combat.load_target_health(database, role, tower) == {target: 0}
                assert missions.mission_stage(database, role, mission_id) == missions.COMPLETED
                assert floors.used(database, role, previous_day) == 1
            saved = game.role("local", role)
            assert holdings(web, game, role) == before

    clock.return_value = boundary
    with serve() as (web, game), case.connect(game, case.ticket(web, TEST_KEY)[1]) as client:
        select(client, role, tower, limit)
        restored = game.role("local", role)
        assert tuple(restored[axis] for axis in "xyz") == tuple(saved[axis] for axis in "xyz")
        assert restored["scene_instance"] == saved["scene_instance"]
        check_points(client, 0, 0)
        claim = integer(1, activity.reward.claim_id)
        with web.transaction() as database:
            activity_items_before = activity_items(database, role)
        assert ACTIVENESS_UPDATE not in send(client, ACTIVENESS_CLAIM, claim)
        assert ACTIVENESS_UPDATE not in send(client, 12890, attack)
        assert 10954 not in send(client, global_heavenfall.CHALLENGE, challenge)
        with web.transaction() as database:
            assert combat.load_target_health(database, role, tower) == {target: 0}
            assert missions.mission_stage(database, role, mission_id) == missions.COMPLETED
            assert floors.used(database, role, previous_day) == 1
            assert floors.used(database, role, current_day) == 0
            assert activity.progress(database, role, previous_day)[0] == 1
            assert activity.progress(database, role, current_day)[0] == 0
        leave_floor(client, limit)
        assert dict(scalar_fields(send(client, 12895, mission)[12550])) == {1: mission_id, 2: 1}
        expected = before[0] + quest.silver, before[1] + quest.skill_soul
        assert holdings(web, game, role) == expected
        assert dict(scalar_fields(send(client, 12895, mission)[12550])) == {1: mission_id, 2: 0}
        check_points(client, 0, 0)
        assert holdings(web, game, role) == expected

    with serve() as (web, game), case.connect(game, case.ticket(web, TEST_KEY)[1]) as client:
        select(client, role, city, limit)
        assert holdings(web, game, role) == expected
        enter_floor(client, limit - 1, credited=True)
        check_points(client, activity.rule.points, 1)
        claimed = send(client, ACTIVENESS_CLAIM, claim)
        assert dict(scalar_fields(claimed[ACTIVENESS_UPDATE]))[2] == 1 << activity.reward.award_index
        assert ACTIVENESS_UPDATE not in send(client, ACTIVENESS_CLAIM, claim)
        leave_floor(client, limit - 1)
        enter_floor(client, limit - 2, credited=False)
        defeat(client)
        with web.transaction() as database:
            assert combat.load_target_health(database, role, tower) == {target: 0}
        check_points(client, activity.rule.points, 1)
        with web.transaction() as database:
            assert missions.mission_stage(database, role, mission_id) == missions.TURNED_IN
            assert floors.used(database, role, previous_day) == 1
            assert floors.used(database, role, current_day) == 2
            assert activity.progress(database, role, previous_day)[0] == 1
            assert activity.progress(database, role, current_day) == (1, 1 << activity.reward.award_index)
            assert activity_items(database, role) == activity_items_before + activity.reward.quantity
        assert holdings(web, game, role) == expected
