# Pirate rescue, assignments 3452 and 3453

The receipt from 3451 still opens the shoreline investigation. Scene 213 has two separate islands. The reachable landing sites use nearby shore surfaces on the same islands as the client's marks. The southern check lasts two seconds. The northern mark is an immediate receipt and requires the southern receipt first. The ordinary Feitian network links the southern shore to scene 6 and the northern shore to scene 38.

The northern contact 6651 opens private room 404 after both checks. A hostile 6654 pressures ward 6652, and ignoring that pressure fails the attempt. The ward and enemy health reset for a repeat. Victory returns the role to 6651 for a manual reward. The short encounter's health, damage and pulse intervals are authored tunables.

Apply `quest-pirate-shores.toml` with `experiments/attach_quest_field_maps.py` and use the resulting world with `experiments/attach_quest_route_cases.py` and `quest-rescue-pirates.toml`. Pass the current combat layer and existing extra layers to both commands. Use the resulting world and combat layers in `PWM_ACCEPTANCE_PROFILE`:

```text
python -B -m pytest -q prototype/tests/game/acceptance_g1_rescue_pirates.py
```
