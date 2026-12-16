"""Keep TOML edits in their own files while using immutable CommonItem metadata."""

from pwm.config.documents import ConfigFiles
from pwm.config.scenario import resolve_scenario
from pwm.config.world import game_options, parse_options
from pwm.game.global_decompose import resolve_decomposition


def test_reopen_catalog_from_edited_config(tmp_path):
    """Edit a shop, profile and recipe independently and rehydrate the runtime from the same tables."""
    catalog = tmp_path / "tables"
    catalog.mkdir()
    tables = {
        "CommonItem_JD.txt": (
            "Id\tMaxStackSize\tBindType\tCanUse\tMinLevelRequire\tMaxLevelRequire\t"
            "NeedXiuZhenLv\tIsSeasonLimit\tProfessionRequire\tSexReq\tDecomposeId\n"
            "5000\t10\t1\t0\t1\t999\t-1\t0\t-1\t-1\t100\n"
            "6000\t10\t0\t0\t1\t999\t-1\t0\t-1\t-1\t-1\n"
        ),
        "UsableItem_JD.txt": "Id\tScriptId\tIsSkillUse\tConsumeFlag\tUseParamA\tUseParamB\tCoolDownId\n",
    }
    for name, body in tables.items():
        (catalog / name).write_bytes(body.encode())
    (tmp_path / "mask.bin").write_bytes(b"synthetic")
    inputs = tmp_path / "sources.toml"
    inputs.write_bytes(b'[scenario.inputs]\nsend_mask_file="mask.bin"\nbag_data="tables" # local\n')
    profile = tmp_path / "launch.toml"
    profile.write_bytes(b"""[scenario.profiles.scene]
class_id=11
spawn=[1,2,3]

[scenario.profiles.bag]
slots=2 # space
items.5000.bound=true
items.6000.bound=false

[scenario.profiles.limit_shop]
version=6
starting_bound_ingots=300
[scenario.profiles.limit_shop.offers.37]
item_id=5000 # resource
stack=1
price=170
discount=98
limit=1
expires_at=200000
show_sort=41
shop_type=0
""")
    recipe = tmp_path / "outputs.toml"
    recipe.write_bytes(b"[craft.decompose.100]\nitems=[{id=6000, quantity=2}] # ore\n")
    original = [p.read_bytes() for p in (inputs, profile, recipe)]
    files = ConfigFiles.load([inputs, profile, recipe])
    files.model.scenario.profiles.bag["slots"] = 3
    files.model.scenario.profiles.limit_shop["offers"]["37"]["limit"] = 2
    files.model.craft.decompose[100].items[0].quantity = 4
    files.save()
    assert inputs.read_bytes() == original[0]
    assert profile.read_bytes() == original[1].replace(b"slots=2", b"slots=3").replace(b"limit=1", b"limit=2")
    assert recipe.read_bytes() == original[2].replace(b"quantity=2", b"quantity=4")
    edited = ConfigFiles.load([recipe, profile, inputs])
    assert edited.model == files.model
    _, args = parse_options(
        [],
        database=":memory:",
        api_port=0,
        game_port=0,
        allow_registration=False,
        require_game=True,
        scenario=resolve_scenario(edited),
    )
    _, options = game_options(args)
    bag = options["bag"]
    assert bag.slots == 3 and bag.items[5000].max_stack == 10
    assert resolve_decomposition(bag, edited.model.craft.decompose) == {5000: {6000: 4}}
    assert options["limit_shop"]["offers"]["37"]["limit"] == 2
    assert all((catalog / name).read_bytes() == body.encode() for name, body in tables.items())
