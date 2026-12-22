# Optional stone exchange integration

The mounted acceptance profile has a low level cap. Keep its normal progression
unchanged and use this independently prepared profile to exercise Honor and
Bounty Orders with disposable senior characters.

The two appended offers retain the server's item IDs, currencies and minimum
levels of 27 and 55. The prices and allowances are local integration terms.
The mounted item metadata must supply the actual currency conversion for
items 736 and 1257. The test grants these consumables to its two temporary
characters and uses the normal inventory Sort operation to credit the wallets.

From `prototype`, select the existing authored profile and its mask document.
Make a new copy of its configuration directory and extend the copied bag
selection. The original source documents and mounted data are read only.

```sh
source_dir=/path/to/levels4-tower
mask_profile=/path/to/mask.toml
stone_dir=$(mktemp -d)
cp -a "$source_dir/." "$stone_dir/"

python3 - "$stone_dir/vendor-bag.json" config/examples/acceptance-stone-items.json <<'PY'
import json
import sys
from pathlib import Path

target, additions = map(Path, sys.argv[1:])
bag = json.loads(target.read_bytes())
for item, rule in json.loads(additions.read_bytes()).items():
    if item in bag["items"] and bag["items"][item] != rule:
        raise ValueError(f"Conflicting bag selection for item {item}")
    bag["items"].setdefault(item, rule)
target.write_text(json.dumps(bag, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
PY

export PWM_ACCEPTANCE_PROFILE="$stone_dir/maps.toml:$mask_profile:$stone_dir/lab-missions.toml:$stone_dir/vendor-trade.toml:$PWD/config/examples/acceptance-stone-exchanges.toml"
uv run --offline --locked python -m pytest -qs tests/game/acceptance_stone_exchanges.py
```

The test creates independent accounts and a temporary SQLite world. Only those
two role levels are prepared explicitly. The initial progression profile,
source inventory selections, quest routes and commercial checkout settings
stay unchanged. The test checks the exchange refusal one level below each
threshold, the purchase at the threshold, the exhausted allowance with funds
still available, the same allowance after restart and one further purchase on
the following world day. Reaching the senior levels and earning the initial
currency items through natural gameplay are separate acceptance scenarios.
