"""Check daily milestones and separate claim bits with a regular SQLAlchemy session."""

from sqlalchemy.orm import Session

from pwm.db.accounts import Accounts
from pwm.db.query import run_ddl
from pwm.game import global_activeness as daily
from pwm.game.global_inventory import BAG_SCHEMA, BagItem, BagProfile, load_bag


def test_independent_milestones(tmp_path):
    """Retain the original and additional flags only for the day of the victory."""
    engine = Accounts(tmp_path / "activity.db").engine
    bag = BagProfile(1, {12: BagItem(5, True)})
    role = {"id": 1, "level": 10}
    rule = daily.ActivityRule(1, 5, 1, mission_id=7)
    first, second = daily.Milestone(2, 1, 5, 12, 1), daily.Milestone(7, 3, 5, 12, 2)
    activity = daily.Activeness(None, 10, rule, first, (second,))
    with Session(engine) as db, db.begin():
        run_ddl(db, "CREATE TABLE global_roles (character_id INTEGER PRIMARY KEY)")
        run_ddl(db, "INSERT INTO global_roles VALUES(1)")
        for ddl in (BAG_SCHEMA, daily.ACTIVENESS_SCHEMA, daily.ADDITIONAL_ACTIVENESS_CLAIMS_SCHEMA):
            run_ddl(db, ddl)
        assert activity.award_copy_completion(db, role, 3, 7)
        assert not activity.award_copy_completion(db, role, 3, 7)
        assert activity.claim(db, role, 3, bag, second)
        assert activity.progress(db, 1, 3) == (1, 8)
        assert activity.claim(db, role, 3, bag, first)
    with Session(engine) as db, db.begin():
        assert activity.progress(db, 1, 3) == (1, 10)
        assert not activity.claim(db, role, 3, bag, second)
        assert activity.progress(db, 1, 4) == (0, 0)
        assert load_bag(db, 1)[0].quantity == 3
