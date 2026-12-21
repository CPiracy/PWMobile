# Experimental client-copy continuation

Use this additional test profile only on a disposable account database.
The ordinary [continuation test profile](guide-continuations-test.md) ends
the Beast profession 0 route after 943 because 1987 is a client-only row.
Its authored OR condition for 910 reports that alternative as pending.
Its mounted links select profession 0 and copy 183. The experimental rule
models a normal NPC acceptance at Guide, actual copy entrance, a three-target
battle, return and separate NPC hand-in. The 34 XP and 54 silver match the local 1.799.0 bonus record. The
40/40/120 HP, actor positions and wave are authored test values. The client-side event 1987
and automatic client progression still require APK acceptance.

The separate profile preserves the other fourteen profession routes. It
explicitly excludes the other Beast practice branches. A completed 1987
also opens the configured merchant 910 through the declared OR condition,
and the ordinary continuations 273 and 222. The 1988 script and
its automatic client follow-ups are still open.

## Add the optional rule to a disposable profile

Prepare the ordinary continuation profile first, including its combined
rewards and eight copy scenes. Copy the four `guide-continuations-client-copy-*.json`
files to the same private working directory. Generate the extra copy by
running this from `prototype`.

```sh
uv run --locked python ../experiments/prepare_mounted_copy_scene.py \
  --cdn-root "$cdn" --layout "$work/guide-continuations-client-copy-layout.json" \
  --output "$work/client-copy-183.json"
```

Merge the explicitly authored rule, combat targets and bonus in new files.
Append scene 183 to a second copy of the map settings, and point a second
continuation overlay at those outputs.

```sh
uv run --locked python - "$work" <<'PY'
import json
import sys
from pathlib import Path
import tomlkit

work = Path(sys.argv[1])


def read(name):
    return json.loads((work / name).read_text(encoding="utf-8"))


def write(name, data):
    (work / name).write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")


rules = read("guide-continuations-rules-test.json")
rules.extend(read("guide-continuations-client-copy-rules-test.json"))
write("rules-with-client-copy.json", rules)
combat = read("guide-continuations-combat-test.json")
combat["targets"].extend(read("guide-continuations-client-copy-targets-test.json"))
write("combat-with-client-copy.json", combat)
rewards = read("starter-rewards-with-continuations.json")
extra = read("guide-continuations-client-copy-rewards-test.json")
if rewards.keys() & extra.keys():
    raise ValueError("Duplicate client-copy bonus")
rewards.update(extra)
write("rewards-with-client-copy.json", rewards)

maps = tomlkit.parse((work / "maps-with-copies.toml").read_text(encoding="utf-8"))
maps["scenario"]["profiles"]["extra_scene"].append(tomlkit.item(read("client-copy-183.json")))
(work / "maps-with-client-copy.toml").write_text(tomlkit.dumps(maps), encoding="utf-8")
profile = tomlkit.parse((work / "guide-continuations-test.toml").read_text(encoding="utf-8"))
profile["scenario"]["inputs"]["starter_rewards"] = "rewards-with-client-copy.json"
profile["scenario"]["inputs"]["mission_rules"] = "rules-with-client-copy.json"
profile["scenario"]["profiles"]["combat"] = "combat-with-client-copy.json"
(work / "profile-with-client-copy.toml").write_text(tomlkit.dumps(profile), encoding="utf-8")
PY
```

Use these new maps and continuation overlay paths in the normal four-city
acceptance profile. The mask and other input paths are the ordinary ones.
The restart scenario verifies completed missions for each configured route
including the experimental branch.
