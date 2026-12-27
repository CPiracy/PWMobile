# Climb to Heavenfall Tower F3, assignment 300

The existing receipt from 7330 and level 32 enable enrollment when the role begins a charged Normal Tower run. The ordinary level-27 entrance and assignment 299 continue to use F1 in class 242. The F1 opponent retains its existing server ID and combat behavior.

Each boss must fall in the current run. Victory sends the tower result (10761). Advancing uses the client's next-floor command (12593), checks the current saved floor and previous boss, and responds with 10437 and the updated 12628 window. Each next-floor request keeps the same paid attempt. Only the current floor's boss can be hit. A reconnect restores the exact active floor and the prior defeats. Leaving unfinished and starting again charges a new attempt and resets all three bosses.

The next two opponents use the verified Goldenback and Thunder Lich models on reachable points in the same class-242 terrain. The first three recommended ratings come from the client's Tower table, which does not supply their spawn roster. The two added boss placements and HP are authored. The assignment has no native contact, so the local manual hand-in uses the established tower contact 5522 in scene 6.

Apply `prototype/config/acceptance/quest-heavenfall-floor-three.toml` with `experiments/attach_quest_route_cases.py`. Use the combined world and combat outputs with the existing extra layers in `PWM_ACCEPTANCE_PROFILE`:

```text
python -B -m pytest -q prototype/tests/game/acceptance_g1_heavenfall.py
```
