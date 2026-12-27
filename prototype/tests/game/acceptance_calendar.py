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
from pwm.game.global_missions import MISSION_LIST, MISSION_OPERATE_NPC, WAIT_ENTER_COPY_SCENE, MissionSyncList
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
    continuation_id = 582
    continuation_request = integer(1, continuation_id)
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

    def select(client, role, scene, attempts, *, instance=None):
        """Restore the selected character on the expected map and check its daily limit.

        Args:
            client: Connected loopback game client.
            role: Character ID.
            scene: Expected restored scene profile.
            attempts: Remaining attempts for the selected character.
            instance: Exact saved instance when resuming an admitted floor.

        Returns:
            Response packets from acknowledging the restored scene.
        """
        case.take(client, 10003)
        packets = send(client, 11271, integer(1, role))
        assert dict(scalar_fields(packets[12354])) == {1: 0, 2: role}
        assignment = dict(scalar_fields(packets[10954]))
        assert assignment[1] == scene.class_id
        if instance is not None:
            assert assignment[2] == instance
        client.send(10276, integer(1, 1))
        acknowledgement = case.replies(client)
        check_attempts(dict(acknowledgement), attempts)
        return acknowledgement

    def check_attempts(packets, attempts):
        """Verify the client's remaining daily attempts."""
        assert dict(scalar_fields(packets[global_heavenfall.SYNC])) == {
            1: global_heavenfall.FIRST_FLOOR,
            2: attempts,
        }

    def check_points(client, points, count, *, claimed=False):
        """Verify the activity score, reward mask and single objective counter.

        Args:
            client: Acknowledged game connection.
            points: Total points earned in the active period.
            count: Expected qualifying entries into the tower.
            claimed: Whether the character collected this period's milestone.
        """
        fields = list(scalar_fields(send(client, ACTIVENESS_REQUEST)[ACTIVENESS_UPDATE]))
        assert dict(fields).get(1, 0) == points
        assert dict(fields).get(2, 0) == (1 << activity.reward.award_index if claimed else 0)
        counters = [value for tag, value in fields if tag == 3]
        assert counters[activity.rule.activity_id] == count
        assert sum(counters) == count

    def check_ascend(packets, state, *, paid=False):
        """Check the quest state visible to a newly connected character.

        Args:
            packets: Native responses to the scene acknowledgment.
            state: Expected wire objective state, or None without an active entry.
            paid: Whether the separate completion bit was set by turn-in.
        """
        listing = MissionSyncList.FromString(dict(packets)[MISSION_LIST])
        word, bit = divmod(mission_id, 32)
        assert bool(listing.done_flag[word] & (1 << bit)) is paid
        entries = [row for row in listing.missions if row.mission_id == mission_id]
        if state is None:
            assert not entries
        else:
            (entry,) = entries
            assert entry.targets[0].state == state

    def challenge_floor(client, *, credited):
        """Observe a charged assignment before acknowledging the floor."""
        packets = send(client, global_heavenfall.CHALLENGE, challenge)
        assignment = dict(scalar_fields(packets[10954]))
        assert assignment[1] == tower.class_id
        assert (ACTIVENESS_UPDATE in packets) == credited
        if credited:
            assert tuple(packets).index(ACTIVENESS_UPDATE) < tuple(packets).index(10954)
        return assignment[2]

    def check_target(entry, health):
        """Check health in the native actor snapshot, ignoring unrelated NPCs."""
        actors = [dict(scalar_fields(dict(scalar_fields(body))[1])) for command, body in entry if command == 10870]
        opponents = [actor for actor in actors if actor[1] == target]
        assert len(opponents) == 1, (target, opponents)
        hp = game.combat_targets[tower.class_id, target].hp
        assert (opponents[0][12], opponents[0][15]) == (health, hp)

    def enter_floor(client, attempts, *, credited):
        """Acknowledge a new paid entry and require a fresh opponent."""
        challenge_floor(client, credited=credited)
        client.send(10276, integer(1, 1))
        entry = case.replies(client)
        check_attempts(dict(entry), attempts)
        check_target(entry, starting_health)

    def hit_target(client, expected_hp):
        """Strike once with the controlled cooldown and check the resulting health."""
        attack_clock.return_value += attack_profile.effect.cooldown_ms * 1_000_000
        with patch("pwm.game.global_game.time_ns", attack_clock):
            hit = send(client, 12890, attack)
        assert dict(scalar_fields(hit[10672])) == {1: target, 2: expected_hp}
        return hit

    def defeat(client, attempts):
        """Use two confirmed hits, respecting the persisted cooldown across restarts."""
        hit_target(client, partial_health)
        final = hit_target(client, 0)
        if target in tower.heavenfall_bosses:
            assert dict(scalar_fields(final[global_heavenfall.FIGHT_RESULT])) == {1: 1, 2: 1, 4: attempts, 6: 1}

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

    def refuse_continuation(client):
        """Check that the optional continuation cannot be accepted or settled.

        Args:
            client: Connected loopback game client.
        """
        accepted = send(client, 11257, continuation_request)
        assert dict(scalar_fields(accepted[10482])) == {2: 0}
        refused = send(client, 12895, continuation_request)
        assert dict(scalar_fields(refused[12550])) == {1: continuation_id, 2: 0}
        assert 11468 not in refused and 12432 not in refused

    limit = global_heavenfall.DAILY_ATTEMPTS
    with serve() as (web, game):
        activity = game.activeness
        assert activity.rule.scene_class == tower.class_id and activity.rule.limit == 1
        with global_world_time.calendar(files.model.game):
            assert (activity.day(boundary - 1), activity.day(boundary)) == (previous_day, current_day)
        quest = game.missions[mission_id]
        continuation = game.missions.get(continuation_id)
        if continuation is not None:
            assert continuation.prerequisites == (mission_id,)
            assert continuation.npc == quest.turn_in_npc == continuation.turn_in_npc
            assert continuation.countdown_seconds == 5
            assert (continuation.experience, continuation.silver) == (1, 1)
        (target,) = quest.copy_scene.defeat_targets
        role = game.create_role("local", "CalendarReset", {2: 0, 3: 1}, [])["id"]
        booker = next(npc.server_id for npc in city.npcs if npc.data_id == quest.npc.data_id)
        with web.transaction(write=True) as database:
            roles.save_stats(database, role, level=max(activity.minimum_level, global_heavenfall.MIN_LEVEL))
            assert roles.update_role_position(database, "local", role, city.spawn, city, city.ground_profile)
        before = holdings(web, game, role)
        attack_profile = game.basic_attack_for(game.role("local", role))
        attack_clock = Mock(return_value=1_000_000_000)
        attack = integer(1, attack_profile.skill_id) + integer(2, target)
        starting_health = game.combat_targets[tower.class_id, target].hp
        partial_health = starting_health - attack_profile.effect.damage
        assert 0 < partial_health <= attack_profile.effect.damage
        with case.connect(game, case.ticket(web, TEST_KEY)[1]) as client:
            check_ascend(select(client, role, city, limit), None)
            check_points(client, 0, 0)
            dialogue = send(client, MISSION_OPERATE_NPC, mission + integer(3, 3) + integer(4, booker))
            assert 10482 not in dialogue and 11827 not in dialogue and 10954 not in dialogue
            assert dict(scalar_fields(send(client, 12895, mission)[12550])) == {1: mission_id, 2: 0}

        with case.connect(game, case.ticket(web, TEST_KEY)[1]) as client:
            check_ascend(select(client, role, city, limit), None)
            assert holdings(web, game, role) == before
            if continuation is not None:
                refuse_continuation(client)
            accepted = send(client, 11257, mission)
            assert dict(scalar_fields(accepted[10482]))[2] == 1
            assert 10954 not in accepted

        with case.connect(game, case.ticket(web, TEST_KEY)[1]) as client:
            check_ascend(select(client, role, city, limit), WAIT_ENTER_COPY_SCENE)
            check_points(client, 0, 0)
            first_instance = challenge_floor(client, credited=True)
            with web.transaction() as database:
                assert missions.mission_stage(database, role, mission_id) == missions.ACCEPTED
                assert global_heavenfall.selected_floor(database, role) == 1
                assert floors.used(database, role, previous_day) == 1
            saved = game.role("local", role)
            assert (saved["scene_class"], saved["scene_instance"]) == (tower.class_id, first_instance)

    with serve() as (web, game), case.connect(game, case.ticket(web, TEST_KEY)[1]) as client:
        entry = select(client, role, tower, limit - 1, instance=first_instance)
        check_ascend(entry, missions.ACCEPTED)
        check_target(entry, starting_health)
        check_points(client, activity.rule.points, 1)
        hit_target(client, partial_health)

    with serve() as (web, game), case.connect(game, case.ticket(web, TEST_KEY)[1]) as client:
        entry = select(client, role, tower, limit - 1, instance=first_instance)
        check_ascend(entry, missions.ACCEPTED)
        check_target(entry, partial_health)
        check_points(client, activity.rule.points, 1)
        with web.transaction() as database:
            assert combat.load_target_health(database, role, tower) == {target: partial_health}
            assert floors.used(database, role, previous_day) == 1
        leave_floor(client, limit - 1)
        assert dict(scalar_fields(send(client, 12895, mission)[12550])) == {1: mission_id, 2: 0}
        assert holdings(web, game, role) == before
        enter_floor(client, limit - 2, credited=False)
        check_points(client, activity.rule.points, 1)
        with web.transaction() as database:
            assert missions.mission_stage(database, role, mission_id) == missions.ACCEPTED
            assert floors.used(database, role, previous_day) == 2
        defeat(client, limit - 2)
        with web.transaction() as database:
            assert combat.load_target_health(database, role, tower) == {target: 0}
            assert missions.mission_stage(database, role, mission_id) == missions.COMPLETED
            assert floors.used(database, role, previous_day) == 2
        saved = game.role("local", role)
        assert holdings(web, game, role) == before
        print(
            f"Ascend {tower.class_id}/{first_instance}: {starting_health} → {partial_health} HP after reconnect, "
            f"fresh challenge {starting_health} HP, entries {limit} → {limit - 1} → {limit - 2}"
        )

    def resume_victory(client, attempts):
        """Restore the victorious attempt without triggering a second admission.

        Args:
            client: New game session for the same account.
            attempts: Remaining entries on the current calendar day.
        """
        check_ascend(select(client, role, tower, attempts, instance=saved["scene_instance"]), missions.COMPLETED)
        restored = game.role("local", role)
        assert tuple(restored[axis] for axis in "xyz") == tuple(saved[axis] for axis in "xyz")
        assert restored["scene_instance"] == saved["scene_instance"]
        assert holdings(web, game, role) == before

    with serve() as (web, game), case.connect(game, case.ticket(web, TEST_KEY)[1]) as client:
        resume_victory(client, limit - 2)
        check_points(client, activity.rule.points, 1)
        assert 10954 not in send(client, global_heavenfall.CHALLENGE, challenge)
        with web.transaction() as database:
            assert combat.load_target_health(database, role, tower) == {target: 0}
            assert floors.used(database, role, previous_day) == 2
            assert activity.progress(database, role, previous_day) == (1, 0)

    clock.return_value = boundary
    with serve() as (web, game), case.connect(game, case.ticket(web, TEST_KEY)[1]) as client:
        resume_victory(client, limit)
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
            assert floors.used(database, role, previous_day) == 2
            assert floors.used(database, role, current_day) == 0
            assert activity.progress(database, role, previous_day)[0] == 1
            assert activity.progress(database, role, current_day)[0] == 0
        leave_floor(client, limit)
        if continuation is not None:
            refuse_continuation(client)
            with web.transaction() as database:
                assert missions.mission_stage(database, role, continuation_id) is None
        assert dict(scalar_fields(send(client, 12895, mission)[12550])) == {1: mission_id, 2: 1}
        expected = before[0] + quest.silver, before[1] + quest.skill_soul
        assert holdings(web, game, role) == expected
        assert dict(scalar_fields(send(client, 12895, mission)[12550])) == {1: mission_id, 2: 0}
        check_points(client, 0, 0)
        assert holdings(web, game, role) == expected
        if continuation is not None:
            accepted = send(client, 11257, continuation_request)
            assert dict(scalar_fields(accepted[10482]))[2] == 1
            assert dict(scalar_fields(accepted[11525])) == {1: continuation_id, 2: 0, 3: 0, 4: 5}
            experience_before = game.role("local", role)["experience"]
            clock.return_value += 2
            assert dict(scalar_fields(send(client, 12895, continuation_request)[12550])) == {
                1: continuation_id,
                2: 0,
            }
            assert game.role("local", role)["experience"] == experience_before
            assert holdings(web, game, role) == expected
            clock.return_value += 2

    with serve() as (web, game), case.connect(game, case.ticket(web, TEST_KEY)[1]) as client:
        entry = select(client, role, city, limit)
        check_ascend(entry, None, paid=True)
        assert holdings(web, game, role) == expected
        if continuation is not None:
            assert dict(scalar_fields(dict(entry)[11525])) == {1: continuation_id, 2: 0, 3: 0, 4: 1}
            with web.transaction() as database:
                assert missions.mission_stage(database, role, continuation_id) == missions.ACCEPTED
            assert game.role("local", role)["experience"] == experience_before
            assert dict(scalar_fields(send(client, 12895, continuation_request)[12550])) == {
                1: continuation_id,
                2: 0,
            }
            clock.return_value += 1
            claimed = send(client, 12895, continuation_request)
            assert dict(scalar_fields(claimed[12550])) == {1: continuation_id, 2: 1}
            assert dict(scalar_fields(claimed[11468])) == {1: continuation.experience}
            expected = expected[0] + continuation.silver, expected[1]
            experience_after = experience_before + continuation.experience
            assert game.role("local", role)["experience"] == experience_after
            assert holdings(web, game, role) == expected
        enter_floor(client, limit - 1, credited=True)
        check_points(client, activity.rule.points, 1)
        claimed = send(client, ACTIVENESS_CLAIM, claim)
        assert dict(scalar_fields(claimed[ACTIVENESS_UPDATE]))[2] == 1 << activity.reward.award_index
        assert ACTIVENESS_UPDATE not in send(client, ACTIVENESS_CLAIM, claim)
        leave_floor(client, limit - 1)
        enter_floor(client, limit - 2, credited=False)
        defeat(client, limit - 2)
        with web.transaction() as database:
            assert combat.load_target_health(database, role, tower) == {target: 0}
        check_points(client, activity.rule.points, 1, claimed=True)
        with web.transaction() as database:
            assert missions.mission_stage(database, role, mission_id) == missions.TURNED_IN
            assert floors.used(database, role, previous_day) == 2
            assert floors.used(database, role, current_day) == 2
            assert activity.progress(database, role, previous_day)[0] == 1
            assert activity.progress(database, role, current_day) == (1, 1 << activity.reward.award_index)
            assert activity_items(database, role) == activity_items_before + activity.reward.quantity
        assert holdings(web, game, role) == expected

    if continuation is not None:
        with serve() as (web, game), case.connect(game, case.ticket(web, TEST_KEY)[1]) as client:
            check_ascend(select(client, role, tower, limit - 2), None, paid=True)
            check_points(client, activity.rule.points, 1, claimed=True)
            assert ACTIVENESS_UPDATE not in send(client, ACTIVENESS_CLAIM, claim)
            with web.transaction() as database:
                assert activity_items(database, role) == activity_items_before + activity.reward.quantity
            leave_floor(client, limit - 2)
            refuse_continuation(client)
            with web.transaction() as database:
                assert missions.mission_stage(database, role, mission_id) == missions.TURNED_IN
                assert missions.mission_stage(database, role, continuation_id) == missions.TURNED_IN
            assert game.role("local", role)["experience"] == experience_after
            assert holdings(web, game, role) == expected
