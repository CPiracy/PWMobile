"""Exercise mount spirit deployment using a plain SQLAlchemy session."""

from sqlalchemy.orm import Session

from pwm.db import missions
from pwm.db.accounts import Accounts
from pwm.db.query import run_ddl
from pwm.game import global_mount_spirit as fairy
from pwm.protocol.catalog import command_type


def test_recall_preserves_passive(tmp_path):
    """Keep deployment quest-specific and preserve the passive after recall."""
    engine = Accounts(tmp_path / "mount_spirit.db").engine
    deploy = command_type(fairy.SET_BATTLE)(f1=fairy.GUID).SerializeToString()
    recall = command_type(fairy.SET_BATTLE)(f1=fairy.NO_SPIRIT).SerializeToString()
    with Session(engine) as db, db.begin():
        run_ddl(db, "CREATE TABLE global_roles (character_id INTEGER PRIMARY KEY)")
        run_ddl(db, "INSERT INTO global_roles VALUES(1),(2)")
        for ddl in (missions.MISSION_SCHEMA, fairy.SCHEMA, fairy.SKILL_SCHEMA):
            run_ddl(db, ddl)
        assert not fairy.packets(db, 1, 7501, fairy.SET_BATTLE, deploy)
        missions.accept(db, 1, 7501, missions.TURNED_IN, None)
        run_ddl(db, "INSERT INTO global_mount_spirit_skills VALUES(1,7501,1)")
        assert fairy.packets(db, 1, 7501, fairy.SET_BATTLE, deploy)
    with Session(engine) as db, db.begin():
        assert fairy.is_deployed(db, 1, 7501)
        assert not fairy.is_deployed(db, 2, 7501)
        assert not fairy.is_deployed(db, 1, 7502)
        assert fairy.packets(db, 1, 7501, fairy.SET_BATTLE, recall)
        assert not fairy.is_deployed(db, 1, 7501)
        assert fairy.passive_skill(db, 1, 7501) == fairy.DEXTERITY
        assert fairy.passive_skill(db, 1, 7502) is None
