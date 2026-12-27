# Crane attack and the Realm of Fate

The route adds five server assignments. Its compiled profile also confirms four client interactions and places seven existing assignments on the connected story route. The installed letter 2165 remains the public introduction.

| Mission | Required work |
| --- | --- |
| 2167 | Enter private copy 736 in City of the Plume after the children's song. Defeat five Crane Spirits and report to Skylar. |
| 2169 | Follow Skylar to the altar. Enter private copy 737, defeat three Necromancers and two Nether Striders, and report to Skylar. |
| 2171 | Touch the lotus on its original public map. Enter personal Realm of Fate 734 and report to the figure inside the copy. |
| 2173 | Touch the first Fate Bubble. Pause at two observation points in order and report locally. |
| 2179 | Use the second bubble to reach Divine Realm 735. After the two dialogues, touch the third bubble in Realm of Fate 738. Follow Ashwing through Old City of the Plume 733 and report to the White Crane. |

The old admissions give a lower level of 99999. The battle entrances and initial Fate entrance use an authored minimum of 299, following the native level 299 used by the nearby released steps 2163 and 2164. The lotus ambush also requires the Crane Spirit victory. Characters already paid for 2168 must still complete the earlier ambush.

The public entrances use `MisCopyScene` rows 50022, 50023 and 50021. The opponents use `ClientNpc` rows 3914–3918 and 3919–3923. The first roster is commented out in the current release tables. The pack retains its participant models and uses reachable floor positions near those markers. Skylar's first contact is set down on the reachable POLE surface about 6.4 meters from the native point. The battle HP and the two observation stations are authored. Classic's `TaskServer.cpp::OnTaskKillMonster` records defeat evidence from the server. Its `OnTaskReachSite` checks the reported location before counting an objective.

The lotus and three Fate Bubble timings use native `MisAction` rows 67863–67866. They keep the horizontal coordinates and four-second duration. The checked contact starts a station timer, and client completion still requires the role to hold that position. The second bubble follows native event 5076 and behavior 920 into 735. The subsequent passages into 738 and 733 connect to the target scenes in the native quest records. The old-city path uses a POLE-checked series of 28 consecutive route legs between the native acceptance and destination. The server advances Ashwing along that route and persists completed legs, while reconnecting reopens the current leg.

Scene transfers write the current completion, payment, next mission and assigned position in one transaction. Explicit returns restore the owning character's previous scene. A paid passage can admit its owner again at the actual contact without paying a second time. Older records preserve their stages and amounts. Unfinished migrated objectives resume against the new route. The release gives the five new server assignments no fixed payout. The seven replaced local assignments 2166, 2168, 2175, 2176, 2178, 2180 and 2181 retain their installed awards. The four client bridges are 2170, 2172, 2174 and 2177.

## Mount and verify the profile

Use the local release and an already composed world. Keep the four support layers in their existing order.

```sh
python experiments/attach_quest_route_cases.py \
  --config "$world" --config "$combat" \
  --config "$mask" --config "$vendors" --config "$shops" --config "$exchanges" \
  --pack prototype/config/acceptance/quest-crane-fate.toml \
  --apk "$apk" --schema "$schema" --world-output "$output" --combat-output "$output_combat"
```

Set `PWM_CRANE_FATE_PROFILE` to the new world, new combat and the four support layers, separated by the platform path separator. Use the usual prototype and experiment import paths. Run `pytest prototype/tests/game/test_crane_fate_route.py`. The loopback tests use temporary role databases. They cover ordered movement, authentic combat actions, timed contact, interrupted scene persistence, replay, and older paid records. The installed client UI is outside this loopback check.

For 2171, the public entrance uses scene 38 and the recipient uses private scene 734. Strict startup checks the action center on the same POLE surface that the live dialogue uses. Classic's `OnTaskCheckAward` checks the NPC finish mode before awarding a dialogue, and `OnTaskReachSite` checks the world's tag before spatial credit. Here the mobile mission placement and the assigned personal copy determine the recipient and its scene. Run `pwm --check-acceptance-profile` again with the same mounted files after updating the server. Existing exported profiles already include both scenes and the recipient coordinates.
