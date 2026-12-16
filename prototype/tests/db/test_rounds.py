"""Exercise participant admission and departure within one SQLAlchemy session."""

import pytest
from sqlalchemy.orm import Session

from pwm.api.local_world import LocalWorldServer
from pwm.db.accounts import Character
from pwm.game import local_round as rounds
from pwm.game.local_rules import RuleError


def test_team_departure_rolls_back_with_the_ball(tmp_path):
    """Restore membership, possession and cooldown after a failed exit."""
    with LocalWorldServer(tmp_path / "round.db", port=0, allow_registration=True) as world:
        with Session(world.account_store.engine) as database:
            database.connection().exec_driver_sql("BEGIN IMMEDIATE")
            for key in range(1, 7):
                database.add(Character(id=key, name=f"Player{key}", name_key=f"player{key}", account_id=f"player{key}"))
            database.flush()
            key = rounds.start_team_round(database, (1, 2, 3), (4, 5, 6), 100)
            database.commit()

            database.connection().exec_driver_sql("BEGIN IMMEDIATE")
            row = rounds.owned_round(database, 1, key)
            rounds.reserve_ball_cast(database, row, 1, "snatch_ball", 100, 5)
            rounds.depart_team_round(database, row, 1)
            assert rounds.active_ball_round(database, 1, 100) is None
            assert rounds.owned_round(database, 2, key)["ball_holder_id"] == 2
            database.rollback()

            database.connection().exec_driver_sql("BEGIN IMMEDIATE")
            row = rounds.owned_round(database, 1, key)
            assert row["ball_holder_id"] == 1
            rounds.reserve_ball_cast(database, row, 1, "snatch_ball", 101, 5)
            with pytest.raises(RuleError, match="round_ball_cooldown"):
                rounds.reserve_ball_cast(database, row, 1, "snatch_ball", 101, 5)
            assert rounds.active_ball_round(database, 1, 101) == key
            assert rounds.active_ball_round(database, 1, 100 + rounds.ROUND_SECONDS) is None
