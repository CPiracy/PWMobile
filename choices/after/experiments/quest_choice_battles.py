"""Stage the private battles selected by an NPC response."""

from attach_quest_defeats import mounted_campaign
from compile_quest_balance import BalancePlan
from pwm.config.base import read_profile_document
from pwm.game.global_missions import parse_mission


def build_choice_battles(root, config_dir, scenes, previous, choices):
    """Require each new trial to be selected by its actual parent menu.

    Args:
        root: Mounted CDN directory.
        config_dir: Directory containing the local assignments and price plan.
        scenes: Scene profiles by class.
        previous: Effective mission rules before the choice expansion.
        choices: Fresh native choice rows by mission ID.

    Returns:
        Selected battles, private actors by room, and combat targets.

    Raises:
        ValueError: A choice is already installed or does not own its trial.
    """
    menus = {key: parse_mission(row, None) for key, row in choices.items()}
    if menus.keys() & previous.keys() or any(key != row.mission_id or not row.choice for key, row in menus.items()):
        raise ValueError("New choice battles require distinct, uninstalled parent menus")
    pack = read_profile_document(config_dir / "quest-choice-battles.toml")
    balance = BalancePlan.model_validate(read_profile_document(config_dir / "quest-balance.toml"))
    rows, actors, targets = mounted_campaign(root, pack, balance, scenes, previous | menus)
    visitors = sorted({job for scene in scenes.values() for job in scene.start_professions})
    for row in rows:
        key = row["prerequisite_id"]
        menu = menus.get(key)
        if menu is None or row["mission_id"] not in menu.choice or row["scene_class"] != menu.scene_class:
            raise ValueError(f"Trial {row['mission_id']} is not selected by its local menu")
        row["choice_prerequisite"] = key
        row["action"]["copy_scene"]["professions"] = visitors
    return rows, actors, targets
