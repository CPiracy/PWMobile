"""Exercise private hits, legacy cooldown gates, and rollback on a plain Session."""

from sqlite3 import IntegrityError
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from pwm.db import combat
from pwm.db.query import run_ddl
from pwm.game.global_combat import apply_attack, attack_is_ready, load_target_health


def test_private_impacts_and_group_cooldown_rollback_together():
    """Check that a rejected hit consumes neither health nor cooldown.

    The first attack leaves 60 health. Retrying at the same instant after
    rollback must deal both hits and leave 20 health.
    """
    scene = SimpleNamespace(class_id=16, instance=4)
    npc = SimpleNamespace(server_id=17)
    effect = SimpleNamespace(cooldown_ms=100, cooldown_id=5, cooldown_by_id=False, hits=2, damage=20)
    with Session(create_engine("sqlite://")) as database:
        for schema in [
            combat.COMBAT_TARGET_SCHEMA,
            combat.COMBAT_COOLDOWN_SCHEMA,
            combat.GROUPED_COMBAT_COOLDOWN_SCHEMA,
        ]:
            run_ddl(database, schema)
        assert len(apply_attack(database, 5, scene, [(npc, 100)], effect, 0)) == 2
        effect.cooldown_by_id = True
        assert not attack_is_ready(database, 5, effect, 99)
        assert not apply_attack(database, 5, scene, [(npc, 60)], effect, 99)
        assert attack_is_ready(database, 5, effect, 100)
        database.commit()
        run_ddl(
            database, "CREATE TRIGGER reject_hit BEFORE UPDATE ON global_combat_targets BEGIN SELECT RAISE(IGNORE); END"
        )
        with pytest.raises(IntegrityError, match="combat impacts"):
            apply_attack(database, 5, scene, [(npc, 60)], effect, 100)
        database.rollback()
        assert attack_is_ready(database, 5, effect, 100)
        assert load_target_health(database, 5, scene) == {17: 60}
        run_ddl(database, "DROP TRIGGER reject_hit")
        assert len(apply_attack(database, 5, scene, [(npc, 60)], effect, 100)) == 2
        assert not apply_attack(database, 5, scene, [(npc, 20)], effect, 101)
        assert load_target_health(database, 5, scene) == {17: 20}
