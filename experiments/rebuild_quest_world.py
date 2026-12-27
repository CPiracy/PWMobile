"""Rebuild the v7 quest world with the existing profile compilers."""

import argparse
import hashlib
import json
import re
import runpy
import shutil
import sys
import tomllib
import traceback
from contextlib import chdir, redirect_stderr, redirect_stdout
from dataclasses import dataclass
from pathlib import Path

import tomlkit
from pwm.config.mission_catalog import cache_catalog_reads

EXPERIMENTS = Path(__file__).resolve().parent
REPO = EXPERIMENTS.parent
CONFIG = REPO / "prototype/config/acceptance"
RECIPE = CONFIG / "quest-world-replay-v7.toml"
SEED_PROFILES = (
    "maps-v7-quests-2480.toml",
    "lab-missions-v7-quests-2480.toml",
    "bag-v7-quests-2472.toml",
    "shared-copy-rules-4.toml",
    "rules.toml",
    "rewards.toml",
)
STAGE_NAME = re.compile(r"[a-z0-9][a-z0-9-]*\Z")


@dataclass(frozen=True)
class Command:
    """One compiler invocation and the files it is expected to create."""

    name: str
    tool: str
    args: tuple[str, ...]
    outputs: tuple[Path, ...]
    world: Path
    combat: Path


def plan_commands(stages, output, support, apk, schema, packs=None):
    """Thread the current world and combat paths through the recipe.

    Args:
        stages: Ordered compiler descriptions from the recipe.
        output: Destination of the staged profiles, policy fragments and logs.
        support: Additional config paths in their original precedence order.
        apk: Local Global APK used by the source validators.
        schema: Local client table schema used by the source validators.
        packs: Names of combined packs relative to the output directory.

    Returns:
        The validated command sequence in execution order.

    Raises:
        ValueError: A stage name, output flag or Trade location is invalid.
    """
    profiles = output / "profiles"
    world, combat = (profiles / filename for filename in SEED_PROFILES[:2])
    names = {"2480"}
    trade_mounted = False
    planned = []
    for stage in stages:
        name, tool = stage["name"], stage["tool"]
        if not STAGE_NAME.fullmatch(name) or name in names or not tool.startswith("attach_") or not tool.isidentifier():
            raise ValueError(f"Invalid or duplicate replay stage {name!r} using {tool!r}")
        names.add(name)
        trade = stage.get("trade", False)
        if trade and trade_mounted:
            raise ValueError("Trade may be mounted only once")
        trade_mounted |= trade
        config_flag = "--profile" if trade else "--config"
        args = [value for layer in (world, combat, *support) for value in (config_flag, str(layer))]
        if stage.get("resources", True):
            args.extend(("--apk", str(apk), "--schema", str(schema)))
        if pack := stage.get("pack"):
            path = output / "packs" / pack if packs and pack in packs else CONFIG / pack
            args.extend(("--pack", str(path)))
        args.extend(arg.format(config=CONFIG) for arg in stage.get("flags", ()))

        world_flag = stage.get("world_flag", "--output")
        if world_flag not in {"--output", "--world-output"}:
            raise ValueError(f"Invalid world output flag at {name}: {world_flag}")
        world = profiles / f"maps-v7-quests-{name}.toml"
        args.extend((world_flag, str(world)))
        outputs = [world]
        if stage.get("bag"):
            bag = profiles / f"bag-v7-quests-{name}.toml"
            args.extend(("--bag-output", str(bag)))
            outputs.append(bag)
        if stage.get("combat"):
            combat = profiles / f"lab-missions-v7-quests-{name}.toml"
            args.extend(("--combat-output", str(combat)))
            outputs.append(combat)
        planned.append(Command(name, tool, tuple(args), tuple(outputs), world, combat))
    return planned


def prepare_output(output):
    """Create the output directories only when the destination is empty.

    Args:
        output: New or empty output directory.

    Raises:
        ValueError: Prior files are present or the destination is a file.
    """
    if output.exists() and (not output.is_dir() or any(output.iterdir())):
        raise ValueError(f"Use an empty output directory: {output}")
    for directory in ("profiles", "day-03", "support", "packs", "logs"):
        (output / directory).mkdir(parents=True)


def seed_files(seed_dir, support):
    """Map the required support and starter files to their copied paths.

    Args:
        seed_dir: Directory containing the saved profiles and calendar.
        support: Four auxiliary profile paths in overlay order.

    Returns:
        Pairs of source paths and paths relative to the build output.

    Raises:
        ValueError: The calendar is missing or two copies would share a name.
    """
    files = [(seed_dir / "profiles" / name, Path("profiles") / name) for name in SEED_PROFILES]
    calendar = seed_dir / "day-03"
    files.extend((path, Path("day-03") / path.name) for path in sorted(calendar.glob("*.json")))
    if not (calendar / "lab-calendar.json").is_file():
        raise ValueError(f"Missing seed calendar: {calendar / 'lab-calendar.json'}")
    files.extend((path, Path("support") / path.name) for path in support)
    files.extend(
        (sidecar, Path("support") / sidecar.name)
        for path in support
        if (sidecar := path.parent / "mask.bin").is_file() and path.name == "mask.toml"
    )
    destinations = [target for _, target in files]
    if len(set(destinations)) != len(destinations):
        raise ValueError("Support file names must be distinct")
    return files


def relocate(value, prefixes):
    """Rewrite only strings beginning with an explicitly mapped input path.

    Args:
        value: Parsed TOML node that can contain file paths.
        prefixes: Pairs of old and local path prefixes with forward slashes.

    Returns:
        The input node with matching path values relocated.
    """
    if isinstance(value, dict):
        return {key: relocate(child, prefixes) for key, child in value.items()}
    if isinstance(value, list):
        return [relocate(child, prefixes) for child in value]
    if isinstance(value, str):
        path = value.replace("\\", "/")
        for old, new in prefixes:
            if path == old or path.startswith(old + "/"):
                return new + path[len(old):]
    return value


def stage_seeds(files, output, prefixes):
    """Copy the sources and apply path mappings to the copied TOML only.

    Args:
        files: Pairs of source paths and paths relative to the output.
        output: Directory receiving staged copies.
        prefixes: Explicit old and local path prefixes.
    """
    for original, relative in files:
        target = output / relative
        if prefixes and original.suffix == ".toml":
            with original.open("rb") as source:
                document = tomllib.load(source)
            updated = relocate(document, prefixes)
            if updated != document:
                target.write_text(tomlkit.dumps(updated), encoding="utf-8")
                continue
        shutil.copy2(original, target)


def run_stage(command, logs):
    """Run one existing compiler and stop if it fails or omits an output.

    Args:
        command: The compiled command line and required outputs.
        logs: Directory receiving the compiler's combined output.

    Raises:
        ValueError: The compiler failed or did not publish its expected files.
    """
    log = logs / f"{command.name}.log"
    script = EXPERIMENTS / f"{command.tool}.py"
    print(f"Building {command.name} ({command.tool})", flush=True)
    original_argv = sys.argv
    sys.argv = [str(script), *command.args]
    try:
        with log.open("w", encoding="utf-8") as stream, chdir(REPO), redirect_stdout(stream), redirect_stderr(stream):
            try:
                runpy.run_path(str(script), run_name="__main__")
            except SystemExit as error:
                if error.code not in (0, None):
                    traceback.print_exc(file=stream)
                    raise ValueError(f"{command.name} exited with {error.code}. See {log}") from error
            except Exception as error:
                traceback.print_exc(file=stream)
                raise ValueError(f"{command.name} failed: {error}. See {log}") from error
    finally:
        sys.argv = original_argv
    verify_outputs(command, log)


def verify_outputs(command, log):
    """Check published files and any inherited bag linked from the world.

    Route packs stage a new bag only when they add quest reward items. Their
    world may therefore retain the previous bag even when given --bag-output.

    Args:
        command: The compiled command line and its declared outputs.
        log: Compiler diagnostics to include in a failure.

    Raises:
        ValueError: A mandatory output or a referenced bag is missing.
    """
    route_bag = None
    if command.tool == "attach_quest_route_cases":
        route_bag = next((path for path in command.outputs if path.name.startswith("bag-")), None)
    required = (path for path in command.outputs if path != route_bag or path.exists())
    if not all(path.is_file() and path.stat().st_size for path in required):
        raise ValueError(f"{command.name} did not create its expected outputs. See {log}")
    if route_bag is not None:
        with command.world.open("rb") as source:
            profiles = tomllib.load(source).get("scenario", {}).get("profiles", {})
        if isinstance(bag := profiles.get("bag"), str):
            bag_path = command.world.parent / bag
            if not bag_path.is_file() or not bag_path.stat().st_size:
                raise ValueError(f"{command.name} references a missing bag: {bag_path}. See {log}")


def input_hashes(files):
    """Hash the locally supplied source files.

    Args:
        files: Paths read by staging or by a compiler.

    Returns:
        A mapping of file names to SHA256 hex digests.
    """
    result = {}
    for path in files:
        with path.open("rb") as stream:
            result[str(path)] = hashlib.file_digest(stream, "sha256").hexdigest()
    return result


def execute(commands, output, source_files):
    """Run the recipe and verify that each supplied source file survived unchanged.

    Share validated client-table reads across compilers. Each stage still
    loads and validates the current world and its outputs. Verify the
    original inputs even when a compiler exits unsuccessfully.

    Args:
        commands: Validated compiler invocations in execution order.
        output: Build output containing a logs directory.
        source_files: Supplied source files to check for mutation.

    Raises:
        ValueError: A compiler failed or a supplied file changed.
    """
    originals = input_hashes(source_files)
    (output / "input-sha256.json").write_text(json.dumps(originals, indent=2) + "\n", encoding="utf-8")
    try:
        with cache_catalog_reads():
            for command in commands:
                run_stage(command, output / "logs")
    finally:
        if originals != input_hashes(source_files):
            raise ValueError("A source file changed during the replay")


def parse_args(argv):
    """Parse the local files, output location and optional path relocation.

    Args:
        argv: Command-line arguments, or None to read the process arguments.

    Returns:
        The parsed options for the requested build.
    """
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seed-directory", type=Path, required=True, help="Local 2480 directory with profiles and day-03")
    parser.add_argument("--support", type=Path, action="append", required=True, help="Additional profile in overlay order")
    parser.add_argument("--apk", type=Path, required=True, help="Local Global APK for source validation")
    parser.add_argument("--schema", type=Path, required=True, help="Local client table schema or directory")
    parser.add_argument("--output-directory", type=Path, required=True, help="New or empty destination outside the checkout")
    parser.add_argument("--recipe", type=Path, default=RECIPE, help="Ordered build recipe")
    parser.add_argument(
        "--path-prefix", action="append", nargs=2, metavar=("OLD", "LOCAL"), default=[],
        help="Replace a source path prefix in copied TOML with a local path",
    )
    parser.add_argument("--dry-run", action="store_true", help="Print complete commands without writing files")
    return parser.parse_args(argv)


def main(argv=None):
    """Build the complete world or emit the exact invocation plan.

    Args:
        argv: Command-line arguments, or None to read the process arguments.

    Raises:
        ValueError: A required input is missing or the build failed.
    """
    args = parse_args(argv)
    output = args.output_directory.resolve()
    if output.is_relative_to(REPO):
        raise ValueError(f"Choose an output directory outside the checkout: {output}")
    source_support = [path.resolve() for path in args.support]
    support = [output / "support" / path.name for path in source_support]
    apk, schema = args.apk.resolve(), args.schema.resolve()
    recipe = args.recipe.resolve()
    with recipe.open("rb") as stream:
        configuration = tomllib.load(stream)
    packs = configuration.get("combined_packs", {})
    if any(Path(name).name != name or Path(name).suffix != ".toml" for name in packs):
        raise ValueError("Combined packs must have distinct TOML file names within the packs directory")
    commands = plan_commands(configuration["step"], output, support, apk, schema, packs)
    if not commands:
        raise ValueError("The recipe has no build stages")
    if len(source_support) != 4:
        raise ValueError("Pass four --support profiles in mask, vendor, shops, stone order")
    files = seed_files(args.seed_directory.resolve(), source_support)
    pack_sources = [CONFIG / file for group in packs.values() for file in group]
    stage_sources = [
        CONFIG / pack for stage in configuration["step"] if (pack := stage.get("pack")) and pack not in packs
    ]
    source_files = [source for source, _ in files] + [apk, recipe, *pack_sources, *stage_sources]
    source_files.extend([schema] if schema.is_file() else sorted(path for path in schema.rglob("*") if path.is_file()))
    source_files = list(dict.fromkeys(source_files))
    for source in (*source_files, *(EXPERIMENTS / f"{command.tool}.py" for command in commands)):
        if not source.is_file():
            raise ValueError(f"Missing local input: {source}")
    if not schema.exists():
        raise ValueError(f"Missing local schema: {schema}")
    invocation_plan = json.dumps([
        {"stage": command.name, "script": f"experiments/{command.tool}.py", "args": command.args}
        for command in commands
    ], indent=2, ensure_ascii=False) + "\n"
    if args.dry_run:
        print(invocation_plan, end="")
        return
    prepare_output(output)
    prefixes = [(old.replace("\\", "/").rstrip("/"), Path(new).resolve().as_posix()) for old, new in args.path_prefix]
    stage_seeds(files, output, prefixes)
    for name, fragments in packs.items():
        joined = "\n".join((CONFIG / fragment).read_text(encoding="utf-8") for fragment in fragments)
        (output / "packs" / name).write_text(joined, encoding="utf-8")
    (output / "commands.json").write_text(invocation_plan, encoding="utf-8")
    execute(commands, output, source_files)
    final = commands[-1]
    result = json.dumps({"world": str(final.world), "combat": str(final.combat), "support": list(map(str, support))})
    (output / "profile-paths.json").write_text(result + "\n", encoding="utf-8")
    print(result, flush=True)


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError) as error:
        raise SystemExit(str(error)) from error
