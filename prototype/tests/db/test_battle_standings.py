"""Exercise battle aggregation on a standard Session without the SQLite adapter."""

from sqlite3 import IntegrityError
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from pwm.db import standings as store
from pwm.db.query import run_ddl
from pwm.game import global_battle_standings as standings


def test_replay_rank_and_rollback():
    engine = create_engine("sqlite://")
    scene = SimpleNamespace(class_id=147, instance=3)
    first, second = SimpleNamespace(id=1), SimpleNamespace(id=2)
    battle = SimpleNamespace(armies=(second, first), start_at=100)
    season = SimpleNamespace(starts_at=99, ends_at=200)
    with Session(engine) as database:
        assert standings.guilds_between(database, 99, 199) == {}
        run_ddl(database, standings.SCHEMA)
        run_ddl(database, standings.GUILD_SCHEMA)
        assert standings.record(database, scene, battle, first, guild_ids=(20, 10))
        assert not standings.record(database, scene, battle, first, guild_ids=(20, 10))
        with pytest.raises(IntegrityError, match="Conflicting"):
            standings.record(database, scene, battle, second, guild_ids=(20, 10))
        battle.start_at = 110
        assert standings.record(database, scene, battle, None, guild_ids=(20, 10))
        assert standings.leaders(database, scene_class=147)[0] == dict(army_id=1, rank=1, wins=1, losses=0, draws=1)
        assert standings.guilds_between(database, 100, 100)["147"][1] == dict(
            guild_id=20, rank=2, wins=0, losses=1, draws=0
        )
        matches = standings.guild_league_history(database, season, 199)[0]["matches"]
        assert [row["winner_guild"] for row in matches] == [None, 10]
        database.commit()
        run_ddl(
            database,
            "CREATE TRIGGER stop_assignment BEFORE INSERT ON global_battle_guilds BEGIN SELECT RAISE(IGNORE); END",
        )
        battle.start_at = 111
        with pytest.raises(IntegrityError, match="Missing guild assignment"):
            standings.record(database, scene, battle, first, guild_ids=(20, 10))
        database.rollback()
        assert store.saved_result(database, (147, 3, 111)) is None
