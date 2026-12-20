"""Validate the selected resource independently of the installed language."""

import pytest

from pwm.config.acceptance import acceptance_gaps
from pwm.config.documents import ConfigFiles
from pwm.config.scenario import resolve_scenario
from pwm.game.global_character_names import read_name_table


def test_name_source_is_relative_to_the_owning_profile(tmp_path):
    """Keep resource paths relative to their original TOML file."""
    path = tmp_path / "profile.toml"
    path.write_text('[scenario.inputs]\nrandom_names = "Table/RandomNames_JD.txt"\n', encoding="utf-8")
    resolved = resolve_scenario(ConfigFiles.load([path]))
    assert resolved["game_random_names"] == tmp_path / "Table" / "RandomNames_JD.txt"


@pytest.mark.parametrize("row", ["", "4\t5\tLake", "4\t4\t ", "4\t4", "bad\t4\tLake"])
def test_name_source_rejects_missing_or_malformed_groups(tmp_path, row):
    """Reject partial tables before opening the world."""
    path = tmp_path / "names.txt"
    path.write_text("Id\tGroupID\tName\n1\t1\tIvy\n2\t2\tHill\n3\t3\tMay\n" + row, encoding="utf-8")
    with pytest.raises(ValueError, match="random name|Random names"):
        read_name_table(path)


def test_missing_name_table_fails_during_acceptance_check(tmp_path):
    """Report a broken mount before opening the game."""
    from pwm.game.global_game import Scene

    path = tmp_path / "RandomNames_JD.txt"
    with pytest.raises(FileNotFoundError):
        acceptance_gaps(Scene(11, (0, 0, 0)), {"random_names": path})
