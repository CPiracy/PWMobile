# Server configuration

The standalone reader validates TOML without starting a world, opening a
database or loading client resources. The examples below use invented IDs
and prices. They illustrate individual settings. Load the corresponding
catalogs and fixtures before using these rules in a world. The optional
quest example belongs to the standalone editor only.

See [scenario migration](scenario.md) for all 87 original command options,
local JSON references, explicit conversion, and the standalone validator.

## File layout

Use one file or any number of files. The six names below are suggestions.
Pass each document once with `--config FILE`. A path such as
`server.api_port` can occur in only one file. Different fields of the same
table can live in different files. Keep each ordered array in a single file.
No file has priority over another. Explicit CLI values take priority over TOML.
Relative database and resource paths in TOML resolve from the file defining
the key. Keep all configuration files outside the CDN directory.

For an API-only launch, save just the database and API port settings under
`[server]` in `settings/server.toml`. Run from the project directory.
For a fresh local database, enable registration for this run only.

```sh
uv run --locked pwm --config settings/server.toml --allow-registration
```

After registering a test account, omit `--allow-registration` on subsequent
runs. The [client HTTPS listener](client.md) requires an existing account
and always keeps registration closed.

Use client data for existing gameplay definitions. Add only missing rules or
server settings here. Do not copy all CDN tables into the configuration.
Validate references against the selected client catalog separately.

### server.toml

Use port 0 for automatic allocation. Set the CDN root only when serving
resources. Keep the database outside the resource directory. Supply the
scene and protocol settings required by the game listener at startup.

```toml
[server]
database = "data.db"
api_port = 8060
game_port = 3345
cdn_root = "resources"
cdn_port = 8080
world_status = "smooth"
allow_registration = false
```

For the [client HTTPS listener](client.md), add a `[server.client]` block.
Keep actual credentials and authenticator seeds out of these documents.

### game.toml

World time determines the day boundary. Weekdays use 1 for Monday through
7 for Sunday. Set `day_start` to change the hour and minute of daily and
weekly world resets. An explicit calendar in a content profile keeps its
own schedule. Without settings, each feature preserves its original reset.
The game server uses `world_energy` for World messages when no [chat energy
profile](scenario.md) is supplied. An explicit profile replaces the legacy
setting. The default rates are 10 for World and 20 for BigWorld. Set
both to zero in the profile for a free lab. Paid private chat is not yet
available, so keep `private_energy` at zero.

An explicit `invite_seconds` sets
the HTTP invitation lifetime and the response window for a displayed team
invitation. Without it, each protocol keeps its original timing.

`breakthrough_bonus` adds a fraction of success per pill in steps of 0.01
from 0.01 to 1.0. `discard = "deny"` prevents disposal. `"destroy"` removes
only stacks marked as discardable. `"drop"` moves the entire discardable
stack to the ground. It requires an unbound stack, explicit unbound pickup
metadata and a non-equipment item. Other stacks stay in the backpack.
Picking up a discarded stack requires an empty backpack slot and preserves
the original stack ID, quantity and binding.

`ground_seconds` sets the lifetime for newly spawned personal and party
drops. A partial pickup keeps the original deadline. Existing drops keep
their saved deadlines across restarts.

With scene observers enabled, `pickup_protection_seconds` reserves each new
eligible solo drop for its owner. After the delay another player in the same
shared room can pick it up within the usual radius. Zero opens pickup
immediately. Omit the setting to keep personal drops private. Previously
private drops, bound items, equipment, private rooms, shared party drops
and their private remainders never open to outsiders. If the lifetime
expires first, the item disappears without becoming public.

```toml
[game]
day_start = "04:00"
week_start = 1
world_energy = 0
private_energy = 0
invite_seconds = 60
breakthrough_bonus = 1.0
discard = "deny"
ground_seconds = 300
```

### economy.toml

The game uses `silver_per_ingot` for Gold Ingot conversion and the Riverside
Market listing fee. It defaults to 6000. The setting does not enable exchange
or change the Silver Ingot rate. Commission rates are fractions. Use `bag`, `mail` or `bag_or_mail` for
delivery. An offer specifies a quantity, price and currency. A purchase
limit can use a day or week boundary. Current balances and consumed limits
belong to the database.

```toml
[economy]
silver_per_ingot = 6000
auction_commission = 0.02
stall_commission = 0.03

[economy.delivery]
purchase = "bag_or_mail"
craft = "bag"
auction = "mail"
reward = "mail"
event = "mail"

[economy.shop.1] # Ore bundle
id = 101 # Ore
quantity = 3
currency = 0 # Silver
price = 60
limit = 2
period = "day"
```

For the primary NPC shop, keep the vendor, wallet and item catalog in
the game profile. Set `offers` to an empty object when TOML supplies every
offer. Slot numbers are 0 through 79. Price and limit apply to bundles.
A limit without a period resets daily. Only existing profiles define resale.
Keep the separate supplemental catalogs in their current profiles.

For a player stall, remove `deal_tax` from the market profile before moving
its value here. A 3 percent commission becomes `stall_commission = 0.03`.
Only whole percentages below 100 are supported for player stalls.

`auction_commission` applies only to shared proceeds of guild event rewards.
Choose a fraction from 0 to 1 in steps of 0.0001. The default is 0.10.
The world saves the rate when creating the lot. A later change applies to
new lots only. Older lots keep the original ten percent rate. The settlement
rounds the fee to the nearest whole credit, with ties rounded up, then
splits the remaining credits among the recorded participants. An ordinary
seller keeps the full bid.

`delivery.event` controls festival exchanges. By default the server adds
the reward to the bag and refuses the exchange if it does not fit.
Use `mail` to always send a letter, or `bag_or_mail` to send one only
if the reward does not fit after spending the materials. Either mail
option enables a mailbox for configured festivals. The attachment keeps
the item's binding. The same request ID returns the recorded response
without sending another letter.

`delivery.craft` applies to gathering, recipes, their byproducts and ordinary Combine
operations. It accepts the same three options and defaults to `bag`. With
`bag_or_mail` each complete output goes to the bag if it fits. The server
can put the main product in the bag and send the bonus by mail. A mail
write failure rolls back the materials and both outputs. A grant that
cannot fit even in an empty bag is refused. Combine keeps the binding
inherited from its ingredients. Collect mailed resources before using them
as ingredients.

Use `delivery.purchase` for direct NPC purchases, both limited shops,
daily exchanges, Mall and Token Shop items. The default is `bag`.
With mail the server sends all bundles of one purchase as a single
attachment. The charge, limit and attachment commit together. Buying
event coins, resale, buyback and player trades keep their own rules.

`delivery.auction` controls fixed-price purchases and winning bids. The
fixed-price default is `mail`. Direct buyout delivery requires one empty slot so that
the whole stack keeps its GUID. Use `bag_or_mail` to fall back to a
letter when there is no empty slot. The original delivery receipt survives
policy changes. Winning bids default to `bag`. A mailed sack keeps its
original GUID. If the catalog drops the item after the winning bid, settlement
uses the backpack because mail can only be claimed with a known item.
Cancellations, unsold items and transfers to guild storage keep their existing rules.

`delivery.reward` controls items from missions, group instance clears, Daily
Sign-In, New Server Gifts, Activeness, achievement claims, the flight
tutorial, the tournament lottery, practice battle victories and weekly
test recharge bonuses. It defaults to `bag` except for achievement point
bundles. Without a setting, these
bundles keep their existing mail fallback when a mailbox is available.
An explicit `bag` disables the fallback.
A full backpack blocks turn-in unless the policy allows mail. Currency,
experience, titles and follow-up missions stay in the same transaction.
Sorting existing items, opening a choice box and direct operator grants
continue to use the bag. The reward setting does not affect these actions.

### loot.toml

Use the shared monster data ID, independent of its scene object number.
The combat profile must have a matching shared target with no other drop
source. Each possible total must fit a pickup-enabled backpack stack.

Choose 1 to 100 rolls per defeat. Each roll starts a new draw and creates
separate ground stacks. Repeated item rows within one draw add up only
after their chances have been evaluated.

An item without a chance is guaranteed. In an independent roll each row
gets its own chance, including repeated rows with identical IDs. In a
`one` roll a single draw selects at most one optional row. Use a total
probability of one for a guaranteed selection. A smaller total currently
leaves a chance of no optional item.

```toml
[loot.7] # Cave guardian
rolls = 2
roll = "independent"
items = [
    { id = 101, quantity = 1 },                # Ore
    { id = 102, quantity = 1, chance = 0.25 }, # Crystal
    { id = 102, quantity = 1, chance = 0.25 }, # Crystal
]
```

### craft.toml

Index each table by the relevant rule ID. Specify only missing outputs.
Gathering, production and combination support one guaranteed output per rule.
Gathering uses the position ID. Production uses the product ID. Omit
`quantity` from the matching profile row. Combination uses the formula ID
and fills a missing `product` with a single item.

Decomposition uses the positive `DecomposeId` from the selected
`CommonItem` rows under `scenario.inputs.bag_data`. Several source items
can share one rule. The ID identifies the rule, not the output item.
Each row specifies a guaranteed output per unit. The loader rejects
unknown outputs, unsupported chances, cycles and rules without eligible
inputs. The game supports manual requests for ordinary stackable items.
It excludes equipment, containers and items with protected state.
A bound source keeps the products bound. The server applies
`delivery.craft` and rolls back the whole request on delivery failure.

```toml
[craft.gather.5] # Mine
items = [
    { id = 101, quantity = 1 }, # Ore
]

[craft.produce.102] # Crystal
items = [
    { id = 102, quantity = 1 }, # Crystal
]

[craft.combine.7] # Sample combination
items = [
    { id = 103, quantity = 1 }, # Chest
]

[craft.decompose.8] # Recycling
items = [
    { id = 101, quantity = 2 }, # Ore
]
```

### events.toml

The game checks festival exchanges by run ID and reward item. Each offer
grants one guaranteed item. All offers in a run share the same material
cost. The limit applies per role and offer for that run. Use whole-second
timestamps with UTC offsets. The end instant is excluded. Omit the
editor-only `quests` section from runtime files.
The optional quest below demonstrates ordered reward choices only.
Omit quests that client tables already describe.

```toml
[events.9] # Winter festival
start = "2026-12-20T04:00:00+03:00"
end = "2026-12-27T04:00:00+03:00"
limit = 1
materials = [
    { id = 102, quantity = 5 }, # Crystal
]

[[events.9.rewards]]
items = [
    { id = 103, quantity = 1 }, # Chest
]

[quests.916] # Example quest
choice = "choose_one"

[[quests.916.rewards]]
roll = "independent"
items = [
    { id = 103, quantity = 1 }, # Chest
]

[[quests.916.rewards]]
roll = "one"
items = [
    { id = 101, quantity = 5, chance = 0.70 }, # Ore
    { id = 102, quantity = 2, chance = 0.30 }, # Crystal
]
```

## Edit existing settings

Run Python in the installed `pwm` environment. To try the example, copy the
six TOML blocks above into a new directory as separate files.

```python
from pathlib import Path

from pwm.config.documents import ConfigFiles

files = ConfigFiles.load(Path("settings").glob("*.toml"))
files.model.check_items({101, 102, 103})
files.model.economy.shop[1].price = 75
files.save()
```

Saving keeps comments, unchanged values and the original file boundaries.
Relative document paths are anchored when you load or create the file.
Changing the working directory later leaves the save location intact.
Reorder, add or delete rows in an existing `rewards` or `items` list.
Keep the original objects for retained rows. Make a separate object for
each new draw, even when two draws use the same item. The editor keeps
each retained row's trailing comment and leaves new rows unlabelled.

When you reorder scene paths or mission IDs, their trailing comments move
with them. Equal references keep their original relative order. Labels for
coordinates and minimum or maximum values stay in place. Save a reorder
before editing an ID so the editor can still identify each source row.

Keep the guaranteed chest and add five independent chances for a crystal.

```python
from pwm.config.models import RewardItem

items = files.model.quests[916].rewards[0].items
items.extend(RewardItem(id=102, quantity=1, chance=0.25) for _ in range(5))
files.save()
```

Saving stops before writing if a row is shared, the source of a comment is
ambiguous, or the edited model is invalid. To add a key, replace every row,
remove the last table header or resize other lists, create a new file with
`ConfigFiles.create(Path("new.toml"), files.model, labels={"item.101": "Ore"})`.
Generation uses a common layout. It cannot infer the original comments.
Keep a generated replacement outside any directory whose files are loaded
together with the originals.

## Check the integration profile

Run `pwm --config world.toml --check-acceptance-profile` with the same
database path and game port as a regular launch. The command checks
profile inputs without opening the database or starting listeners.
A missing catalogue or missing profession coverage produces exit code 2.
The check covers initial attributes, starting quests, inventory, costumes,
mount colours and market configuration. The full profile also requires
the [five virtual exchanges](scenario.md#configure-virtual-currency-exchanges).
Check `acceptance_currency_exchange.missing_pairs` for missing source and
target ID pairs. All three destination buttons can remain available while
one source is missing. Keep the recharge catalogue hidden
by default. Set `recharge_catalog = true` in `[scenario]` only for an isolated
visibility check. This setting does not enable checkout. Full acceptance
rejects both a visible recharge catalogue and a configured `test_recharges`
profile. Test them independently in isolated worlds.
It does not run purchases, validate live trading or guarantee client UI
behaviour. Minimal test worlds may still launch without this check.

For a repeatable Heavenfall floor, keep the opponent in the quest's
`defeat_targets` and omit `requires_mission` on its private combat target.
That target can appear on a new admission before or after quest delivery.
Only an accepted mission can advance on victory. The full check requires
a private opening opponent without a mission or previous defeat requirement.
Ordinary mission copies still require mission-bound targets.

Daily Packs always use a level threshold of 2147483647, the largest signed
32-bit value. The Offer entry remains hidden at the tested levels below
this threshold. The database permits the maximum level itself, where the
entry may be visible. Native Daily Pack orders and reward claims are
unavailable at every level, including laboratory recharge profiles.

When `starter_rewards` loads missions from a mounted resource directory,
the check follows generic and profession-specific links in `MisBase_JD.txt`.
Localized copies must agree on each branch. The check follows client-only
steps without requiring a server profile for them. It stops at the first
missing server mission or source row on each branch. Supply the missing
profiles and repeat the check. Success establishes reference coverage only.
It does not prove that objectives and rewards work in the client.

### Repeat the four-city check

Start with a clean checkout. Keep `experiments/protocol` and
`experiments/progression_profiles` beside `prototype` in sparse checkouts.
Copy [acceptance.toml](examples/acceptance.toml) to a private directory.
Resolve paths relative to that copy, or replace them with absolute paths.
The example contains the world settings. Supply your own files for each
input before starting the check.

| Input | Requirements |
| --- | --- |
| `cdn` | Mounted resource root containing the profession and guide tables under `UpdateResPackage` and five named terrain grids under `SubResPackage/Map`. Keep the case of each filename. |
| `starter-rewards.json`, `stats.json` | [Guide reward preparation](scenario.md#first-guide-objectives) and initial attributes for each profession and model. Keep the four city spawns linked to the profession tables. |
| `ground91.json` | Checked [terrain triangles](scenario.md#additional-terrain-for-short-steps) for the starting area. The fifth scene is the market fixture. Align its NPC and location with your market data. |
| `bag.json`, `mount-skins.json`, `market.json`, `auction.json` | Use compatible items, wardrobe and dye materials, mount colours and starting balances. |
| `practice.json`, `quests.json`, `charms.json`, `companions.json` | Register all mission dependencies and materials. Set `"prerequisite_id": null` on an independent branch after another quest. |
| `synthetic.bin` | Local test input required by the scenario loader. The loopback test uses its own fixture settings. |

Run these commands from `prototype` with the path to your copy.

```sh
export PWM_ACCEPTANCE_PROFILE=/absolute/path/to/acceptance.toml
uv run --locked pwm --database acceptance.sqlite3 --game-port 0 --config "$PWM_ACCEPTANCE_PROFILE" --check-acceptance-profile
uv run --locked python -m pytest -q tests/game/acceptance_starts.py
```

For a split profile, pass each file to the server with a separate
`--config`. In the route test, set `PWM_ACCEPTANCE_PROFILE` to the same
ordered paths, separated by the platform path separator. For example,
use `base.toml:maps.toml:catalogs.toml` on Linux. The test checks the
starter routes only. Run the full profile check separately to find
missing missions outside those routes.

The first command validates a single resolved profile without creating the
database. The second runs two cases with disposable accounts and temporary
databases. One turns in the guide mission directly. The other restarts
before turn-in. Both cover four cities, creation eligibility for 15
professions and two models each, and saved positions after restart.
A successful start check does not exercise every configured activity or
verify the visual result in a game client.

For the extended four-city laboratory profile, keep the same ordered
`PWM_ACCEPTANCE_PROFILE` and use a fresh log directory for each run.

```sh
out=$(mktemp -d)
uv run --locked python -m pytest -qs tests/game/acceptance_starts.py \
    tests/game/acceptance_recovery_paths.py tests/game/acceptance_groups.py \
    > "$out/routes.log" 2>&1 &&
uv run --locked python -m pytest -qs tests/game/acceptance_mounted_groups.py \
    tests/game/acceptance_calendar.py tests/game/acceptance_trade.py \
    tests/game/acceptance_forger.py tests/game/acceptance_fate.py \
    tests/game/acceptance_practice.py tests/game/acceptance_progression.py \
    tests/game/acceptance_market.py tests/game/acceptance_currency.py \
    > "$out/activities.log" 2>&1 &&
PWM_ACCEPTANCE_LOGS="$out/routes.log:$out/activities.log" \
    uv run --locked python -m pytest -qs tests/game/acceptance_turn_ins.py
```

The room lifecycle check uses mounted scenes 6 and 43 and two parties
of three. The separate group fixture exercises expiry on synthetic maps.
The activity checks expect the laboratory Ascend calendar, Forger, one
auction slot, Riverside stall quotas, Fate rewards, Practice ranks, automatic
level transitions, mounted Market categories and five virtual currency pairs.
The currency test checks three exchange destinations and confirms that
checkout remains disabled before and after restart. UI visibility requires
a separate client check.
They use disposable accounts, local listeners and temporary databases.
The tests deliberately place some roles at the required level and contact.
They cannot establish that a new character can reach those levels unaided.
The coverage check compares successful turn-ins with the selected mission
definitions. Keep the two logs together and use the platform path separator.

To add full automatic level and system market checks, mount the four-city
integration profile with `firm_items`, an explicit market page size and
continuous automatic level rules for every playable model up to the
effective limit. Run the following in Linux or WSL with the same exported
`PWM_ACCEPTANCE_PROFILE`.

```sh
PWM_ACCEPTANCE_SOAK=0 make -j3 acceptance
```

The three jobs use separate temporary databases. One runs the direct
route, recovery paths and group expiry. One restarts at the guide.
The third checks the mounted activities, all automatic levels and every
configured market page before and after restart. Each invocation prints
a fresh directory under `REPORTS` for the logs and JUnit results.
Only a successful run of all three jobs starts the turn-in comparison.
Use `make acceptance` for a sequential run on smaller machines.
Passing these checks covers the selected missions. Run
`--check-acceptance-profile` separately to identify missing catalogue rows.

To exercise the authored continuations, prepare the
[disposable continuation profile](examples/guide-continuations-test.md) and
replace the guide delivery overlay in `PWM_ACCEPTANCE_PROFILE` with its
`guide-continuations-test.toml`. Use the restart case to verify the result.

```sh
uv run --locked python -m pytest -qs tests/game/acceptance_starts.py -k restart_at_guide
```

The continuation pass selects one eligible model per profession. It plans
cardinal ground steps to quest givers, private opponents, objective areas
and delivery contacts, checks each saved route and exercises ordinary
combat and explicit interactions. It restarts after accepting each stage,
verifies the configured quest counters and rewards, rejects premature and
repeated delivery, and reopens the final character to check persistence.
The configured practice branches also verify the immediate objective's
separate reward commit, refusal for other reached professions, copy arrival,
early exit and re-entry, the closed second wave, ground travel and the
victory return position before hand-in. Other selected stages verify a
scripted event sequence, countdown, client-accepted interaction and a timed
pickup and delivery route in a private copy. The automatic delivery stages
check the predecessor's acceptance and completion notifications, the saved
reward-ready entry after restart, refusal of abandonment and another restart
before separate delivery. The explicit OR conditions are also checked by
requesting the merchant mission at its actual giver from characters whose
branch does not yet have a completed prerequisite. The Clues stages use a
separate area delivery, and the scripted battle verifies the early opening,
refuses an incorrect cutscene acknowledgement, checks the spawned opponent's
configured health, follows the complete ground route, and waits for the
configured victory return before hand-in.
The report lists the quest IDs completed at each stage and the number of
roles that completed that stage.

The acceptance tests advance the world clock by default. This clock is shared
by each restart in the scenario. It does not change host time, socket
timeouts, or the lifetime of a real connection. Direct walks to the guide
and later ground routes use every checked step without a real pause in
the default mode. Jump phases still use elapsed time. Set
`PWM_ACCEPTANCE_SOAK=1` only when measuring elapsed time, memory growth or
connection stability. Leave it unset for deadline and reconnect checks.

For repeated reconnects, keep the same profile and run the direct case.
The example schedules 40 rounds at three-minute intervals in world time,
then restarts the server and checks the same roles again.
The default is zero extra rounds. Use a positive interval in seconds.

```sh
PWM_ACCEPTANCE_RECONNECT_ROUNDS=40 PWM_ACCEPTANCE_RECONNECT_SECONDS=180 \
  uv run --locked python -m pytest -qs tests/game/acceptance_starts.py -k direct
```

The independent group test uses a synthetic world with two parties.
One wins while the other waits on two floors with one player offline.
The default deadline is 15 world seconds. The command below exercises
six hours of world time. It checks the last second of membership and the
exact expiration boundary. Each test uses a separate temporary database.
For runs approaching or exceeding the session lifetime the five online players
sign in again at three quarters of each session. The test verifies their
original map and instance on each return. The sixth stays offline until expiry.
This scenario tests room lifetime across sign-ins, not an uninterrupted connection.

```sh
PWM_ACCEPTANCE_ROOM_SECONDS=21600 uv run --locked python -m pytest -qs tests/game/acceptance_groups.py
```

### Read the startup inventory

The acceptance check and strict launch emit `acceptance_inputs` before
checking catalogue consistency. The counts describe resolved input records.
A true switch indicates a supplied profile, not verified UI availability.
Check `market`, `mall`, `limit_shop` and `common_limit_shop` separately.
The acceptance example enables the local coin exchange at ten silver per
gold coin with no fee. It leaves ingot conversion and cash checkout off.
See [coin exchange observations](../../research/inventory.md#обмен-монет-в-исходном-conquest).

### World list status

When one process serves both the game and CDN, set the label in the
existing server section with `world_status` and restart the process.

Choose `unlabeled` (0), `smooth` (1), `full` (2) or `offline` (3). Omit
the setting to keep the value in the local list. The standalone file
server always uses its file. The client can cache a list until restart.

The combined server replaces only the sixth field of the local world
in the `[serverlist]` section of responses ending in
`/conf/serverlist/Android_HW.txt`. The source file stays unchanged.
The label is independent of player count and admission rules.

### Timed Offer visibility

Set `enabled = false` on a prepared `limit_shop` to hide Timed Offer and reject stale orders without seeding the wallet. Omitting the entire catalog leaves the visibility field unset. When enabled, the server checks the ordinary sale windows at login and catalog synchronization. Time Store alone does not open Timed Offer.

### Mounted scene coverage

With `profession_cdn_root`, the acceptance check compares scene metadata across mounted languages. Inspect `acceptance_scene_coverage` for source maps absent from the profile and configured classes outside the catalog. The source count covers local block 0, type 1, original-world rows that reference themselves and have no copy. It is an inventory for review. This check neither starts instances nor makes the listed scenes public.

### Additional virtual shop catalogs

Append [acceptance-extra-shops.toml](examples/acceptance-extra-shops.toml) after the base vendor and trade profile. The base bag must include items 2080, 718 and 1297. The example uses local prices, purchase limits and test balances. It adds Time Store types 1 and 3 and Treasure Pavilion type 2. It leaves checkout disabled. Offer indices 101 and 102 in `limit_shop` and 3 in `common_limit_shop` must be free.

From `prototype`, with the base acceptance profile already selected on Linux, run

```sh
PWM_ACCEPTANCE_PROFILE="${PWM_ACCEPTANCE_PROFILE:?}:$PWD/config/examples/acceptance-extra-shops.toml" \
  uv run --locked python -m pytest -q tests/game/acceptance_extended_shops.py
```

The test uses a fixed date inside the configured sale window and a disposable database. For live testing after the window closes, set new UTC deadlines in your copy of the profile.

## Independent quest chains

Use one JSON file per chain. Resolve each path relative to the TOML document that declares it.

```toml
[scenario.profiles]
quest = ["lab-quest.json", "lab-tower-continuation-test.json"]
```

The first entry of each file starts a separate chain unless it specifies a prerequisite. Subsequent entries follow the previous quest by default. To start another chain within a file, set `"prerequisite_id": null`. Use an explicit `prerequisite_id` or `prerequisite_any_of` to connect files. File paths and mission IDs must be unique. Keep inline entries and file paths separate. The single-file `--game-quest` option still works.

## Optional NPC contacts after client-only steps

For an isolated test, append [the two contact rules](examples/optional-contact-rules-test.json) to the existing `scenario.inputs.mission_rules` list and [their rewards](examples/optional-contact-rewards-test.json) to `scenario.inputs.starter_rewards`. Use the same TOML document that owns each list. Leave both files out of the default profile.

Each `client_steps` array lists every intermediate client-only ID in order. The loader requires one unbranched path from an existing server quest to the next manual NPC contact. Intermediate steps must have no server quest definition. They do not generate server progress or rewards.

The example requires delivery of 312 or 316 on its respective route, then acceptance at the next NPC and explicit interaction within 0.5 units of the mounted target. The two local examples award one experience point and one silver each. Client-side reading of the letters is unverified. These rules test the contacts independently of the letter UI.

## Check virtual trade catalogues

Use `--check-trade-catalogs` with the same ordered TOML files, database argument and game port as a normal launch. This read-only check runs before opening the database or starting listeners. It reports `trade_catalog_coverage` and exits with code 2 if a required catalogue or supported exchange pair is missing, or if the paid catalogue or test checkout is enabled.

To check a standalone synthetic example without external content, run from `prototype`:

```sh
fixture=$(mktemp -d)
printf 'synthetic' > "$fixture/fixture.bin"
uv run --locked pwm --config config/examples/virtual-trade-test.toml \
  --database "$fixture/world.sqlite3" --check-trade-catalogs -- \
  --game-send-mask-file "$fixture/fixture.bin" &&
  test ! -e "$fixture/world.sqlite3" &&
  rm "$fixture/fixture.bin" && rmdir "$fixture"
```

[The example](examples/virtual-trade-test.toml) provides local test prices, stock and schedules for every required virtual catalogue. Paid catalogue and test checkout are disabled. The small generated file satisfies the launch-profile input check and is only for this read-only command. Success produces zero gaps and leaves the database absent.

The check covers the NPC vendor, Mall, Hero and stone exchanges, Token, limited shops, common limited shops, system market, player stalls and virtual currency conversion. Both `--check-acceptance-profile` and startup with `server.require_acceptance_profile = true` require these catalogues and shop types. Use the independent check to validate trading while other parts of the world are incomplete. The auction is reported separately. An inactive sale window or configured pause does not imply missing stock. Check the schedule fields separately before a live session. The report does not verify client buttons or the availability of advanced exchanges at the starting level.

For limited offers, compare `active_by_type` in the trade report's
`catalogs.limit_shop` and the full `acceptance_limit_shop` event. Type 0
is the ordinary storefront. Types 1 and 3 belong to Time Store. A missing
key means no active offer of that type. Each window includes its start
and excludes its end. These counts precede the character's level check.

Compare `page_size`, `items_by_category` and `pages_by_category` under
`trade_catalog_coverage.catalogs.system_market` or in the full
`acceptance_system_market` event. Both checks use the server catalogue.
An empty group has zero pages even though a first-page request returns
an empty list. These values do not establish which tab the client selected.

For the additional shop types use [the virtual offers](examples/acceptance-extra-shops.toml) and the [stone exchange setup](examples/acceptance-stone-exchanges.md).

## Inspect missing server missions

Run from `prototype` with the same profile files in launch order. This example uses a Bash array.

```sh
profiles=(--profile maps.toml --profile mask.toml --profile lab-missions.toml --profile vendor-trade.toml)
uv run --locked python ../experiments/inspect_missing_missions.py "${profiles[@]}" > missing.json
uv run --locked python ../experiments/inspect_missing_missions.py "${profiles[@]}" --predecessor 259
```

The first command lists every missing server mission. Add `--supported-types-only --configured-parent-only` to restrict the list to known type combinations with a configured direct predecessor. The report preserves branches and labels admission as unverified. A possible mode is only a starting point for authoring a rule. The command does not create rewards or modify the world.

Add `--references` to include numeric limit, logic and bonus references for
each selected mission. A null value means the reference is absent or not a
positive ID. A null reference group means the source does not supply these
fields. Equivalent integer spellings across sources are accepted, while
conflicting values or incomplete reference columns fail the check. Use
these identifiers when authoring rule and reward profiles. The report
supplies no inferred reward amounts or admission conditions.

### Price and release local NPC jobs

The commented [balance plan](acceptance/quest-balance.toml) assigns a goal
and payout to every gap in the original world. Its `completion` table
describes the evidence required for each kind and the mandatory and optional
parameters. Only `offers` install executable rules. An independent job must
name its entry policy. A continuation must preserve its predecessor links.
Unreleased prices stay in the two reserve files. Keep those files out of the
server inputs.

Build from the original maps and missions each time. Use the same mounted
catalogue and companion profiles in both inspections. The example uses Bash
from `prototype`, with the virtual environment synchronized and activated.
Set `BASE` to the directory containing the local base profiles, `MASK` to the
separate character mask profile, and `CDN` to the root containing
`UpdateResPackage`. Use absolute paths. Keep the output outside the mounted
resources.

```bash
set -euo pipefail
out=$(mktemp -d)
plan=config/acceptance/quest-balance.toml
trade=("$BASE/vendor-trade.toml" "$BASE/acceptance-extra-shops.toml" "$BASE/acceptance-stone-exchanges.toml")

inspect_world() {
    local file
    local profiles=()
    for file in "$@"; do profiles+=(--profile "$file"); done
    python ../experiments/inspect_missing_missions.py "${profiles[@]}" --references
}

inspect_world "$BASE/maps.toml" "$MASK" "$BASE/lab-missions.toml" "${trade[@]}" > "$out/base.json"
python ../experiments/compile_quest_balance.py --report "$out/base.json" \
    --balance "$plan" --output-dir "$out/review"
python ../experiments/prepare_quest_world.py --maps "$BASE/maps.toml" \
    --missions "$BASE/lab-missions.toml" --world config/acceptance/quest-world.toml \
    --review-dir "$out/review" --output-dir "$out/review"

world=("$out/review/maps.toml" "$MASK" "$out/review/lab-missions.toml" "${trade[@]}")
inspect_world "${world[@]}" > "$out/remaining.json"
python ../experiments/audit_quest_balance.py --catalog-root "$CDN" \
    --baseline "$out/base.json" --remaining "$out/remaining.json" \
    --balance "$plan" > "$out/audit.json"
export PWM_ACCEPTANCE_PROFILE=$(IFS=:; echo "${world[*]}")
make -j3 acceptance-coverage EXTRA_SHOPS=1 REPORTS="$out"
```

[Quest world settings](acceptance/quest-world.toml) select the mounted
layouts, local training permissions and mission-bound opponents. Use the
generated map **and** mission profiles together. Adding rules to the original
mission profile alone omits these opponents. The test portal numbers,
combat health and payout bands are local author choices.

Check `offered_but_missing` and `configured_without_offer` in the audit.
Both lists should be empty. A graph path only identifies a sequence of
references. Verify actual movement, transitions, reward delivery and
reconnection in the acceptance runs. Independent roles start at their
issuing NPC, so those runs cover travel after acceptance only.

Run the full-world check separately against the generated profile.
It refuses incomplete catalogues before opening the database. A partial
playtest can pass its selected scenarios while this command returns 2.
Inspect every reported cause.

```bash
args=()
for file in "${world[@]}"; do args+=(--config "$file"); done
pwm --database "$out/check.sqlite3" --game-port 0 "${args[@]}" --check-acceptance-profile
```

### Admit NPC jobs in batches

Use the baseline report and variables from the previous section. You can
start here as soon as `$out/base.json` exists. The [world compiler](../../experiments/compile_quest_world.py)
builds the authored offers, adds verified routes and checks the updated
world again. It stops when a pass adds nothing. Use the original maps and
mission documents on every run. Each pass gets fresh copies of the world
overlays. The final output directory must be new and outside the mounted
resources.

[Admission settings](acceptance/quest-batches.toml) supply reviewed local
rules when mounted fields are missing. The batch compiler checks actors,
flags, terrain, objectives and handoffs for each admitted route. It covers
conversations, searches, inspections, waits, payments, level checks and
configured copies with explicit targets or events.

The [dependency resolver](../../experiments/quest_batch_routes.py) reads
incoming links from the mounted catalog first.

- A direct link waits for its server predecessor. A unique linear sequence
  of client-only steps keeps its ordered IDs in `client_steps`. A script,
  extra action or event requires a checked handler for that step. A client-only step
  cannot produce an additional server reward.
- For an ordinary join, `prerequisite_alternatives` records every source.
  Any one active alternative can unlock the destination. The planner checks
  the walk from each enabled handoff before publishing the offer.
- `automatic_from` records the source ID and exact slot for a completion
  trigger. A manual area interaction beside an automatic continuation
  requires the second branch to be present. Auto-assignment after an area
  report still requires interaction with the mounted inspection target.
- Profession columns must match the profession of the configured copy.
  Matching suffixes in both mounted profession icon identifiers supply
  the number. Use `[professions]` for absent aliases. Slots for the same
  profession and target count once. Unrelated profession branches stay
  separate.

Use `independent` only for confirmed side jobs without an incoming link.
Use `[conditions.<id>]` for missing prerequisites or exclusions. The
following synthetic example requires completion of either 11 or 12 and
excludes 15. Mission 14 has a single required predecessor.

```toml
[conditions.13]
prerequisite_any_of = [11, 12]
excluded_missions = [15]

[conditions.14]
prerequisite_id = 13
```

Local positive requirements cannot replace a mounted edge or coexist with
an independent entrance. A known inactive alternative remains in the
configuration. The server requires at least one active route. A condition
may also provide a missing `copy_scene`, `entry_source`, `return_point`,
`mounted_target_scene` or `client_accept` using the regular offer schema.

For a missing start contact on a manual search, `accept_at_report` names
the exact previous mission. The server requires its sole direct link
and the actual previous recipient in the same scene. `move_recipient`
records a personal change of position for an existing actor. A transfer
also requires its own approved route and a checked destination.

The example [policy](acceptance/quest-batches.toml) covers choices, NPC
dialogues, timed gathering, training, personal opponents and smith work.
Approve only objectives with the necessary contacts, items, event or
target evidence. For gathering, `"cdn"` reads the displayed counters
from the mounted locales. Supply local counts only for missing counters.
Use the [world settings](acceptance/quest-world.toml) for the corresponding
layouts and starter materials. A new approved ID still has to pass all
route and objective checks.

```bash
batch="$out/batch"
profiles=()
for file in "$MASK" "${trade[@]}"; do profiles+=(--profile "$file"); done
preserve=()
if [[ -n ${PREVIOUS_BALANCE:-} ]]; then
    preserve=(--preserve-balance "$PREVIOUS_BALANCE")
fi
python ../experiments/compile_quest_world.py --baseline "$out/base.json" \
    --balance "$plan" --policy config/acceptance/quest-batches.toml \
    --maps "$BASE/maps.toml" --missions "$BASE/lab-missions.toml" \
    --world config/acceptance/quest-world.toml "${profiles[@]}" "${preserve[@]}" \
    --output-dir "$batch"
world=("$batch/maps.toml" "$MASK" "$batch/lab-missions.toml" "${trade[@]}")
inspect_world "${world[@]}" > "$batch/remaining.json"
python ../experiments/audit_quest_balance.py --catalog-root "$CDN" \
    --baseline "$out/base.json" --remaining "$batch/remaining.json" \
    --balance "$batch/balance.toml" > "$batch/audit.json"
export PWM_ACCEPTANCE_PROFILE=$(IFS=:; echo "${world[*]}")
make -j3 acceptance-coverage EXTRA_SHOPS=1 REPORTS="$batch"
```

Set `PREVIOUS_BALANCE` to a previously tested `balance.toml` to require
all its offer IDs in the new output. This check allows deliberate price
changes. It does not import the previous rules. Inspect changes to
payouts separately. For a single pass on an already assembled profile,
use `compile_quest_batches.py`.

In `batch.json`, `additions_per_pass` records the size of each pass,
including the final zero. `added` lists all new assignments relative to
the initial plan. `admitted_routes` records their checked links. `matched`
counts pending jobs that fit a known action shape at the end of the run.
For each one, read `pending` for the first rejection, its dependency
and any reusable offer parameters.

Use `forecast.by_blocker` to see which immediate successors with a known
action await a given predecessor. The same successor can appear for
several alternative predecessors. Use `forecast.distinct` for the unique
count. Review `forecast.requires_more` for remaining joint requirements.
Each successor still needs an actual route and objective checks when the
predecessor becomes available.

Batch paths include local links. The separate catalog audit follows the
mounted links only.
`frontier.groups` counts each pending
ID once at the first unresolved step of one upstream path. Alternative
paths and later conditions still need review. `frontier.unresolved` lists
IDs without a traced entry. Use `audit.json` for alternative predecessors,
branches, cycle membership and reward references. Run the separate strict
check with the updated `world` array.

The audit's `mechanics` section groups the pending rows by objective kind,
mission type, logic type and acceptance mode. `count` is the group size.
`entries` lists the first blocked steps of this type. `paths_via_entries`
counts every traced path through those entries, including the entry itself.
These paths can contain different kinds of objectives. Plan work by that
count and inspect the actual trigger before enabling a group.

Use a full checkout with the protocol and progression test fixtures.
A run with `-j3` can shorten the three independent scenarios on an idle
host. Keep the full regression separate when checking network deadlines.

### Rebuild and compare the quest world

Run [prepare_quest_release.py](../../experiments/prepare_quest_release.py) from
`prototype` in the activated environment. Use the same `BASE`, `MASK` and
`CDN` as in [the initial build](#price-and-release-local-npc-jobs).
Set `PREVIOUS` to an audited batch directory, such as the preceding release's
`batch/`. The comparison needs its balance, batch and audit. For a first
build without an audited package use [the individual steps](#admit-npc-jobs-in-batches).

Use the matching local numeric reference package (`APK`) and table field
declarations (`SCHEMA`) for missing tables. The server reads its mounted
resources first. The offline checks compare shared fields before using a
reference. Keep these inputs and the generated reports outside the repository.
The comparison hashes the exact schema input. Keep the same declarations for
repeat builds, including `LevelUp` for the optional experience review.

```bash
set -euo pipefail
out=$(mktemp -d)
release="$out/release"
extra=("$MASK" "$BASE/vendor-trade.toml" "$BASE/acceptance-extra-shops.toml" "$BASE/acceptance-stone-exchanges.toml")
args=()
for file in "${extra[@]}"; do args+=(--profile "$file"); done
python ../experiments/prepare_quest_release.py --apk "$APK" --schema - \
    --maps "$BASE/maps.toml" --missions "$BASE/lab-missions.toml" \
    --previous "$PREVIOUS" --policy-dir config/acceptance --level 4 \
    --output-dir "$release" "${args[@]}" < "$SCHEMA"
batch="$release/batch"
review="$release/review"
world=("$batch/maps.toml" "$batch/lab-missions.toml" "${extra[@]}")
export PWM_ACCEPTANCE_PROFILE=$(IFS=:; echo "${world[*]}")
```

The original scenario selects the mounted root. The command checks the previous
target positions, prepares the [admission policy](acceptance/quest-access.toml)
and builds passes until the next pass adds no offers. It loads the result,
recomputes the source conditions and compares the two inventories. A lost
offer, failed check or source disagreement prevents publication. Use a new
destination on each run. Keep its relative location to the original resources.

- Read `comparison.json` for additions, removals, changed rules and payouts.
- Inspect `review/catalog.json` for each ID's stage, action, constraints and
  evidence. `loaded` means the loader found the offer. A `draft` is a held rule.
  An `unbound` goal still needs an action binding. Only the server tests can
  show which of the loaded missions a specific role actually delivered.
- Keep `gates/admission-review.toml`, `review/review.toml`, and the two
  reserve files out of the launch profile. They contain overlapping evidence.
  The loaded world uses `batch/maps.toml` and `batch/lab-missions.toml`.
- Treat `review/targets.json` entries under `client_copies` as intermediate
  steps. A shared actor and callback identify a group for investigation.
  They do not prove a spawn, a kill or an additional reward.

Run the server scenarios in a separate directory. These tests use independent
databases. Use one log per scenario and preserve order across reconnects.

```bash
reports="$out/tcp"
mkdir "$reports"
make -j3 acceptance-coverage EXTRA_SHOPS=1 REPORTS="$reports"
logs=()
for suite in activities direct restart; do logs+=(--log "$reports/acceptance-$suite.log"); done
python ../experiments/quest_access_replay.py --package "$batch" \
    --admissions "$review/admission-checks.json" "${logs[@]}" > "$out/replay.json"
python ../experiments/quest_reward_replay.py --package "$batch" \
    --baseline "$release/base.json" "${logs[@]}" > "$out/receipts.json"
```

Pass `--rates` with a separate TOML file to the last command to test a change
such as `[local]` followed by `silver = 4`. A fixed history keeps choices and
purchase order constant. An increase can change eligibility in real play.
The [v6 review](../../research/quest-batch-v6.md) includes the observed limits.
Run the [strict check](#price-and-release-local-npc-jobs) separately before
using a batch as a complete world.

### Draft an author worklist

From `prototype`, turn an existing JSON report produced with `--references`
into a review list without loading any additional catalogues:

```sh
uv run --locked python ../experiments/draft_mission_worklist.py --report references.json --format toml > draft.toml
uv run --locked python ../experiments/draft_mission_worklist.py --report references.json > draft.json
uv run --locked python ../experiments/draft_mission_worklist.py --report references.json --format csv > draft.csv
```

Each entry preserves the report's mission ID, type codes, diagnostic
`possible_mode` and numeric reference availability in source order. The
`reference_state` is `complete` when all three reference IDs are present,
`incomplete` when at least one is absent,
`missing_row` when the report has no reference group, or `invalid` when a
supplied reference is not a positive integer. These checks describe the
reported data only. They do not verify the referents, objectives or rewards.

`limit_catalog_matches` and `bonus_catalog_matches` count catalogue rows
sharing each selected ID. Positive IDs outside the report's shared groups
have one match. Missing or invalid IDs have no count. JSON and TOML include
counts of selected entries with ambiguous limits, shared bonuses, or either.
The generator rejects an inconsistent shared group rather than assigning
its count to the wrong mission. When provided, missing-reference lists
must also match the source rows. Duplicate JSON fields are rejected.
A complete row can still have shared IDs.
The copied mode is a diagnostic label for the report, not a template choice.

The commented TOML worklist omits absent numeric IDs and retains their
status fields. Each row starts with an empty `template` and `parameters`
table. JSON and CSV also leave these choices empty. Review the candidates
and create an explicit authoring plan with chosen templates and assignments.

After reviewing the TOML, JSON or CSV, fill each chosen row's `template` with
a name from your own template library. The optional `parameters` field
contains an object with `rule_overrides` and/or `reward_overrides`.
In TOML, enter the overrides as a table, such as
`parameters = {reward_overrides = {silver = 5}}`. For CSV, use a JSON object
in one cell. Leave unreviewed choices empty. The library is a separate
TOML `[templates]` table with independently authored rule and reward values.
The existing JSON object format is also supported.

For a large report, add `--grouped` to the TOML or JSON worklist
command. The grouped draft lists the exact mission IDs for each combination
of diagnostic type and mode, including counts of incomplete and shared
references. Choose a shared template only when its authored rule applies
to every ID in that group. The reviewer rejects overlapping groups and
produces the same explicit assignment format as an individual worklist.

```sh
uv run --locked python ../experiments/prepare_mission_authoring_plan.py \
  --worklist reviewed.toml --templates templates.toml --format toml > authored-plan.toml
uv run --locked python ../experiments/compile_authored_mission_rules.py \
  --report references.json --plan authored-plan.toml > compiled-draft.json
```

The conversion rejects repeated mission IDs, unknown templates and
parameters without an assignment. The compiler checks the original
reference report independently before producing rule and reward data.

Use `--client-routes-only` instead of `--configured-parent-only` to find
missing missions separated from a configured predecessor by client-only
steps. The report includes the source ID and the ordered `client_steps`
for each unambiguous chain. The rule loader checks the links. Check
`possible_mode`, the target terrain and the required action separately
before authoring a rule. The filter neither enables a mission nor
authorizes a reward.

For a standalone demonstration of authored objectives, see the
[synthetic three-step profile](../tests/game/fixtures/authored_quest_chain.toml).
The corresponding test generates a flat navigation grid and starts a
disposable world. It verifies completion, movement, interaction and
retained progress across restart without any mounted catalogues.

```sh
uv run --locked python -m pytest -q tests/game/test_authored_quest_chain.py
```

### Compare world deliveries and isolated mechanic checks

Run this section in the same shell after both steps in
[Rebuild and compare the quest world](#rebuild-and-compare-the-quest-world).
Keep `CDN` set to the mounted root used for the build. Use fixed prices for
`receipts.json`. The two isolated replays create their own temporary databases
and refuse to overwrite existing output. Keep all reports outside Git.

```bash
profiles=()
for file in "${world[@]}"; do profiles+=(--profile "$file"); done
python ../experiments/quest_level_replay.py --package "$batch" --root "$CDN" \
    --output "$out/levels.json"
python ../experiments/verify_quest_trade.py "${profiles[@]}" \
    --policy-dir config/acceptance --output "$out/trade.json"
python ../experiments/quest_mechanic_coverage.py --package "$batch" \
    --receipts "$out/receipts.json" --levels "$out/levels.json" \
    --trade "$out/trade.json" > "$out/coverage.json"
```

Read `world` for unique delivered IDs in the audited batch. Repeated deliveries
across scenarios count once. `isolated.levels` and `isolated.trade` stay inside
`pending`. `outside_these_runs` contains the other pending IDs. `by_goal` groups
the same partition by objective. A partial rotation or a blocked chain fails
the combined check. Inspect the individual output for the failing step.

- The level trial uses one artificial predecessor per run and one XP per level.
  It checks the real claim handler against mounted thresholds and the reserved
  prices. The production compiler still requires a reachable predecessor and
  earned progression.
- The merchant trial uses [local stops](acceptance/quest-trade-world.toml),
  checked merchant contacts, a level-25 role and simulated map acknowledgements.
  `original_route_audit` records the initial contacts before adding merchants.
  Dry walks exclude submerged floors even where the scene allows swimming.
  Only the trial uses this overlay.
- Compare role histories separately. Use the same admission checks and source
  declarations as the batch. Keep both TCP logs as independent witnesses.

```bash
python ../experiments/quest_xp_budget.py --apk "$APK" --schema - \
    --balance "$batch/balance.toml" --batch "$batch/batch.json" \
    --admission-checks "$review/admission-checks.json" \
    --admission-policy config/acceptance/quest-access.toml "${profiles[@]}" \
    --xp-witness-log "$reports/acceptance-direct.log" \
    --xp-witness-log "$reports/acceptance-restart.log" \
    < "$SCHEMA" > "$out/xp.json"
python ../experiments/quest_progression_routes.py --apk "$APK" --schema - \
    --balance "$batch/balance.toml" \
    --policy config/acceptance/quest-progression-routes.toml \
    --admission-checks "$review/admission-checks.json" "${profiles[@]}" \
    < "$SCHEMA" > "$out/ranks.json"
```

Read `live_verified_supply.models` per profession and model. Keep the character
level separate from the cultivation milestone. A candidate rank requires its
own playable trial and persisted achievement. See the [v7 review](../../research/quest-batch-v7.md)
for the scope of each check.

## Run the expanded shop scenarios

After preparing both additional shop profiles, include their TOML documents in `PWM_ACCEPTANCE_PROFILE` after the base trade file. From `prototype`, run `make -j3 acceptance EXTRA_SHOPS=1`. The two additional tests share the shorter direct-entry job. They use separate disposable worlds. Leave the option unset for the original profile.
