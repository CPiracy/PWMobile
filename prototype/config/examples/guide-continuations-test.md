# Four-city authored continuations test

This profile extends the four-city laboratory profile by twenty-eight quests. Use
it with the same mounted maps, starting stats, inventory and other profiles
as the guide delivery tests. It replaces `guide-deliveries-test.toml`.

## Prepare a disposable profile

Copy `guide-continuations-test.toml` and the rule, combat, reward and eight
copy-layout JSON files described below to a private working directory. Supply the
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

Generate the eight copy scenes from their mounted sources and authored actor
layouts. Run from `prototype`, with absolute paths for the private working
directory and the mounted root:

```sh
for name in practice beast-practice winged-practice soul-practice wine flute ride beetle-human; do
  uv run --locked python ../experiments/prepare_mounted_copy_scene.py \
    --cdn-root "$cdn" --layout "$work/guide-continuations-$name-layout.json" \
    --output "$work/copy-$name.json"
done
```

Add the generated scenes to a private copy of the class and map settings.
The following command assumes `maps.toml` already uses absolute input paths.
Its authored scene list can include the generated profile inline:

```sh
uv run --locked python - "$maps" "$work" <<'PY'
import json
import sys
from pathlib import Path
import tomlkit

maps, work = map(Path, sys.argv[1:])
settings = tomlkit.parse(maps.read_text(encoding="utf-8"))
for copy in sorted(work.glob("copy-*.json")):
    settings["scenario"]["profiles"]["extra_scene"].append(
        tomlkit.item(json.loads(copy.read_text(encoding="utf-8")))
    )
(work / "maps-with-copies.toml").write_text(tomlkit.dumps(settings), encoding="utf-8")
PY
```

Launch or check the profile using the normal configuration stack. Select the
private maps-with-copies file, mask and this continuation TOML. The
`--check-acceptance-profile` command still requires the complete catalog and
therefore reports missing quests.

## Rule sources

- The mounted catalog supplies mission types, predecessor links, actors,
  acceptance and delivery positions, and objective locations.
- Quest 321's reward (73 XP and 117 silver), four-counter goal, and 80 HP
  opponent are based on the [recorded original session](../../../research/quest-runtime.md#trying-your-hand-i-321-в-исходном-global).
  Its attack slot and follow-up IDs for profession 4 were tested in the
  [local client exercise](../../../research/quest-runtime.md#живой-цикл-задания-321).
- The 341 and 361 counter goals use the mounted four-counter display.
  The amount of credit per defeat, private spawn offsets, attack stats,
  and unconfirmed attack selections are authored
  development settings. The damage is 20 per hit, HP is 80, cooldown is one
  second, and attack radii range from 2 to 12 units.
- Quest 945 uses the [observed Found Wanting rule](../../../research/quest-runtime.md#found-wanting-945-в-исходном-global): completion on acceptance, separate NPC hand-in, 0 XP and 100 silver. The observation covered a fresh Blademaster; applying the rule to the other three professions sharing 945 is a development extrapolation.
- The 943 and 944 ground interactions are authored development activities.
  Their event references identify the corresponding catalog rows. Cultivation
  effects remain open for gameplay implementation and client acceptance.
- Quest 713 uses the [reviewed practice admission and return](../../../research/quest-runtime.md#квестовый-вход-в-etherblade-185) for profession 4 and its observed 34 XP and 54 silver bonus. The [observed two-wave battle](../../../research/quest-runtime.md#зачёт-dedicated-practice-713-в-исходном-global) used six small puppets with 10 HP and a stronger puppet with 300 HP. The test layout positions those seven targets around the mounted arrival, gates the second wave on defeat of the first opponent, and uses the ordinary configured attacks. The precise training script and client tutorial prompts remain open.

- The 137, 1982, 705, 183, 1986 and 282 copy routes use mounted conditional
  mission links and scene classes. For 705 the copy scene is 458 even though
  its mounted mission target is 185. The three-target battle (two puppets
  with 40 HP and one with 120 HP) and runner positions are local test settings.
  Each route grants the checked 34 XP and 54 silver.
- Quests 5602, 5603 and 5604 restore the previously checked
  [Tellus sequence](../../../research/quest-runtime.md#сквозной-цикл-labtellus):
  story 293, cutscene 570 and story 294 in copy 605, a five-second timer,
  then trigger 611 in copy 606 with a temporary mount. The recorded rewards
  are 64/103, 43/69 and 93/134 XP/silver with bound Amber 20136 for the last
  quest. The original timer and rewards are retained for the four Earthguard
  professions. The mount moves the rider after entry. Reconnect checks use the
  last mount position sent to the player.
- The 5605 client-accepted Display milestone and its 93 XP/134 silver reward
  follow the [reviewed action](../../../research/quest-runtime.md#aura-of-artifact-после-earthguard-chief).
  The client handles its three-second Display animation. The server checks
  the explicit interaction and location before completion. Quest 5606 uses
  an authored timed Copy600 pickup and delivery sequence (1200 seconds),
  and the mounted 141 XP/183 silver bonus. Original completion remains open.
- The Horse Merchant 916 route and the automatic Guard's Worries 257
  follow the [reviewed transition](../../../research/quest-runtime.md#переход-от-horse-merchant-916-к-guards-worries-257):
  916 awards 28 XP, 40 silver and bound Amber 20136; 257 enters the ready
  stage automatically and awards 42 XP/60 silver only on delivery. The profile
  selects the mounted `NextMisID1` link from 916. The shared merchant route
  supports all four Human professions; applying the recorded Blademaster
  behavior to the other three is an extrapolation. The mounted Winged quests
  899 and 285 use their actual counterpart NPCs and selected `NextMisID1`
  link. Their matching XP, silver and Amber bonus values are checked against
  the Global 1.799 source tables (bundle SHA-256 prefix `4d12c20d6b4e7566`).
  Their progression stages use the Human behavior as an authored
  extrapolation; original client acceptance remains open. Only 916 and 899 are
  selected automatic predecessors; the mounted alternative routes from
  917–921 and 901–905 remain open. The locally selected automatic deliveries
  prevent abandonment to retain the role's reachable progression until their
  native repeat acceptance behavior is established.
- The Beast merchant 910 gives 28 XP/40 silver and bound Amber 20136;
  its automatic successor 273 gives 42 XP/60 silver. The prerequisite OR
  condition for 910 and both bonus values are checked against the Global
  1.799 source tables (bundle SHA-256 prefix `4d12c20d6b4e7566`). The
  merchant and guard stages apply the previously checked Human behavior
  as a local extrapolation. Quest 910 declares all four original
  alternatives: 183, 1986, 1987 and 1999. This ordinary profile admits only
  completed 183 and 1986, leaving the other two pending. The separately
  enabled experimental client-copy profile can also admit completed 1987;
  an incomplete 1999 chain cannot grant the merchant route. Its guard
  delivery uses the selected mounted `NextMisID1` link, with the same
  local abandonment policy as 257 and 285.
- The Clues 222, 223 and 224 actions follow the checked OR conditions and
  source values (0 XP, 75 silver, 20 Spirit and a two-unit action radius with
  a two-second client animation). The [observed 224 route](../../../research/quest-runtime.md#от-guards-worries-257-к-clues-224)
  uses a normal NPC acceptance, an explicit target interaction and a separate
  area delivery. The 222 and 223 stages use this behavior as a local
  extrapolation at their own mounted targets. The profile selects the
  configured predecessors 273, 285 and 257, respectively. Their alternative
  timer routes 272, 284 and 256 remain pending.
- Quest 1977 uses the [observed scripted battle](../../../research/quest-runtime.md#следующая-сцена-191-по-заданию-1977):
  a separate client acceptance after 224, copy 191 with early cutscene 303,
  Giant Beetle 6273 with 1337 HP at the mounted target, then a five-second
  victory return. The return position follows the original trace; the local
  environment ID -1 follows the prior checked local scenario. Its reward is
  116 XP, 167 silver and 10 Spirit. The test uses the same standard attacks
  as the rest of the profile. The monster's source position is resolved from
  the mounted objective and reached by the normal grounded route. The
  behavior was observed for Blademaster and is extrapolated to the other
  Human professions. The original timing between monster death and the
  victory result and the optional loot interaction remain open.
- The layouts for 600, 605 and 606 supply a grounded `story_entry`. The
  matching copy rules select `entry_source: "scene"`. Rebuild both the
  scene and mission profiles together. The catalog still identifies the
  source and destination. A story arrival must pass terrain validation
  without a height fallback.
- The copy layouts for 184 and 394 use explicit unique-floor
  fallbacks because their mounted entry height is outside the navigation
  tolerance. The 184 entry is particularly inconsistent (mounted Y=139,
  selected floor Y=329.18). The floor choices and actor offsets are local
  navigation settings.

The two reward files keep separate sets of bonus references to make local
balance edits independent of the reviewed routes. Both now match the fixed
XP, silver, Spirit, items and permanent titles in the local 1.799.0
`MisBase` and `MisBonus` tables. The server reads these bonuses from the
profile because the mounted CDN lacks `MisBonus`. It validates each used
title against the mounted `TitleData` tables before starting.

| Missions | XP | Silver | Spirit | Permanent title |
|---|---:|---:|---:|---:|
| 321, 341, 361 | 73 | 117 | 10 | 114 |
| 943, 944, 945 | 0 | 100 | 20 | 150 |

The starting bonus file is still a separate test input. The title award
test covers ownership and repeated delivery. It does not measure title
stat bonuses or client rendering.


For the separate Beast and Winged beetle battle experiment, see the
[optional extra battle profile](guide-continuations-beetle-extra-test.md).
The spawn offsets and actor instance IDs are authored for this test. The
layout can instead use `target_mission_id` with an authored server instance
ID, as in 1977, to resolve the target actor and terrain point directly from
the mounted quest objective. The scene preparation command validates these
positions, and the acceptance scenario follows the route to each actor.

## Optional area hand-ins alongside automatic deliveries

Add `guide-continuations-area-rules-test.json` to the `mission_rules` array
and `guide-continuations-area-rewards-test.json` to `starter_rewards`.
Keep the existing rule files, including the automatic deliveries. The
additional rules are local test settings. Each grants one XP and one silver.
The interaction radius of 0.5 is a test value until measured in the client.

| Completed | Manual area interaction | Automatic delivery |
| --- | --- | --- |
| 899 | 901 | 285 |
| 910 | 911 | 273 |
| 916 | 917 | 257 |

For a split, the first link must select the manual action and the second
must match the configured automatic delivery. The area action requires a
giver, matching target and delivery coordinates on the same map, and no
target actor. It uses the mounted type pair (2, 3) and auto-commit flag.
The rule opts in with `turn_in_on_interaction` and `requires_interaction`.
Walking into the area leaves the objective active.

Run `tests/game/acceptance_starts.py -k restart_at_guide` with the combined
profile. The loopback client takes the manual route first, interacts,
checks a duplicate hand-in, then resumes the automatic delivery after
restarting the server. Check the actual interaction signal and rewards
separately before using these rules outside the lab.
