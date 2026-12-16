"""Exercise guild transitions with a regular SQLAlchemy transaction."""

from sqlalchemy.orm import Session

from pwm.api.local_world import LocalWorldServer
from pwm.db.accounts import Character
from pwm.game import local_guild as guild


def test_guild_changes_follow_the_callers_transaction(tmp_path):
    """Rollback restores invitations, stock and pending alliances together."""
    with LocalWorldServer(tmp_path / "guild.db", port=0, allow_registration=True) as world:
        with Session(world.account_store.engine) as database:
            database.connection().exec_driver_sql("BEGIN IMMEDIATE")
            for key, name in enumerate(("Aster", "Beryl", "Cedar"), 1):
                database.add(Character(id=key, name=name, name_key=name.lower(), account_id=name))
            database.flush()
            guild.create(database, 1, "Wolves")
            guild.create(database, 2, "Falcons")
            first = guild.membership(database, 1)
            second = guild.membership(database, 2)
            guild.invite(database, first, "Aster", 3)
            guild.change_relation(database, first["id"], "propose_pact", second["id"])
            pact = guild.snapshot(database, 2)["guild"]["pacts"][0]
            database.commit()

            database.connection().exec_driver_sql("BEGIN IMMEDIATE")
            guild.accept(database, 3, first["id"], clock=lambda: 17)
            guild.apply(database, 1, "Aster", {"action": "set_storage_officer", "target": 3, "assigned": True})
            guild.save_storage(database, first["id"], 7)
            assert guild.storage_view(database, 3, 10)["can_withdraw"]
            assert guild.membership(database, 3)["accepted_at"] == 17
            guild.change_relation(database, second["id"], "accept_pact", pact["id"])
            assert guild.single_active_alliance(database, first["id"]) == (second["id"], "Falcons")
            database.rollback()

            assert guild.snapshot(database, 3) == {
                "guild": None,
                "invitations": [{"id": first["id"], "name": "Wolves"}],
            }
            assert guild.storage_quantity(database, first["id"]) == 0
            assert guild.single_active_alliance(database, first["id"]) is None
            assert guild.snapshot(database, 2)["guild"]["pacts"] == [pact]
