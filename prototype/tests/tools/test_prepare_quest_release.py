"""Keep a generated quest world and its admission evidence in the same revision."""

import pytest
from prepare_quest_release import verify_release


@pytest.fixture
def result():
    """Model a batch adding one live and one draft mission beside an older admission."""
    admissions = {
        "summary": {"selected": [2, 3]},
        "missions": {"1": {}, "2": {}, "3": {}, "4": {}},
    }
    comparison = {
        "active": {"added": [2], "lost": [], "changed_rules": [1], "changed_rewards": []},
        "baseline": {"active": 1},
    }
    index = {
        "missions": {str(k): {"stage": s} for k, s in enumerate(("loaded", "loaded", "draft", "unbound"), 1)},
        "summary": {"stages": {"loaded": 2, "draft": 1, "unbound": 1}},
    }
    return admissions, comparison, index


def test_separate_generated_from_loaded(result):
    """Report retained and changed IDs without confusing a prepared condition with activation."""
    before, changes, index = result
    assert verify_release(before, before, changes, index) == {
        "loaded": 2,
        "remaining": 2,
        "draft": 1,
        "unbound": 1,
        "added": 1,
        "changed_rules": 1,
        "changed_rewards": 0,
    }


@pytest.mark.parametrize("reason", ["source", "changed_gate", "loss", "draft", "coverage", "foreign", "totals"])
def test_inconsistent_release_is_held(tmp_path, result, reason):
    """Refuse inconsistent evidence even when the changed source has the same number of rows."""
    import copy

    from prepare_quest_catalog import prepare

    before, changes, index = result
    after = copy.deepcopy(before)
    if reason == "source":
        after["missions"]["4"] = {"blocked": ["unknown"]}
    elif reason == "changed_gate":
        after["summary"]["selected"] = [1, 2]
    elif reason == "loss":
        changes["active"]["lost"] = [1]
    elif reason == "draft":
        changes["active"]["added"] = [3]
    elif reason == "coverage":
        index["missions"]["5"] = index["missions"].pop("4")
    elif reason == "foreign":
        changes["active"]["changed_rewards"] = [4]
    else:
        index["summary"]["stages"]["loaded"] = 3

    output = tmp_path / "bundle"
    with pytest.raises(ValueError):
        prepare(tmp_path / "mounted", output, lambda _: verify_release(before, after, changes, index))
    assert not output.exists()
    assert not list(tmp_path.iterdir())
