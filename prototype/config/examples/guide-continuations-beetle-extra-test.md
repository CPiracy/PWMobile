# Experimental Beast and Winged beetle battles

Add this separate test layer to the ordinary [continuation profile](guide-continuations-test.md).
The source quest links, target actor positions and rewards of 1975 and 1976
are checked from the Global 1.799 source tables (bundle SHA-256 prefix
`4d12c20d6b4e7566`). The rewards are 116 XP, 167 silver and 10 Spirit.
The ordinary authored actions use their actual private copies 189 and 190
and actual target actors 6275 and 6274, respectively. All three beetle actors
6273, 6274 and 6275 share level 5 and combat attributes index 90081 in the
mounted NPC table. Their 1337 HP is a local extrapolation from two observed
1977 battles. The local profile uses a manually requested delayed copy and
ordinary battle return, because the source cutscene IDs and victory timing
for 1975 and 1976 remain open. The return positions are the corresponding
mounted target points on the source maps. Source 189 requires the explicit
unique entry floor of 335.82. The standard attack balance is retained.

The profile currently admits Beast professions 6 and 14 and Winged
professions 2, 3 and 8. The separately enabled experimental 1987 route can
open 222 for profession 0, but its further admission would require explicitly
adding 0 to both profession restrictions of 1975. This keeps the ordinary
extra battle profile independent of the client-copy experiment.

## Prepare a disposable profile

First assemble the ordinary continuation profile and eight copy scenes.
Copy the three `guide-continuations-beetle-extra-*.json` files and the two
`guide-continuations-beetle-beast-layout.json` and
`guide-continuations-beetle-winged-layout.json` layout files to the same
private working directory. Generate the two additional scenes from
`prototype`.

```sh
for name in beast winged; do
  uv run --locked python ../experiments/prepare_mounted_copy_scene.py \
    --cdn-root "$cdn" --layout "$work/guide-continuations-beetle-$name-layout.json" \
    --output "$work/extra-beetle-$name.json"
done
```

Merge the explicitly authored rule and combat layer and the reviewed
bonuses into new files, leaving the ordinary profiles intact.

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
rules.extend(read("guide-continuations-beetle-extra-rules-test.json"))
write("rules-with-extra-beetles.json", rules)
combat = read("guide-continuations-combat-test.json")
combat["targets"].extend(read("guide-continuations-beetle-extra-targets-test.json"))
write("combat-with-extra-beetles.json", combat)
rewards = read("starter-rewards-with-continuations.json")
extra = read("guide-continuations-beetle-extra-rewards-reviewed.json")
if rewards.keys() & extra.keys():
    raise ValueError("Duplicate extra beetle bonus")
rewards.update(extra)
write("rewards-with-extra-beetles.json", rewards)

maps = tomlkit.parse((work / "maps-with-copies.toml").read_text(encoding="utf-8"))
for name in ("beast", "winged"):
    maps["scenario"]["profiles"]["extra_scene"].append(tomlkit.item(read(f"extra-beetle-{name}.json")))
(work / "maps-with-extra-beetles.toml").write_text(tomlkit.dumps(maps), encoding="utf-8")
profile = tomlkit.parse((work / "guide-continuations-test.toml").read_text(encoding="utf-8"))
profile["scenario"]["inputs"]["starter_rewards"] = "rewards-with-extra-beetles.json"
profile["scenario"]["inputs"]["mission_rules"] = "rules-with-extra-beetles.json"
profile["scenario"]["profiles"]["combat"] = "combat-with-extra-beetles.json"
(work / "profile-with-extra-beetles.toml").write_text(tomlkit.dumps(profile), encoding="utf-8")
PY
```

Use these new maps and continuation overlay paths in the normal four-city
acceptance profile. The mask and other input paths are the ordinary ones.
The restart scenario exercises the early exit and another delayed entrance,
normal combat, checked return, and separate reward delivery for each added
route. Original client acceptance of these two local battle profiles remains
open.
