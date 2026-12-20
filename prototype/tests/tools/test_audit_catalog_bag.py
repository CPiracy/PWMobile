"""Verify the offline Bag audit with real storage and slot updates."""

import sqlite3
from contextlib import closing
from io import StringIO

import audit_catalog_bag
import pytest
from audit_catalog_bag import audit_catalog

from pwm.game.global_inventory import UPDATE_ITEM, item_message
from pwm.protocol.catalog import command_type


def test_catalog_bag_probes_independent_grants_and_reports_profile_membership():
    """Keep distinct technical limits and include entries with any name."""
    catalog = StringIO(
        "Id\tName\tMaxStackSize\n"
        "INT\tSTRING\tINT16\n"
        "100\t(Abandoned)\t1\n"
        "200\t\t9999\n"
        "300\tItem\t0\n"
        "2147483648\tItem\t1\n"
    )
    with closing(sqlite3.connect(":memory:")) as database:
        result = list(audit_catalog(catalog, database, {"200": {}}))
        assert database.execute("SELECT item_id FROM global_bag").fetchall() == []
    assert [(row["item_id"], row["status"], row["profile_selects_id"]) for row in result] == [
        (100, "stored", False),
        (200, "stored", True),
        (300, "invalid_max_stack", False),
        (2147483648, "invalid_item_id", False),
    ]


def test_catalog_bag_rejects_duplicate_id():
    """Detect duplicate catalog IDs independently of their row status."""
    catalog = StringIO("Id\tMaxStackSize\n42\t1\n33\t1\n42\t0\n")
    with (
        closing(sqlite3.connect(":memory:")) as database,
        pytest.raises(ValueError, match="Duplicate CommonItem ID 42"),
    ):
        list(audit_catalog(catalog, database))


@pytest.mark.parametrize("change", ["absent_zero", "extra_item_field", "wrong_quantity"])
def test_grant_rejects_inconsistent_slot_message(monkeypatch, change):
    """Distinguish omitted defaults and extra nested data from an exact update."""

    def inconsistent(slot, stack):
        update = command_type(UPDATE_ITEM).FromString(item_message(slot, stack))
        if change == "absent_zero":
            update.ClearField("f2")
        elif change == "extra_item_field":
            update.f3.f5 = 0
        else:
            update.f3.f4 += 1
        return update.SerializePartialToString()

    monkeypatch.setattr(audit_catalog_bag, "item_message", inconsistent)
    catalog = StringIO("Id\tMaxStackSize\n100\t1\n")
    with closing(sqlite3.connect(":memory:")) as database:
        with pytest.raises(RuntimeError, match="Unexpected Bag slot update"):
            list(audit_catalog(catalog, database))
        assert not database.execute("SELECT item_id FROM global_bag").fetchall()
