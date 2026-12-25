# Launch a local exercise from TOML

Put your startup settings in `server`. Keep authored test fixtures in
`scenario`. A normal launch needs no scenario. These tables follow the same
[merge and edit rules](README.md) as other settings. File names have no
meaning. Do not put personal files, generated databases or client data in
Git or a directory served by the CDN.

## Run the examples

Copy [world.toml](examples/world.toml) into a private work directory.
Install `pwm` first. Change to that directory.

```sh
python -m pwm.config.convert check world.toml
pwm --config world.toml
```

The example opens an HTTP listener on a free port and creates `local.db`.
It enables local registration for this isolated exercise. Disable registration
when you supply an account file or configure an access key.
Stop the server before starting another exercise. For a TCP listener,
copy [listener.toml](examples/listener.toml) alongside the first file.
Supply your own local `mask.bin` next to it.

```sh
python -m pwm.config.convert check listener.toml world.toml
pwm --config world.toml --config listener.toml
```

All 47 profile options accept a file path or a typed inline value.
`check` validates the inline fields, including nested scene settings,
before the server starts. It does not open the database or external files.
For a path it checks only the reference. At startup both paths reach the
same game loaders. Those loaders resolve client resources and check
game rules and dependencies between profiles. Passing `check` alone
does not establish that the client can play the scenario.

## Choose the starting scene for a new character

Group professions with the same starting location in a scene profile. Use
the primary scene for the default and add one table per additional location.
The following example uses illustrative IDs and replaces the scene section
in the listener example.

```toml
[scenario.profiles.scene]
class_id = 11
spawn = [1, 2, 3]
start_professions = [1, 2]
intro_cutscene = 8122

[[scenario.profiles.extra_scene]]
class_id = 41
spawn = [5, 6, 7]
start_professions = [4, 9]
intro_cutscene = 8123
```

A profession can occur in only one starting scene. Match arenas and wedding
venues that redirect players on login cannot be assigned to professions.
Unlisted professions use the primary scene and its optional introduction.
Each automatic starting mission must belong to the starting scene of every
profession it lists. The server saves the scene and position during character creation.
It sends the optional introduction once after entering that scene. Selecting
an existing character restores the saved location without replaying the
introduction, even if the first connection ended before playback finished.

For terrain checks, set `ground_poles`, `derive_spawn_height = true` and
`require_ground_contact = true` on each participating scene. Supply the
height of the intended surface at the selected X and Z. On a single surface
the height hint must be within one grid step. A rounded map label can fall
outside this range.

## Load local map sources

With `profession_cdn_root`, the server reads mounted SceneClass tables and
`SubResPackage/Map`. It appends original local sources in ID order after the
authored scenes. Each source must have Type 1, IsOriginalWorldLoad 1,
CopySceneID 0, SourceSceneClass equal to its ID and BlockID 0.
This rule excludes derivatives, remote blocks and on-demand copies.
It does not establish access rights or schedules.

An authored scene takes precedence for its class. For each additional map,
the server uses Entry coordinates and requires a unique terrain file by
case-insensitive basename. A missing file, ambiguous match or invalid entry
requires an explicit scene profile. The server reuses grids by resolved path.
A private home template is never a substitute for a public source.

To load a reviewed local variant, set `local_derivatives = [21]` in
`[scenario]` or pass `--game-local-derivatives 21`. Replace the example ID
with a variant whose SourceSceneClass points directly to a local primary
source. The same type, load, copy and block requirements apply. The variant
reads its own Entry and Safe coordinates and can reuse the primary grid.
Each ID must be unique and separate from authored scenes. This selection
requires mounted discovery and does not create portals or grant access.

To run a focused test, set `authored_scenes_only = true` in `[scenario]` or
pass `--game-authored-scenes-only`. This also supports partial mounts with
only profession and recovery data. Full acceptance still checks the source
list and reports missing maps or a missing mounted SceneClass.

## Limit wall sliding on a grounded map

Set `max_slide_grade` in the scene profile to a ratio from 0 to 1.
The default of 1 allows a height change of at most the distance moved
along the free axis. Use 0 for level surfaces only. This setting applies
to a blocked diagonal walking step of at most one grid cell. It does
not change ordinary path validation or the character's facing.

The server keeps the requested displacement along the only open axis
and obtains the height from the supporting floor. It checks the return
path, the saved point and the rounded reply. Ambiguous corners, water
cells and restricted rooms do not qualify. The server reports a successful
partial move as `game_wall_slide` after the position is saved.

## Set a fallback for a map without a usable recovery point

For scenes with `require_ground_contact = true`, the world loader reads
`Safe_x`, `Safe_y` and `Safe_z` from the localized SceneClass tables under
`profession_cdn_root`. The loader checks the floor, saved position, client
rounding and at least one reversible half-unit step along X or Z. A single
unconditional floor can correct a stale catalog height. Overlapping floors
require an exact height. Conflicting translations stop the load.

Set `safe_point_fallback = [12.5, 23.0, 7.5]` inside the affected scene or
private template only if its mounted point is missing or unusable. Replace
the example with coordinates verified on that map. The fallback uses the
normal entry height tolerance. The loader prefers usable mounted data.
Changing this setting leaves character creation and saved positions intact.
For an unusable mounted point, the `acceptance_recovery` event includes
`catalog_error` even if the configured fallback passed. Check the floor,
restoration, correction precision or reversible steps as indicated.
For Stuck, the server reads the preparation time in milliseconds from
`SkillXmlBase` row 9009, field `LoadTime`. When the table or row is absent,
set `recovery_cast_fallback_ms` under `[scenario]` to the duration verified
in the client. The equivalent CLI option is `--game-recovery-cast-fallback-ms`.
The mounted row takes precedence. Invalid or conflicting rows stop startup.

Full profile validation emits one `acceptance_recovery` event per scene
that requires ground contact. The `catalog` field reports `missing`,
`unusable` or `usable`. The `source` field reports `catalog`, `fallback`
or `none`. A usable fallback does not hide a rejected catalog position.

A minimal launch permits missing recovery data. Full acceptance reports
missing points on grounded scenes and a missing duration when a point is
configured. Verify the progress bar in the client. Start Stuck, move during
the countdown and check that the position stays put after movement ends.
Then start Stuck again and wait without moving. Verify the destination after
reconnecting. A valid point alone does not enable Stuck in restricted rooms.

## Select the character name dictionary

Set `random_names` under `[scenario.inputs]` to the mounted path of one
localized `RandomNames_JD.txt` table. The legacy flag is
`--game-random-names`. The table is read once per server launch. Missing
or incomplete files fail startup and the acceptance check. Omit the
option to use the small built-in laboratory dictionary. The server never
chooses a different language from the mount on its own.

The local generator pairs groups 3 and 4 for the first list and 1 and 2
for the second. It filters occupied names and duplicate suggestions by
normalized spelling. A suggestion reserves no name. Character creation
still checks availability in its own transaction.

## Configure public scene lines

For an ordinary open scene, set `extra_lines` to the number of additional
public instances. The configured `instance` is the primary one. Omit
`extra_lines` to keep a single instance. Additional lines use consecutive
instance numbers after the primary one and share that scene's geometry
and authored actors. Player visibility and shared target health are scoped
to the assigned instance. Character progression follows the role.

Set `line_limit` to a positive player count to restrict switches into each
additional line. A pending transfer reserves a place until assignment or
failure. The primary line remains open. Omitting the limit leaves switches
unrestricted. Reconnecting to an existing position is independent of the
switch limit.

The local server can switch a confirmed role to an enabled line through
`GlobalGameServer.switch_public_line`. Its saved position and line are
restored on selection. If that line is removed, a valid saved position
is reused in the primary instance. This server operation does not define
a client Switch CH request. Dungeon and other authored admission routes
use their existing separate instance rules.

## Isolate temporary group rooms

On the source scene, set `phoenix_readiness = true`. With neither a roster
nor a party size this opens only the ready check.

- Set `party_instance_size = 3` to admit complete teams of three from
  the current world. Every participant must meet the level requirement,
  belong to the same party, be present and confirm readiness.
- Set `phoenix_admission_roles` to restrict the eligible characters.
  By default the listed characters enter as one team. With six named
  characters, set `party_instance_size = 3` to admit two independent
  teams of three. Named rewards require the same admission list.

For a reward on the admission map, set
`copy_reward = { role_ids = "participants", item_id = 11002, quantity = 1, grant_on_clear = true }`.
Use a configured bag item and enable timed copy progress. The server
checks membership in that particular room before each grant. Each
participant can claim once per visit while still assigned to the room.
Automatic grants run for connected participants when the outcome is
published. Returning to the original map ends the claim window.

The destination's configured `instance` is a lower bound for new numbers.
The world database retains the highest issued number. Each new admission
uses the next positive signed 32-bit number. A restart or reconnect keeps the
same number. At 2147483647 further allocations fail. Use a persistent database
to keep this guarantee across restarts. Fixed public maps retain their own IDs.

Use `party_floors = [91]` on the same admission scene to include map 91
as an additional floor. Reserve a map with no saved public characters.
Register that map as an extra scene with an exit to
the world of origin. Do not assign starting professions or a separate
deadline to the floor. Server transfers between the entry room and a listed
floor preserve the instance number, admission deadline and return point.
This option defines membership in a visit. It does not create portals.

A shared victory portal on the admission map can use the live roster even
without a reward. Leaving and rejoining a party does not renew access to
that visit. Movement and loot require current participation on each floor.
Leave remains available after the deadline or a membership change.

Each member keeps a separate world location until return. A removed room,
expired deadline, completed run or lost membership sends the character back
on selection. Return to the recorded coordinates whenever they remain valid.
If the terrain no longer supports that point, use the verified recovery point
on the same original map and instance. Do not select another instance or use
the creation position. If the map or instance is unavailable or neither point
is usable, keep the visit and retry after restoring the profile. A failed
write also preserves the visit. Older saves without a recorded visit cannot
recover an unknown origin. Finish old runs before enabling group admission
on an existing world.

## Reopen a local lesson world

The Android lesson reads the scene tables from `world.toml` in the lesson
folder or from an explicit `--config` path. Include the primary scene and
all extra scenes used by the characters. The old `PWM_LAB_SCENE` override
is no longer used. A missing primary scene is a configuration error.

For a persistent exercise add `database = "lesson.db"` under `[server]`.
Use a dedicated private lesson database. Relative paths start at the TOML
directory. The lesson creates the test account and optional roster only
when it creates the file. Omit the database setting for disposable runs.
Listener ports and other lesson-specific settings remain separate.

If a saved ordinary map is absent, selection fails without overwriting the
saved position. Restore that scene to the profile before trying again.
Changing the spawn alone leaves saved positions valid on the same terrain.
For saves from older versions, reopen the character with the original spawn
before changing it so the server can upgrade the saved terrain fingerprint.

## Convert an existing launch

Run the converter from the same directory as the original command. Pass
only the standalone launch options after `--`. The output must be new.

```sh
python -m pwm.config.convert migrate lab.toml -- --state local.db --allow-registration --port 0 --game-port 0 --game-scene scene.json --game-send-mask-file mask.bin
pwm --config lab.toml
```

The command stores paths relative to the generated document when possible.
It does not read the referenced resources. To embed authored profiles,
repeat `--inline` with the profile names below. Review their contents first.
Never select a downloaded catalog or a file containing secrets.

```sh
python -m pwm.config.convert migrate own.toml --inline scene --inline quest -- --state local.db --allow-registration --game-port 0 --game-scene room.json --game-quest exercise.json --game-send-mask-file mask.bin
```

An explicit JSON null inside a profile uses `{ json_null = true }`.
For example, a mission with an explicit null prerequisite may start a
separate branch. An omitted prerequisite may follow the previous mission.
The converter reserves `json_null` for this distinction in profiles that allow nulls.
In `scenario.profiles.vouchers`, keys are voucher codes. The code `json_null`
can have an integer amount such as 1. A boolean amount is invalid.
To replace an existing scalar with an explicit null in the editor, assign
`NullMarker(json_null=True)` from `pwm.config.profile_fields`. You can restore
the scalar later. Python `None` means the field is absent. Use a new document
for structural edits such as replacing a section and its comments with null.

The following mapping covers all 90 options. Replace hyphens
with underscores and remove the initial `game_` within `scenario`.
For example, `--game-world-chat-cooldown 0` becomes
`world_chat_cooldown = 0` under `[scenario]`. Use `true` for a switch.
Explicit options after the launch separator override a configured value.
A repeated `--game-extra-scene` replaces the complete array.

| Table | Count | Values |
| --- | ---: | --- |
| `server` | 4 | `--state` becomes `database`, `--port` becomes `api_port`, plus `game_port` and `allow_registration`. The management CLI also supports `cdn_root` and `cdn_port`. |
| `scenario` | 34 | Boolean flags, numbers, reviewed guide delivery limits and feature thresholds. Keep test credits and lab switches out of routine launches. |
| `scenario.inputs` | 11 | Paths only for `profession_cdn_root`, `random_names`, `starter_rewards`, `accounts_file`, `tls_cert`, `tls_key`, `schemas`, `send_mask_file`, `bag_data`, `mount_skins` and `knapsack_catalog`. |
| `scenario.profiles` | 47 | A path to an existing JSON file or the authored data as a table or array. |

See the [option inventory](../../research/toml-registry.md) and
[typed fields](../src/pwm/config/scenario.py). For a machine-readable list,
run the following in the installed environment.

```python
from pwm.config.scenario import Inputs, Profiles, Scenario, argument_name

for group in (Scenario, Inputs, Profiles):
    for name in group.model_fields:
        if name not in ("inputs", "profiles"):
            print(group.__name__, name, "--" + argument_name(name).replace("_", "-"))
```

## Set chat energy costs

World text messages cost 10 energy and BigWorld text messages cost 20 by
default. The chat energy profile supports the following settings.

```toml
[scenario.profiles.chat_energy]
world_cost = 10
bigworld_cost = 20
daily_amount = 100
daily_min_level = 15
limit = 5000
per_activity_point = 1
```

Daily replenishment applies from the configured minimum role level. The
limit bounds the energy balance, and each activity point replenishes the
configured amount. Omitted values keep their defaults. For a free text chat
exercise, explicitly set `world_cost = 0` and `bigworld_cost = 0` here.
The legacy `--game-chat-energy` option accepts an equivalent JSON profile.

## Source paths and precedence

Paths in TOML belong to the file containing the key. An inline scene's
`ground_poles` and an inline chat profile's `relay_directory` follow that
rule. A referenced JSON scene keeps terrain relative to the original JSON.
Legacy options on the command line and a relay directory inside external
JSON keep the original working directory as their base.

A single `extra_scene` array may include both paths and authored scenes.

```toml
[scenario.profiles]
extra_scene = [
    "room-12.json",
    { class_id = 13, spawn = [4, 5, 6] }, # Second exercise
]
```

To return to the previous launch, use the original flags with the
original profiles. The converter leaves the inputs in place.

## Read character starts from mounted resources

Set `scenario.inputs.profession_cdn_root` to the local directory containing
`UpdateResPackage`. Relative paths use the directory of the defining TOML
file. In each inline starting scene, keep the map key, terrain path and
intro cutscene. Set `spawn = "cdn"` and omit `start_professions`,
`player_data_ids` and `derive_spawn_height`. Other maps may still use
ordinary numeric spawns.

At startup the server reads every available
`UpdateResPackage/ResData/*/Table/ProfessionConfig_Com_JD.txt` and compares
profession IDs, map assignments, coordinates and both model IDs across
localizations. Each starting map needs one unambiguous start. Changes take
effect on restart. A saved position takes precedence on return.

When the table supplies `OpenCreate0`, `OpenCreate1` and `ValidSex`, new
characters require both an open creation flag and a supported model
(0 or 1 for a single variant, 2 for either). The check happens before
reserving the name. Saved characters can still select a model that has
since closed. Legacy tables without all three columns retain the old
behavior. Providing only some of these columns is an error.

Use `spawn = "cdn-surface"` only for a reviewed map where the table height
is unreliable. This requires exactly one base surface at the supplied X/Z
and preserves the normal checks for conditional terrain. City of the Lost
needed this mode during the four-city check. Other maps use the table
height as a hint with the normal one-cell tolerance.

### First guide objectives

Set `scenario.inputs.starter_rewards` to a local JSON object indexed by
bonus ID. Each value needs `experience` and `silver` and may include
`skill_soul` and `items`. The mounted update tables contain bonus references
but may lack the reward amounts. Keep this input outside the repository.

This mode requires mounted profession starts. You can also supply an
authored quest chain with distinct mission IDs. Its first mission remains
independent unless it names a starter in `prerequisite_id` or
`prerequisite_any_of`. Subsequent entries retain their normal ordering.

The server reads the profession's initial mission, objective,
turn-in location and guide from the available localized `ProfessionConfig_Com`,
`MisBase`, `MisDictionary` and `NpcAttr` JD tables. The initial objective
must be a server-side type 2 with logic 5. An off-surface target can snap to a
single unconditional surface within two grid steps. This adjustment applies
only to the objective. Movement validation stays unchanged.

New characters receive the initial mission automatically. A character
created before missions were enabled can explicitly accept its profession's
starter in the starting scene after confirming entry, provided the character
has no recorded mission progress. Reloading a profile does not assign a
mission on its own. Existing progress is preserved. The loader does not
infer subsequent quests or grant rewards for incomplete objectives.

Use `experiments/prepare_starter_rewards.py` with `--cdn-root`, a local
`--bonus-rows` JSON object of decoded MisBonus rows keyed by ID, one
`--profession` per selected ID and an `--output` path outside Git.

### Load reviewed guide deliveries

A regular starter launch includes no unverified continuation. For an
independently checked admission rule set `scenario.guide_delivery_limits`
to a list of positive `LimitID` values. On the command line use
`--game-guide-delivery-limits` followed by the same integers. This declares
that **one** of the directly linked predecessors must be completed and no
additional condition applies. Verify that rule before adding its ID.
Supply fixed amounts under their `BonusID` in the same `starter_rewards`
file. Use separate files for synthetic amounts during acceptance.

The loader follows `NextMisID0` from the localized tables and registers
the deliveries in dependency order. A delivery must use a server-side
type 2, logic 3, ground objective with the same guide for acceptance,
target and turn-in. The guide keeps its dialogue radius. The objective
uses the current 0.5-unit reach and the scene's contact check. Progress
requires a real step. Turning in twice cannot grant the reward twice.

Startup rejects incomplete, cyclic or conditional predecessor paths,
contradictory locales, scripts, ambiguous contacts and missing reward
references. Keep other mission types in their own verified profiles.
Run `--check-acceptance-profile` to see which branches are still missing.
With the acceptance inputs mounted, the `restart_at_guide` case in
`tests/game/acceptance_starts.py` also reconnects after each accepted
delivery and checks the resulting balance.

### Configure authored continuation rules

Both `starter_rewards` and `mission_rules` accept a path or a nonempty
array of paths in TOML. Relative names resolve from the TOML file that
declares the array. Author new documents in commented TOML and use a
single `rules` array of tables or a single `rewards` table, respectively.
Existing JSON rule arrays and reward objects are also accepted, including
mixed-format path lists.

```toml
[scenario.inputs]
starter_rewards = ["starters.json", "verified-bonuses.toml", "lab-bonuses.toml"]
mission_rules = ["guide-rules.toml", "practice-rules.toml"]
```

A rule document can contain multiple `[[rules]]` entries. The action and
other nested fields use the same validated structure as the JSON format.
For example:

```toml
# Synthetic example: complete an explicitly authored immediate objective.
[[rules]]
limit_id = 101
logic_id = 201
[rules.action]
complete_on_accept = true
```

A fixed reward document uses numeric bonus IDs as table keys:

```toml
# Synthetic example: fixed virtual reward.
[rewards."301"]
experience = 5
silver = 7
```

Declare each path array in one TOML file. Repeating its key in another file
does not append entries. The loader rejects duplicate document fields,
unknown TOML root sections, duplicate uniform limit IDs, repeated mission
selectors, overlapping
uniform/explicit selectors and overlapping bonus keys. It
resolves prerequisites across the combined rules before opening the world.
Keep test values in a separate file so you can replace them independently.
The single-file CLI options still accept one path each.

Set `scenario.inputs.mission_rules` to a separate local TOML or JSON file
(or use `--game-mission-rules`) together with `starter_rewards`. The file contains
explicit rules matched by `LimitID` and `LogicID0`. A continuation admits the
role after any directly linked predecessor has been turned in. The loader
checks all languages and requires every selected predecessor to have a
server profile, including explicitly configured client milestones. It uses existing grounded acceptance and delivery contacts
on the starting map. The optional profession branch settings below admit
selected copy routes from conditional source columns.

For an independent side job, set `open_at_npc = true` together with an
explicit `mission_id`. The catalog must have no incoming link. A normal
continuation omits the flag and keeps its dependency. Both forms require
manual acceptance and delivery on the same map, grounded NPCs and no
script. A positive target NPC must identify the delivery contact. Use
`complete_on_accept = true` for a dialogue or handoff (4, 3), or specify
`countdown_seconds` for a delayed job (4, 12). The role receives payment
only on turn-in. Neither form starts at character creation.

When a numeric limit matches multiple source rows, include `mission_id`
with the rule's `limit_id` and `logic_id` to choose one exact mission.
Write a separate explicit rule for each additional chosen mission. A
selector is also valid when its limit has only one source match, so an
existing explicit rule remains valid if the catalogue removes another
row. The loader requires the selected mission's exact limit and logic
references. It does not choose between source rows or author missing rules.
A uniform rule without `mission_id` still requires one unambiguous limit;
it cannot share a limit with any explicit rule in the same profile.

The [synthetic rules](examples/authored-mission-rules-test.toml) and
[fixed rewards](examples/authored-mission-rewards-test.toml) are tested
together against a small, locally authored catalog. Its continuation
references are illustrative:

| Mission ID | Predecessor | LimitID | LogicID0 | BonusID | Action |
| --- | --- | --- | --- | --- | --- |
| 7101 | 831 | 910101 | 920101 | 930101 | Immediate |
| 7102 | 7101 | 910102 | 920102 | 930102 | Wait (7 seconds) |
| 7103 | 7102 | 910103 | 920103 | 930103 | Reach target |

The [synthetic authoring plan](examples/authored-mission-plan-test.toml)
contains five explicit assignments and includes authored loot and copy
actions. It is tested through the compiler and overlay validation.

Use these files as authoring examples. Replace the reference IDs with
those of your own compatible catalog and keep the original starter
rewards in the reward list. The synthetic values do not establish any
matching route in another catalog.

If a continuation has no positive bonus reference, an author can provide
a fixed local `fallback_reward` in its rule, for example
`{"experience": 2, "silver": 5}`. Both amounts are required. Optional
`skill_soul`, `items` and `title_id` use the ordinary mission reward
formats. A positive bonus reference still requires the separate fixed
reward profile and rejects an inline fallback. An optional positive
`bonus_id` on an authored rule verifies that the selected catalog row still
uses that reward reference. It cannot be combined with `fallback_reward`.
Rules without an expected bonus ID retain their ordinary reward lookup.
No reward is generated implicitly for an absent reference.

For a defeat objective, author the required count and credit per defeat.
Supply enough distinct private opponents. Each spawn has a local server ID
and an X/Z offset relative to the mounted target location. The loader
resolves that location to the navigation surface, registers the actors
using the mounted NPC attributes, and rejects duplicate or insufficient
spawns. Configure each of those server IDs as a private combat target in the
normal `scenario.profiles.combat` settings. Keep the reward under the mounted
`BonusID` in `starter_rewards`. This example uses illustrative IDs.

```json
[{"limit_id": 12, "logic_id": 34,
  "action": {"loot": {"count": 2, "per_defeat": 1,
    "spawn": [{"server_id": 100001, "offset": [0, 0]},
              {"server_id": 100002, "offset": [1, 0]}]}}}]
```

A ground movement or interaction is selected with an action such as
`{"reach": {"point": "target", "radius": 0.5, "requires_interaction": true}}`.
Guide deliveries to the same contact set `action.allow_npc_talk` to true.
A character already within both radii can also reach the objective by
speaking to the assigned NPC over a valid ground path. This updates the
objective once. Turn-in still checks eligibility and grants the reward.

Use `delivery` when the quest objective is the mounted delivery position.
A delivery without an NPC requires an interaction there. For an authored
alternative to a script or event, supply its mounted `script_id` or `event_id`
explicitly in the rule. The loader checks those references against the
catalog. It implements the authored ground activity through the normal
mission engine. External scripts and events stay outside this flow.

Select `{"complete_on_accept": true}` for a reviewed delivery objective
whose completion is recorded at acceptance. The normal NPC hand-in still
commits its rewards separately. This action requires a server delivery type
and a registered delivery NPC.

A reviewed countdown objective uses `{"countdown_seconds": 5}` and the
normal NPC hand-in. The timer survives a restart and early delivery is refused.
Removing the countdown from the loaded profile stops timer reconciliation
for that mission. A saved deadline is retained if its countdown is restored.

For a battle or scripted copy, use the existing `action.copy_scene` format,
including the destination, admission profession and minimum level, excluded
quests, configured defeat targets or ordered events, and return position.
Use `profession` for one class or `professions` for an explicit list of
classes. Provide a normal additional scene profile for the destination with
checked ground, the mounted arrival and the matching `exit_to`. The loader
checks all admitted professions against the predecessor route. Supply
`return_point` as `giver` or `delivery` to derive a grounded return from the
corresponding catalog contact, or set `return_position` explicitly.

The loader checks the mounted target and copy routing fields. If the mounted
mission target is missing or differs from a separately established copy route,
set `mounted_target_scene` to the actual catalog value and document the
selected destination. If the mounted entry height is unusable, a local copy
layout can specify the unique surface height as `spawn_height_fallback`.
The scene preparation command rejects ambiguous surfaces. For a known
mission target, its actor layout can use `target_mission_id` and an authored
`server_id` to resolve the actor data and ground point from the mounted
objective. This supports targets reached along a longer navigable route.

A profession branch requires `branch = {"column": "NextExampleMisID0",
"profession": 4}` in its JSON rule. Select the actual incoming column and
the reviewed profession mapping. The copy's admission profession must match
this mapping and be reachable from the loaded predecessor route. If a
conditional branch lacks an explicit mapping, disagrees with the source,
or leads through an unconfigured client-only predecessor, the load fails.

For a separately reviewed OR condition, `prerequisite_alternatives` lists
all source predecessor mission IDs, including branches whose server profiles
are still missing. The loader checks that this list matches the entire
incoming `NextMisID0` set. It admits the roles that completed one of the
configured predecessor routes and reports those available and pending IDs
on each load. At least one route must be configured. A client-only predecessor
only participates after an explicit server profile has been enabled for it.
Ordinary rules without this declared OR condition still require all mounted
predecessor profiles.

A client-only interactive milestone with a mounted client-accept action and
no NPC acceptance can be selected explicitly using `client_accept`, with
its `logic_id`, `min_level`, and `profession` or `professions`. Configure the
real grounded interaction and NPC hand-in before linking any server quest
through this milestone. Its client-side display animation is independent of
the server interaction.

An automatic delivery without an acceptance NPC uses `automatic_from` to
select the known incoming quest links explicitly. For example, the following
illustrative rule selects one mounted alternative and creates its reward-ready
objective at the predecessor's separate successful hand-in:

```json
{"limit_id": 34, "logic_id": 12,
 "automatic_from": [{"mission_id": 56, "column": "NextMisID1"}],
 "action": {"complete_on_accept": true}}
```

Each selected predecessor must be loaded and that exact generic link must
point to the target in the source. It must have no other automatic target.
The target must have `AutoAccept` enabled and `AutoAcceptTrigerType` set to
1 in the catalog, with no acceptance NPC and a normal delivery NPC. This explicit selection leaves the catalog's
other unconfigured paths open for future implementation. The automatic
objective and its predecessor reward commit together; its own reward still
requires separate delivery. A locally authored automatic delivery cannot be
abandoned until the native route for repeat acceptance has been established.

A client-only target-area action with a mounted acceptance NPC can be
selected explicitly using `client_action: true`. It requires an authored
`reach` of the mounted target with an explicit interaction and no mounted
NPC or delivery contact at that target. The server stages completion on the
interaction and requires a separate turn-in inside the same grounded area.
If the mounted action has `AutoComit=1` and a matching positive event
reference, explicitly set `turn_in_on_interaction: true` and `event_id` in
the rule. The server then turns the quest in on a validated interaction,
including any explicitly configured automatic successor. Omit the option for
separate delivery. A client-created object with a positive mounted target ID
also requires `target_kind: "object"` in the `reach` settings. It is allowed
only for this automatic interaction, on the mounted target scene, with an
existing `NpcAttr` row and an authored radius equal to its `DialogRadius`.
The object is not registered as a server NPC; an existing NPC with the same
data ID in that scene is rejected.
Its client-side action duration remains a client responsibility.

A manually requested server copy without a mounted acceptance NPC uses
`client_accept` with its logic ID, minimum level and profession restriction.
The authored copy must have matching profession admission, a checked return
and either scripted events or real defeat targets. Without scripted events,
entry is delayed until the ordinary copy request. Its acceptance, entry,
event acknowledgements, battles and return use the existing mission copy
engine.

For an experimental client-only NPC copy, use `client_copy = true` in the
JSON rule. This opt-in requires the mounted client-only flag, an explicit
profession branch, a normal copy objective, separate NPC acceptance and
hand-in, and matching script and event references. Use this in a separate
profile to preserve the normal quest set in regular worlds.

Use a separate local continuation profile and reward file for authored or
provisional rules. Checked source values and test balance decisions should
remain identifiable. Full catalog acceptance still reports every missing
server mission independently of the selected rules.

### Require ordered observations on a public map

Use `action.observe_sequence` for two or three distinct grounded areas on the
same public map as the acceptance and report NPCs. Each area needs `position`,
`radius`, and a positive `seconds` duration. Give the mission a manual report
and keep `can_abandon` disabled.

A checked ordinary movement step starts the current stage. A heartbeat confirms
it once the configured duration has elapsed at the same saved position. Movement
or a scene change clears an unfinished wait. The quest snapshot includes the
number of confirmed stages, and the final stage enables the normal NPC report.

### Check the source of quest loot

For each `action.loot` objective, `--check-acceptance-profile` looks for
a private combat target with the requested NPC data ID in that scene.
Shared targets skip individual quest credit. If the target requires another
active quest, at least one route must allow both quests to be active
together. The check reports the quest, scene and missing NPC. It verifies
a possible source only. The number of available kills and the route to
the target still need a gameplay test.

### Same-guide continuations

Choose one overlay for the [four-city restart test](README.md#repeat-the-four-city-check).
Use [guide-deliveries.toml](examples/guide-deliveries.toml) with the
reviewed local profile for limit 254. Its reward file must include the
initial missions and the reviewed bonus. For disposable tests only,
[guide-deliveries-test.toml](examples/guide-deliveries-test.toml) also
selects 270 and 281 using test conditions and unverified reward amounts.

Copy one example into your private configuration directory. Keep both
reward files outside Git. Set `scenario.inputs.starter_rewards` and
`scenario.guide_delivery_limits` only in that overlay. Pass the base
profile and overlay as separate `--config` arguments, or include both
paths in `PWM_ACCEPTANCE_PROFILE` when testing.

To prepare the test file from the reviewed local rewards, run the following
command in the private directory. It preserves any existing local values
and refuses to overwrite an existing output.

```sh
python - <<'PY'
import json
from pathlib import Path

rewards = json.loads(Path("starter-rewards-verified.json").read_text(encoding="utf-8-sig"))
if {"270", "281"}.intersection(rewards):
    raise ValueError("A local value already exists for a test bonus")
rewards.update({
    "270": {"experience": 1, "silver": 3},
    "281": {"experience": 2, "silver": 4},
})
with Path("starter-rewards-synthetic.json").open("x", encoding="utf-8") as output:
    json.dump(rewards, output, indent=2)
    output.write("\n")
PY
```

Run the `restart_at_guide` test against the selected profile. The separate
full acceptance check still reports gaps in the later branches.

## Additional terrain for short steps

For a ground-contact scene, set `ground_mesh` to a local JSON path or a
list of paths alongside `ground_poles`. Paths resolve relative to the
file defining them. All parts must identify the same scene and contain
valid, nonempty geometry. The server checks their combined faces,
including any obstacles. Generate the files outside the repository with
`experiments/prepare_mesh_ground.py` from explicitly reviewed colliders
for this map. The scene class must match. Regenerate it when terrain
changes. Keep the same input mounted for reconnects.

The server checks POLE first. A rejected short step can use a continuous
chain of upward-facing triangles sharing full edges. Each coordinate
change and the vertical tolerance are capped at one grid step. A hole,
water or a conditional interval disables this extra check. Every contact
along the segment must belong to one connected surface.

For a lower passage under stacked geometry, include both the walkable
floor and the overhead structure in the configured input. A continuous
downward-facing roof must cover the entire step inside the mapped height
limit. A nearby upper layer, wall or gap blocks the fallback. The server
checks saved positions against the same geometry after a restart.
Scenes without a mesh retain the original behavior.

## Daily credit for solo admission

Use one objective per Activeness profile. Select `solo_admission` to credit a
successful first-floor entry, `copy_completion` for a mission victory, or
`defeat` for a target defeat. The example uses a local milestone item that
must exist in the bag catalogue.

```toml
[scenario.profiles.activeness]
minimum_level = 27
solo_admission = { scene_class = 242, activity_id = 35, points = 5, limit = 1 }
reward = { award_index = 1, required_points = 5, item_id = 9, quantity = 1 }
```

The world must register that scene as a solo entrance. Admission, arrival
and credit commit together. Reconnecting to an existing run, changing floors
or entering after the daily cap gives no extra points. The calendar uses
one daily counter per role. Change the objective at a day boundary or use
a fresh test database to avoid carrying progress between objectives.

## Deferred entrance after automatic acceptance

An automatic follow-up with prerequisites can set
`action.copy_scene.entry_area = { position = [12.5, 3.0, 7.5], radius = 2.0 }`
in its mission definition. Use coordinates in the source scene. The
server verifies the center against the source ground and checks the
saved position on entry. Omit the area to keep the existing route.
NPC acceptance, client acceptance, immediate entry and dedicated solo
challenges do not use this option.

For a first floor with dedicated admission, accept a defeat objective
without scripted entry events. Only the challenge enters the floor.
Defeating the targets completes the objective and leaves the character
on the floor. Leave the instance to turn in the mission in town.

## Select storefront data

Resolve item references against `scenario.profiles.bag.items`. Set
`scenario.inputs.bag_data` to the mounted item table directory to read
`CommonItem_JD.txt` and `UsableItem_JD.txt`. A catalogue still needs
an explicit assortment. An item in a table alone does not open a shop.

| Storefront | Server configuration under `scenario.profiles` | Selection and availability |
| --- | --- | --- |
| NPC vendor | `shop` and optional `economy.shop` at the document root | Vendor, scene, slot, currency and purchase limit |
| Mall | `mall` | Sale dates, discount dates and stack price in game currency |
| Exchange | `exchange` | Items, costs and daily limits |
| Token shop | `token_shop` | Selected version, sale dates, level and token limits |
| Common limited shop | `common_limit_shop` | Shop and tab, minimum level, expiry, optional rotation and weekly quota |
| Timed Offer and Time Store | `limit_shop` | Versioned daily offers with independent sale windows and an optional maximum level |
| System market | `system_market` | Categories, ordered item references and page size |
| Personal stalls | `market` | Player listings, separate from the system market |

Use the [catalogue source report](../../experiments/catalog_source_hints.py)
to distinguish references in `StaticSystemshop`, `YuanBaoShop`,
`ExchangeShop`, `TokenExchangeShop` and `ActivenessShop` from enabled
offers. The report lists candidates, without activating sales. Keep
the separate real-money catalogue disabled for acceptance.

### Configure virtual currency exchanges

The acceptance [example](examples/acceptance.toml) uses rates from the
three currency previews. Only the local wallet is involved. Keep
`scenario.recharge_catalog` off and omit `test_recharges`.

```toml
[scenario.profiles.currency_exchange]
rate = 10
fee = 0
allow_silver_ingots = true
allow_gold_ingots = true
gold_coins_per_gold_ingot = 600
silver_ingots_per_gold_ingot = 10
```

| Spend | Receive | Profile rule per source unit |
| --- | --- | --- |
| Gold Coin | Silver Coin | `rate`, less one flat `fee` per transaction |
| Silver Ingot | Silver Coin | 600 when `allow_silver_ingots` is enabled |
| Gold Ingot | Silver Coin | `economy.silver_per_ingot` (default 6000) |
| Gold Ingot | Gold Coin | `gold_coins_per_gold_ingot` |
| Gold Ingot | Silver Ingot | `silver_ingots_per_gold_ingot` |

All three Gold Ingot sources require `allow_gold_ingots`. Omit either
target rate to leave that direction disabled. Bound Gold Ingots cannot
fund an exchange. An insufficient balance, overflow or storage failure
preserves both balances. At scene entry the server enables the exchange
button for each configured destination. Gold Ingot and Bound Gold Ingot
remain unavailable for top-ups. The app supplies its own preview, so use
matching rates to keep the displayed amounts consistent with settlement.

### Configure system market pages

Set `scenario.profiles.system_market` or pass a JSON profile with
`--game-system-market`. Each category lists item IDs in presentation
order. Use the same item catalogue as the backpack. For example, with
items 7, 9 and 12 configured, the following stock has two pages.

```toml
[scenario.profiles.system_market]
page_size = 2
categories.materials = [12, 9, 7]
categories.tools = []
```

For a table-backed bag, use `firm_items` instead of `categories` to choose
the stock without repeating its category. For example, the following
synthetic selection requires three supported references in the bag.

```toml
[scenario.profiles.system_market]
page_size = 2
firm_items = [12, 9, 7]
```

The existing `bag_data` reader loads `CommonItem.FirmBuyType` on startup.
The system market groups selected IDs under the numeric keys `"1"` (refining),
`"2"` (gems), `"3"` (spirits) and `"4"` (other), preserving the operator's
order inside each group. Empty groups stay available. Duplicate IDs, a missing
category, a sell-only item (99), an unsupported type and a combination of
both stock formats fail validation. No product is selected automatically.
The client tab order still requires verification. The page size is a local
setting.

The configuration editor moves item comments with the associated IDs.
When changing the assortment, save replacements separately from reordering.
Changing the order of whole categories requires creating a new document.

The first page of `materials` contains 12 and 9. The second contains 7.
Request page 1 of an empty category to receive no items and a total of
zero pages. Unknown categories, out-of-range pages, missing items and
duplicate entries within a category fail validation. Edit the order
or membership and restart the server to reload it. The preflight field
`system_market` indicates that the profile was supplied. The
`acceptance_system_market` event counts categories, stocked categories and
item references. A supplied catalog without stock is valid for an ordinary
run. A full-profile check requires a catalog with at least one stocked category. The
separate `market` flag covers personal stalls. The system catalogue is
available to the server. Delivery to the client's market screen is still
pending.

## Schedule daily offers

Each entry under `[scenario.profiles.limit_shop.offers]` accepts an optional
`starts_at` and requires `expires_at`, both in Unix seconds. The start is
inclusive and defaults to zero. The end is exclusive and must be later than
the start. Use distinct indices for independent quotas. A change to a sale
window does not reset a character's daily purchases.

The server checks the same window and inclusive `max_level` when listing
and settling an offer. It reads the saved level at synchronization and
again inside each purchase transaction. A change in level preserves the
daily quota. An exhausted offer may still appear with zero remaining.

Type 0 provides Timed Offer entries. Types 1 and 3 control Time Store via
Hourglass. An available offer in either store lets the client read the
shared catalogue. When only Time Store is available, the server restores
the hidden Timed Offer flag immediately after synchronizing Hourglass.
The client rebuilds the tabs on reopening Mall. An old confirmation cannot
buy an expired item, even if its card is still on screen.
Set `enabled = false` under `[scenario.profiles.limit_shop]` to keep
the offers in the profile while stopping both sales. The server validates
the entries but ignores their starting balance and orders. An empty offer
map still fails validation. A configured catalogue defaults to enabled.
This catalogue uses the local bound-ingot wallet.

During acceptance checks, `acceptance_limit_shop` reports `missing` for
an omitted catalogue, `disabled` for a paused one, and `configured` for
an enabled one. The offer count includes future and expired entries.
`active_by_type` counts only offers in their sale window at check time.
Type 0 covers Timed Offer. Types 1 and 3 use the Time Store timer.
An empty object with `state = "configured"` means no offer is currently
scheduled for sale. These counts do not account for a character's level
or remaining quota.
