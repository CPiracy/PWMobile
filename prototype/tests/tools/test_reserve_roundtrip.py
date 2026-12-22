"""Exercise a reserve policy edit and deterministic re-export through the CLI."""

import json
import subprocess
import sys
from pathlib import Path

from pwm.game.global_common_limit_shop import parse_common_limit_shop
from pwm.game.global_item_data import backpack_from_tables


def test_reserve_export_retains_operator_policy(tmp_path):
    """Reuse a generated selection and edited policy without modifying mounted tables.

    Args:
        tmp_path: Disposable directory for inputs and each independent output.
    """
    script = Path(__file__).resolve().parents[3] / "experiments" / "prepare_catalog_reserve.py"
    tables = tmp_path / "tables"
    tables.mkdir()
    (tables / "CommonItem_JD.txt").write_text(
        "Id\tMaxStackSize\tCanUse\tMinLevelRequire\tMaxLevelRequire\t"
        "NeedXiuZhenLv\tIsSeasonLimit\tProfessionRequire\tSexReq\n"
        + "".join(f"{item}\t10\t0\t1\t999\t-1\t0\t-1\t-1\n" for item in range(11, 16)),
        encoding="utf-8",
    )
    (tables / "UsableItem_JD.txt").write_text(
        "Id\tScriptId\tIsSkillUse\tConsumeFlag\tUseParamA\tUseParamB\tCoolDownId\n",
        encoding="utf-8",
    )
    catalog = tmp_path / "catalog.json"
    catalog.write_text(
        json.dumps(
            {
                "items": [
                    {"item_id": item, "class_id": 1, "min_level": 7, "availability": {"status": status}}
                    for item, status in enumerate(("missing", "unreviewed", "missing", "reachable", "excluded"), 11)
                ]
            }
        ),
        encoding="utf-8",
    )
    seed_bag = tmp_path / "bag.json"
    seed_bag.write_text(json.dumps({"slots": 4, "items": {"11": {"bound": False}}}), encoding="utf-8")
    shop = tmp_path / "shop.json"
    shop.write_text(
        json.dumps(
            {
                "shop_id": 1,
                "scene_class": 1,
                "npc_data_id": 1,
                "radius": 1,
                "starting_balances": {"0": 0},
                "offers": {
                    "0": {"item_id": 11, "buy_currency": 0, "buy_price": 5, "sell_currency": 0, "sell_price": 1}
                },
            }
        ),
        encoding="utf-8",
    )
    policy = tmp_path / "policy.json"
    initial_policy = {
        "rotation": {"starts_at": 0, "page_size": 2, "period_seconds": 60},
        "base_price": 25,
        "per_level": 2,
        "per_class": {},
        "prices": {},
        "disabled_items": [],
        "currency_rates": {"0": 1},
        "limit": 1,
        "min_level": 1,
    }
    policy.write_text(json.dumps(initial_policy), encoding="utf-8")
    inputs = (catalog, seed_bag, shop, policy, *tables.iterdir())
    original = {path: path.read_bytes() for path in inputs}

    def generate(bag_source, policy_source, output):
        """Generate and parse one independent reserve using the normal CLI.

        Args:
            bag_source: Existing bag selection JSON.
            policy_source: Operator policy JSON.
            output: New destination directory.

        Returns:
            Expanded bag and parsed reserve storefront.
        """
        result = subprocess.run(
            [
                sys.executable,
                str(script),
                "--catalog",
                str(catalog),
                "--bag",
                str(bag_source),
                "--shop",
                str(shop),
                "--policy",
                str(policy_source),
                "--tables",
                str(tables),
                "--output",
                str(output),
            ],
            capture_output=True,
            text=True,
            timeout=10,
        )
        assert result.returncode == 0, result.stderr
        bag = backpack_from_tables(tables, json.loads((output / "bag.json").read_bytes()))
        reserve = parse_common_limit_shop(json.loads((output / "reserve.json").read_bytes()), bag)
        return bag, reserve

    first = tmp_path / "first"
    bag, reserve = generate(seed_bag, policy, first)
    assert set(bag.items) == {11, 12, 13, 14}
    assert not bag.items[11].bound
    assert {key: offer.price for key, offer in reserve.offers.items()} == {11: 39, 12: 39, 13: 39}
    editable_policy = first / "policy.json"
    assert json.loads(editable_policy.read_bytes()) == initial_policy
    edited_policy = initial_policy | {"base_price": 100, "prices": {"12": 90}, "disabled_items": [13]}
    editable_policy.write_text(json.dumps(edited_policy), encoding="utf-8")
    edited_bytes = editable_policy.read_bytes()

    second = tmp_path / "second"
    revised_bag, revised_reserve = generate(first / "bag.json", editable_policy, second)
    assert revised_bag == bag
    assert {key: offer.price for key, offer in revised_reserve.offers.items()} == {11: 114, 12: 90}
    pricing = json.loads((second / "pricing.json").read_bytes())
    assert {k: v["price"] for k, v in pricing.items()} == {"11": 114, "12": 90}
    assert revised_reserve.rotation == reserve.rotation
    assert json.loads((second / "policy.json").read_bytes()) == edited_policy

    third = tmp_path / "third"
    final_bag, final_reserve = generate(second / "bag.json", second / "policy.json", third)
    assert final_bag == revised_bag and final_reserve == revised_reserve
    assert {path.name: path.read_bytes() for path in second.iterdir()} == {
        path.name: path.read_bytes() for path in third.iterdir()
    }
    assert editable_policy.read_bytes() == edited_bytes
    assert {path: path.read_bytes() for path in inputs} == original
