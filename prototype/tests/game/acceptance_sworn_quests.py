"""Play the compiled sworn formation and expeditions over native TCP."""

from contextlib import ExitStack, contextmanager
from time import sleep
from unittest.mock import patch

from acceptance_guild_commissions import GuildCareer, participate
from acceptance_late_progression import CASE, Clock, fields
from acceptance_navigation import cache_route_searches
from acceptance_profile import load_profile, serve_profile
from test_growth_circle import replies
from test_sworn_expeditions import PLAYERS

from pwm.db import missions, roles, sworn_circles, sworn_expeditions
from pwm.game import global_brotherhood as native
from pwm.game import local_party
from pwm.game.global_game import LEAVE_COPY_SCENE
from pwm.game.global_missions import MISSION_SPECIAL_OPERATE
from pwm.protocol.global_wire import LOGIN_RESULT

PARENTS = {5103: 5102, 5107: 5106, 5109: 5108, 5110: 5109, 5111: 5110}


@contextmanager
def selected(game, clock, account, role):
    """Select and acknowledge a real role connection for the test account."""
    with CASE.connect(game, CASE.ticket(game.world, PLAYERS[account])[1]) as client:
        CASE.take(client, LOGIN_RESULT)
        career = GuildCareer(game, client, clock, role, account)
        career.acknowledge(career.request(11271, (1, role)), career.role()["scene_class"])
        yield career


def await_room(game, careers, scene):
    """Wait for all acknowledged players to be visible to the party service."""
    for _ in range(100):
        peers = game.team_peers()
        if all(career.role_id in peers and peers[career.role_id][1].room[0] == scene for career in careers):
            return
        sleep(0.01)
    raise AssertionError(f"Sworn roster did not acknowledge room {scene}")


def stage(game, careers, mission_id, contact):
    """Stage old saves just before the prerequisite and near the mounted contact."""
    source = game.scenes[contact.scene_class]
    with game.world.transaction(write=True) as db:
        for account, role in careers.items():
            earlier = roles.owned_role(db, account, role)
            roles.save_role_progression(db, dict(earlier, level=80))
            assert roles.update_role_position(db, account, role, contact.area.position, source, source.ground_profile)
            if missions.mission_stage(db, role, mission_id) != missions.TURNED_IN:
                assert missions.accept(db, role, mission_id, missions.TURNED_IN, None)


def form(game, careers):
    """Create the three-member circle by unanimous native confirmation."""
    lead, *peers = careers
    for career in careers:
        career.accept(5101)
        career.commit(5101, False)
    result = fields(replies(lead.client, native.TRY_CREATE), native.TRY_RESULT)
    assert result in ([{}], [{1: 0}])
    assert fields(replies(lead.client, native.CREATE, f1="Ancient Oath", f2=False), native.INVITE)
    for career in peers:
        replies(career.client, native.CONFIRM, f1=True, f2=lead.role_id, f3=lead.role()["name"])
    with game.world.transaction() as db:
        circle = sworn_circles.membership(db, lead.role_id)
        assert {member["id"] for member in sworn_circles.members(db, circle["id"])} == {
            career.role_id for career in careers
        }
    for career in careers:
        assert career.stage(5101) == missions.COMPLETED
        career.commit(5101)
        career.commit(5101, False)


def run_rounds(game, careers, quest, contact):
    """Fight all requested rounds with three verified participants and one payout each."""
    lead, aide, finisher = careers
    rule, key = quest.sworn_expedition, quest.mission_id
    for career in careers:
        career.walk(quest.npc.area)
        career.accept(key)
        career.commit(key, False)
        if quest.npc.scene_class != rule.entry_scene:
            career.transfer(rule.entry_scene)
        career.walk(contact.area)
    instances = set()
    for index in range(rule.rounds):
        await_room(game, careers, rule.entry_scene)
        for career in careers:
            career.acknowledge(career.request(MISSION_SPECIAL_OPERATE, (1, key)), rule.scene_class)
        instance = lead.scene().instance
        assert instance not in instances and all(career.scene().instance == instance for career in careers)
        instances.add(instance)
        await_room(game, careers, rule.scene_class)
        first_target, *_ = rule.targets
        for career in (lead, aide):
            participate(career, first_target)
        for target in rule.targets:
            finisher.victory(*finisher.shared_target(target))
        with game.world.transaction() as db:
            assert sworn_expeditions.expedition(db, instance)["result"] == "cleared"
            for career in careers:
                assert sworn_expeditions.member(db, instance, career.role_id)["qualified"]
                if index + 1 < rule.rounds:
                    assert missions.active_objective_count(db, career.role_id, key) == index + 1
        for career in careers:
            career.acknowledge(career.request(LEAVE_COPY_SCENE), rule.entry_scene)
    for career in careers:
        assert career.stage(key) == missions.COMPLETED
        if quest.turn_in_npc.scene_class != rule.entry_scene:
            career.transfer(quest.turn_in_npc.scene_class)
        career.walk(quest.turn_in_npc.area)
        before = career.holdings()
        career.commit(key)
        career.commit(key, False)
        assert tuple(a - b for a, b in zip(career.holdings(), before, strict=True)) == (
            quest.experience,
            quest.silver,
            quest.skill_soul,
        )
    print(f"expedition={key} scene={rule.scene_class} rounds={len(instances)}", flush=True)


def test_native_sworn_formation_and_all_mounted_routes(tmp_path):
    """Verify all six quest IDs and seventeen real shared room victories."""
    profile = load_profile()
    clock = Clock(230000)
    with (
        cache_route_searches(),
        patch("pwm.game.global_game.time_ns", side_effect=lambda: int(clock.value * 1_000_000_000)),
        serve_profile(profile, tmp_path / "sworn-2708.sqlite3", PLAYERS, clock=clock) as (_, game),
    ):
        players = {
            account: game.create_role(account, f"AncientOath{index}", {2: 0, 3: 4, 4: 17, 5: 23, 6: 31}, [42, 131])[
                "id"
            ]
            for index, account in enumerate(PLAYERS, 1)
        }
        chief, *members = players.values()
        with game.world.transaction(write=True) as db:
            party = local_party.create(db, chief)
            for member in members:
                local_party.join(db, member, party)
        stage(game, players, 5100, game.missions[5101].npc)
        with ExitStack() as stack:
            careers = [stack.enter_context(selected(game, clock, account, role)) for account, role in players.items()]
            await_room(game, careers, 6)
            form(game, careers)
        for key, parent in PARENTS.items():
            quest = game.missions[key]
            contact = game.sworn_expeditions.contacts[key]
            stage(game, players, parent, quest.npc)
            with ExitStack() as stack:
                careers = [
                    stack.enter_context(selected(game, clock, account, role)) for account, role in players.items()
                ]
                run_rounds(game, careers, quest, contact)
