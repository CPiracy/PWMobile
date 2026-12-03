import unittest

from audit_quest_catalog import audit, normalize_base


class QuestEventAuditTest(unittest.TestCase):
    def test_counts_missing_triggers_by_quest_and_by_target(self):
        tables = {
            "missions": {
                1: normalize_base({"MisType": 2, "EventTriggerID": 88, "IsClientMis": 1}),
                2: normalize_base({"MisType": 2, "EventTriggerID": 88, "ScriptID": 7}),
            },
            "dictionary": {1: {}, 2: {}},
            "triggers": {},
            "limits": {},
            "published_script_id_field": True,
        }
        result = audit(tables, main_only=True)
        self.assertEqual(result["links"]["triggers"]["missing"], 2)
        findings = result["client_event_audit"]
        self.assertEqual(findings["missing_trigger_targets"], 1)
        self.assertEqual(findings["missing_trigger_quests_by_is_client_mis"], {0: 1, 1: 1})
        self.assertEqual(findings["missing_trigger_with_published_script_id"], [(2, 88, 7)])

    def test_counts_only_observed_client_event_slots_in_dispatch(self):
        tables = {
            "missions": {1: normalize_base({"MisType": 2, "EventTriggerID": 6})},
            "dictionary": {1: {}},
            "triggers": {6: {"m_EventType": [1, 2, 503], "m_BehaviorID": [10, 20, 30]}},
            "behaviors": {10: {"m_Type": 1, "m_Param": [101]},
                          20: {"m_Type": 100, "m_Param": []},
                          30: {"m_Type": 3, "m_Param": []}},
            "cutscene": set(),
            "limits": {},
            "published_script_id_field": False,
        }
        findings = audit(tables, main_only=True)["client_event_audit"]
        self.assertEqual(findings["slots_by_client_behavior_type_on_observed_event_codes"], {1: 1})
        self.assertEqual(findings["slots_outside_client_dispatch_on_observed_event_codes"], {100: 1})
        self.assertEqual(findings["unresolved_slots_on_observed_event_codes"],
                         [(1, 1, 10, "cutscene", 101)])
        self.assertIsNone(findings["missing_trigger_with_published_script_id"])


if __name__ == "__main__":
    unittest.main()
