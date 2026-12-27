# Ordered investigations and defence sequences

The mounted package adds 18 missions in three story sequences. Existing entry history for 3481, 4526, and 4871 still satisfies the corresponding story gate. The content uses the mounted Mobile release for mission IDs, order, minimum levels, fixed bonuses, contacts, copy terrain, and explicit defeat quotas. Server scripts and combat timing come from the local rules.

## Golden Mask

Mission 3482 starts at the Old Man in Dragon Battlefield (scene 346). Inspect the upper dune, return by the Feitian marker, and follow the lower approach to the Golden Mask. The first observation is saved independently. The mask has its own two-second client action, 3483. This action opens personal scene 430 for 3484.

The two corrosive phases have separate stationary admission timers and their own hostile actors. After surviving them, defeat the manifested Golden Mask (model 6683) while keeping the rescued man alive. Earlier payments survive a lost connection. An unfinished continuous trial returns to its entrance and starts over on a new admission.

## Altar at the Molten Temple

A Feitian marker in City of the Lost leads to Langford on the upper shore of scene 1305. The existing connection between the lower shore and scene 11 remains available. Mission 4527 begins at Langford and holds the altar against attackers in its native copy 562. The entrance and Safe use the same checked upper surface. Recovery verifies movement in both directions around the exact authored personal spawn.

Each of 4528–4532 requires 40 individually defeated Wraiths of model 8849. A stage consists of five groups of eight. Each new group becomes targetable after the previous group dies. Only active enemies apply pressure to the altar. The altar regains its assigned initial health at the start of each new mission or retry. A failed stage stops the sequence, while a paid stage opens the next in the same room. Reconnecting resets only the unfinished stage and returns the role to Langford.

## The Yosef investigation

A Feitian marker in scene 11 leads to the public court of scene 1333 and connects the story to personal scene 635. White, Ivan, Moonless, and the witness are mounted at the locations supported by the same native terrain. Missions 4872 and 4873 use ordered checked interactions for disclosing the evidence and confirming the witness. The interactions encode evidence as personal receipts.

The battles of 4874 and 4881 use distinct appearances of the demonic Yosef. Once 4875 is reached, the transfer of Stormbringer Force requires two stationary interactions for a total of six seconds at Ivan and Moonless. Progress through finished actions is saved. Moving away or reconnecting cancels an unfinished timer. The renewed battles of 4876 and 4877 use separate copies of the exact 8955 actor. The final 4878 requires eight confirmed kills of model 8957.

Public contacts are placed on the corresponding surface of scene 1333 so the role can report and re-enter across sessions. This gives each mission an explicit departure and avoids stranding characters who already have the old 4871 receipt. The local quest retains the release's manual reports and automatically pays the two final victories on return.

## Applying the packages

Each field pack adds checked two-way Feitian markers to the existing public maps. Apply the matching route pack after the field pack. Use the resulting world and combat layers as input to the next sequence. All other mounted layers remain arguments throughout.

| Sequence | Field pack | Route pack |
| --- | --- | --- |
| Golden Mask | `quest-golden-mask-field.toml` | `quest-golden-mask.toml` |
| Altar | `quest-altar-field.toml` | `quest-altar-defence.toml` |
| Yosef | `quest-yosef-field.toml` | `quest-yosef-investigation.toml` |

```sh
python experiments/attach_quest_field_maps.py \
  --config WORLD.toml --config COMBAT.toml --config EXTRA.toml \
  --pack prototype/config/acceptance/quest-altar-field.toml \
  --output FIELD_WORLD.toml

python experiments/attach_quest_route_cases.py \
  --config FIELD_WORLD.toml --config COMBAT.toml --config EXTRA.toml \
  --pack prototype/config/acceptance/quest-altar-defence.toml \
  --apk "$APK" --schema "$SCHEMA" \
  --world-output SEQUENCE_WORLD.toml --combat-output SEQUENCE_COMBAT.toml \
  --bag-output SEQUENCE_BAG.toml
```

Include every extra mounted layer as its own `--config`. If a sequence adds bag rewards, the compiler points the output world layer at the expanded bag. The route compiler checks the relevant native copy and kill definitions before publishing. The native TCP scenarios use temporary databases and listener-assigned ports.

```sh
pytest -q prototype/tests/game/test_mission_trials.py \
  prototype/tests/game/test_personal_copy_branches.py \
  prototype/tests/game/test_mission_area_prerequisite.py
pytest -q prototype/tests/game/acceptance_f2_sequences.py
```

Set `PWM_ACCEPTANCE_PROFILE` to the mounted owners and accompanying layers for the last command, separated by the platform path separator.
