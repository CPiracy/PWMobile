"""Cross-check local Global response numbers against actual sends and model constructors."""

import ast
from collections import defaultdict
from importlib import import_module
from pathlib import Path
from types import ModuleType

from pwm import game, protocol
from pwm.game import global_activity_play, global_auto_sell, global_missions
from pwm.protocol.catalog import COMMANDS


def _resolve(node, namespace):
    """Resolve constants and module attributes without evaluating call expressions.

    Args:
        node: AST node containing the command expression.
        namespace: Globals of the module being inspected.

    Returns:
        The literal or bound value, or None for a dynamic expression.
    """
    if isinstance(node, ast.Constant):
        return node.value
    if isinstance(node, ast.Name):
        return namespace.get(node.id)
    if isinstance(node, ast.Attribute):
        module = _resolve(node.value, namespace)
        if isinstance(module, ModuleType):
            return getattr(module, node.attr, None)
    return None


def outgoing_sites():
    """Find static emission candidates, including queued messages and indirect replies.

    Creating a model alone does not establish transmission.

    Returns:
        GC numbers mapped to source sites and a separate index of expressions
        that require review.
    """
    sites = defaultdict(list)
    dynamic = defaultdict(list)
    for package in (game, protocol):
        for path in sorted(Path(package.__file__).parent.glob("*.py")):
            module = import_module(f"{package.__name__}.{path.stem}")
            tree = ast.parse(path.read_text(encoding="utf-8-sig"))
            for node in ast.walk(tree):
                if not isinstance(node, ast.Call) or not node.args:
                    continue
                method = getattr(node.func, "attr", getattr(node.func, "id", None))
                if method not in {
                    "reply",
                    "write_reply",
                    "reply_to_friend_role",
                    "write_wire_frame",
                    "send_frame",
                    "command_type",
                }:
                    continue
                operand = node.args[1 if method in {"reply_to_friend_role", "send_frame"} else 0]
                number = _resolve(operand, vars(module))
                location = f"{path.name}:{node.lineno}:{method}"
                if not isinstance(number, int):
                    dynamic[f"{method}({ast.unparse(operand)})"].append(location)
                elif number not in (1, 2):
                    if COMMANDS[number].name.startswith("GC_"):
                        sites[number].append(location)
                    elif method != "command_type":
                        raise ValueError(f"{location}: unexpected client command {number}")
    for event, (_, number) in global_missions.COPY_SCENE_EVENTS.items():
        if number is not None:
            sites[number].append(f"global_missions.COPY_SCENE_EVENTS.{event}")
    for mode, channels in global_activity_play.SCORE_CHANNELS.items():
        for number in channels:
            sites[number].append(f"global_activity_play.SCORE_CHANNELS.{mode}")
    for mode, number in global_activity_play.RESULT_CHANNELS.items():
        sites[number].append(f"global_activity_play.RESULT_CHANNELS.{mode}")
    sites[global_auto_sell.SELECTED].append("global_auto_sell.update")
    return dict(sites), dict(dynamic)
