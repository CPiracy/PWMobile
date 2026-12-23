"""Exercise common invitation and private-battle profession admission."""

import pytest

from pwm.config.mission_rules import Rule


@pytest.fixture
def invitation():
    """Return one private trial originally authored for a subset of careers."""
    return dict(
        limit_id=21,
        logic_id=104,
        client_accept=dict(logic_id=104, professions=[2, 4], min_level=3),
        action=dict(
            copy_scene=dict(
                scene_class=92, professions=[2, 4], min_level=3, excluded_missions=[72], defeat_targets=[9201]
            )
        ),
    )


def test_shared_copy_expands_both_admissions_without_changing_the_template(invitation):
    """Include new routes and preserve the original minimum level and exclusions.

    Args:
        invitation: Original trial with an explicitly limited audience.
    """
    shared = Rule.model_validate(invitation | {"shared_professions": True})
    first = shared.for_professions({4, 0, 2})
    second = shared.for_professions({1, 4, 0, 2})
    assert first.client_accept.allowed_professions == first.action.copy_scene.allowed_professions == (0, 2, 4)
    assert second.client_accept.allowed_professions == second.action.copy_scene.allowed_professions == (0, 1, 2, 4)
    assert first.client_accept.min_level == first.action.copy_scene.min_level == 3
    assert second.action.copy_scene.excluded_missions == [72]
    assert shared.client_accept.allowed_professions == shared.action.copy_scene.allowed_professions == (2, 4)
    static = Rule.model_validate(invitation)
    assert static.for_professions({0, 2, 4}) == static


@pytest.mark.parametrize("problem", ["missing", "inconsistent", "branch", "unreachable"])
def test_shared_trial_cannot_override_a_profession_gate(invitation, problem):
    """Preserve narrow admissions and reject rules that would change their meaning.

    Args:
        invitation: Original grouped trial.
        problem: Missing or incompatible gate to reject.
    """
    if problem == "missing":
        del invitation["client_accept"]
    elif problem == "inconsistent":
        invitation["client_accept"]["professions"] = [2]
    elif problem == "branch":
        invitation["branch"] = {"column": "NextHeroMisID0", "profession": 2}
    with pytest.raises(ValueError, match="shared copy"):
        Rule.model_validate(invitation | {"shared_professions": True}).for_professions(
            {2} if problem == "unreachable" else {2, 4}
        )
