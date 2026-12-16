"""Exercise numeric Depot category preparation with the server's actual reader."""

import tempfile
import unittest
from pathlib import Path

from pwm.game.global_depot import depot_categories_from_tables
from prepare_global_depot import export_categories


class DepotExportTest(unittest.TestCase):
    def setUp(self):
        self.directory = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.groups = {1: {"m_LevelLimit": 1, "m_Name": "unused"}, 2: {"m_LevelLimit": 90}}
        self.items = {310: {"m_GroupId": 2}, 120: {"m_GroupId": 1}}

    def test_roundtrip_keeps_only_selected_storable_items_and_numeric_levels(self):
        export_categories(self.directory, self.groups, self.items)
        self.assertEqual(depot_categories_from_tables(self.directory, {120, 6000}), ({1: 1, 2: 90}, {120: 1}))
        self.assertEqual((self.directory / "StorageItemGroup_JD.txt").read_bytes(),
                         b"Id\tLevelLimit\n1\t1\n2\t90\n")
        self.assertEqual((self.directory / "StorageItem_JD.txt").read_bytes(),
                         b"Id\tGroupId\n120\t1\n310\t2\n")

    def test_existing_file_is_preserved_and_no_partial_pair_is_created(self):
        for name in ("StorageItem_JD.txt", "StorageItemGroup_JD.txt"):
            with self.subTest(name=name):
                directory = self.directory / name
                directory.mkdir()
                original = directory / name
                original.write_bytes(b"custom")
                with self.assertRaises(FileExistsError):
                    export_categories(directory, self.groups, self.items)
                self.assertEqual(list(directory.iterdir()), [original])
                self.assertEqual(original.read_bytes(), b"custom")

    def test_unknown_item_group_is_rejected_before_writing(self):
        with self.assertRaises(ValueError):
            export_categories(self.directory, self.groups, {5: {"m_GroupId": 3}})
        self.assertEqual(list(self.directory.iterdir()), [])
