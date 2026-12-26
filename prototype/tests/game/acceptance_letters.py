"""Play table-initiated letters and their local story chapters on a real listener."""

from unittest.mock import patch

from acceptance_late_progression import ACCOUNT, ACCOUNTS, Clock, selected
from acceptance_middle_reports import travel
from acceptance_navigation import cache_route_searches
from acceptance_profile import load_profile, serve_profile
from protocol.fixture_fields import integer
from sqlalchemy import text
from test_read_message_quest import state_updates

from pwm.db import missions, roles
from pwm.game.global_inventory import load_bag


def prepare_recipient(game, name, level, parents):
    """Provide an ordinary level and only the independent earlier receipts."""
    role = game.create_role(ACCOUNT, name, {2: 0, 3: 4, 4: 17, 5: 23, 6: 31}, [42, 131])["id"]
    scene = game.scenes[11]
    with game.world.transaction(write=True) as db:
        db.execute(
            text("UPDATE global_role_stats SET level = :level WHERE character_id = :role"),
            {"role": role, "level": level},
        )
        assert roles.update_role_position(db, ACCOUNT, role, scene.spawn, scene, scene.ground_profile)
        for key in parents:
            assert missions.accept(db, role, key, missions.TURNED_IN, None)
    return role


def gift_count(career):
    """Count the bound gift actually retained by the logged-in recipient."""
    with career.game.world.transaction() as db:
        return sum(item.quantity for item in load_bag(db, career.role_id).values() if item.item_id == 38199)


def play_letter(career, key, chapter):
    """Confirm explicit reading and the single payment before following the new route."""
    quest = career.game.missions[key]
    travel(career, quest.scene_class)
    assert career.stage(key) == missions.ACCEPTED, key
    career.accept(key, False)
    career.commit(key, False)
    before = career.holdings()
    state = integer(1, key) + integer(2, 0) + integer(3, missions.COMPLETED)
    assert state_updates(career.client, state, state) == [{1: key, 2: 0, 3: 2}]
    assert career.holdings() == before
    if quest.turn_in_npc:
        career.commit(key, False)
        career.walk(quest.turn_in_npc.area)
    career.commit(key)
    career.commit(key, False)
    assert career.stage(key) == missions.TURNED_IN
    assert tuple(new - old for new, old in zip(career.holdings(), before, strict=True)) == (
        quest.experience,
        quest.silver,
        quest.skill_soul,
    )
    follow = career.game.missions[chapter]
    assert key in follow.prerequisites
    assert all(career.stage(prev) is None for prev in follow.prerequisites if prev != key)
    travel(career, follow.scene_class)
    career.finish(chapter)


def test_mail_and_all_following_chapters(tmp_path):
    """Check level gates, admission, directions, finance and receipt survival."""
    profile = load_profile()
    database = tmp_path / "letters.sqlite3"
    clock = Clock(1000)
    chapters = {4481: 4482, 5701: 5702, 2431: 2432, 8191: 8031, 1909: 1910, 2160: 2161, 2645: 2646, 4940: 4941}
    with (
        cache_route_searches(),
        patch("pwm.game.global_game.time_ns", side_effect=lambda: int(clock.value * 1_000_000_000)),
        serve_profile(profile, database, ACCOUNTS, clock=clock) as (_, game),
    ):
        low = prepare_recipient(game, "Sender", 91, ())
        high = prepare_recipient(game, "Postman", 689, (2155, 2588, 4933))
        with selected(game, clock, low) as career:
            assert career.stage(4481) is None and career.stage(5701) is None
            career.accept(4481, False)
            assert gift_count(career) == 0
        with selected(game, clock, high) as career:
            assert game.missions[4481].silver == 200
            assert gift_count(career) == 0
            assert career.stage(2431) is None
            for key, chapter in chapters.items():
                play_letter(career, key, chapter)
            assert gift_count(career) == 1
            paid = career.holdings()
    with serve_profile(profile, database, ACCOUNTS, clock=clock) as (_, game), selected(game, clock, high) as career:
        for key, chapter in chapters.items():
            assert career.stage(key) == career.stage(chapter) == missions.TURNED_IN
            career.commit(key, False)
        assert gift_count(career) == 1
        assert career.holdings() == paid
