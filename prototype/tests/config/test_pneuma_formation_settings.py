"""Validate formation profile values against the native coordinate and ID bounds."""

import pytest
from pydantic import ValidationError

from pwm.config.skills import PneumaFormation

CONFIG = {
    "slots": {"0": [2, 3]},
    "cards": {"1": {"max_hp": [36]}, "18": {"max_hp": [73]}},
    "combinations": {"34": {"cards": [18, 1], "bonuses": {"magical_critical_resistance": 177}}},
}


@pytest.mark.parametrize(
    "overrides",
    [
        {"combinations": {"2147483648": CONFIG["combinations"]["34"]}},
        {"cards": CONFIG["cards"] | {"2147483648": {"max_hp": [73]}}},
        {"combinations": {"34": {"cards": [1, 2147483648], "bonuses": {"max_hp": 1}}}},
        {"slots": {"10": [0]}},
        {"slots": {"-1": [0]}},
        {"slots": {"0": [5]}},
        {"slots": {"0": [-1]}},
        {"cards": CONFIG["cards"] | {"1": {"max_hp": [2147483648]}}},
        {"combinations": {"34": {"cards": [1, 18], "bonuses": {"max_hp": 2147483648}}}},
    ],
)
def test_pneuma_profile_rejects_out_of_range_ids_positions_and_values(overrides):
    """Reject configurations the client's signed fields cannot represent."""
    with pytest.raises(ValidationError):
        PneumaFormation.model_validate(CONFIG | overrides)
