# Mirage: Illusion, assignment 3308

The paid 3374 receipt lets Annie 9032 open the Illusion stage. The role visits the checked central pillar, finds the real reflection among two shadows, and defeats the revealed Mirage Devil. The stage uses class 359 and the existing return to Annie in scene 4. Interacting with the reflection before the pillar, touching a shadow, or trying to hit the hidden opponent leaves the stage unchanged.

The pillar interaction comes from the client assignment description. The placement of the pillar, the three figures, the fight and their models are authored as a local puzzle on the mounted 359 terrain. No original quest script is required.

The same map template still offers Annie's 3304 production assignment. One role can have both quests active. Each entry saves the selected branch together with the role's location, and a reconnect restores its own phase and actors. Leaving one branch, completing the other and returning to the first preserves each quest's state and material rules.

Apply `prototype/config/acceptance/quest-mirage-illusion.toml` with `experiments/attach_quest_route_cases.py` over a profile that already includes the 3304 crafting copy. Use the resulting world and combat layers in `PWM_ACCEPTANCE_PROFILE`:

```text
python -B -m pytest -q prototype/tests/game/acceptance_g1_mirage_illusion.py
```
