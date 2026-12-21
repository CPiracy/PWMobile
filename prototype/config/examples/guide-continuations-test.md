# Four-city authored continuations test

This profile extends the four-city laboratory profile by nine quests. Use
it with the same mounted maps, starting stats, inventory and other profiles
as the guide delivery tests. It replaces `guide-deliveries-test.toml`.

## Prepare a disposable profile

Copy `guide-continuations-test.toml` and the four
`guide-continuations-*.json` files to a private working directory. Supply the
existing local `starter-rewards-synthetic.json` file in that directory. The
following command creates the one reward file consumed by the ordinary
loader. It keeps the original files unchanged and rejects duplicate bonus
references.

```sh
python - <<'PY'
import json
from pathlib import Path

combined = {}
for name in (
    "starter-rewards-synthetic.json",
    "guide-continuations-rewards-reviewed.json",
    "guide-continuations-rewards-test.json",
):
    values = json.loads(Path(name).read_text(encoding="utf-8"))
    if combined.keys() & values.keys():
        raise ValueError(f"Duplicate bonuses in {name}")
    combined.update(values)
Path("starter-rewards-with-continuations.json").write_text(
    json.dumps(combined, indent=2) + "\n", encoding="utf-8"
)
PY
```

Launch or check the profile using the normal configuration stack. Select the
maps, mask and this continuation TOML. `--check-acceptance-profile` still
requires the complete catalog and therefore reports missing quests.

## Rule sources

- The mounted catalog supplies mission types, predecessor links, actors,
  acceptance and delivery positions, and objective locations.
- Quest 321's reward (73 XP and 117 silver), four-counter goal, and 80 HP
  opponent are based on the [recorded original session](../../../research/quest-runtime.md#trying-your-hand-i-321-в-исходном-global).
  Its attack slot and follow-up IDs for profession 4 were tested in the
  [local client exercise](../../../research/quest-runtime.md#живой-цикл-задания-321).
- The 341 and 361 counter goals use the mounted four-counter display.
  The amount of credit per defeat, private spawn offsets, attack stats,
  remaining rewards, and unconfirmed attack selections are authored
  development settings. The damage is 20 per hit, HP is 80, cooldown is one
  second, and attack radii range from 2 to 12 units.
- The 943, 944, 945, 5602, 5603 and 5604 ground interactions are authored
  development activities. Their configured script or event references identify
  the corresponding catalog rows. Additional cultivation, story, and mount
  effects remain open for gameplay implementation and client acceptance.

The `reviewed` and `test` reward files distinguish the observed bonus from
the balance assumptions. Keep the two files separate when changing rewards.
This test sets the spawn offsets and actor instance IDs. The loader derives
their positions from the mounted data at startup.
