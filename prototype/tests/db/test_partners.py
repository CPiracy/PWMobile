"""Exercise proposals, guest reservations and cancellation in one mapped transaction."""

from sqlalchemy.orm import Session

from pwm.api.local_world import LocalWorldServer
from pwm.db.accounts import Character
from pwm.game import local_partners as partners


def test_reservation_and_partnership_share_the_same_transaction(tmp_path):
    """Cancel, replay and roll back an appointment without losing the accepted partnership."""
    with LocalWorldServer(tmp_path / "partners.db", port=0, allow_registration=True) as world:
        with Session(world.account_store.engine) as database:
            database.connection().exec_driver_sql("BEGIN IMMEDIATE")
            for key, name in enumerate(("Aster", "Beryl", "Cedar"), 1):
                database.add(Character(id=key, name=name, name_key=name.lower(), account_id=name))
            database.flush()
            partners.propose(database, 1, "Aster", 2, 100, 30)
            invitation = partners.snapshot(database, 2, 110)["incoming"][0]
            partners.apply(database, 2, "Beryl", {"action": "accept", "target": invitation["id"]}, 115, 30)
            database.commit()

            database.connection().exec_driver_sql("BEGIN IMMEDIATE")
            slot = {"starts_at": 200, "ends_at": 230}
            request = {"action": "reserve", "guest_id": 3, "request_id": "first"}
            ticket = partners.appointment(database, 1, 150, slot, request)
            assert partners.active_ceremony(database, 3, 199) is None
            assert partners.active_ceremony(database, 3, 200)["recipient_name"] == "Beryl"
            assert partners.active_ceremony(database, 3, 230) is None
            cancel = {"action": "cancel", "reservation_id": ticket["reservation_id"]}
            partners.appointment(database, 2, 205, slot, cancel)
            assert partners.appointment(database, 1, 206, slot, request) == ticket
            assert partners.active_ceremony(database, 3, 206) is None
            database.rollback()
            assert partners.snapshot(database, 2, 240)["partner"]["role"]["id"] == 1
            assert partners.appointment(database, 1, 151, slot)["reservation_id"] is None
            partners.appointment(database, 1, 152, slot, request)
            assert partners.active_ceremony(database, 3, 200)["proposer_name"] == "Aster"
