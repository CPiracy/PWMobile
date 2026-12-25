"""Keep validated numeric catalog reads within one compiler invocation."""

from pathlib import Path

import pytest

from pwm.config.mission_catalog import cache_catalog_reads, localized_rows, read_mission_links


@pytest.fixture
def locales(tmp_path):
    """Provide equivalent numeric tables for two mounted languages."""
    paths = []
    for language in ("EN", "FR"):
        path = tmp_path / "UpdateResPackage" / "ResData" / language / "Table" / "MisBase_JD.txt"
        path.parent.mkdir(parents=True)
        path.write_text(
            "Id\tIsClientMis\tNextMisID0\tMisType\tLogicType\tLimitID\n1\t0\t2\t2\t3\t10\n2\t0\t-1\t2\t3\t20\n"
        )
        paths.append(path)
    return tmp_path, paths


def test_reuse_validated_superset_and_isolate_returned_rows(locales, monkeypatch):
    """Reuse only previously validated rows without leaking a caller's edits."""
    root, paths = locales
    opened = []
    original = Path.open

    def track(path, *args, **kwargs):
        if path in paths:
            opened.append(path)
        return original(path, *args, **kwargs)

    monkeypatch.setattr(Path, "open", track)
    with cache_catalog_reads():
        rows = localized_rows(root, "MisBase", {1, 2}, ("LimitID",))
        rows[1]["LimitID"] = "999"
        assert localized_rows(root, "MisBase", {1}, ("LimitID",)) == {1: {"LimitID": "10"}}
        assert len(opened) == 2
        links = read_mission_links(root)
        links[1][1]["NextMisID0"] = 999
        assert read_mission_links(root)[1][1] == {"NextMisID0": 2}
        assert len(opened) == 4
        with pytest.raises(ValueError):
            localized_rows(root, "MisBase", {3}, ("LimitID",))
    with cache_catalog_reads():
        assert localized_rows(root, "MisBase", {1}, ("LimitID",)) == {1: {"LimitID": "10"}}
    assert opened.count(paths[0]) >= 3


def test_catalog_changes_are_revalidated_even_in_one_invocation(locales):
    """A changed locale invalidates earlier successful validation."""
    root, paths = locales
    with cache_catalog_reads():
        assert read_mission_links(root)[1][1] == {"NextMisID0": 2}
        assert localized_rows(root, "MisBase", None, ("LimitID",))[1]["LimitID"] == "10"
        paths[1].write_text(paths[1].read_text().replace("2\t2\t3\t10", "9\t2\t3\t100"))
        with pytest.raises(ValueError):
            read_mission_links(root)
        with pytest.raises(ValueError):
            localized_rows(root, "MisBase", {1}, ("LimitID",))
    paths[0].write_text(paths[1].read_text())
    with cache_catalog_reads():
        assert read_mission_links(root)[1][1] == {"NextMisID0": 9}
        assert localized_rows(root, "MisBase", None, ("LimitID",))[1]["LimitID"] == "100"


def test_nested_world_load_keeps_the_compile_scope(locales, monkeypatch):
    """Reuse a mounted projection in a nested load without retaining it after the compile."""
    root, paths = locales
    opened = []
    original = Path.open

    def track(path, *args, **kwargs):
        if path in paths:
            opened.append(path)
        return original(path, *args, **kwargs)

    monkeypatch.setattr(Path, "open", track)
    with cache_catalog_reads():
        localized_rows(root, "MisBase", {1, 2}, ("LimitID",))
        with cache_catalog_reads():
            assert localized_rows(root, "MisBase", {2}, ("LimitID",)) == {2: {"LimitID": "20"}}
        assert opened == paths
    assert localized_rows(root, "MisBase", {2}, ("LimitID",)) == {2: {"LimitID": "20"}}
    assert opened == paths * 2


def test_localized_projection_retains_quoting_and_checks_all_numeric_rows(locales):
    """Select after validating numeric input even if a bad row was not requested."""
    root, paths = locales
    before = 'Label\tValue\tId\nFields\tValue\tID\n"Tsv\tfield\nagain"\t{}\t1\nUnused\t7\t2\n'
    for path, number in zip(paths, ("+005", "5"), strict=True):
        path.write_text(before.format(number), encoding="utf-8", newline="\n")
    assert localized_rows(root, "MisBase", {1}, ("Label",)) == {1: {"Label": "Tsv\tfield\nagain"}}
    assert localized_rows(root, "MisBase", {1}, ("Value",), canonical_integers=True) == {1: {"Value": "5"}}
    paths[1].write_text(before.format("5").replace("Unused\t7", "Unused\tbad"), encoding="utf-8", newline="\n")
    with pytest.raises(ValueError, match=r"Invalid MisBase field Value .*:5$"):
        localized_rows(root, "MisBase", {1}, ("Value",), canonical_integers=True)
