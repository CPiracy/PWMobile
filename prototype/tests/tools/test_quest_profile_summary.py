"""Summarize one comparison without counting two models as two profession paths."""

from quest_profile_summary import audit_summary, summarize_model


def test_audit_summary_groups_models_and_keeps_external_evidence():
    """Report each model and each profession while separating unresolved actions."""
    requirements = [
        {"kind": "other_active_role", "mission_id": 5250, "stage": 1},
        {"kind": "other_active_role", "mission_id": 5250, "stage": 1},
    ]
    open_route = {
        "turn_ins": [5249],
        "scene_route": {
            "steps": [{"admission": {"kind": "contact"}, "requirements": requirements}],
            "first_unverified": None,
        },
        "resource_estimate": {"first_unfunded_operation": None},
    }
    models = {
        "0:0": {"5249": open_route, "5559": {"reason": "search_limit"}},
        "0:1": {"5249": {"reason": "profession"}, "5559": {"reason": "search_limit"}},
        "4:0": {"5249": open_route, "5559": {"reason": "search_limit"}},
    }
    audit = {
        "profile_id": "current",
        "target_histories": {"models": models},
        "comparison": {
            "baseline_profile_id": "previous",
            "baseline_target_histories": {"models": models},
            "changed_rules": {"5249": ["added"], "889": ["mission_rule"]},
            "dependent_missions": [5559],
            "route_changes": {"0:1": {"lost_witnesses": [5249]}},
        },
    }
    report = audit_summary(audit)
    assert report["current"]["by_model"]["0:0"]["runtime_requirements"] == {"other_active_role": 1}
    profession = report["current"]["by_profession"]["0"]
    assert profession["models"] == ["0:0", "0:1"]
    assert profession["statuses"] == {"model_specific": 1, "search_limit": 1}
    assert profession["model_specific_targets"] == [5249]
    assert profession["runtime_requirements"] == {"other_active_role": 1}
    assert report["current"]["by_profession"]["4"]["statuses"] == {"admission_witness": 1, "search_limit": 1}
    assert report["comparison"] == {
        "direct_changes": 2,
        "dependent_missions": 1,
        "lost_witnesses": {"0:1": [5249]},
    }


def test_summary_distinguishes_manual_ascension_from_missing_experience():
    """Name the gate even when a quest has enough XP saved at the boundary."""
    rows = {
        1: {"turn_ins": [1], "first_unfunded_level": {"reason": "manual_ascension_required", "boundary": 59}},
        2: {"turn_ins": [2], "first_unfunded_level": {"required_xp": 6000, "preceding_xp": 5800}},
    }
    assert summarize_model(rows)["statuses"] == {"manual_ascension_required": 1, "example_needs_experience": 1}
