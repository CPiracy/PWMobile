"""Exercise quest-bound companions with a plain SQLAlchemy session."""

from sqlalchemy.orm import Session

from pwm.db import missions
from pwm.db.accounts import Accounts
from pwm.db.query import run_ddl
from pwm.game import global_eidolons as pets
from pwm.protocol.catalog import command_type


def test_companion_identity_survives_restart(tmp_path):
    """Match both the unsigned GUID and the quest before restoring the selected companion."""
    engine = Accounts(tmp_path / "companions.db").engine
    guid = 2**64 - 2
    roster = {guid: pets.Companion(pets.MOON_DEITY)}
    quests = {guid: 7501}
    request = command_type(pets.SELECT)(f1=guid).SerializeToString()
    with Session(engine) as db, db.begin():
        run_ddl(db, "CREATE TABLE global_roles (character_id INTEGER PRIMARY KEY)")
        run_ddl(db, "INSERT INTO global_roles VALUES(1),(2)")
        for ddl in (missions.MISSION_SCHEMA, pets.SCHEMA, pets.SKILL_SCHEMA):
            run_ddl(db, ddl)
        assert pets.selection(db, 1, quests, request) is None
        missions.accept(db, 1, 7501, missions.TURNED_IN, None)
        assert pets.selection(db, 1, quests, request)
    with Session(engine) as db, db.begin():
        assert pets.active_guid(db, 1, quests) == guid
        assert pets.active_guid(db, 2, quests) is None
        assert pets.active_guid(db, 1, {guid: 7502}) is None
        packet = command_type(pets.SYNC_PACK).FromString(pets.pack(db, 1, quests, roster))
        assert packet.f3[0].f1 == guid
