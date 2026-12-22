"""Classify acquisition leads without turning static references into paths."""

import io
import unittest

from catalog_source_hints import apply_profile_audits, classify, quest_frontier, quest_graph, read_catalog


class CatalogSourceHintsTest(unittest.TestCase):
    def test_resolve_link_requires_a_separate_acquisition_path(self):
        """Keep insight recycling evidence separate from playable acquisition."""
        items = {i: {"name": str(i), "class_id": 1, "subclass_id": 2, "source_id": -1} for i in [51, 52, 53]}
        tables = dict.fromkeys(
            (
                "MisBase",
                "MisBonus",
                "MisDictionary",
                "MisLootItem",
                "StaticSystemshop",
                "ItemSource",
                "ItemSourceLogic",
            ),
            {},
        )
        tables["XinFaBase"] = {
            1: {
                "m_ItemId": 51,
                "m_ResolveGroupId": 1,
                "m_HuLunXinDeItemId": 52,
                "m_XiaoChengXinDeItemId": -1,
                "m_DaChengXinDeItemId": -1,
                "m_WanMeiXinDeItemId": -1,
            }
        }
        tables["XinFaXinDeResolve"] = {
            2: {
                "m_GroupId": 1,
                "m_Level": 2,
                "m_HuLunItemId": [53],
                "m_HuLunItemCount": [2],
            }
        }
        report = classify(items, tables)
        result = report["items"][-1]
        self.assertEqual(result["status"], "referenced")
        self.assertEqual(result["references"][0]["input_item_id"], 52)
        self.assertNotIn("availability", result)

    def test_forge_preview_is_only_a_lead_and_craft_outputs_are_not_paths(self):
        """Keep a forge preview separate from a named craft output."""
        items = {i: {"name": str(i), "class_id": 1, "subclass_id": 2, "source_id": -1} for i in [51, 52, 53, 54]}
        tables = {
            name: {}
            for name in (
                "MisBase",
                "MisBonus",
                "MisDictionary",
                "MisLootItem",
                "StaticSystemshop",
                "ItemSource",
                "ItemSourceLogic",
            )
        }
        tables["CraftsmanForgeFormula"] = {1: {"m_ShowItemId": 51, "m_StuffId": [52], "m_StuffCount": [3]}}
        tables["LifeSkillMaking"] = {53: {"m_MaterialID": 52, "m_MaterialNum": 2, "m_ConconmitantID": 54}}
        report = classify(items, tables)
        rows = {r["item_id"]: r for r in report["items"]}
        self.assertEqual(rows[51]["status"], "hint_only")
        self.assertEqual(rows[51]["hints"][0]["kind"], "forge_preview")
        self.assertEqual(rows[51]["references"], [])
        self.assertEqual(rows[52]["status"], "unresolved")
        self.assertEqual(rows[53]["references"][0]["kind"], "life_skill_craft")
        self.assertEqual(rows[54]["references"][0]["kind"], "life_skill_byproduct")
        apply_profile_audits(report, {})
        self.assertTrue(all(row["availability"]["status"] == "unreviewed" for row in rows.values()))

    def test_box_choices_keep_limits_and_require_an_existing_parent(self):
        """Keep valid choices separate from actual acquisition paths."""
        items = {
            i: {"name": str(i), "class_id": 6, "subclass_id": 0, "source_id": -1}
            for i in [4775, 4776, 4777, 38000, 38100, 38101]
        }
        tables = {
            name: {}
            for name in (
                "MisBase",
                "MisBonus",
                "MisDictionary",
                "MisLootItem",
                "StaticSystemshop",
                "ItemSource",
                "ItemSourceLogic",
            )
        }
        tables["UsableItem"] = {
            4775: {"ScriptId": "270", "UseParamA": "146", "UseParamB": "1"},
            4776: {"ScriptId": "270", "UseParamA": "147", "UseParamB": "2"},
            4777: {"ScriptId": "270", "UseParamA": "148", "UseParamB": "1"},
            9999: {"ScriptId": "270", "UseParamA": "147", "UseParamB": "1"},
        }
        choice = {
            "m_ItemID": [38000, 38100, 38101, -1],
            "m_ItemNum": [1, 3, 0, -1],
            "m_LowerLevelLimit": [-1, 15, -1, -1],
            "m_UpperLevelLimit": [-1, 99, -1, -1],
            "m_NeedSeason": [-1, 2, -1, -1],
            "m_ServerOpenDay": [0, 3, 0, 0],
        }
        tables["ChooseRewardItemBox"] = {146: choice, 147: choice | {"m_ItemID": [38101, -1, -1, -1]}}
        report = classify(items, tables)
        rows = {r["item_id"]: r for r in report["items"]}
        self.assertEqual(
            rows[38100]["references"],
            [
                {
                    "kind": "choice_box",
                    "box_id": 4775,
                    "choice_id": 146,
                    "index": 1,
                    "quantity": 3,
                    "lower_level": 15,
                    "upper_level": 99,
                    "season": 2,
                    "server_open_day": 3,
                }
            ],
        )
        self.assertEqual(rows[38000]["status"], "referenced")
        self.assertEqual(rows[38101]["status"], "unresolved")
        self.assertEqual(report["summary"]["choice_boxes"]["missing_choices"], [148])
        apply_profile_audits(report, {"start": [{"item_id": 4775, "status": "reachable", "reason": "Gift"}]})
        self.assertEqual(rows[38100]["availability"]["status"], "unreviewed")

    def test_combine_links_distinct_products_without_proving_acquisition(self):
        items = {
            item: {"name": str(item), "class_id": 6, "subclass_id": 0, "source_id": 42 if item == 13 else -1}
            for item in range(10, 17)
        }

        def recipe(output, ingredients, quantities):
            return {
                "m_ProductId": output,
                "m_Stuff": ingredients,
                "m_StuffCount": quantities,
                "m_ShowPriority": 1,
                "m_AnyStuffShow": -1,
                "m_InheritStallTime": 1,
                "m_NeedBindNotice": 1,
            }

        tables = {
            "MisBase": {},
            "MisBonus": {},
            "MisDictionary": {},
            "MisLootItem": {},
            "StaticSystemshop": {
                1: {"m_IsOpen": 1, "m_Pid": [12], "m_MoneyType": [0], "m_Price": [240], "m_Level": [1]}
            },
            "ItemSource": {42: {"m_Source": [5], "m_LimitSource": [-1]}},
            "ItemSourceLogic": {5: {"m_LogicId": 2}},
            "CompoundFormula": {
                8: recipe(13, [12, 10, -1], [4, 2, -1]),
                7: recipe(12, [10, -1], [6, -1]),
                9: recipe(13, [11, -1], [5, -1]),
                10: recipe(14, [10, 11], [4, 0]),
                11: recipe(15, [15, -1], [1, -1]),
                12: recipe(16, [99, -1], [1, -1]),
            },
        }
        source = classify(items, tables)
        rows = {row["item_id"]: row for row in source["items"]}
        self.assertEqual([ref["kind"] for ref in rows[12]["references"]], ["static_shop", "combine"])
        self.assertEqual([ref["formula_id"] for ref in rows[13]["references"]], [8, 9])
        self.assertEqual(
            rows[13]["references"][0],
            {
                "kind": "combine",
                "formula_id": 8,
                "materials": [{"item_id": 12, "quantity": 4}, {"item_id": 10, "quantity": 2}],
                "conditions": {
                    "m_ShowPriority": 1,
                    "m_AnyStuffShow": -1,
                    "m_InheritStallTime": 1,
                    "m_NeedBindNotice": 1,
                },
            },
        )
        self.assertEqual(rows[13]["status"], "referenced")
        self.assertEqual(rows[10]["status"], "unresolved")
        self.assertEqual([rows[item]["status"] for item in (14, 15, 16)], ["unresolved"] * 3)
        self.assertEqual(
            source["summary"]["combine"],
            {
                "formulas": {"single_material": 2, "multiple_materials": 1},
                "issues": {"invalid_ingredient_pair": [10], "self_ingredient": [11], "unknown_ingredient": [12]},
                "products_with_other_references": {"static_shop": 1},
                "products_by_prior_status": {"referenced": 1, "hint_only": 1},
            },
        )
        apply_profile_audits(
            source, {"Tellus": [{"item_id": 12, "status": "missing", "reason": "Insufficient balance"}]}
        )
        self.assertEqual(rows[12]["availability"]["status"], "missing")
        self.assertEqual(rows[13]["availability"]["status"], "unreviewed")

    def test_profile_audit_keeps_table_hints_and_scopes_exclusions_to_each_profile(self):
        source = {
            "summary": {},
            "items": [
                {"item_id": item, "status": group}
                for item, group in (
                    (10, "referenced"),
                    (11, "hint_only"),
                    (12, "unresolved"),
                    (13, "referenced"),
                    (14, "hint_only"),
                )
            ],
        }
        cases = {
            "Tellus": [
                {"item_id": 10, "status": "excluded", "reason": "Not on this route"},
                {"item_id": 11, "status": "missing", "reason": "Insufficient balance"},
                {"item_id": 13, "status": "excluded", "reason": "Technical marker"},
                {"item_id": 14, "status": "unreviewed", "reason": "Outside the profile"},
            ],
            "Other": [
                {"item_id": 10, "status": "reachable", "reason": "Mission 110 -> Shop 8/0"},
                {"item_id": 11, "status": "excluded", "reason": "Not on this route"},
            ],
        }
        apply_profile_audits(source, cases)
        self.assertEqual(
            source["summary"]["availability_counts"], {"reachable": 1, "missing": 1, "excluded": 1, "unreviewed": 2}
        )
        self.assertEqual(source["items"][0]["status"], "referenced")
        self.assertEqual(
            source["items"][0]["availability"],
            {
                "status": "reachable",
                "profiles": [
                    {"profile": "Other", "status": "reachable", "reason": "Mission 110 -> Shop 8/0"},
                    {"profile": "Tellus", "status": "excluded", "reason": "Not on this route"},
                ],
            },
        )
        self.assertEqual(source["items"][2]["availability"], {"status": "unreviewed"})
        for invalid in (
            [{"item_id": 25, "status": "reachable", "reason": "Unknown item"}],
            [{"item_id": 10, "status": "reachable", "reason": " "}],
            [cases["Other"][0]] * 2,
            [{"item_id": 10, "status": "referenced", "reason": "Only a table reference"}],
        ):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                apply_profile_audits(source, {"Invalid": invalid})

    def test_graph_keeps_catalog_continuations_separate_from_admission(self):
        """Show both sides of named branches without granting an unsupported trigger."""
        tables = {
            "MisBase": {
                5: {"LimitID": "105", "NextMisID0": "7"},
                7: {"LimitID": "107", "AutoAccept": "1", "AutoAcceptTrigerType": "11"},
                1: {"LimitID": "101", "NextFaShiMisID0": "3", "NextMisID1": "7", "NextMisID0": "3"},
                3: {"LimitID": "103", "AutoAccept": "1", "AutoAcceptTrigerType": "1", "NextMisID0": "-1"},
                8: {"LimitID": "108", "NextMisID0": "90", "NextMisID1": "0", "Other": "3"},
            },
            "MisLimit": {101: {}, 103: {"m_LowLevel": 3}, 105: {}, 107: {"m_PreMisIDAnd": [5]}, 108: {}},
        }
        checkpoint = {"profession": 0, "race": 0, "level": 1, "completed_missions": [1]}
        rows = quest_graph(tables, checkpoint)
        self.assertEqual(rows[1]["successors"], {"NextFaShiMisID0": 3, "NextMisID0": 3, "NextMisID1": 7})
        self.assertEqual(rows[1]["dependents"], [])
        self.assertEqual(rows[3]["predecessors"], {1: ["NextFaShiMisID0", "NextMisID0"]})
        self.assertEqual(rows[3]["acceptance"], {"AutoAccept": 1, "AutoAcceptTrigerType": 1})
        self.assertEqual(rows[3]["status"], "blocked")
        self.assertEqual(rows[3]["successors"], {})
        self.assertEqual(rows[7]["predecessors"], {1: ["NextMisID1"], 5: ["NextMisID0"]})
        self.assertEqual(rows[7]["acceptance"]["AutoAcceptTrigerType"], 11)
        self.assertEqual(rows[7]["prerequisites"]["all_of"], [5])
        self.assertEqual(rows[8]["missing_successors"], [90])
        self.assertEqual(rows[8]["acceptance"], {})

    def test_graph_reports_new_admissions_only_for_a_single_turn_in(self):
        """Keep other conditions, exclusions and unknown states in the forecast."""
        limits = {
            1: {},
            2: {},
            3: {"m_PreMisIDAnd": [1, 2]},
            4: {"m_PreMisIDOr": [1, 2]},
            5: {"m_PreMisIDAnd": [2], "m_RaceID": 1},
            6: {"m_PreMisIDAnd": [2], "m_Camp": 0},
            7: {"m_PreMisIDOr": [2], "m_PreMisIDNot": [2]},
            8: {"m_PreMisIDAnd": [2], "m_PreMisIDOr": [1]},
            9: {"m_PreMisIDAnd": [2], "m_LowLevel": 10},
            10: {"m_PreMisIDAnd": [2], "m_ProfessionID": 1},
            11: {"m_PreMisIDAnd": [2], "m_PreMisIDNot": [1]},
            12: {"m_PreMisIDAnd": [2]},
            13: {"m_PreMisIDAnd": [2]},
        }
        tables = {"MisBase": {q: {"LimitID": str(q)} for q in limits}, "MisLimit": limits}
        checkpoint = {"profession": 0, "race": 0, "level": 1, "completed_missions": [1, 13], "active_missions": [2, 12]}
        rows = quest_graph(tables, checkpoint)
        self.assertEqual(rows[1]["unlocks_on_turn_in"], [])
        self.assertEqual(rows[2]["unlocks_on_turn_in"], [3, 8])
        self.assertEqual(rows[2]["excluded_by"], [7])
        self.assertEqual(rows[1]["excluded_by"], [11])
        self.assertEqual(rows[8]["admission_sources"], {"all_of": "m_PreMisIDAnd", "any_of": "m_PreMisIDOr"})
        fresh = quest_graph(tables, dict(checkpoint, completed_missions=[], active_missions=[2]))
        self.assertEqual(fresh[2]["unlocks_on_turn_in"], [4, 11, 12, 13])

    def test_graph_distinguishes_unverified_rules_from_mandatory_blocked_paths(self):
        """Keep gates and evidence even for indirect prerequisites and missing links."""
        tables = {
            "MisBase": {q: {"LimitID": str(q + 100)} for q in range(1, 10)},
            "MisLimit": {
                101: {},
                102: {"m_ProfessionID": 3},
                103: {"m_PreMisIDAnd": [2], "m_Camp": 0},
                104: {"m_PreMisIDOr": [2, 1, 90]},
                105: {"m_PreMisIDAnd": [90]},
                106: {"m_PreMisIDAnd": [4], "m_Camp": 0},
                107: {"m_PreMisIDNot": [4]},
                108: {"m_PreMisIDAnd": [6]},
            },
        }
        checkpoint = {"profession": 0, "race": 0, "level": 1, "completed_missions": [1]}
        rows = quest_graph(tables, checkpoint)
        self.assertEqual(
            [rows[q]["status"] for q in range(1, 10)],
            ["completed", "blocked", "blocked", "reachable", "unknown", "unknown", "reachable", "unknown", "unknown"],
        )
        self.assertEqual(rows[2]["dependents"], [3, 4])
        self.assertEqual(rows[2]["blockers"], {"profession": 3})
        self.assertEqual(rows[4]["limit_id"], 104)
        self.assertEqual(rows[4]["prerequisites"]["any_of"], [1, 2, 90])
        self.assertEqual(rows[4]["missing_references"], [90])
        self.assertEqual(rows[9]["blockers"], {"missing_limit": 109})
        for goal, reason, path in ((3, "gate", [3, 2]), (5, "missing", [5, 90]), (8, "unknown", [8, 6])):
            with self.subTest(goal=goal):
                snapshot = quest_graph(tables, dict(checkpoint, explain_mission=goal))
                self.assertEqual(snapshot[goal]["obstacle"], {"kind": reason, "path": path})
        with self.assertRaises(ValueError):
            quest_graph(tables, dict(checkpoint, explain_mission=999))
        self.assertEqual(quest_graph(tables, dict(checkpoint, active_missions=[4]))[7]["status"], "blocked")

    def test_quest_frontier_reports_gates_and_only_follows_observed_predecessors(self):
        missions = {
            quest: {
                "LimitID": str(quest),
                "BonusID": str(quest),
                "LogicType": "7",
                "LogicID0": "56060",
                "ScriptID": "-1",
                "EventTriggerID": "-1",
            }
            for quest in (5605, 5606, 5607, 5608, 5609, 5610)
        }
        limits = {
            5606: {"m_LowLevel": 1, "m_RaceID": 3, "m_PreMisIDOr": [5605, 9900]},
            5607: {"m_LowLevel": 1, "m_PreMisIDOr": [5606]},
            5608: {
                "m_LowLevel": 5,
                "m_ProfessionID": 0,
                "m_RaceID": 0,
                "m_Camp": 0,
                "m_PreMisIDAnd": [5605, 5606],
                "m_PreMisIDNot": [5609, -1],
            },
            5609: {"m_LowLevel": 1, "m_PreMisIDOr": [5605]},
            5610: {"m_LowLevel": 1, "m_PreMisIDOr": [5606, -1], "m_PreMisIDAnd": [5605]},
        }
        tables = {"MisBase": missions, "MisLimit": limits, "MisBonus": {5606: {"m_Money": 134}}}
        checkpoint = {"profession": 9, "race": 3, "level": 3, "completed_missions": [5605], "active_missions": [5609]}
        result = {row["quest_id"]: row for row in quest_frontier(tables, checkpoint)}
        self.assertEqual(set(result), {5606, 5608, 5610})
        self.assertEqual(result[5606]["state"], "needs_route_proof")
        self.assertEqual(result[5606]["logic_ids"], [56060])
        self.assertEqual(result[5606]["silver"], 134)
        self.assertEqual(result[5608]["state"], "blocked_at_checkpoint")
        self.assertEqual(
            result[5608]["blockers"],
            {
                "level": 5,
                "profession": 0,
                "race": 0,
                "all_of": [5606],
                "excluded_missions": [5609],
                "unverified_conditions": {"m_Camp": 0},
            },
        )
        self.assertEqual(result[5610]["blockers"], {"any_of": [5606]})

    def test_quest_frontier_preserves_mandatory_and_alternative_predecessors(self):
        """Report full groups when a checkpoint satisfies only one or both gates."""
        missions = {key: {"LimitID": str(key)} for key in range(1, 7)}
        tables = {
            "MisBase": missions,
            "MisLimit": {6: {"m_PreMisIDAnd": [1, 2, -1], "m_PreMisIDOr": [3, 4], "m_PreMisIDNot": [5]}},
            "MisBonus": {},
        }
        groups = {"all_of": [1, 2], "any_of": [3, 4], "excluded_missions": [5]}
        for completed, active, expected in (
            ([1, 3], [], {"all_of": [2]}),
            ([1, 2], [], {"any_of": [3, 4]}),
            ([1, 2, 4], [], {}),
            ([1, 2, 4], [5], {"excluded_missions": [5]}),
        ):
            with self.subTest(completed=completed, active=active):
                checkpoint = {
                    "profession": 0,
                    "race": 0,
                    "level": 1,
                    "completed_missions": completed,
                    "active_missions": active,
                }
                (row,) = quest_frontier(tables, checkpoint)
                self.assertEqual(row["quest_id"], 6)
                self.assertEqual(row["prerequisites"], groups)
                self.assertEqual(row["linked_predecessors"], completed)
                self.assertEqual(row["blockers"], expected)
                self.assertEqual(row["state"], "blocked_at_checkpoint" if expected else "needs_route_proof")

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
