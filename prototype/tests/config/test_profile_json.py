"""Exercise file validation before the startup profile can discard a duplicate."""

import pytest

from pwm.config.starter_missions import mission_documents
from pwm.config.world import read_profile, scenario_scene


@pytest.mark.parametrize(
    ("kind", "document"),
    [
        ("catalogue", '{"offers":[{"item":7,"price":100,"price":1}]}'),
        ("catalogue", r'{"items":{"7":5,"\u0037":2}}'),
        ("mission", '{"1":{"silver":10,"silver":500}}'),
        ("scene", '{"class_id":2,"spawn":[1,2,3],"spawn":[4,5,6]}'),
    ],
)
def test_duplicate_is_rejected_with_its_file_before_world_start(tmp_path, kind, document):
    """Report the offending source and leave it intact."""
    source = tmp_path / "ambiguous.json"
    source.write_text(document, encoding="utf-8")
    with pytest.raises(ValueError, match=r"ambiguous\.json.*Duplicate") as error:
        if kind == "scene":
            scenario_scene(source)
        elif kind == "mission":
            list(mission_documents(source))
        else:
            read_profile(source, encoding="utf-8")
    assert document not in str(error.value)
    assert source.read_text(encoding="utf-8") == document


def test_separate_items_may_reuse_fields_and_utf8_bom(tmp_path):
    """Keep BOM-aware input and accept equal keys in separate objects."""
    source = tmp_path / "shop.json"
    source.write_text('[{"price":10},{"price":15}]', encoding="utf-8-sig")
    data = read_profile(source, encoding="utf-8-sig")
    assert data == [{"price": 10}, {"price": 15}]
    assert read_profile(data, encoding="utf-8") is data


@pytest.mark.parametrize(
    ("section", "document"),
    [
        ("rules", "[rewards]\n"),
        ("rules", "metadata = 1\nrules = []\n"),
        ("rules", "rules = []\nrules = []\n"),
        ("rewards", '[rewards."101"]\nsilver = 3\nsilver = 4\n'),
        ("rewards", "[rewards]\n[unknown]\n"),
    ],
)
def test_toml_mission_documents_reject_ambiguous_sections(tmp_path, section, document):
    """Reject wrong or repeated top-level sections and duplicate nested fields.

    Args:
        tmp_path: Disposable directory for the mission input.
        section: Exact top-level section expected by its consumer.
        document: Malformed or unexpected TOML document.
    """
    source = tmp_path / "ambiguous.toml"
    source.write_text(document, encoding="utf-8")
    with pytest.raises(ValueError, match="ambiguous.toml"):
        list(mission_documents(source, section=section))


def test_world_reads_external_toml_profile_using_scenario_nulls(tmp_path):
    """Read an external table-backed bag as TOML with the inline profile semantics.

    Args:
        tmp_path: Temporary directory for the declared external profile.
    """
    source = tmp_path / "training-bag.toml"
    source.write_text('slots = 32\n[items."25"]\ninfo = { json_null = true }\n', encoding="utf-8-sig")
    assert read_profile(source, encoding="utf-8") == {"slots": 32, "items": {"25": {"info": None}}}
    source.write_text("slots = 32\nslots = 4\n", encoding="utf-8")
    with pytest.raises(ValueError, match=r"training-bag\.toml"):
        read_profile(source, encoding="utf-8")
