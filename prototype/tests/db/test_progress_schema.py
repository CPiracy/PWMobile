"""Check legacy craft, exchange and refinement schemas with a plain session."""

from sqlalchemy import select
from sqlalchemy.orm import Session

from pwm.db import craft, exchange, refinement
from pwm.db.accounts import Accounts
from pwm.db.query import run_ddl, table_columns


def test_progress_upgrade_is_repeatable(tmp_path):
    """Preserve the original offer count and first refinement, including on restart."""
    engine = Accounts(tmp_path / "progress.db").engine
    with Session(engine) as db, db.begin():
        run_ddl(db, "CREATE TABLE global_roles (character_id INTEGER PRIMARY KEY)")
        run_ddl(db, "INSERT INTO global_roles VALUES(1)")
        run_ddl(db, "CREATE TABLE global_exchange_counts (character_id INTEGER, day INTEGER, purchased INTEGER)")
        run_ddl(db, "INSERT INTO global_exchange_counts VALUES(1,8,2)")
        run_ddl(db, "CREATE TABLE lab_item_refinements (guid INTEGER PRIMARY KEY)")
        run_ddl(db, "INSERT INTO lab_item_refinements VALUES (41)")
        craft.initialize_craft(db)
        run_ddl(db, "ALTER TABLE global_gather_depleted DROP COLUMN ready_at")
        run_ddl(db, "ALTER TABLE global_gather_depleted DROP COLUMN respawn_announced")
        run_ddl(db, "ALTER TABLE global_craft_ranks DROP COLUMN product_drug")
        run_ddl(db, "ALTER TABLE global_craft_ranks DROP COLUMN fishing")
        run_ddl(db, "ALTER TABLE global_craft_ranks DROP COLUMN lucky")
        run_ddl(db, "INSERT INTO global_craft_ranks VALUES(1,2,3,18)")
        run_ddl(db, "INSERT INTO global_gather_depleted VALUES(7,1,71,2)")
    for fishing in (None, 1):
        with Session(engine) as db, db.begin():
            exchange.initialize(db, 23)
            refinement.create_refinement_schema(db)
            craft.initialize_craft(db)
            assert exchange.purchased(db, 1, 8, 23) == 2
            assert exchange.purchased(db, 1, 8, 24) == 0
            assert db.scalar(select(refinement.Refinement.level).filter_by(guid=41)) == 1
            assert "ready_at" in table_columns(db, "global_gather_depleted")
            assert tuple(craft.load_ranks(db, 1)) == (2, 3, None, 18)
            assert tuple(craft.load_ranks(db, 1, with_fishing=True)) == (2, 3, None, 18, fishing)
            assert tuple(craft.load_ranks(db, 1, with_lucky=True)) == (2, 3, None, 18, fishing)
            if fishing is None:
                craft.save_ranks(db, 1, 2, 3, None, 18, fishing=1, lucky=1)
            node = craft.DepletedSource
            assert db.execute(select(node.ready_at, node.respawn_announced)).one() == (None, False)
