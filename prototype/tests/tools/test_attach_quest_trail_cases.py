"""Check F4 admission and client-only bridges across the authored packet."""

from pathlib import Path

import pytest

from pwm.config.base import read_profile_document

PACK = Path(__file__).resolve().parents[2] / "config/acceptance/quest-trail-cases.toml"
EXPECTED = {
    4776: 4775,
    4777: 4776,
    4778: 4777,
    2470: 2468,
    2471: 2470,
    3313: 3312,
    3315: 3313,
    4293: 4292,
    4294: 4293,
    4834: 4819,
    4821: 4834,
    815: 810,
    2381: 2379,
    2393: 2391,
    2465: 2463,
    2812: 2829,
    2834: 2833,
    3302: 3301,
    3399: 3398,
    3480: 3479,
    4137: 4136,
}


@pytest.mark.parametrize(("key", "prior"), EXPECTED.items())
def test_authored_f4_mission_has_its_observed_predecessor(key, prior):
    """Cover every requested server ID and preserve its earlier server prerequisite."""
    deck = read_profile_document(PACK)
    rows = {row["mission_id"]: row for row in deck["missions"]}
    assert len(rows) == len(deck["missions"]) == 22
    assert {mission for mission in rows if mission in EXPECTED} == EXPECTED.keys()
    assert rows[key]["prerequisite_id"] == prior
    assert rows[key]["action"]


def test_private_and_public_client_actions_keep_native_timing():
    """Cover five timed receipts and the separately confirmed branch."""
    deck = read_profile_document(PACK)
    gates = {r["area_prerequisite"]["area_mission_id"]: r for r in deck["missions"] if r.get("verify_client_area")}
    assert {key: r["area_prerequisite"]["areas"][0]["seconds"] for key, r in gates.items()} == {
        2380: 2,
        2392: 3,
        2469: 12,
        3314: 2,
        4820: 10,
    }
    assert {key for key, row in gates.items() if row.get("area_in_arrival")} == {2380, 3314, 4820}
    (chooser,) = (r for r in deck["missions"] if r.get("client_choice"))
    assert chooser["mission_id"] == 2463
    assert chooser["action"]["choose_branch"] == {"left_mission_id": 2464, "right_mission_id": 2465}
    assert deck["choice_attachments"] == [{"mission_id": 2464, "choice_prerequisite": 2463}]
