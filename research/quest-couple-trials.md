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
