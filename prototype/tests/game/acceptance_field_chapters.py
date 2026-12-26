"""Play every assignment in the mounted field chapters through the local listener."""

import tomllib
from collections import defaultdict
from pathlib import Path
from unittest.mock import patch

from acceptance_late_progression import ACCOUNT, ACCOUNTS, Clock, selected
from acceptance_navigation import cache_route_searches
from acceptance_profile import load_profile, serve_profile
from sqlalchemy import text
from test_read_message_quest import packets_through_heartbeat

from pwm.db import missions
from pwm.game.global_game import LEAVE_COPY_SCENE
from pwm.game.global_missions import MISSION_SPECIAL_OPERATE

POLICY = Path(__file__).resolve().parents[2] / "config/acceptance/quest-field-chapters.toml"


def prepare_chapter(game, profession, keys, pack):
    """Provide an isolated level-nine visitor with only older report receipts.

    Args:
        game: Mounted game listener.
        profession: Playable profession starting in this chapter's city.
        keys: Ordered mission IDs from the current city.
        pack: All IDs under test, including the other cities.

    Returns:
        The new character's ID.
    """
    sex = next(i for i in (0, 1) if game.creation_models is None or (profession, i) in game.creation_models)
    role = game.create_role(ACCOUNT, f"Trail{profession}", {2: sex, 3: profession, 4: 17, 5: 23, 6: 31}, [42, 131])
    parents = set()
    for key in keys:
        choices = game.missions[key].prerequisites
        if not any(prev in keys for prev in choices):
            assert choices and not set(choices).intersection(pack)
            parents.add(choices[0])
    with game.world.transaction(write=True) as db:
        db.execute(text("UPDATE global_role_stats SET level = 9 WHERE character_id = :role"), {"role": role["id"]})
        for parent in sorted(parents):
            assert missions.accept(db, role["id"], parent, missions.TURNED_IN, None)
    return role["id"]


def play_chapter_step(career, key):
    """Exercise real objective events, a single payout and a duplicate request.

    Args:
        career: Logged-in TCP session with a controlled world clock.
        key: Next mission to offer.
    """
    quest = career.game.missions[key]
    if not (quest.arrival_scene or quest.observe_sequence):
        career.finish(key)
        return
    before = career.holdings()
    career.walk(quest.npc.area)
    career.accept(key)
    career.commit(key, False)
    if quest.arrival_scene:
        career.acknowledge(career.request(MISSION_SPECIAL_OPERATE, (1, key)), quest.arrival_scene)
        assert career.holdings() == before
        career.acknowledge(career.request(LEAVE_COPY_SCENE), quest.scene_class)
    else:
        for index, stop in enumerate(quest.observe_sequence):
            career.walk(stop)
            career.clock.value += stop.seconds
            packets_through_heartbeat(career.client)
            packets_through_heartbeat(career.client)
            if index + 1 < len(quest.observe_sequence):
                assert career.stage(key) == missions.ACCEPTED
        assert career.stage(key) == missions.COMPLETED
        career.walk(quest.turn_in_npc.area)
        career.commit(key)
    career.commit(key, False)
    assert career.stage(key) == missions.TURNED_IN
    actual = tuple(after - previous for previous, after in zip(before, career.holdings(), strict=True))
    assert actual == (quest.experience, quest.silver, quest.skill_soul), (key, actual)


def test_all_mounted_field_chapters(tmp_path):
    """Keep campaign order, committed rewards and completed steps across a restart."""
    pack = tomllib.loads(POLICY.read_text(encoding="utf-8"))
    ids = {row["id"] for row in pack["assignments"]}
    assert len(ids) == len(pack["assignments"]) == pack["mission_count"]
    profile = load_profile()
    database = tmp_path / "field.sqlite3"
    clock = Clock(1000)
    chapters, saved = defaultdict(list), {}
    with (
        cache_route_searches(),
        patch("pwm.game.global_game.time_ns", side_effect=lambda: int(clock.value * 1_000_000_000)),
        serve_profile(profile, database, ACCOUNTS, clock=clock) as (_, game),
    ):
        for key, quest in game.missions.items():
            if key in ids:
                chapters[quest.scene_class].append(key)
        assert sum(map(len, chapters.values())) == len(ids)
        for city, keys in chapters.items():
            profession = game.scenes[city].start_professions[0]
            role_id = prepare_chapter(game, profession, keys, ids)
            with selected(game, clock, role_id) as career:
                assert career.scene().class_id == city
                for key in keys:
                    play_chapter_step(career, key)
                saved[city] = role_id, career.holdings()
    with serve_profile(profile, database, ACCOUNTS, clock=clock) as (_, game):
        for city, (role_id, holdings) in saved.items():
            with selected(game, clock, role_id) as career:
                keys = chapters[city]
                assert all(career.stage(key) == missions.TURNED_IN for key in keys)
                career.accept(keys[-1], False)
                career.commit(keys[-1], False)
                assert career.holdings() == holdings
