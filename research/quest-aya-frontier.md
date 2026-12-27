# Aya's frontier investigation, assignments 2583 and 2584

Use the existing paid 2582 receipt to open the route through Aya 9437 in scene 592. Her marker comes from the earlier class-688 copy entrance. In the private room, the first 2583 report checks the client's four-second position. The second report checks the listed overlook at 9441 for one authored second. The first receipt must precede the second and the player must be in the room assigned to their own role.

The two receipts unlock three targets of model 9453. All three must fall before the three targets of model 9451 appear. The server persists each target and both battle slots. After the sixth defeat, the role returns to 9446 inside the room to collect the reward. Reconnect works during the battle and while the completed report is waiting.

The copy uses the registered 688 terrain. The lower entrance, witness positions and battle rosters are authored on checked surfaces near the client anchors. The six target IDs are server-local.

Apply `prototype/config/acceptance/quest-aya-frontier.toml` with `experiments/attach_quest_route_cases.py` and the current world, combat, and extra layers. Use both output layers in `PWM_ACCEPTANCE_PROFILE`:

```text
python -B -m pytest -q prototype/tests/game/acceptance_g1_aya_frontier.py
```
