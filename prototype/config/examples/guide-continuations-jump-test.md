# Portal and descent acceptance

Use a private copy of the [four-city continuation profile](guide-continuations-test.md)
with the eight additional scenes. This test extends the route after 1977.
The [recorded checks](../../../research/quest-runtime.md#штатный-переход-к-коробке-first-jump)
describe the portal, the object and the delivery. Keep the mounted data and
the generated profiles outside the repository.

Save these two rules as `jump-rules.json`. Include its path in the
`mission_rules` array alongside the existing rule files.

```json
[
  {
    "limit_id": 311,
    "logic_id": 865,
    "event_id": 311,
    "client_action": true,
    "turn_in_on_interaction": true,
    "action": {
      "reach": {
        "point": "target",
        "target_kind": "object",
        "requires_interaction": true,
        "radius": 2
      }
    }
  },
  {
    "limit_id": 312,
    "logic_id": 374,
    "automatic_from": [{"mission_id": 311, "column": "NextMisID0"}],
    "action": {"complete_on_accept": true}
  }
]
```

Save these two entries as `jump-rewards.json`. Include its path in the
`starter_rewards` array alongside the existing reward files.
Enable `"2080": {"bound": true}` in the table-backed bag's `items`.
The mounted bag table supplies stack limits.

```json
{
  "311": {"experience": 94, "silver": 122, "skill_soul": 10},
  "312": {
    "experience": 94,
    "silver": 122,
    "skill_soul": 10,
    "items": [{"item_id": 2080, "quantity": 1}]
  }
}
```

Extend the existing scene 11 under `[[scenario.profiles.extra_scene]]`.
These portal and landing tolerances are local test settings. The object
radius must match the mounted interaction radius. The test walks from the
portal exit into range before interacting.

```toml
practice_jump = true

[scenario.profiles.extra_scene.mission_portal]
portal_id = 2
mission_id = 311
source = [108.769302, 327.600006, 213.678284]
radius = 1.25
destination = [95.769997, 350.640015, 199.199997]

[scenario.profiles.extra_scene.jump_landing]
mission_id = 311
departure = [95.19730377197266, 350.65, 201.0953369140625]
departure_radius = 1.5
landing = [112.45763397216797, 327.6, 218.3418426513672]
landing_radius = 1.5
```

Run from `prototype` with the extended maps and continuation files.

```sh
PWM_ACCEPTANCE_PROFILE="$maps:$mask:$missions" \
  uv run --locked pytest -q -s tests/game/acceptance_starts.py -k restart_at_guide
```

The loopback client drives a synthetic descent between configured areas.
Verify the actual controls and landing trajectory separately in the app.

## Two additional loopback routes

Use the [extra battle profiles](guide-continuations-beetle-extra-test.md)
for 1975 and 1976. Append [the interaction rules](guide-continuations-jump-extra-rules-test.json)
to the `mission_rules` file list and [the test rewards](guide-continuations-jump-extra-rewards-test.json)
to `starter_rewards`. Each new step pays one XP and one silver in this test.
Portal IDs 900001 and 900002, transfer points, landing zones and payouts
are local fixtures. Keep them out of the client acceptance profile until
the corresponding requests and locations are measured.

In the 28-scene lab profile, add these fields to the existing primary
scene 91. Insert the flag before its child tables.

```toml
practice_jump = true

[scenario.profiles.scene.mission_portal]
portal_id = 900001
mission_id = 313
source = [109.05,306.39,275.75]
radius = 1.25
destination = [101.71,330.27,277.9]

[scenario.profiles.scene.jump_landing]
mission_id = 313
departure = [101.71,330.27,277.9]
departure_radius = 1.5
landing = [109.30,306.39,275.75]
landing_radius = 1.5
```

Add the following to the existing entry for scene 38 in the extra scene
array. Keep both child tables before the next array element.

```toml
practice_jump = true

[scenario.profiles.extra_scene.mission_portal]
portal_id = 900002
mission_id = 315
source = [234.94,299.41,157.65]
radius = 1.25
destination = [159.58,330.16,251.25]

[scenario.profiles.extra_scene.jump_landing]
mission_id = 315
departure = [151.75,330.85,249.25]
departure_radius = 0.24
landing = [235.19,299.41,157.65]
landing_radius = 1.5
```

Run the same loopback test as above. Check 1975 → 313 → 314 and
1976 → 315 → 316. The portal requires an accepted mission. Using it
must preserve that state until the player interacts with the object.
For 315 walk from the interaction point to the separate takeoff area.
The cell at the object has extra navigation intervals and cannot serve
as an unconditional jump origin. Verify the descent, the next hand-in
and rejection of a repeated reward after reopening the database.
