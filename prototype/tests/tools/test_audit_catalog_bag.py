"""Verify the offline Bag audit with real storage and slot updates."""

import sqlite3
from contextlib import closing
from io import StringIO

import pytest
from audit_catalog_bag import audit_catalog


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
