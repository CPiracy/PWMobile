"""Keep the two daily populations tied to their mounted objective and gate."""

from pathlib import Path

import pytest
from attach_quest_daily_hunts import HuntPack, resolve_contract, verify_families
from compile_quest_balance import BalancePlan

from pwm.config.base import read_profile_document

ROOT = Path(__file__).resolve().parents[2] / "config/acceptance"


@pytest.fixture
def pack():
    """Read the actual editable daily hunt sites."""
    return HuntPack.model_validate(read_profile_document(ROOT / "quest-daily-hunts.toml"))


def test_all_recurring_public_variants_are_assigned_exactly_once(pack):
    """Cover both complete families without taking over a different recurring pool."""
    families = read_profile_document(ROOT / "quest-repeat.toml")["families"]
    verify_families(pack, families)
    assert len(pack.sites) == 29
    assert sum(site.opponent is not None for site in pack.sites) == 13
    assert sum(site.second is not None for site in pack.sites) == 12
    for sites in (pack.sites[:-1], [*pack.sites, pack.sites[0]]):
        with pytest.raises(ValueError):
            verify_families(pack.model_copy(update={"sites": sites}), families)


@pytest.mark.parametrize(
    "error", ["count", "override", "single", "foreign", "one_shot", "dependency", "wrong_type", None]
)
def test_suppression_has_an_exact_counter_target_and_admission(pack, error):
    """Reject shortcuts to the shared monster population even if a translated title differs."""
    site = next(site for site in pack.sites if site.id == 6900)
    plan = BalancePlan.model_validate(read_profile_document(ROOT / "quest-balance.toml"))
    goal = next(goal for goal in plan.goals if site.id in goal.ids)
    limit = {
        "m_LowLevel": 35,
        "m_IsLoop": int(error != "one_shot"),
        "m_PreMisIDAnd": [256 if error == "dependency" else -1],
    }
    if error == "override":
        site.opponent = 6015
    if error == "single":
        site.second = None
    contact = {"AceptNpcDataID": 11201, "AceptNpcSceneID": 34}
    if error == "foreign":
        contact["AceptNpcDataID"] = -1
    kind = (10, 13) if error == "wrong_type" else (11, 2)
    total = [1] if error == "count" else [500]
    if error:
        with pytest.raises(ValueError):
            resolve_contract(site, goal, kind, contact, limit, total, 2619)
    else:
        contract = resolve_contract(site, goal, kind, contact, limit, total, 2619)
        assert (contract.city, contract.contact, contract.model, contract.count, contract.level) == (
            34,
            11201,
            2619,
            500,
            35,
        )


@pytest.mark.parametrize(("key", "actor", "model"), [(3000, 2470, 20302), (3006, 2519, None)])
def test_encounter_uses_the_peaceful_target_as_the_contact_only(pack, key, actor, model):
    """Resolve both the ambush and inspection without attacking the local contact."""
    site = next(site for site in pack.sites if site.id == key)
    plan = BalancePlan.model_validate(read_profile_document(ROOT / "quest-balance.toml"))
    goal = next(goal for goal in plan.goals if key in goal.ids)
    contact = {"TarNpcDataID0": actor, "TarNpcSceneID0": 4}
    limit = {"m_LowLevel": 1, "m_IsLoop": 1}
    contract = resolve_contract(site, goal, (10, 13), contact, limit, [1], None)
    assert (contract.model, contract.contact) == (model, actor)
    site.opponent = actor
    with pytest.raises(ValueError):
        resolve_contract(site, goal, (10, 13), contact, limit, [1], None)
