"""Classify acquisition leads without turning static references into paths."""

import io
import unittest

from catalog_source_hints import classify, read_catalog


class CatalogSourceHintsTest(unittest.TestCase):
    def test_keeps_every_item_and_distinguishes_direct_references_from_hints(self):
        """Keep blocked offers, ambiguous text and broken source links visible."""
        names = {11: "Moon Ore", 12: "Moon Ore", 13: "Ring", 14: "Herb", 15: "Badge", 16: "Token", 17: "Key"}
        items = {
            key: {"name": name, "class_id": 6, "subclass_id": 0, "source_id": {14: 80, 15: 99, 17: 81}.get(key, -1)}
            for key, name in names.items()
        }
        tables = {
            "MisBase": {
                1: {
                    "BonusID": "40",
                    "LimitID": "42",
                    "LogicType": "6",
                    "LogicID0": "7",
                    "LogicID1": "-1",
                    "LogicID2": "-1",
                    "Desc": "Ore objective",
                },
            },
            "MisLimit": {42: {"m_LowLevel": 9, "m_PreMisIDOr": [2, -1]}},
            "MisDictionary": {1: {"TraceText0": "Moon Ore", "TarNpcDataID0": "50", "ProgressText0": "0/2"}},
            "MisLootItem": {7: {"m_NpcDateID": 50}},
            "MisBonus": {
                40: {
                    "m_ItemID": [13],
                    "m_ItemNum": [1],
                    "m_ToolID": [-1],
                    "m_ToolNum": [-1],
                    "m_ProItemID": [16],
                    "m_ProNum": [2],
                },
                41: {"m_ItemID": [15], "m_ItemNum": [1]},
            },
            "StaticSystemshop": {
                5: {"m_IsOpen": 0, "m_Pid": [13, 99], "m_MoneyType": [1, 1], "m_Price": [12, 14], "m_Level": [2, 2]},
            },
            "ExchangeShop": {
                24: {
                    "ItemId": "11",
                    "TabIndex": "3",
                    "Cost": "4",
                    "ReqLevel": "9",
                    "SellStart": "*20260101000000",
                    "SellEnd": "*20260101235959",
                },
            },
            "TokenExchangeShop": {4: {"ItemId": "16", "ShopVersion": "2", "SellEnd": "-1"}},
            "TokenExchangeShopVersion": {
                5: {"ShopVersion": "2", "StartTime": "*20260201000000", "EndTime": "*20260201235959"},
                7: {"ShopVersion": "5", "StartTime": "*20260301000000", "EndTime": "*20260301235959"},
            },
            "ItemSource": {
                80: {"m_Source": [5, 800], "m_LimitSource": [-1]},
                81: {"m_Source": [810], "m_LimitSource": [-1]},
            },
            "ItemSourceLogic": {5: {"m_LogicId": 2}, 80: {"m_LogicId": 9}, 99: {"m_LogicId": 4}},
        }
        result = classify(items, tables)
        rows = {row["item_id"]: row for row in result["items"]}
        self.assertEqual(list(rows), list(names))
        self.assertEqual(
            [row["status"] for row in rows.values()],
            ["referenced", "hint_only", "referenced", "hint_only", "unresolved", "referenced", "unresolved"],
        )
        self.assertEqual(
            rows[12]["hints"],
            [
                {
                    "kind": "quest_objective",
                    "quest_id": 1,
                    "objective": 0,
                    "candidate_count": 2,
                    "npc_id": 50,
                    "count": 2,
                    "target": "match",
                    "match": "objective",
                }
            ],
        )
        self.assertEqual([ref["kind"] for ref in rows[13]["references"]], ["quest_reward", "static_shop"])
        self.assertEqual(rows[13]["references"][0]["conditions"], {"m_LowLevel": 9, "m_PreMisIDOr": [2]})
        self.assertEqual(rows[13]["references"][1]["open_flag"], 0)
        self.assertEqual(rows[16]["references"][0]["profession_index"], 0)
        self.assertEqual(
            rows[16]["references"][1]["versions"],
            [
                {"row_id": 5, "StartTime": "*20260201000000", "EndTime": "*20260201235959"},
            ],
        )
        self.assertEqual(rows[11]["references"][0]["SellEnd"], "*20260101235959")
        self.assertEqual(rows[14]["source_group"]["logic_ids"], [5])
        self.assertEqual(rows[14]["source_group"]["missing_logic_ids"], [800])
        self.assertEqual(rows[15]["source_group"]["state"], "missing_group")
        self.assertEqual(rows[17]["source_group"]["state"], "missing_logic")
        self.assertEqual(result["summary"]["outside_catalog"], {"static_shop": [99]})
        self.assertEqual(result["summary"]["counts"], {"referenced": 3, "hint_only": 2, "unresolved": 2})

    def test_catalog_keeps_zero_id_and_rejects_duplicates(self):
        """Keep numeric rows without a source or display name."""
        catalog = (
            "Id\tName\tDesc\tClassID\tSubClassID\tSourceId\n"
            "INT\tSTRING\tSTRING\tINT\tINT\tINT\n"
            "0\t\t\t0\t0\t-1\n9\tBadge\t\t4\t0\t42\n"
        )
        self.assertEqual(list(read_catalog(io.StringIO(catalog))), [0, 9])
        with self.assertRaisesRegex(ValueError, "duplicate.*9"):
            read_catalog(io.StringIO(catalog + "9\tBadge\t\t4\t0\t42\n"))
