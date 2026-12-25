# PWMobile server

Run these commands from this directory in a source checkout with
[uv](https://docs.astral.sh/uv/getting-started/installation/) installed.
Run `uv build` to create a standalone wheel. After installation, replace `uv run --locked pwm` with `pwm` in the examples below.

## Quick start

```sh
uv run --locked pwm --help
uv run --locked pwm --database data.db --allow-registration
```

Open [the world API](http://localhost:8060/bootstrap) to check that it responds.
Press Ctrl+C to stop the server. Reuse the same database file to keep your progress.

## Migrate launch settings

Back up the stopped SQLite database before its first upgrade. Alembic adopts
existing account and character tables when the world opens. Leave game
profiles and resource files in place. Move the launch options first.

Save this example as `local.toml` outside the CDN directory.

```toml
[server]
database = "data.db"
api_port = 8060
allow_registration = false
```

For a new local database, enable registration for the first run. Stop the
server after creating a test account. Leave out `--allow-registration` on
later runs to use the account with registration closed.

```sh
uv run --locked pwm --config local.toml --allow-registration
uv run --locked pwm --config local.toml --config game.toml --api-port 8081
```

The second command uses the registered account and a separate [game configuration](config/README.md).
Paths resolve relative to the file defining them. Explicit CLI values take
priority. Each complete key and ordered array belongs to one file. Move
one rule at a time and remove the old value when migrating a JSON profile.
Restart to apply changes. To revert configuration, restore the previous
profiles and arguments together.

## Options

| Option | Purpose |
| --- | --- |
| `--config PATH` | Read a TOML document. Repeat for additional files in any order. |
| `--database PATH` | Required unless `server.database` is set. Open or create a SQLite database. Keep it outside the CDN directory. |
| `--api-port PORT` | Listen for API requests on this port. Defaults to 8060. |
| `--allow-registration` / `--no-allow-registration` | Enable local account registration for this run. Disabled by default. |
| `--cdn-root DIR` | Serve an existing directory of public files over HTTP on `localhost`. Omit to disable the CDN. |
| `--cdn-port PORT` | Set the CDN port. Defaults to 8080 when `--cdn-root` is set. |
| `--game-port PORT` | Enable the game TCP listener. Supply a scene and a protocol mask as shown below. |

Each listener uses a separate loopback port. Use `0` to let the OS choose a free port.

## Read the local system market

The loopback JSON API exposes the configured `scenario.profiles.system_market`
for authenticated local sessions. Send the session token as an `Authorization: Bearer <token>`
header. The routes only list the configured item references.

- `GET /world/system-market` returns `page_size` and the ordered `categories`, each with `name` and `page_count`.
- `GET /world/system-market?category=stocked&page=1` returns `category`, `page`, `page_count` and an ordered array of item IDs in `items`. URL-encode category names and use one-based page numbers. An empty category accepts page 1 with zero total pages and an empty array.

The API returns 401 without a session, 404 without a configured catalogue,
and 400 for malformed queries, unknown categories or out-of-range pages.
Restart with the updated profiles to change the listing. This local API does
not establish that the game's Firm screen works in the APK.

## Integration checks

Set `require_acceptance_profile = true` in the `[server]` section of the
integration world. Each launch checks the resolved game settings before
opening the database or starting listeners. Leave this option out of small
test scenarios. To check a profile and exit, run:

```sh
uv run --locked pwm --config local.toml --config game.toml --check-acceptance-profile
```

The check covers starter routes, health and mana profiles, starting quests,
inventory, dye materials, mount skins, and Riverside market access.

## Local apprenticeship pilot

The optional `[game.mentor]` configuration gives two local accounts a shared
board. Each account authenticates as usual and uses an owned role. Read the
board with `GET /characters/{id}/mentor` and send actions as JSON to the same
path with POST. Each successful action returns the updated relationships and
offers visible to that role.

| Action | Role and required fields |
|---|---|
| `invite` | Eligible mentor, with `apprentice_id` and a new `request_key`. |
| `consent` | Invited apprentice, with `relationship_id`. |
| `offer` | Active mentor, with `relationship_id`, configured `mission_id`, and a new `request_key`. |
| `enroll` | Assigned apprentice at the mission contact, with `offer_id`. |
| `close` | Either participant, with `relationship_id`. |

Use different accounts for the two roles. Closing a relationship cancels its
pending offers. An enrolled apprentice can finish the accepted mission after
the relationship closes, through the ordinary personal battle and hand-in.
Reusing a request key for the same action returns a conflict. An apprentice
can have one pending or active relationship at a time.

The authored v7 example builds `config/acceptance/quest-mentor-pilot.toml` with
`experiments/attach_quest_defeats.py --pack`. Mount the resulting map and combat
files together with `config/acceptance/mentor-pilot-world.toml`. Its mentor must
reach ordinary level 4 and turn in advancement 338. The apprentice can start
5200 at level 1. Relationship and offer actions use the loopback API. The game
connection uses its existing personal battle and quest packets. Profiles with
`scene_players` update the learner's online scene on enrollment. The quest
log also restores enrollment on entry.

To add the eleven further assignments 5201–5211, build
`config/acceptance/quest-mentor-defeats.toml` on top of the pilot map and combat
files and select `config/acceptance/mentor-defeats-world.toml` for the board.

To offer the authored 5220–5233 assignments as well, stack
`config/acceptance/quest-mentor-unlisted-defeats.toml` on those map and combat
files and select `config/acceptance/mentor-unlisted-world.toml` for the board.

## Authored integration examples

The self-contained synthetic authored example composes two documents and
requires no mounted resource directory. Use a disposable mask and database
path for its read-only check:

```sh
tmp=$(mktemp -d)
printf synthetic > "$tmp/mask.bin"
uv run --locked pwm --config config/examples/virtual-trade-test.toml \
  --config config/examples/synthetic-acceptance-test.toml \
  --database "$tmp/world.db" --check-acceptance-profile -- \
  --game-send-mask-file "$tmp/mask.bin" &&
  test ! -e "$tmp/world.db" &&
  rm "$tmp/mask.bin" && rmdir "$tmp"
```

This example exercises the authored acceptance requirements. Mounted-world
coverage additionally depends on the operator's catalog and resources.
The authored timed mount uses `color_count` for wardrobe slots (1 by
default). The example leaves the database absent and enables no checkout.

For a longer original authored quest chain, use
[original-quest-world-test.toml](config/examples/original-quest-world-test.toml)
in place of `synthetic-acceptance-test.toml` in the command above. It adds a
local survey scene with six missions, explicit objective parameters and
preliminary rewards. The separate trade fixture supplies the required
virtual catalogues. The in-process acceptance test completes the chain
with a controlled clock, verifies the two defeat objectives, and checks
the rewards after reopening the local world.

The standalone [original-branching-world-test.toml](config/examples/original-branching-world-test.toml)
shows a manual choice between two mutually exclusive workshop inspections,
with distinct virtual rewards and one common follow-up requiring either
completed branch. The local acceptance test loads this profile independently,
checks both choices and verifies the exact saved rewards after reopening the world.

The `acceptance_token_shop` event reports the schedule separately from
the opening level and the level required to redeem an offer. The end
second is inclusive in store time (UTC+8). `initial_budget_units` estimates
how many offer units a fresh wallet can fund across multiple orders
during the event. It assumes no additional income, enough inventory space
and a character meeting both level requirements. It does not change limits.
The `acceptance_scene_coverage` event groups every catalog row by its
first routing condition. Copy references, other types, the original-world
flag, a different source class and an external block take precedence over
automatic local loading, in that order. Compare `routing_counts` with
`registered_by_route` to see which scenes have server profiles. The
`unregistered_examples` field lists up to ten IDs per category.
`unselected_derivatives` lists every remaining derived scene, its source
ID, the source routing category and whether that source has a registered
profile. The selection reason uses the same routing rule as explicit
`local_derivatives`: `local_source` is eligible, `missing_source` means
the source row is absent, `nonlocal_source` means the row has another
routing category, and `other_block` excludes the variant itself. This
inventory reports routing eligibility before terrain and access checks.
The `mission_copy_templates`, `practice_admission_templates` and
`group_visit_templates` fields list registered destinations with restricted
recovery. Local sources listed in `local_sources_as_copy_templates` or
`local_sources_as_admission_templates` fail acceptance because ordinary public
recovery is unavailable on those maps. A copy
profile does not imply a running instance. With a mounted scene catalog,
the full check also requires ground contact and verified recovery on each
configured scene, including the home template. Explicit registration alone
cannot establish that a character can walk away from the recovery point.

When a profession CDN root is mounted, the check requires a server definition
for every mission row marked for server processing, even if the starter
reward file is omitted. It reports the first gaps
on starting branches separately from other missing IDs. In
`acceptance_mission_coverage`, `missing_link_targets` counts distinct
successor IDs absent from the mounted tables, including links outside
the starting branches. `server_missing` counts existing rows without
a required server definition. `server_missing_by_type` groups those rows by
the mounted `MisType` and `LogicType` pair (both null for link-only tables).
`missing_server_continuation_types` counts those same missing rows by
compatibility with the server continuation loader. A `candidate` has a
recognized type pair but still needs valid objectives, transitions,
admission and rewards. `unsupported` means the pair has no server
continuation handler. A separate starter loader or a client-only action
cannot be used to infer one. Link-only rows are `unknown`. Zero counts
are omitted. All three groups remain gaps in the full profile.
Each starting-chain example for a missing server definition includes
`mis_type` and `logic_type` when the catalog provides them. A missing catalog
row has no type information. Client-only rows and local test missions do
not count toward server coverage.
The structural `starting_chain_frontiers` remain independent of admission.
`starting_chain_profession_frontiers` traces a separate path per profession
and skips configured missions whose starting, client acceptance or instance
admission excludes that profession. Each example lists unconfigured
client-only steps in `unconfigured_client_missions`.
`starting_chain_configured_route_frontiers` additionally stops at the first
configured mission with no authored prerequisite route for that profession.
Its `configured_route` examples include prerequisite IDs and contribute to
`missing_configured_routes`, without changing the catalog coverage counts.
Objective behavior and unconfigured client steps still require verification.
The acceptance check rejects an enabled recharge catalogue or a configured
test checkout. Both default to off in ordinary worlds. The check also
validates Practice pills when Practice is configured.
Client screens and the remaining cross-profile rules still need a live test.
See the [four-city integration example](config/README.md#repeat-the-four-city-check) for the two restart scenarios.

## Client sign-in

Add the [client HTTPS settings](config/client.md) to use the dedicated
`/server`, `/session` and device ticket routes with registered local test
accounts. This mode requires TLS. Leave the client block out for the
diagnostic API used in the quick start.

## Optional services

To serve `./cdn/version.txt` at [localhost:8080/version.txt](http://localhost:8080/version.txt),
put the file in `./cdn` and run the following command instead of the quick start.

```sh
uv run --locked pwm --database data.db --allow-registration --cdn-root ./cdn --cdn-port 8080
```

The optional `server.notice` settings generate login notices at
`/1799/res_zs/notice_<locale>/Android_Notice/Android_Notice.txt`:

```toml
[server.notice]
mode = "localized"

[server.notice.translations.EN]
title = "Town hall"
body = "Server news."

[server.notice.translations.FR]
title = "Événement"
body = "À bientôt !"
```

Both fields accept nonempty printable plain text without markup, control
characters or field delimiters. Locale keys are uppercase, two or three
letters. The response is UTF-8 without a BOM. An unconfigured locale returns
404, even if a static notice exists for it. Static and generated notice responses
include `Cache-Control: no-store`, including empty replies and missing translations.
This leaves ordinary resource caching unchanged. This header cannot remove a
previously cached response or prevent the client from opening its own window.

For HTTP testing, set `mode = "no-content"` and omit the translations.
This returns HTTP 204. The tested Android build still shows its built-in
welcome message on 204 and briefly displays an empty window on 404.
Supply a translation for every supported language. Without the
`server.notice` section, existing static files are served as usual.
For the standalone resource service, pass the same TOML document to
`experiments/serve_resources.py --notice-config notice.toml` alongside the mounts.

For all three listeners, provide your own [scene and protocol files](../experiments/README.md#локальный-сервер-global).
Options after `--` go to the existing world server.

```sh
uv run --locked pwm --database data.db --allow-registration --api-port 8060 --cdn-root ./cdn --cdn-port 8080 --game-port 3345 -- --game-scene scene.json --game-send-mask-file mask.bin
```

The same launch can use [TOML scenario inputs](config/scenario.md). From
the project directory, create a local file next to your private inputs.

```sh
uv run --locked python -m pwm.config.convert migrate scenario.toml -- --state data.db --allow-registration --port 8060 --game-port 3345 --game-scene scene.json --game-send-mask-file mask.bin
uv run --locked pwm --config scenario.toml --cdn-root ./cdn --cdn-port 8080
```

## Development

```sh
uv run --locked pytest tests/cdn
uv run --locked pytest
uv run --locked ruff check .
uv run --locked ruff format --check .
uv build
uv run --locked python tools/check_wheel.py
```

The first command runs CDN tests. The second runs the full suite, including tests for the development tools in `../experiments/`.

On Linux or WSL, run `make quick` for protocol, configuration, profile and clock checks. Use `make integration TESTS="tests/api tests/cdn"` to focus on specific directories. The default integration selection covers the game, API, database and CDN. `make load` exercises the catalog progression scenario alone. `make full` runs every collected test, including that scenario. Parallel targets use two workers by default. Use `make full WORKERS=16` on the RTX host.

Each target replaces its XML and JSON reports in `../out/tests`. Preserve a baseline in a separate directory with `make full REPORTS=../out/base`. Compare on the same host with the same worker count using `uv run --locked python ../experiments/pytest_timings.py ../out/tests/full.xml --baseline ../out/base/full.xml`. The total difference requires matching successful cases without skips. Individual durations overlap across workers, so their sum measures neither elapsed time nor CPU use.

For a sparse checkout, keep the test data alongside the source tree. The paths in the [workflow](../.github/workflows/server.yml) select the server, tools, configuration and test evidence. Extend that list when adding a fixture in another directory.
The progress and command coverage tests also read `../research/gameplay-progress.md`
and `../research/dungeon-coverage.md` to validate markers and evidence links.
The archive, frame comparison and voice settings tests use tracked files
under `../research/screenshots/` in `auto-combat`, `bugs/etherblade-terrain-122`,
`guest-chat-1212`, `map-acceptance`, `voice-settings-121` and
`windows-android-pilot`. These directories include JSON records as well as images.
Set `PWSERVER_ETHERBLADE_POLE` to your local Etherblade terrain file to include
the water transition check. It is skipped when the variable is unset.

The last command builds a fresh wheel in a temporary directory, imports every server module without development dependencies and runs the startup tests against the installed package. Pass `--output PATH` to create a new directory containing that wheel and its source distribution only after the checks pass.

[Server checks](../.github/workflows/server.yml) runs on pushes to master, pull requests and manual dispatch. The Linux job syncs the lockfile, runs Ruff and the full test suite, then checks the installed server. It uploads only the two verified distributions. The test log includes skip reasons. The job has no private terrain file, Android device, running game session or local acceptance profile. Run the separate acceptance scenarios on a prepared host.

The isolated protocol tests use `../experiments/protocol/fixture_fields.py`.
The wheel check copies that helper into its temporary test directory after
the runtime import check. The installation step needs a package index or a
populated cache even if the development environment is already installed.

### Request diagnostics

Set `request_diagnostics = true` in `[scenario]` or add
`--game-request-diagnostics` after the CLI separator `--`. The default is off.
Each game listener logs up to 20 distinct outcomes per 60-second window.
Repeated outcomes across sessions are suppressed. If a command has no handler
and budget remains, one of the 20 events is reserved for a
`game_unsupported_commands` summary at the end of the window or on shutdown.
It counts requests for the first 20 distinct unsupported command numbers across
all sessions. Further numbers contribute to `overflow`. A full event budget can
prevent the summary entirely. Use an isolated listener to correlate these counts
with a repeated UI action. The numbers alone cannot identify the action.

`game_request_rejected` distinguishes missing missions, failed eligibility
checks, disabled market profiles, closed markets, wrong scenes and distance
limits. Known commands without a handler carry their command number.
`game_request_accepted` records the transition to an accepted or completed
mission. Neither event includes account identifiers or request payloads.
