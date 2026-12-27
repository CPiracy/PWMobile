"""Exercise native ordered investigations and defence sequences on mounted maps."""

from contextlib import contextmanager
from unittest.mock import patch

from acceptance_g1_aya_frontier import no_damage
from acceptance_g1_mirage_illusion import interact, phase
from acceptance_g1_timed_encounters import deadline, enter, pulse
from acceptance_guild_commissions import ACCOUNTS, GuildCareer, selected
from acceptance_late_progression import CASE, Clock, fields
from acceptance_navigation import cache_route_searches
from acceptance_profile import load_profile, serve_profile
from test_read_message_quest import packets_through_heartbeat

from pwm.db import missions, roles
from pwm.game.global_game import COPY_SCENE_RESULT, ENTER_SCENE, ENTER_SCENE_OK
from pwm.game.global_missions import MISSION_SPECIAL_OPERATE, MISSION_STATE_REQUEST
from pwm.protocol.global_wire import LOGIN_RESULT


@contextmanager
def local_profile(tmp_path):
    """Start an isolated mounted game using a world clock controlled by the fixture."""
    clock = Clock(991_000)
    with (
        cache_route_searches(),
        patch("pwm.game.global_game.time_ns", side_effect=lambda: int(clock.value * 1_000_000_000)),
        serve_profile(load_profile(), tmp_path / "f2-sequences.sqlite3", ACCOUNTS, clock=clock) as (_, game),
    ):
        yield clock, game


def role_at(game, account, name, prior, origin, level):
    """Stage only the prior authored payout and the city return position."""
    role = game.create_role(account, name, {2: 0, 3: 4, 4: 17, 5: 23, 6: 31}, [42, 131])["id"]
    scene = game.scenes[origin]
    with game.world.transaction(write=True) as db:
        assert missions.accept(db, role, prior, missions.TURNED_IN, None)
        assert roles.update_role_position(db, account, role, scene.spawn, scene, scene.ground_profile)
        roles.save_stats(db, role, level=level)
    return role


def opponents(career, quest):
    """Resolve the actual scene actors in the mission's required order."""
    scene = career.scene()
    actors = {actor.server_id: actor for actor in scene.npcs}
    return tuple(actors[actor] for actor in quest.copy_scene.defeat_targets)


def defeat(career, actor):
    """Fight one real target with a skill available to the selected profession."""
    target = career.game.combat_targets[career.scene().class_id, actor.server_id]
    return career.victory(actor, actor.server_id, target.hp)


def reconnect_failed_trial(game, clock, account, role, room, source):
    """Confirm the native resume packet and the return after an interrupted trial."""
    with CASE.connect(game, CASE.ticket(game.world, ACCOUNTS[account])[1]) as client:
        CASE.take(client, LOGIN_RESULT)
        career = GuildCareer(game, client, clock, role, account)
        assignment = career.request(11271, (1, role))
        assert fields(assignment, ENTER_SCENE)[0][1] == room
        failed = career.request(ENTER_SCENE_OK, (1, 1))
        assert fields(failed, COPY_SCENE_RESULT)[0][1] == 0
        career.acknowledge(failed, source)


def test_native_altar_defence_counts_all_five_waves_and_retries_current_wave(tmp_path):
    """Keep earlier payouts while an interrupted batch resets its current counter."""
    ids = tuple(range(4527, 4533))
    with local_profile(tmp_path) as (clock, game):
        role = role_at(game, "first", "AltarDefender", 4526, 38, 389)
        first = game.missions[ids[0]]
        with selected(game, clock, "first", role) as career:
            career.transfer(1305)
            enter(career, first)
            end = deadline(career, first.mission_id)
            loss = pulse(career, end, result_scene=1305)
            assert loss[0][1] == 0
            enter(career, first, retry=True)
            for actor in opponents(career, first):
                defeat(career, actor)
            end = deadline(career, first.mission_id)
            assert pulse(career, end)[0][1] == 1
            assert career.stage(4527) == missions.TURNED_IN
            second = game.missions[4528]
            first_wave = opponents(career, second)
            assert len(first_wave) == 40
            no_damage(career, first_wave[8])
            defeat(career, first_wave[0])
            with game.world.transaction() as db:
                assert game.grouped_defeat_counts(db, role, second) == (1,)
        clock.value += 1
        reconnect_failed_trial(game, clock, "first", role, 562, 1305)
        with selected(game, clock, "first", role) as career:
            after_first = career.holdings()
            career.commit(4527, False)
            assert career.holdings() == after_first
            career.acknowledge(career.request(MISSION_SPECIAL_OPERATE, (1, 4528)), 562)
            with game.world.transaction() as db:
                assert game.grouped_defeat_counts(db, role, second) == (0,)
            for key in ids[1:]:
                quest = game.missions[key]
                roster = opponents(career, quest)
                assert len({actor.server_id for actor in roster}) == 40
                assert {actor.data_id for actor in roster} == {8849}
                for actor in roster:
                    last = defeat(career, actor)
                if key == ids[-1]:
                    career.acknowledge(last, 1305)
                else:
                    assert career.scene().class_id == 562
                assert career.stage(key) == missions.TURNED_IN
            after_all = career.holdings()
            for key in ids:
                career.commit(key, False)
            assert career.holdings() == after_all


def test_native_mask_requires_the_dune_then_the_client_action_and_both_holds(tmp_path):
    """Resume the saved investigation and only pay each pressure interval once."""
    with local_profile(tmp_path) as (clock, game):
        role = role_at(game, "first", "MaskSurveyor", 3481, 38, 119)
        visit, combat = (game.missions[key] for key in (3482, 3484))
        dune, descent = visit.observe_sequence
        with selected(game, clock, "first", role) as career:
            career.transfer(346)
            career.walk(visit.npc.area)
            career.accept(3482)
            career.walk(dune, require_step=True)
            clock.value += dune.seconds
            packets_through_heartbeat(career.client)
            assert career.stage(3482) == missions.ACCEPTED
            career.transfer(38)
        with selected(game, clock, "first", role) as career:
            for scene in (11, 346):
                career.transfer(scene)
            career.walk(visit.turn_in_npc.area)
            career.commit(3482, False)
            career.walk(descent, require_step=True)
            clock.value += descent.seconds
            packets_through_heartbeat(career.client)
            career.walk(visit.turn_in_npc.area)
            career.commit(3482)
            career.accept(3484, False)
            bridge = combat.area_prerequisite
            (area,) = bridge.areas
            career.walk(area, pickup=True)
            career.request(MISSION_STATE_REQUEST, (1, bridge.area_mission_id), (2, 0), (3, missions.COMPLETED))
            career.accept(3484, False)
            career.request(MISSION_STATE_REQUEST, (1, bridge.area_mission_id), (2, 0), (3, missions.ACCEPTED))
            clock.value += area.seconds
            career.request(MISSION_STATE_REQUEST, (1, bridge.area_mission_id), (2, 0), (3, missions.COMPLETED))
            enter(career, combat)
            assert pulse(career, deadline(career, 3484))[0][1] == 1
            assert career.stage(3484) == missions.TURNED_IN
            assert career.stage(3485) == missions.ACCEPTED
        reconnect_failed_trial(game, clock, "first", role, 430, 346)
        with selected(game, clock, "first", role) as career:
            career.acknowledge(career.request(MISSION_SPECIAL_OPERATE, (1, 3485)), 430)
            assert pulse(career, deadline(career, 3485))[0][1] == 1
            final = game.missions[3486]
            (target,) = opponents(career, final)
            assert target.data_id == 6683
            packets = defeat(career, target)
            career.acknowledge(packets, 346)
            before = career.holdings()
            for key in (3482, 3484, 3485, 3486):
                assert career.stage(key) == missions.TURNED_IN
                career.commit(key, False)
            assert career.holdings() == before


def event(career, quest, index):
    """Use one actual checked story station through its native state command."""
    step = quest.copy_scene.events[index]
    career.walk(step.interaction)
    replies = interact(career, quest.mission_id)
    if step.seconds:
        career.clock.value += step.seconds
        return packets_through_heartbeat(career.client)
    return replies


def story_report(career, quest, replies):
    """Confirm a scene return before addressing the named public reporter."""
    career.acknowledge(replies, 1333)
    career.walk((quest.turn_in_npc or quest.npc).area)
    career.commit(quest.mission_id)
    career.commit(quest.mission_id, False)


def test_native_yosef_checks_evidence_force_and_all_wraiths_in_order(tmp_path):
    """Keep completed evidence on reconnect while restarting unfinished channeling."""
    with local_profile(tmp_path) as (clock, game):
        role = role_at(game, "first", "YosefWitness", 4871, 11, 529)
        reveal, expose, force = (game.missions[key] for key in (4872, 4873, 4875))
        with selected(game, clock, "first", role) as career:
            career.transfer(1333)
            enter(career, reveal)
            event(career, reveal, 1)
            assert phase(career, 4872) == 0
            event(career, reveal, 0)
            assert phase(career, 4872) == 1
        with selected(game, clock, "first", role) as career:
            assert career.scene().class_id == 635
            assert phase(career, 4872) == 1
            event(career, reveal, 1)
            story_report(career, reveal, event(career, reveal, 2))
            enter(career, expose)
            event(career, expose, 0)
            event(career, expose, 1)
            story_report(career, expose, event(career, expose, 2))
            for key in (4874, 4881):
                quest = game.missions[key]
                if key == 4874:
                    enter(career, quest)
                else:
                    career.walk(quest.npc.area)
                    career.acknowledge(career.request(MISSION_SPECIAL_OPERATE, (1, key)), 635)
                (enemy,) = opponents(career, quest)
                no_damage(career, enemy)
                event(career, quest, 0)
                story_report(career, quest, defeat(career, enemy))
            enter(career, force)
            event(career, force, 0)
            assert phase(career, 4875) == 1
            step = force.copy_scene.events[1]
            career.walk(step.interaction)
            interact(career, 4875)
            assert phase(career, 4875) == 1
        clock.value += 20
        with selected(game, clock, "first", role) as career:
            assert phase(career, 4875) == 1
            packets_through_heartbeat(career.client)
            assert phase(career, 4875) == 1
            story_report(career, force, event(career, force, 1))
            for key in (4876, 4877, 4878):
                quest = game.missions[key]
                if key != 4878:
                    enter(career, quest)
                else:
                    career.acknowledge(career.request(MISSION_SPECIAL_OPERATE, (1, key)), 635)
                event(career, quest, 0)
                roster = opponents(career, quest)
                assert len({actor.server_id for actor in roster}) == (8 if key == 4878 else 1)
                assert {actor.data_id for actor in roster} == ({8957} if key == 4878 else {8955})
                for actor in roster:
                    outcome = defeat(career, actor)
                if key == 4876:
                    story_report(career, quest, outcome)
                else:
                    career.acknowledge(outcome, 1333)
                    assert career.stage(key) == missions.TURNED_IN
                    career.commit(key, False)
