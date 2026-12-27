# Couple trials

The recurring Archosaur objectives 7765–7770 use reciprocal mission pairs 7765/7766, 7767/7768 and 7769/7770. Each spouse accepts an independent mission through the Guide Light contact in scene 6. The server verifies the current marriage, both acceptances, both characters at their assigned stations in the same scene instance, and two native gestures within six seconds. Either spouse can perform their gesture first. The first gesture expires if that character moves or leaves the server. Completion is written for both spouses in one transaction. Each spouse reports to their own contact and receives one native fixed payout for the attempt. The standard world-day reset governs repetition. Participants can abandon a pending assignment and return to it. An unfinished assignment from an earlier day is replaced on the next checked acceptance.

The release marks these objectives as repeatable spouse dailies (`MisLimit.IsLoop`, `MisBase` type 5 and logic 13). `ClientNpc` 1065, 1067, 1069, 1071, 1073 and 1075 identify the Guide Light models 3499–3504 and both original positions. Archosaur's POLE provides the standing height 303.53 at those two horizontal coordinates. The release's `MisEventTrigger` 3047/3048 runs voiceover behaviors. It does not identify a `CharInteractSingle` gesture. The pack chooses Sad/Happy, Clap/Meditate and Hand Heart/Greet as authored pairs using the native solo gesture IDs. Classic's `TaskTempl.inl` separates team and marriage checks. This implementation uses the acknowledged partnership and the two quest assignments as its participation gate.

## Mount the profile

Use the local release and an already composed world as input. Keep the existing combat layer and any additional support layers in their usual order.

```sh
python experiments/attach_quest_route_cases.py \
  --config "$world" --config "$combat" \
  --config "$mask" --config "$vendors" --config "$shops" --config "$exchanges" \
  --pack prototype/config/acceptance/quest-couple-gestures.toml \
  --apk "$apk" --schema "$schema" --world-output "$output"
```

Set `PWM_COUPLE_GESTURE_PROFILE` to the new world and those same support layers, separated by the platform path separator. Run `pytest prototype/tests/game/test_couple_gesture_trials.py` with the usual prototype and experiment import paths. The loopback tests cover the six authored gesture objectives, missed timing, separation, abandonment, the daily reset, restart and individual payout. They use two authenticated test clients and temporary role databases.

## Shared battle copies

| Public scene | Copy | Missions | Enemy models |
| --- | --- | --- | --- |
| 4 | 301 | 7759/7761 | 3491 |
| 93 | 302 | 7786 | 3491 |
| 38 | 303 | 7787 | 3492 |
| 11 | 304 | 7762/7764 | 3492 |
| 91 | 305 | 7760/7763 | 3493 and 3494 |
| 6 | 306 | 7788 | 3493 and 3494 |

The release binds these entries to its type 5, logic 15 spouse dailies and to the named routes in `MisMultiCopyScene`. A battle with two IDs assigns one ID to each spouse. For a route with one ID, each spouse accepts it independently. The assignment is tied to the same current marriage. Characters in the same ordinary team still need that assignment. Both must accept before either can enter. The entrance places them in the same copy instance and keeps other couples in separate instances.

The POLE mounts use the six native copy classes. The native airborne contacts in public scenes 4 and 93 require authored walkable approaches because the release coordinates exceed the supported flight clearance. The scene 4 contact is approximately 18 m from the original horizontal coordinates on dry shore. Scene 93 uses the connected upper lip near [90.25, 295.23, 99.25]. The local route search found no dry approach to the original lower location from the configured public spawn. Copy 302 stays near the native entry's horizontal coordinates on that lower surface. The other entrances, returns and copy actors use nearby checked surfaces. Copy enemy actors use their native model IDs. Their combat positions and HP are authored. Model 3493 belongs to Dawson, while mission 3493 is a separate activity.

Both spouses must be present in the copy and each must deal positive damage before its last opponent can fall. The server persists the room, HP, participation and completion. Leaving retains the unfinished attempt for the current day. Abandoning replaces the trial instance and resets its evidence, while the other spouse retains their acceptance. After victory each spouse returns to their own public contact to claim their fixed quest award once.

Apply `prototype/config/acceptance/quest-couple-battles.toml` with the same compiler after the gestures pack. Supply a distinct `--combat-output` and use the new combat file with the new world. Set `PWM_COUPLE_BATTLE_PROFILE` to those files and the usual support layers. Run `pytest prototype/tests/game/test_couple_battle_trials.py` with the same import paths. The loopback tests cover the six authored battle copies, both mission IDs in shared routes, ordinary team rejection, restart, abandonment and the next day.
