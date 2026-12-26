"""Check that guild commission policy and typed copy references stay aligned."""

from pathlib import Path

import pytest

from pwm.config.base import read_profile_document

POLICY = Path(__file__).resolve().parents[2] / "config" / "acceptance" / "quest-guild-commissions.toml"

EXPECTED = {
    (592, 614): ((3701, 3706, 3707), (3708, 3709, 3710)),
    (1000, 126): ((4037, 4042, 4043), (4044, 4045, 4046)),
    (38, 271): ((4052, 4057, 4058), (4059, 4060, 4061)),
    (91, 272): ((4067, 4072, 4073), (4074, 4075, 4076)),
    (11, 273): ((4082, 4087, 4088), (4089, 4090, 4091)),
}


@pytest.mark.parametrize(("route", "ids"), EXPECTED.items())
def test_guild_commission_policy_resolves_distinct_entrance_and_target(route, ids):
    """Keep the original entrance independent of the target report and its terrain."""
    from attach_guild_commissions import CommissionPack, resolve_copy

    policy = CommissionPack.model_validate(read_profile_document(POLICY))
    group = next(group for group in policy.families if (group.source, group.scene) == route)
    assert (tuple(group.fights), tuple(group.rescues)) == ids
    for mission_id in ids[0] + ids[1]:
        detail = {
            "TarNpcSceneID0": str(group.scene),
            "TarNpcDataID0": "20314",
            "TarPosX0": "30",
            "TarPosY0": "40",
            "TarPosZ0": "50",
            "TarPosIsFly0": "0",
        }
        source = {
            "m_SceneID": group.scene,
            "m_EnterSceneID": group.source,
            "m_EnterNpcDataID": 20313 if mission_id in ids[0] else 20312,
            "m_EnterPosX": 12,
            "m_EnterPosY": 13,
            "m_EnterPosZ": 14,
            "m_EnterNpcIsFly": 0,
        }
        spec = resolve_copy(mission_id, group, source, detail)
        assert spec.entry_hint == (12, 13, 14)
        assert spec.target_hint == (30, 40, 50)
        assert (spec.entry_scene, spec.scene_class) == route
        with pytest.raises(ValueError, match="typed copy"):
            resolve_copy(mission_id, group, source | {"m_EnterSceneID": group.scene}, detail)
