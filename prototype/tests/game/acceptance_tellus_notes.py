"""Exercise an automatic letter, a public crossing, a vision and private combat."""

import tomllib
from pathlib import Path
from unittest.mock import patch

from acceptance_field_chapters import play_chapter_step
from acceptance_late_progression import ACCOUNTS, Clock, selected
from acceptance_letters import prepare_recipient
from acceptance_navigation import cache_route_searches
from acceptance_profile import load_profile, serve_profile
from protocol.fixture_fields import integer
from test_read_message_quest import state_updates

from pwm.db import missions

POLICY = Path(__file__).resolve().parents[2] / "config/acceptance/quest-tellus-notes.toml"


def test_follow_letter_to_tellus_and_reenter_the_vision(tmp_path):
    """Prove the crossing, single payouts and distinct enemy counts after reading the letter."""
    pack = tomllib.loads(POLICY.read_text(encoding="utf-8"))
    steps = [step["id"] for step in pack["assignments"]]
    assert steps == [4737, 4702, 4703, 4704, 4706, 4707, 4708]
    profile, database = load_profile(), tmp_path / "notes.sqlite3"
    clock = Clock(1000)
    with (
        cache_route_searches(),
        patch("pwm.game.global_game.time_ns", side_effect=lambda: int(clock.value * 1_000_000_000)),
        serve_profile(profile, database, ACCOUNTS, clock=clock) as (_, game),
    ):
        assert 4705 not in game.missions
        left = game.missions[4704].copy_scene.defeat_targets
        right = game.missions[4708].copy_scene.defeat_targets
        assert len(left) == 1 and len(right) == 10 and set(left).isdisjoint(right)
        actor = prepare_recipient(game, "Scroll", 460, (4624,))
        with selected(game, clock, actor) as career:
            career.finish(4629)
            assert career.stage(4701) == missions.ACCEPTED
            career.commit(4701, False)
            state = integer(1, 4701) + integer(2, 0) + integer(3, missions.COMPLETED)
            assert state_updates(career.client, state, state) == [{1: 4701, 2: 0, 3: 2}]
            career.commit(4701)
            career.commit(4701, False)
            career.accept(4737, False)
            career.transfer(592)
            before = career.holdings()
            for previous, key in zip([4701, *steps[:-1]], steps, strict=True):
                assert tuple(game.missions[key].prerequisites) == (previous,)
                assert game.missions[key].access.min_level == 460
                play_chapter_step(career, key)
            paid = career.holdings()
            assert tuple(b - a for a, b in zip(before, paid, strict=True)) == tuple(
                sum(getattr(game.missions[k], field) for k in steps) for field in ("experience", "silver", "skill_soul")
            )
    with serve_profile(profile, database, ACCOUNTS, clock=clock) as (_, game), selected(game, clock, actor) as career:
        assert career.scene().class_id == 592
        assert all(career.stage(k) == missions.TURNED_IN for k in (4629, 4701, *steps))
        career.accept(4708, False)
        career.commit(4708, False)
        assert career.holdings() == paid
