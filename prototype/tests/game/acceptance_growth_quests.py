"""Exercise the mounted growth lessons through the Global TCP dispatcher."""

from collections import Counter
from unittest.mock import patch

from acceptance_exorcism import inventory, receipts, timed_action
from acceptance_guild_commissions import ACCOUNTS, selected
from acceptance_late_progression import Clock, fields
from acceptance_navigation import cache_route_searches
from acceptance_profile import load_profile, serve_profile

from pwm.db import books, combat, costumes, guild, missions
from pwm.db.roles import owned_role, save_role_progression
from pwm.game import global_eidolons, global_sacred_books
from pwm.game.global_game import MANUAL_LEVEL_UP
from pwm.game.global_guild_commissions import ENTER_BASE
from pwm.game.global_inventory import USE_ITEM, load_bag
from pwm.game.global_missions import MISSION_SPECIAL_OPERATE, MISSION_STATE_REQUEST

CITY, TOWER, GUILD_BASE = 6, 4, 1000


def role_at(game, name, scene_id, level, *, previous=(), experience=0):
    """Restore a progressed role on the map's public arrival with paid predecessors."""
    scene = game.scenes[scene_id]
    role = game.create_role("first", name, {2: 0, 3: 4, 4: 17, 5: 23, 6: 31}, [42, 131])["id"]
    game.save_position("first", role, tuple(scene.spawn), scene=scene)
    with game.world.transaction(write=True) as db:
        save_role_progression(db, dict(owned_role(db, "first", role), level=level, experience=experience))
        for key in previous:
            assert missions.accept(db, role, key, missions.TURNED_IN, None)
    return role


def pay(career, key):
    """Require completion, one native turn-in and no duplicate payment."""
    assert career.stage(key) == missions.COMPLETED
    career.commit(key)
    career.commit(key, False)
    assert career.stage(key) == missions.TURNED_IN


def use(career, item):
    """Consume the exact owned item GUID through the game connection."""
    with career.game.world.transaction() as db:
        (guid,) = [row.guid for row in load_bag(db, career.role_id).values() if row.item_id == item]
    return career.request(USE_ITEM, (1, 0), (2, guid), (3, 1))


def attend_starter_lessons(career):
    """Pay the companion and mastery lessons using their real Bag operations."""
    game = career.game
    career.walk(game.missions[522].npc.area)
    career.accept(522)
    pay(career, 522)
    career.accept(510)
    career.request(global_eidolons.SELECT, (1, 51011303))
    assert career.stage(510) == missions.ACCEPTED
    assert inventory(career)[11303] == 1
    assert any(opcode == global_eidolons.SYNC_PACK for opcode, _ in use(career, 11303))
    assert inventory(career)[11303] == 0
    assert career.stage(510) == missions.ACCEPTED
    career.request(global_eidolons.SELECT, (1, 51011303))
    pay(career, 510)

    career.walk(game.missions[7731].npc.area)
    career.accept(7731)
    pay(career, 7731)
    career.accept(7733)
    career.request(global_sacred_books.SET_BOARD_SLOT, (1, 0), (2, 8), (3, 0), (4, 1))
    assert career.stage(7733) == missions.ACCEPTED
    assert any(
        opcode == global_sacred_books.BOOK_MASTER_INFO
        for opcode, _ in career.request(global_sacred_books.ACTIVATE_BOOK, (1, 8))
    )
    assert inventory(career)[8007] == 1
    pay(career, 7733)
    assert career.stage(7732) == missions.ACCEPTED
    career.request(global_sacred_books.SET_BOARD_SLOT, (1, 0), (2, 8), (3, 0), (4, 1))
    pay(career, 7732)
    with game.world.transaction() as db:
        assert books.rank(db, career.role_id, 8) == 1
        assert books.first_slot(db, career.role_id) == 8
    print("G4 starter 522,510 and 7731,7733,7732", flush=True)


def play_training(career):
    """Train each available class to three native thresholds without buying prior ranks again."""
    game = career.game
    career.finish(1995)
    with game.world.transaction(write=True) as db:
        rules = game.class_training[career.role()["profession"]]
        for prerequisite in {skill.prerequisite for skill in rules.values()} - {None, 1995}:
            stage = missions.mission_stage(db, career.role_id, prerequisite)
            if stage is None:
                assert missions.accept(db, career.role_id, prerequisite, missions.TURNED_IN, None)
            else:
                assert stage == missions.TURNED_IN
    for key, threshold in ((1991, 10), (1993, 25), (1994, 35)):
        career.accept(key)
        with game.world.transaction(write=True) as db:
            trained = combat.trained_class_skills(db, career.role_id)
            for skill in rules.values():
                if len(skill.ranks) >= threshold and trained.get(skill.class_id, 0) < threshold - 1:
                    combat.train_class_skill(db, career.role_id, skill.class_id, threshold - 1)
        career.commit(key, False)
        before = career.holdings()
        costs = Counter()
        for skill in rules.values():
            if len(skill.ranks) < threshold:
                continue
            assert fields(career.request(11967, (1, skill.class_id), (2, 0)), 10373)
            costs.update(silver=skill.ranks[threshold - 1].silver, spirit=skill.ranks[threshold - 1].spirit)
        after = career.holdings()
        assert (before[1] - after[1], before[2] - after[2]) == (costs["silver"], costs["spirit"])
        pay(career, key)
    career.finish(1992)
    print("G4 class training 1995,1991,1993,1994,1992", flush=True)


def test_mounted_growth_actions_over_tcp(tmp_path):
    """Play the starter, recovery, promotion and class skill lessons in the mounted world."""
    profile = load_profile()
    clock = Clock(125_000)
    with (
        cache_route_searches(),
        patch("pwm.game.global_game.time_ns", side_effect=lambda: int(clock.value * 1_000_000_000)),
        serve_profile(profile, tmp_path / "growth-tcp.sqlite3", ACCOUNTS, clock=clock) as (_, game),
    ):
        starter = role_at(game, "GrowthBasics", CITY, 55, previous=(1956,))
        with selected(game, clock, "first", starter) as career:
            attend_starter_lessons(career)
        promotion = role_at(game, "GrowthPromotion", CITY, 59)
        with selected(game, clock, "first", promotion) as career:
            career.accept(703)
            threshold = game.automatic_progression.rules[4][59][0]
            assert game.grant_experience("first", promotion, threshold)
            assert career.role()["level"] == 59
            view = fields(career.request(10381, (1, 1)), 10425)
            assert not view and career.role()["level"] == 59
            career.request(MANUAL_LEVEL_UP, (1, 0))
            assert career.role()["level"] == 60
            pay(career, 703)
        recovery = role_at(game, "RecoveryStudent", CITY, 120, previous=(811,))
        with selected(game, clock, "first", recovery) as career:
            lesson = game.missions[813]
            timed_action(career, 812, 0, 6)
            assert not receipts(career, 812)
            career.walk(lesson.pickup_prerequisite.targets[0].objects[0].area, pickup=True)
            timed_action(career, 812, 0, 6)
            assert receipts(career, 812) == {8120}
            assert inventory(career)[1126] == 1
            career.walk(lesson.npc.area)
            career.accept(813)
            use(career, 1126)
            assert inventory(career)[1126] == 1
            threshold = game.automatic_progression.rules[4][120][0]
            assert game.grant_experience("first", recovery, threshold)
            use(career, 1126)
            assert inventory(career)[1126] == 0
            assert career.role()["level"] == 121
            pay(career, 813)
            assert career.stage(814) == missions.ACCEPTED
        student = role_at(game, "ZephyrStudent", CITY, 99)
        with selected(game, clock, "first", student) as career:
            play_training(career)


def test_mounted_growth_rooms_combat_and_claim_over_tcp(tmp_path):
    """Visit the real makeover instance, earn Battle Will and claim a two-branch milestone."""
    profile = load_profile()
    clock = Clock(220_000)
    with (
        cache_route_searches(),
        patch("pwm.game.global_game.time_ns", side_effect=lambda: int(clock.value * 1_000_000_000)),
        serve_profile(profile, tmp_path / "growth-rooms.sqlite3", ACCOUNTS, clock=clock) as (_, game),
    ):
        artist = role_at(game, "MakeoverGuest", CITY, 100, previous=(3245,))
        lesson = game.missions[3246]
        with selected(game, clock, "first", artist) as career:
            career.walk(lesson.npc.area)
            career.accept(3246)
            assert not fields(career.request(MISSION_SPECIAL_OPERATE, (1, 3246)), 10954)
            career.walk(lesson.copy_scene.entry_area)
            career.acknowledge(career.request(MISSION_SPECIAL_OPERATE, (1, 3246)), 329)
            event = lesson.copy_scene.events[0]
            career.walk(event.interaction)
            result = career.request(MISSION_STATE_REQUEST, (1, 3246), (2, 0), (3, missions.COMPLETED))
            career.acknowledge(result, CITY)
            with game.world.transaction() as db:
                assert costumes.load_costumes(db, artist)[1:] == (4, True)
            pay(career, 3246)
        milestone = role_at(game, "RealmTraveler", TOWER, 185, previous=(3349,))
        with selected(game, clock, "first", milestone) as career:
            career.walk(game.missions[3377].npc.area)
            career.accept(3377, False)
            with game.world.transaction(write=True) as db:
                assert missions.accept(db, milestone, 3362, missions.TURNED_IN, None)
            career.accept(3377)
            expected = game.missions[3377].profession_items["4"]
            pay(career, 3377)
            assert inventory(career)[expected] == 1
        trainee = role_at(game, "WarmindStudent", CITY, 79, previous=(5124,))
        with game.world.transaction(write=True) as db:
            guild.enroll_leader(db, "Warmind Classic", trainee, "first", int(clock.value))
        with selected(game, clock, "first", trainee) as career:
            career.acknowledge(career.request(ENTER_BASE), GUILD_BASE)
            career.walk(game.missions[5123].npc.area)
            career.accept(5123)
            targets = {
                server_id: value
                for (scene, server_id), value in game.combat_targets.items()
                if scene == GUILD_BASE and value.requires_mission == 5123
            }
            assert len(targets) == 10
            for actor in career.scene().npcs:
                if actor.server_id in targets:
                    assert career.stage(5123) == missions.ACCEPTED
                    career.victory(actor, actor.server_id, targets[actor.server_id].hp)
            career.walk(game.missions[5123].npc.area)
            pay(career, 5123)
