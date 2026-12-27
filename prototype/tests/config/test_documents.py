"""Exercise standalone configuration loading and editing."""

import tomllib
from itertools import repeat
from pathlib import Path

import pytest
import tomlkit
from quest_batch_routes import Admissions

from pwm.config.craft import complete_craft
from pwm.config.documents import ConfigFiles
from pwm.config.models import Reward, RewardItem, Settings

PARTS = [
    "[server]\napi_port = 8080\n",
    "[game]\nworld_energy = 10\n",
    "[economy.shop.7] # training offer\nid = 2 # ore\nquantity = 1\nprice = 60\ncurrency = 3 # silver\n",
    "[loot.1] # rabbit\nitems = [{id = 2, quantity = 1}] # ore\n",
    "[craft.decompose.3] # scrap\nitems = [{id = 2, quantity = 2}] # ore\n",
    "[events.4] # festival\nlimit = 3\n",
]
REWARDS = (
    "[quests.916] # Horse Merchant\r\nchoice = 'choose_one'\r\n"
    "[[quests.916.rewards]] # A\r\nroll = 'independent'\r\nitems = [\r\n"
    + "".join(f"  {{ id = 9, quantity = 1, chance = 0.70 }}, # crystal {i}\r\n" for i in range(5))
    + "]\r\n[[quests.916.rewards]] # B\r\nroll = 'one'\r\nitems = [{id = 10, quantity = 2}] # horse\r\n"
)


def write(path: Path, text: str):
    """Write the exact fixture bytes.

    Args:
        path: Test document path.
        text: Source TOML.

    Returns:
        The input path.
    """
    path.write_bytes(text.encode())
    return path


def test_arbitrary_partitions(tmp_path):
    """Preserve values and update only the file owning the changed field.

    Args:
        tmp_path: Isolated test directory.
    """
    files = [write(tmp_path / f"part{i}.toml", body) for i, body in enumerate(PARTS)]
    loaded = ConfigFiles.load(reversed(files))
    merged = ConfigFiles.load([write(tmp_path / "combined.toml", "".join(PARTS))])
    assert loaded.model == merged.model
    extra = write(tmp_path / "other.toml", 'server.database = "demo.db" # SQLite\n')
    loaded = ConfigFiles.load([extra, *files])
    times = [path.stat().st_mtime_ns for path in files]
    loaded.model.server.database = "new.db"
    loaded.save()
    assert extra.read_bytes() == b'server.database = "new.db" # SQLite\n'
    assert times == [path.stat().st_mtime_ns for path in files]
    assert ConfigFiles.load([*files, extra]).model == loaded.model


@pytest.mark.parametrize("conflict", ["server.api_port=8080", "server.api_port.x=1", "server=1"])
def test_conflicting_files(tmp_path, conflict):
    """Reject duplicate leaves and table collisions with both sources.

    Args:
        tmp_path: Isolated test directory.
        conflict: Conflicting TOML fragment.
    """
    a = write(tmp_path / "a.toml", PARTS[0])
    b = write(tmp_path / "b.toml", conflict)
    for paths in [[a, b], [b, a]]:
        with pytest.raises(ValueError) as error:
            ConfigFiles.load(paths)
        assert all(word in str(error.value) for word in ("server", a.name, b.name))


def test_edit_rewards(tmp_path):
    """Keep repeated rows, line endings, formatting and comments on reorder.

    Args:
        tmp_path: Isolated test directory.
    """
    path = write(tmp_path / "rules.toml", REWARDS)
    loaded = ConfigFiles.load([path])
    loaded.save()
    assert path.read_bytes() == REWARDS.encode()
    rewards = loaded.model.quests[916].rewards
    rewards[0].items[0].quantity = 3
    loaded.save()
    assert path.read_bytes() == REWARDS.replace("quantity = 1", "quantity = 3", 1).encode()
    rewards.reverse()
    loaded.save()
    result = path.read_bytes()
    assert result.index(b"# B") < result.index(b"# horse") < result.index(b"# A") < result.index(b"# crystal")
    assert result.count(b"# crystal") == 5
    assert ConfigFiles.load([path]).model == loaded.model


def test_new_document(tmp_path):
    """Generate an independent document from an in-memory model.

    Args:
        tmp_path: Isolated test directory.
    """
    path = tmp_path / "new.toml"
    settings = Settings(loot={1: Reward(items=[RewardItem(id=4, quantity=1)])})
    ConfigFiles.create(path, settings)
    assert ConfigFiles.load([path]).model == settings
    assert "[loot.1]" in path.read_text()


@pytest.mark.parametrize("change", ["quantity = 0", "quantity = true", "quantity = '5'", "amount = 1"])
def test_bad_row(tmp_path, change):
    """Locate invalid rows without writing anything.

    Args:
        tmp_path: Isolated test directory.
        change: Invalid field text.
    """
    source = REWARDS.replace("quantity = 1", change, 1)
    path = write(tmp_path / "rules.toml", source)
    with pytest.raises(ValueError) as error:
        ConfigFiles.load([path])
    assert "rules.toml" in str(error.value) and "items" in str(error.value)
    assert path.read_bytes() == source.encode()


def test_draws():
    """Roll duplicate rewards independently before accumulating amounts."""
    sure = RewardItem(id=8, quantity=5)
    item = RewardItem(id=7, quantity=1, chance=0.25)
    reward = Reward(items=[sure, *repeat(item, 5)])
    assert reward.draw(iter([0.3, 0.2, 0.1, 0.4, 0.2]).__next__) == {8: 5, 7: 3}
    reward = Reward(roll="one", items=[sure, item, RewardItem(id=4, quantity=1, chance=0.75)])
    assert reward.draw(lambda: 0.25) == {8: 5, 4: 1}


def test_catalog_labels_and_validation(tmp_path):
    """Keep local ID labels optional and validate a catalog separately.

    Args:
        tmp_path: Isolated test directory.
    """
    path = tmp_path / "generated.toml"
    row = RewardItem(id=4, quantity=1)
    settings = Settings(loot={1: Reward(items=[row, row])})
    files = ConfigFiles.create(path, settings, labels={"loot.1": "Rabbit", "item.4": "Ore"})
    text = path.read_text()
    assert "[loot.1] # Rabbit" in text
    assert text.count("# Ore") == 2
    files.model.check_items({4})
    with pytest.raises(ValueError, match="loot.1.items.0.id"):
        files.model.check_items({1})


def test_inline_reorder(tmp_path):
    """Move inline comments with duplicate item rows even after reordering.

    Args:
        tmp_path: Isolated test directory.
    """
    path = write(tmp_path / "rules.toml", REWARDS)
    loaded = ConfigFiles.load([path])
    items = loaded.model.quests[916].rewards[0].items
    items.reverse()
    items[0].quantity = 8
    loaded.save()
    assert b"quantity = 8, chance = 0.70 }, # crystal 4" in path.read_bytes()
    assert path.read_bytes().index(b"# crystal 4") < path.read_bytes().index(b"# crystal 3")
    assert ConfigFiles.load([path]).model == loaded.model


def test_reject_stale_source(tmp_path):
    """Do not overwrite an external edit or a second file in the same save.

    Args:
        tmp_path: Isolated test directory.
    """
    first = write(tmp_path / "first.toml", PARTS[0])
    second = write(tmp_path / "second.toml", PARTS[1])
    loaded = ConfigFiles.load([first, second])
    loaded.model.server.api_port = 8081
    write(second, "# edited")
    with pytest.raises(ValueError, match="second.toml"):
        loaded.save()
    assert first.read_text() == PARTS[0]
    assert second.read_text() == "# edited"


def test_invalid_save(tmp_path):
    """Validate a mutated list before writing any file.

    Args:
        tmp_path: Isolated test directory.
    """
    path = write(tmp_path / "rules.toml", REWARDS)
    loaded = ConfigFiles.load([path])
    loaded.model.quests[916].rewards[0].items.clear()
    with pytest.raises(ValueError, match="items"):
        loaded.save()
    assert path.read_bytes() == REWARDS.encode()


@pytest.mark.parametrize("chance", [-0.01, 1.01, True, float("nan")])
def test_bad_chance(chance):
    """Reject invalid probability values.

    Args:
        chance: Invalid draw probability.
    """
    with pytest.raises(ValueError, match="chance"):
        RewardItem(id=7, quantity=1, chance=chance)


def test_duplicate_array(tmp_path):
    """Reject reward arrays spanning multiple sources.

    Args:
        tmp_path: Isolated test directory.
    """
    a = write(tmp_path / "left.toml", REWARDS)
    b = write(tmp_path / "right.toml", "[[quests.916.rewards]]\nroll = 'independent'\n")
    with pytest.raises(ValueError, match="quests.916.rewards"):
        ConfigFiles.load([a, b])


def test_ephemeral_ports(tmp_path):
    """Match the CLI convention for automatic listener port allocation.

    Args:
        tmp_path: Isolated test directory.
    """
    path = write(tmp_path / "dynamic.toml", "[server]\napi_port=0\ncdn_port=0\ngame_port=0")
    assert ConfigFiles.load([path]).model.server.api_port == 0


def test_catalog_empty_table_and_key(tmp_path):
    """Allow an empty table declaration alongside a child in another file.

    Args:
        tmp_path: Isolated test directory.
    """
    a = write(tmp_path / "empty.toml", "[server]\n")
    b = write(tmp_path / "port.toml", PARTS[0])
    for paths in [[a, b], [b, a]]:
        files = ConfigFiles.load(paths)
        assert files.model.server.api_port == 8080
        files.save()
    assert a.read_bytes() == b"[server]\n"


def test_invalid_nested_type_reports_path(tmp_path):
    """Name the source of an invalid nested value with split documents.

    Args:
        tmp_path: Isolated test directory.
    """
    a = write(tmp_path / "server.toml", PARTS[0])
    b = write(tmp_path / "rules.toml", "[quests.9]\nrewards=true\n")
    with pytest.raises(ValueError) as error:
        ConfigFiles.load([a, b])
    assert "rules.toml" in str(error.value)
    assert "quests.9.rewards" in str(error.value)


def test_save_missing_path(tmp_path):
    """Reject additions without a destination and identify the new key.

    Args:
        tmp_path: Isolated test directory.
    """
    path = write(tmp_path / "source.toml", PARTS[0])
    files = ConfigFiles.load([path])
    files.model.server.game_port = 9000
    with pytest.raises(ValueError, match="server.game_port"):
        files.save()
    assert path.read_text() == PARTS[0]


def test_documented_configuration(tmp_path):
    """Check the batch policy separately and combine only the documented world sections.

    Args:
        tmp_path: Isolated test directory.
    """
    guide = (Path(__file__).parents[2] / "config" / "README.md").read_text(encoding="utf-8")
    examples = [block.split("```", 1)[0] for block in guide.split("```toml\n")[1:]]
    (policy,) = [example for example in examples if example.startswith("[conditions.")]
    gates = Admissions.model_validate(tomllib.loads(policy)).conditions
    assert gates["13"].local_parents == [11, 12]
    assert gates["13"].excluded_missions == [15]
    assert gates["14"].local_parents == [13]
    examples.remove(policy)
    assert len(examples) == 7
    parts = [write(tmp_path / f"part{i}.toml", example) for i, example in enumerate(examples)]
    combined = write(tmp_path / "all.toml", "\n".join(examples))
    settings = ConfigFiles.load(reversed(parts)).model
    assert settings == ConfigFiles.load([combined]).model
    settings.check_items({101, 102, 103})
    fresh = ConfigFiles.create(tmp_path / "generated.toml", settings)
    assert fresh.model == settings
    assert fresh.model.server.api_port == 8060
    assert fresh.model.server.world_status == "smooth"
    assert fresh.model.scenario.profiles.quest == ["lab-quest.json", "lab-tower-continuation-test.json"]
    assert fresh.model.economy.shop[1].quantity == 3
    craft, formulas = complete_craft(
        fresh.model.craft,
        {"source": {"pos_id": 5}, "recipe": {"item_id": 102}},
        {"7": {"material": 101}},
    )
    assert craft["source"]["item_id"] == 101
    assert craft["recipe"]["quantity"] == 1
    assert formulas["7"]["product"] == 103
    assert fresh.model.craft.decompose[8].items[0].quantity == 2
    assert fresh.model.loot[7].draw(lambda: 0.1) == {101: 1, 102: 2}
    assert fresh.model.events[9].limit == 1
    assert fresh.model.quests[916].rewards[1].draw(lambda: 0.7) == {102: 2}


def test_resize_independent_crystals(tmp_path):
    """Expand a single labelled row into five distinct draws and remove the extra rows."""
    source = "[loot.1]\r\nitems = [\r\n  {id=9,quantity=1,chance=0.25}, # Crystal\r\n]\r\n"
    path = write(tmp_path / "loot.toml", source)
    files = ConfigFiles.load([path])
    items = files.model.loot[1].items
    items.extend(items[0].model_copy() for _ in range(4))
    files.save()
    assert path.read_bytes().count(b"# Crystal") == 1
    assert b"\n" not in path.read_bytes().replace(b"\r\n", b"")
    loaded = ConfigFiles.load([path]).model.loot[1]
    assert len(loaded.items) == 5
    assert loaded.draw(iter([0.3, 0.1, 0.7, 0.25, 0.0]).__next__) == {9: 2}
    del items[1:]
    files.save()
    assert path.read_bytes() == source.encode()


@pytest.mark.parametrize("table_comment", [True, False])
def test_ambiguous_reorder(tmp_path, table_comment):
    """Preserve unattached notes on ordinary edits and refuse ambiguous moves.

    Args:
        tmp_path: Directory for synthetic rules.
        table_comment: Place the note between reward headers or between items.
    """
    before = "[[quests.916.rewards]]" if table_comment else "  { id = 9"
    offset = REWARDS.rindex(before)
    source = REWARDS[:offset] + "# Which row?\r\n" + REWARDS[offset:]
    path = write(tmp_path / "quest.toml", source)
    files = ConfigFiles.load([path])
    groups = files.model.quests[916].rewards
    files.save()
    assert path.read_bytes() == source.encode()
    groups[0].items[0].quantity = 8
    files.save()
    edited = source.replace("quantity = 1", "quantity = 8", 1).encode()
    assert path.read_bytes() == edited
    rows = groups if table_comment else groups[0].items
    rows.reverse()
    with pytest.raises(ValueError, match="standalone"):
        files.save()
    assert path.read_bytes() == edited


def test_resize_ambiguous_comment(tmp_path):
    """A standalone note might refer to the following item or to its entire group."""
    source = "[loot.1]\nitems = [\n  # Crystal\n  {id=9,quantity=1},\n]\n"
    path = write(tmp_path / "loot.toml", source)
    files = ConfigFiles.load([path])
    files.model.loot[1].items.insert(0, RewardItem(id=17, quantity=1))
    with pytest.raises(ValueError, match=r"loot\.1\.items: .*standalone"):
        files.save()
    assert path.read_text() == source


def test_resize_inline_event_options(tmp_path):
    """Empty explicit inline arrays keep a source when adding and removing their last row."""
    path = write(tmp_path / "events.toml", "[events.4]\nrewards = [] # Options\n")
    files = ConfigFiles.load([path])
    options = files.model.events[4].rewards
    options.append(Reward(items=[RewardItem(id=5, quantity=1)]))
    files.save()
    assert ConfigFiles.load([path]).model == files.model
    options.clear()
    files.save()
    assert path.read_text() == "[events.4]\nrewards = [] # Options\n"


def test_resize_rewards(tmp_path):
    """Grow and shrink both levels, retaining annotated rows and CRLF."""
    source = write(tmp_path / "rewards.toml", REWARDS.rstrip())
    other = write(tmp_path / "server.toml", PARTS[0])
    untouched = other.stat().st_mtime_ns
    files = ConfigFiles.load([source, other])
    groups = files.model.quests[916].rewards
    crystals = groups[0].items
    crystals[:] = [crystals[4], crystals[1]]
    groups.reverse()
    files.save()
    reduced = source.read_bytes()
    assert reduced.index(b"# horse") < reduced.index(b"# crystal 4") < reduced.index(b"# crystal 1")
    assert reduced.count(b"# crystal") == 2

    crystals[1:1] = [RewardItem(id=9, quantity=1, chance=0.25) for _ in range(3)]
    groups.append(Reward(items=[RewardItem(id=10, quantity=3)]))
    files.save()
    expanded = source.read_bytes()
    assert expanded.count(b"[[quests.916.rewards]]") == 3
    assert expanded.count(b"chance = 0.25") == 3
    assert expanded.count(b"# horse") == 1
    assert expanded.count(b"# crystal") == 2
    assert expanded.index(b"# crystal 4") < expanded.index(b"0.25") < expanded.index(b"# crystal 1")
    assert b"\n" not in expanded.replace(b"\r\n", b"")
    assert ConfigFiles.load([source, other]).model == files.model

    del groups[0]
    groups.reverse()
    crystals.reverse()
    crystals[0].quantity = 7
    files.save()
    final = source.read_bytes()
    assert b"# horse" not in final
    assert b"# B" not in final
    assert final.index(b"quantity = 3") < final.index(b"# A") < final.index(b"# crystal 1")
    assert b"quantity = 7, chance = 0.70 }, # crystal 1" in final
    assert b"\n" not in final.replace(b"\r\n", b"")
    assert other.read_bytes() == PARTS[0].encode()
    assert other.stat().st_mtime_ns == untouched
    files.save()
    assert source.read_bytes() == final
    assert ConfigFiles.load([source, other]).model == files.model


def test_resize_same_id_inline(tmp_path):
    """An identical object has no right to an existing item's label."""
    path = write(tmp_path / "loot.toml", "[loot.1]\nitems=[{id=9,quantity=1}] # Ore")
    files = ConfigFiles.load([path])
    items = files.model.loot[1].items
    items.insert(0, RewardItem(id=9, quantity=1))
    files.save()
    del items[1]
    files.save()
    assert path.read_text().endswith(" # Ore")
    assert ConfigFiles.load([path]).model == files.model


@pytest.mark.parametrize("operation", ["same_object", "move", "invalid", "replacement", "replace_all"])
def test_resize_refusal(tmp_path, operation):
    """Reject ambiguous origins and invalid chances before writing any file."""
    path = write(tmp_path / "rules.toml", REWARDS)
    other = write(tmp_path / "other.toml", PARTS[0])
    files = ConfigFiles.load([other, path])
    files.model.server.api_port = 1999
    first, second = files.model.quests[916].rewards
    if operation == "same_object":
        first.items.append(first.items[1])
    elif operation == "move":
        second.items.append(first.items.pop())
    elif operation == "replace_all":
        first.items[:] = [row.model_copy() for row in first.items[:-1]]
    elif operation == "replacement":
        first.items[0] = RewardItem(id=9, quantity=1)
    else:
        second.items.extend([RewardItem(id=9, quantity=1, chance=0.8) for _ in range(2)])
    with pytest.raises(ValueError):
        files.save()
    assert path.read_bytes() == REWARDS.encode()
    assert other.read_bytes() == PARTS[0].encode()


def test_reorder_without_trailing_newline(tmp_path):
    """Separate an unterminated final table when it moves up.

    Args:
        tmp_path: Isolated test directory.
    """
    path = write(tmp_path / "source.toml", REWARDS.rstrip())
    files = ConfigFiles.load([path])
    files.model.quests[916].rewards.reverse()
    files.save()
    assert ConfigFiles.load([path]).model == files.model


def test_invalid_ingot_rate(tmp_path):
    """Validate shared rates before starting either game subsystem.

    Args:
        tmp_path: Isolated test directory.
    """
    path = write(tmp_path / "rates.toml", "[economy]\nsilver_per_ingot=2147483648")
    with pytest.raises(ValueError, match="silver_per_ingot"):
        ConfigFiles.load([path])


def test_replace_list_keeps_duplicate_row_labels(tmp_path):
    """Replacing the list object should preserve the origins of each reused row."""
    path = write(tmp_path / "offers.toml", REWARDS)
    files = ConfigFiles.load([path])
    quest = files.model.quests[916]
    quest.rewards = quest.rewards[::-1]
    reward = quest.rewards[1]
    reward.items = reward.items[::-1]
    reward.items[0].quantity = 3
    files.save()
    result = path.read_bytes()
    assert result.index(b"# B") < result.index(b"# horse") < result.index(b"# A")
    assert result.index(b"# crystal 4") < result.index(b"# crystal 0")
    assert b"quantity = 3, chance = 0.70 }, # crystal 4" in result
    assert ConfigFiles.load([path]).model == files.model


@pytest.mark.parametrize(
    ("text", "key"),
    [
        ("[economy.shop.2]\nid=4", "economy.shop.2.quantity"),
        ("[economy.shop.03]\nid=4", "economy.shop.03"),
        ("[game]\nunsupported=true", "game.unsupported"),
        ("[server", "bad.toml"),
    ],
)
def test_diagnostics_start_with_filename(tmp_path, text, key):
    """Keep the filename intact when the CLI wraps a long path."""
    path = write(tmp_path / "bad.toml", text)
    other = write(tmp_path / "separate.toml", PARTS[0])
    with pytest.raises(ValueError) as error:
        ConfigFiles.load([path, other])
    message = str(error.value)
    assert message.startswith("bad.toml:") and str(path) in message and key in message


@pytest.mark.parametrize("key", ["server.api_port", "economy.shop.7"])
def test_removed_value_reports_its_source(tmp_path, key):
    """Refuse deletions without exposing internal mapping or conversion errors."""
    text = PARTS[0] + PARTS[2]
    path = write(tmp_path / "local.toml", text)
    files = ConfigFiles.load([path])
    if key == "server.api_port":
        files.model.server.api_port = None
    else:
        del files.model.economy.shop[7]
    with pytest.raises(ValueError) as error:
        files.save()
    assert key in str(error.value) and path.name in str(error.value)
    assert path.read_bytes() == text.encode()


def test_failed_second_replace_restores_first_file(tmp_path, monkeypatch):
    """Preserve both documents and allow retry after a transient lock."""
    first = write(tmp_path / "first.toml", PARTS[0])
    second = write(tmp_path / "second.toml", PARTS[1])
    files = ConfigFiles.load([first, second])
    files.model.server.api_port = 8081
    files.model.game.world_energy = 20
    replace = Path.replace

    def locked(source, destination):
        if destination == second:
            raise PermissionError("locked")
        return replace(source, destination)

    with monkeypatch.context() as patch:
        patch.setattr(Path, "replace", locked)
        with pytest.raises(PermissionError, match="locked"):
            files.save()
    assert [file.read_bytes() for file in (first, second)] == [part.encode() for part in PARTS[:2]]
    assert set(tmp_path.iterdir()) == {first, second}
    files.save()
    assert ConfigFiles.load([first, second]).model == files.model


@pytest.mark.parametrize("rolls", [0, -1, 101, True])
def test_invalid_loot_roll_count(rolls):
    """Match the bounds of the existing victory drop pool."""
    with pytest.raises(ValueError, match="rolls"):
        Settings(loot={1: {"rolls": rolls, "items": [{"id": 4, "quantity": 1}]}})


@pytest.mark.parametrize("create", [False, True])
def test_save_keeps_the_original_directory(tmp_path, monkeypatch, create):
    """Update the source even when another directory holds an identical document.

    Args:
        tmp_path: Isolated parent of both settings directories.
        monkeypatch: Restore the original process directory after the edit.
        create: Obtain the document from a new model or an existing file.
    """
    monkeypatch.chdir(tmp_path)
    source = Path("settings.toml")
    if create:
        settings = Settings.model_validate({"server": {"api_port": 8060}})
        files = ConfigFiles.create(source, settings)
    else:
        files = ConfigFiles.load([write(source, "server.api_port = 8060  # API\r\n")])
    raw = source.read_bytes()
    other = tmp_path / "copy"
    other.mkdir()
    (other / source).write_bytes(raw)
    monkeypatch.chdir(other)
    files.model.server.api_port = 8443
    files.save()
    assert (tmp_path / source).read_bytes() == raw.replace(b"8060", b"8443")
    assert (other / source).read_bytes() == raw


def test_repeated_relative_and_absolute_file(tmp_path, monkeypatch):
    """Reject duplicate input names even for a document containing only comments.

    Args:
        tmp_path: Directory for the single input file.
        monkeypatch: Enter the document directory during the test.
    """
    monkeypatch.chdir(tmp_path)
    source = write(Path("notes.toml"), "# Reserved for world settings\n")
    with pytest.raises(ValueError, match="Duplicate configuration file"):
        ConfigFiles.load([source, tmp_path / source])


def test_load_standard_toml_without_formatting_parser(tmp_path, monkeypatch):
    """Read typed values without parsing the editable document representation.

    Args:
        tmp_path: Isolated test directory.
        monkeypatch: Pytest fixture used to reject formatting parser calls.
    """
    path = write(tmp_path / "source.toml", "[server] # local\napi_port = 8080\n")

    def unexpected_parse(*_args, **_kwargs):
        """Fail if read-only loading invokes the formatting parser."""
        pytest.fail("Loading valid TOML does not need the editing parser")

    with monkeypatch.context() as monkey:
        monkey.setattr(tomlkit, "parse", unexpected_parse)
        configuration = ConfigFiles.load([path])
    assert configuration.model.server.api_port == 8080
    configuration.model.server.api_port = 9090
    configuration.save()
    assert path.read_text(encoding="utf-8") == "[server] # local\napi_port = 9090\n"
