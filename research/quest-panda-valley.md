# Panda Valley story

The release connects these branches through the same gate in scene 34. Entering private scene 590 records the selected entrance for that character. The other entrance then refuses admission. The receipt persists on exit and restart. An eligible return uses the same entrance and does not pay it again. A previously paid 4687 can activate its branch by entering from the actual gate, including at the former character level. Older reports retain their recorded stages and previous payouts.

| Branch | Prerequisite and visible server steps | Client actions confirmed on the server |
| --- | --- | --- |
| A | 4671, 4672, 4673, 4674, 4675, 4677, 4681, 4683, 4682 | 4676 photo, 4678 and 4679 quiz, 4680 bamboo |
| B | 4685, 4686, 4687, 4688, 4689, 4691, 4695, 4697, 4696 | 4690 photo, 4692 and 4693 quiz, 4694 bamboo |

This pack adds the ten server IDs 4673, 4674, 4675, 4677, 4681, 4683, 4688, 4689, 4691 and 4695. The existing prologues 4671, 4672 and 4685 keep their original local letter and dialogue rules, including their installed prerequisites. The five replacements 4682, 4686, 4687, 4696 and 4697 retain their installed awards and identities. The six confirmed photo and quiz quests are client-side bridges. Bamboo collections require five distinct local receipts in each branch, as recorded in the native quest objective count.

`MisCopyScene` rows 46730 and 46870 give the entry through scene 34 and model 9832 at the same gate. The release comments out `SceneClass` 590. Its local POLE resolves spawn, gate and every walking approach. `MisLimit.LowLevel=999` disables the original admissions above the release's level 799 ceiling. The pack exposes the new admissions and entrances at level 299 as an authored rule. Inner stages depend on the paid steps and verified private arrival. Classic's `TaskTempl.inl::CheckLevel` and `TaskServer.cpp::OnTaskReachSite` give comparable server-side checks for level and entry to an objective area.

The release supplies the photo target of both branches near the panda exhibit and the pickup's scene and index. The checked dry ground at the exhibit lies about 7.6 meters from the photo marker. The server uses that reachable observation point. The two handbook visits, their durations and the pickup duration are authored. The quiz verifies the release answers from `MisQA` rows 125, 126, 133 and 134, indexed by mission ID. Photo confirmation verifies the native completion message, locally assigned scene, location and order. The protocol provides no photo pixels to verify. The release client UI has not been exercised for this fallback.

## Mount and verify the profile

Use the local release and an already composed world. Keep the companion profile outputs beside the world output and include the existing support layers in their usual order.

```sh
python experiments/attach_quest_route_cases.py \
  --config "$world" --config "$combat" \
  --config "$mask" --config "$vendors" --config "$shops" --config "$exchanges" \
  --pack prototype/config/acceptance/quest-panda-valley.toml \
  --apk "$apk" --schema "$schema" --world-output "$output" --bag-output "$bag"
```

Set `PWM_PANDA_VALLEY_PROFILE` to the new world followed by the same combat and support layers, separated by the platform path separator. Use the usual prototype and experiment import paths. Run `pytest prototype/tests/game/test_panda_valley_route.py`. The TCP tests use separate temporary role databases and verify both branches and a migrated save.
