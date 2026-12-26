"""Ensure local capture policy cannot reinterpret combat or skip reports."""

from pathlib import Path

import pytest
from attach_quest_captures import CapturePack, bind_targets
from quest_campaign import ordered_steps

from pwm.config.base import read_profile_document


@pytest.mark.parametrize("problem", [None, "parent", "not_local", "wrong_action", "no_target", "foreign_location"])
def test_capture_assignment_follows_mounted_path_and_reads_target(problem):
    """Preserve the optional leg and select only the target slot on the matching map."""
    path = Path(__file__).resolve().parents[2] / "config/acceptance/quest-captures.toml"
    pack = CapturePack.model_validate(read_profile_document(path))
    pack.assignments = pack.assignments[:1]
    pack.mission_count = 1
    step = pack.assignments[0]
    graph = {
        475: (False, {"NextMisID0": 476, "NextMisID1": 1962}, (2, 5)),
        476: (problem != "not_local", {"NextMisID0": 402}, (2, 14)),
        402: (False, {"NextMisID0": 1962}, (2, 8 if problem == "wrong_action" else 7)),
    }
    facts = {"TarNpcDataID0": -1 if problem == "no_target" else 5403, "TarNpcSceneID0": 95}
    if problem == "foreign_location":
        step.actors[0].position = None
    prior = {} if problem == "parent" else {475: object()}

    def resolve():
        ordered_steps(pack, graph, prior)
        return bind_targets(step, graph, facts)

    if problem:
        with pytest.raises(ValueError):
            resolve()
    else:
        assert resolve() == [(4304021, 5403, [113.8, 299.14, 43.75])]
