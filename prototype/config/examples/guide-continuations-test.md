# Four-city authored continuations test

This profile extends the four-city laboratory profile by ten quests. Use
it with the same mounted maps, starting stats, inventory and other profiles
as the guide delivery tests. It replaces `guide-deliveries-test.toml`.

## Prepare a disposable profile

Copy `guide-continuations-test.toml` and the five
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

Generate the practice copy from the mounted source and the authored actor
layout. Run from `prototype`, with an absolute path for the private working
directory and the mounted root:

```sh
uv run --locked python ../experiments/prepare_mounted_copy_scene.py \
  --cdn-root "$cdn" --layout "$work/guide-continuations-practice-layout.json" \
  --output "$work/practice-copy.json"
```

Add the generated scene to a private copy of the class and map settings.
The following command assumes `maps.toml` already uses absolute input paths.
Its authored scene list can include the generated profile inline:

```sh
uv run --locked python - "$maps" "$work/practice-copy.json" "$work/maps-with-practice.toml" <<'PY'
import json
import sys
from pathlib import Path
import tomlkit

maps, copy, output = map(Path, sys.argv[1:])
settings = tomlkit.parse(maps.read_text(encoding="utf-8"))
settings["scenario"]["profiles"]["extra_scene"].append(
    tomlkit.item(json.loads(copy.read_text(encoding="utf-8")))
)
output.write_text(tomlkit.dumps(settings), encoding="utf-8")
PY
```

Launch or check the profile using the normal configuration stack. Select the
private maps-with-practice file, mask and this continuation TOML. `--check-acceptance-profile` still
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
- Quest 945 uses the [observed Found Wanting rule](../../../research/quest-runtime.md#found-wanting-945-в-исходном-global): completion on acceptance, separate NPC hand-in, 0 XP and 100 silver. The observation covered a fresh Blademaster; applying the rule to the other three professions sharing 945 is a development extrapolation.
- The 943, 944, 5602, 5603 and 5604 ground interactions are authored
  development activities. Their configured script or event references identify
  the corresponding catalog rows. Additional cultivation, story, and mount
  effects remain open for gameplay implementation and client acceptance.
- Quest 713 uses the [reviewed practice admission and return](../../../research/quest-runtime.md#квестовый-вход-в-etherblade-185) for profession 4 and its observed 34 XP and 54 silver bonus. The [observed two-wave battle](../../../research/quest-runtime.md#зачёт-dedicated-practice-713-в-исходном-global) used six small puppets with 10 HP and a stronger puppet with 300 HP. The test layout positions those seven targets around the mounted arrival, gates the second wave on defeat of the first opponent, and uses the ordinary configured attacks. The precise training script and client tutorial prompts remain open.

The `reviewed` and `test` reward files distinguish the observed bonus from
the balance assumptions. Keep the two files separate when changing rewards.
This test sets the spawn offsets and actor instance IDs. The loader derives
their positions from the mounted data at startup.
