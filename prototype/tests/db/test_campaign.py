"""Check campaign progress, party admission and loot on the same connection."""

from sqlite3 import IntegrityError

import pytest
from sqlalchemy.orm import Session

from pwm.api.local_world import LocalWorldServer
from pwm.db import campaign, party_instances
from pwm.db.accounts import Character
from pwm.game import local_campaign, local_party


def test_campaign_and_instance_rollback(tmp_path):
    """Read pending state and remove all effects of a failed pickup."""
    with LocalWorldServer(tmp_path / "campaign.db", port=0, allow_registration=True) as world:
        with Session(world.account_store.engine) as database:
            database.connection().exec_driver_sql("BEGIN IMMEDIATE")
            database.add(Character(id=1, name="Aster", name_key="aster"))
            database.flush()
            team = local_party.create(database, 1)
            game = local_campaign.load(database, 1, 50)
            game.guided = True
            local_campaign.save(database, 1, game)
            assert local_campaign.load(database, 1, 50).guided
            assert party_instances.eligible(database, team, game.data["scene"]) == 1
            party_instances.create(database, "room", team, "cave", 90, "initial", "{}")
            party_instances.add_loot(database, "reward", "room", "crystal", 2, 4)
            database.commit()

            database.connection().exec_driver_sql("BEGIN IMMEDIATE")
            party_instances.remove_loot(database, "reward")
            campaign.save_receipt(database, 1, "attempt", "claim", "{}")
            with pytest.raises(IntegrityError, match="remove the party loot"):
                party_instances.remove_loot(database, "reward")
            database.rollback()
            assert campaign.receipt(database, 1, "attempt") is None
            assert party_instances.loot(database, "room").fetchone()["item"] == "crystal"
            assert party_instances.current(database, team, 89)["id"] == "room"
            assert party_instances.current(database, team, 90) is None
            assert party_instances.shared(database, "room", 1)["status"] == "timeout"


def test_reused_room_number_does_not_restore_an_old_admission(tmp_path):
    """Do not join a different party's new run through an obsolete saved position."""
    with LocalWorldServer(tmp_path / "campaign.db", port=0, allow_registration=True) as world:
        with Session(world.account_store.engine) as database:
            database.add(Character(id=1, name="Aster", name_key="aster"))
            database.flush()
            current_party = local_party.create(database, 1)
            party_instances.create(database, "0", current_party, "lab-annex", 90, "warden", "{}")
            game = local_campaign.load(database, 1, 50)
            game.guided = True
            game.data["position"] = [0, 4]
            game.apply("travel", "annex-gate", None)
            game.data["instance"].update(id="0", party_id=current_party + 1)
            local_campaign.save(database, 1, game)
            database.commit()

            returned = local_campaign.refresh(database, 1, 51, entering_world=True)
            assert returned.data["instance"] is None
            assert returned.data["scene"] == "lab-entry"
            assert returned.data["position"] == [0, 4]
            assert party_instances.active(database, "0", current_party, 51)
