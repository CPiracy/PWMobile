"""Check authored practice, travel and mail with the existing loaders."""

import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from pwm.config.documents import ConfigFiles
from pwm.config.models import Settings
from pwm.config.scenario import Profiles, resolve_scenario
from pwm.game.global_airbus import parse_airbus
from pwm.game.global_mail import parse_mail
from pwm.game.global_practice import parse_profile


@pytest.mark.parametrize(
    ("key", "invalid"),
    [
        ("airbus", [{"line_id": 1}]),
        ("mail", [{"writer": "Mentor", "guid": "00001"}]),
        ("practice", {"node_id": 1, "min_level": 5, "ranks": [{"silver_cost": False}]}),
    ],
)
def test_missing_or_malformed_fields(key, invalid):
    """Catch missing route data, malformed deliveries and nonnumeric rank costs."""
    with pytest.raises(ValidationError):
        Profiles.model_validate({key: invalid})


def test_route_and_mail_compatibility(tmp_path):
    """Keep ordered nodes, explicit empty mission gates and zero-valued route IDs."""
    root = Path(__file__).resolve().parents[3]
    source = root / "experiments/progression_profiles/global-17990-inspired-blademaster.json"
    practice = json.loads(source.read_text(encoding="utf-8"))
    route = {
        "line_id": 0,
        "scene_class": 11,
        "position": [1, 2, 3],
        "radius": 4,
        "create_mission": {"json_null": True},
        "remove_mission": {"json_null": True},
        "unlock_missions": [1],
    }
    mail = {"guid": 123, "role_id": 1, "writer": "Mentor", "content": "Welcome", "sent_at": 1}
    model = Settings.model_validate(
        {"scenario": {"profiles": {"practice": practice, "airbus": [route], "mail": [mail]}}}
    )
    target = tmp_path / "practice.toml"
    ConfigFiles.create(target, model)
    loaded = resolve_scenario(ConfigFiles.load([target]))
    assert loaded["game_practice"] == practice
    assert parse_profile(loaded["game_practice"]) == parse_profile(practice)
    assert parse_mail(loaded["game_mail"], None, 2) == parse_mail([mail], None, 2)
    assert loaded["game_airbus"] == [dict(route, create_mission=None, remove_mission=None)]
    assert parse_airbus(loaded["game_airbus"], {11: object()}, {1})
