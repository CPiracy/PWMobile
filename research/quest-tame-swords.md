# Tame Each Sword, assignment 4186

The existing receipt from 4185 opens the return to scene 452. The swords from the client records are 6804 and 6806. Both are captured separately. Witness 6807 is a distinct actor and cannot satisfy either slot. The role then reports inside the room to 6805. Reconnecting preserves individual captures and the unpaid report.

The public entry uses the southern island of scene 213. The authored Feitian marker in scene 4 accesses that shore. The private room retains its scene-class geometry and uses the walkable surface at the copy entrance. Its reported source spawn height falls below that surface. The two short capture durations, positions near the witness and public contact placement are authored server rules.

Apply the island map first, then mount the route:

```text
python -B experiments/attach_quest_field_maps.py --help
python -B experiments/attach_quest_route_cases.py --help
```

Supply the current world, combat and additional configuration layers to both commands. Use `prototype/config/acceptance/quest-sword-island.toml` for the map overlay and `prototype/config/acceptance/quest-tame-swords.toml` for the route overlay. Keep the existing combat layer.

Run the TCP check against the assembled profile in `PWM_ACCEPTANCE_PROFILE`:

```text
python -B -m pytest -q prototype/tests/game/acceptance_g1_tame_swords.py
```
