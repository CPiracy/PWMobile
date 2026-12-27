"""Convert authored local launcher options without opening a world or reading private inputs."""

import argparse
import json
import math
import os
import sys
from pathlib import Path

from pydantic import ValidationError

from pwm.config.documents import ConfigFiles
from pwm.config.models import Settings
from pwm.config.scenario import JSON_NULL, Inputs, Profiles, Scenario, argument_name
from pwm.config.world import parse_options

LEGACY_PROFILES = tuple(key for key in Profiles.model_fields if key != "recovery_points")


def _relative(source, base):
    """Relocate a reference without resolving its target's contents.

    Args:
        source: Original file or directory.
        base: Destination document directory.

    Returns:
        Relative path, or an absolute path for another drive.
    """
    absolute = source.resolve()
    try:
        return Path(os.path.relpath(absolute, base)).as_posix()
    except ValueError:
        return absolute.as_posix()


def _unique(items):
    """Keep authored JSON names unique and exclude private fields.

    Args:
        items: Original object entries, including duplicate keys.

    Returns:
        Unambiguous profile fields.

    Raises:
        ValueError: Encountered duplicate or sensitive fields.
    """
    result = {}
    for key, value in items:
        if key in result:
            raise ValueError("Duplicate JSON field")
        if key.lower().replace("-", "_") in {
            "password",
            "secret",
            "private_key",
            "access_key",
            "access_token",
            "refresh_token",
            "totp_secret",
            "tls_key",
            "accounts_file",
        }:
            raise ValueError("Private fields must stay outside the configuration")
        result[key] = value
    return result


def _encode(value):
    """Convert literal nulls without dropping keys or changing row order.

    Args:
        value: Authored JSON data.

    Returns:
        An equivalent TOML value.

    Raises:
        ValueError: A number is nonfinite or a field collides with the null marker.
    """
    if value is None:
        return {JSON_NULL: True}
    if isinstance(value, list):
        return [_encode(entry) for entry in value]
    if isinstance(value, dict):
        if JSON_NULL in value:
            raise ValueError("Reserved json_null field")
        return {key: _encode(entry) for key, entry in value.items()}
    if isinstance(value, float) and not math.isfinite(value):
        raise ValueError("Nonfinite profile number")
    return value


def _embed(source, key, base, external):
    """Read an intentionally selected authored profile.

    Args:
        source: Original JSON location.
        key: Scenario profile name.
        base: Parent of the TOML output.
        external: Files and directories reserved for external inputs.

    Returns:
        Inline data with a relocated path to terrain when needed.

    Raises:
        ValueError: The profile is external or cannot be converted.
    """
    path = source.resolve()
    if any(path.is_relative_to(item) for item in external):
        raise ValueError(f"{path}: external inputs cannot be embedded")
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"), object_pairs_hook=_unique)
        if not isinstance(data, (dict, list)):
            raise ValueError("Expected an object or array")
        if key == "quest" and isinstance(data, list) and not all(isinstance(item, dict) for item in data):
            raise ValueError("Expected an array of quest objects")
        if key in {"scene", "extra_scene", "home_scene"} and isinstance(data, dict):
            for field in ("ground_poles", "ground_mesh"):
                if isinstance(data.get(field), str):
                    data[field] = _relative(path.parent / data[field], base)
                elif field == "ground_mesh" and isinstance(data.get(field), list):
                    if data[field] and all(isinstance(part, str) and part for part in data[field]):
                        data[field] = [_relative(path.parent / part, base) for part in data[field]]
        if key == "bigworld_chat" and isinstance(data, dict) and isinstance(data.get("relay_directory"), str):
            data["relay_directory"] = _relative(Path(data["relay_directory"]), base)
        return data if key == "vouchers" else _encode(data)
    except ValueError as error:
        raise ValueError(f"{path}: {error}") from error


def convert_legacy(output, argv, *, inline=()):
    """Translate a standalone command into one new editable document.

    Args:
        output: New file to create, never an existing document.
        argv: Original options including --state.
        inline: Legacy profile inputs to embed. Recovery overrides are authored directly in TOML.

    Returns:
        The validated output with its original document metadata.

    Raises:
        ValueError: Unknown, missing or malformed authored profile.
        FileExistsError: The output already exists.
        SystemExit: Incompatible legacy arguments.
    """
    selected = set(inline)
    invalid = selected.difference(LEGACY_PROFILES)
    if invalid:
        raise ValueError(f"Only legacy profile inputs can be embedded: {sorted(invalid)}")
    output = Path(output)
    if output.exists():
        raise FileExistsError(output)
    _, args = parse_options(
        argv, database=None, api_port=8060, game_port=None, allow_registration=False, require_game=False
    )
    base = output.resolve().parent
    server = {
        "database": str(args.state) if str(args.state) == ":memory:" else _relative(args.state, base),
        "api_port": args.port,
        "game_port": args.game_port,
        "allow_registration": args.allow_registration,
    }
    settings = {}
    for key in Scenario.model_fields.keys() - {"inputs", "profiles"}:
        value = getattr(args, argument_name(key))
        if value is not None and value is not False and not (key == "world_id" and args.game_port is None):
            settings[key] = value
    inputs = {
        key: path.resolve() for key in Inputs.model_fields if (path := getattr(args, argument_name(key))) is not None
    }
    profiles = {}
    for key in LEGACY_PROFILES:
        source = getattr(args, argument_name(key))
        if source is None:
            if key in selected:
                raise ValueError(f"Missing profile: {key}")
            continue
        paths = source if isinstance(source, list) else [source]
        converted = [
            _embed(path, key, base, inputs.values()) if key in selected else _relative(path, base) for path in paths
        ]
        profiles[key] = converted if isinstance(source, list) else converted[0]
    settings["inputs"] = {key: _relative(path, base) for key, path in inputs.items()}
    settings["profiles"] = profiles
    try:
        model = Settings.model_validate({"server": server, "scenario": settings})
    except ValidationError as error:
        problems = []
        for detail in error.errors(include_input=False):
            parts = detail["loc"]
            origin = ""
            if parts[:2] == ("scenario", "profiles") and len(parts) > 2:
                origin = f"{getattr(args, argument_name(parts[2]))}: "
            problems.append(f"{origin}{'.'.join(map(str, parts))}: {detail['msg']}")
        raise ValueError("\n".join(problems)) from error
    return ConfigFiles.create(output, model)


def main(argv=None):
    """Run explicit migration or standalone validation.

    Args:
        argv: Optional command line for a test or script.
    """
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    migrate = commands.add_parser("migrate", help="Write one new document from standalone launch options.")
    migrate.add_argument("output", type=Path)
    migrate.add_argument(
        "--inline", action="append", default=[], metavar="PROFILE", help="Embed one authored JSON profile."
    )
    check = commands.add_parser("check", help="Check settings without opening referenced paths.")
    check.add_argument("files", nargs="+", type=Path)
    command = list(sys.argv[1:] if argv is None else argv)
    split = command.index("--") if "--" in command else len(command)
    args = parser.parse_args(command[:split])
    try:
        if args.action == "check":
            if split != len(command):
                parser.error("check accepts only TOML documents")
            ConfigFiles.load(args.files)
            print(f"Validated {len(args.files)} document(s)")
        else:
            if split == len(command):
                parser.error("Pass original launcher options after --")
            convert_legacy(args.output, command[split + 1 :], inline=args.inline)
            print(f"Created {args.output}")
    except (OSError, ValueError) as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
