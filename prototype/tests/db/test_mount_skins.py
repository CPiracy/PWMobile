"""Exercise permanent and timed wardrobe ownership through SQLAlchemy."""

from sqlalchemy.orm import Session

from pwm.db.accounts import Accounts
from pwm.db.query import run_ddl
from pwm.game import global_mount_skins as skins


def test_legacy_mount_and_timed_selection(tmp_path):
    """Preserve old appearances while allowing only expired ownership to be replaced."""
    engine = Accounts(tmp_path / "mounts.db").engine
    permanent = skins.MountSkin(33, 1, 2, 4)
    timed = skins.MountSkin(44, 1, 3, 5, auto_mount_id=88, expires_at=100)
    with Session(engine) as db, db.begin():
        run_ddl(
            db,
            """CREATE TABLE global_mount_skins (
            character_id INTEGER NOT NULL, fashion_id INTEGER NOT NULL, color_index INTEGER NOT NULL,
            color_id INTEGER NOT NULL, color_count INTEGER NOT NULL, PRIMARY KEY (character_id, fashion_id))""",
        )
        run_ddl(db, "INSERT INTO global_mount_skins VALUES (1,33,1,2,4)")
        skins.create_mount_skin_schema(db)
        assert skins.load_mount_skins(db, 1) == [permanent]
        assert skins.collect_mount_skin(db, 1, timed, now=99)
        assert not skins.collect_mount_skin(db, 1, timed, now=99)
        assert skins.update_mount_riding(db, 1, 88, True, now=99).riding
    with Session(engine) as db, db.begin():
        skins.create_mount_skin_schema(db)
        assert skins.load_mount_skins(db, 1, now=100) == [permanent]
        assert skins.update_mount_riding(db, 1, 88, False, now=100) is None
        renewed = skins.MountSkin(44, 1, 3, 5, auto_mount_id=88, expires_at=200)
        assert skins.collect_mount_skin(db, 1, renewed, now=100)
        assert skins.load_mount_skins(db, 1, now=100) == [permanent, renewed]
        assert skins.mark_owned_mount(db, 1, 77, {33: 77, 44: 88}, now=100).fashion_id == 33
        assert [skin.auto_mount_id for skin in skins.load_mount_skins(db, 1, now=100)] == [77, 0]
