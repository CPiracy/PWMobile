"""Resolve per-scene recovery points independently of login coordinates."""

from dataclasses import replace

from pwm.config.mission_catalog import localized_rows, private_arrival_point
from pwm.events import record
from pwm.game.navigation import wire_height, wire_interval


def valid_return(scene, start, centimetres):
    """Check that the client can reach and persist a decoded correction.

    Args:
        scene: Loaded terrain profile.
        start: Authoritative position before correction.
        centimetres: Integer coordinates sent or simulated for the client.

    Returns:
        Whether the decoded position supports movement and a subsequent login.
    """
    point = tuple(wire_height(v / 100) for v in centimetres)
    return scene.accepts_move(start, point) and scene.accepts_saved_position(point, scene.ground_profile)


def exit_directions(scene, position, origin, *, exact_surface=False):
    """Check reversible half-unit client steps from one transmitted position.

    Args:
        scene: Loaded terrain profile.
        position: Authoritative position saved by the server.
        origin: Position decoded by the client on entry or correction.
        exact_surface: Verify exact neighboring heights for an authored personal spawn.

    Returns:
        Directions with exactly one compatible, restorable neighboring floor.
    """
    x, y, z = origin
    steps = []
    for direction, dx, dz in (("+x", 0.5, 0), ("-x", -0.5, 0), ("+z", 0, 0.5), ("-z", 0, -0.5)):
        px, pz = wire_height(x + dx), wire_height(z + dz)
        candidates = []
        for height in set(scene.ground.surfaces_at(px, pz)):
            low, high = wire_interval(height - scene.ground.step, height + scene.ground.step)
            if not low <= y <= high:
                continue
            point = (px, height, pz)
            try:
                checked = point if exact_surface else scene.ground.resolve_entry(point)
            except ValueError:
                continue
            target = tuple(wire_height(value) for value in checked)
            if exact_surface and not scene.ground.on_surface(target):
                continue
            if (
                target != origin
                and all(
                    scene.accepts_move(start, target) and scene.accepts_move(target, start)
                    for start in {position, origin}
                )
                and scene.accepts_saved_position(target, scene.ground_profile)
                and valid_return(scene, target, scene.ground_correction(target))
            ):
                candidates.append(target)
        if len(candidates) == 1:
            steps.append(direction)
    return steps


def inspect_point(scene, source, *, catalog):
    """Check projection, client precision and reversible steps for one candidate.

    A neighboring floor may have a different height. Count an exit only if
    the client can take a reversible step to one floor from either transmitted
    position. Check both the float32 assignment and the centimetre correction
    against the authoritative position used by the movement handler.

    Args:
        scene: Loaded scene using ground checks.
        source: Candidate coordinates on that scene.
        catalog: Allow stale heights on single floors for mounted data.

    Returns:
        Projection, persistence, wire round trip and possible exit directions.

    Raises:
        ValueError: The floor cannot be selected unambiguously.
    """
    exact_surface = False
    try:
        position = scene.ground.resolve_entry(source, recovery=catalog)
    except ValueError:
        if (
            catalog
            or not scene.personal_copy
            or tuple(source) != tuple(scene.spawn)
            or not scene.ground.on_surface(source)
            or scene.ground.in_water(source)
        ):
            raise
        position, exact_surface = tuple(source), True
    entry = tuple(wire_height(value) for value in position)
    centimetres = scene.ground_correction(position)
    correction = tuple(wire_height(value / 100) for value in centimetres)
    restorable = scene.accepts_entry_position(position, scene.ground_profile)
    valid = valid_return(scene, position, centimetres)
    steps = []
    if restorable and valid:
        corrected_steps = set(exit_directions(scene, position, correction, exact_surface=exact_surface))
        steps = [
            direction
            for direction in exit_directions(scene, position, entry, exact_surface=exact_surface)
            if direction in corrected_steps
        ]
    return dict(
        scene=scene.class_id,
        source=source,
        round_trip_steps=steps,
        position=position,
        entry_position=entry,
        correction_position=correction,
        restorable=restorable,
        valid_return=valid,
    )


def resolve_recovery_points(root, scenes, *, overrides=None, report_recovery=False):
    """Select checked authored coordinates or prefer the mounted table by default.

    A mission may enter a private map below an isolated platform. Apply
    the private entry projection limit before selecting its recovery point.

    Args:
        root: Optional mounted resource root.
        scenes: Loaded public scenes and private templates in profile order.
        overrides: Scene IDs mapped to authored coordinates or the literal fallback selection.
        report_recovery: Report catalogue usability and the selected source per checked scene.

    Returns:
        Scene copies with verified recovery coordinates when available.

    Raises:
        ValueError: The tables conflict or an authored fallback is unusable.
    """
    keys = {scene.class_id for scene in scenes if scene.require_ground_contact}
    overrides = {int(key): value for key, value in (overrides or {}).items()}
    if unavailable := overrides.keys() - keys:
        scene_ids = ", ".join(map(str, sorted(unavailable)))
        raise ValueError(f"recovery_points requires grounded scene {scene_ids}")
    catalog_keys = keys - overrides.keys()
    columns = ("Safe_x", "Safe_y", "Safe_z")
    rows = localized_rows(root, "SceneClass", catalog_keys, columns, optional=True) if root and catalog_keys else {}
    result = []
    for scene in scenes:
        selection = overrides.get(scene.class_id)
        row = rows.get(scene.class_id) if selection is None and scene.require_ground_contact else None
        status = "missing" if row is None else "unusable"
        selected = "none"
        catalog_error = None
        fallback = scene.safe_point_fallback
        if selection is not None:
            status = "not_checked"
            if selection != "fallback":
                fallback = tuple(selection)
            elif fallback is None:
                raise ValueError(f"recovery_points for scene {scene.class_id} requires safe_point_fallback")
        for catalog, source in ((True, row), (False, fallback)):
            if source is None:
                continue
            try:
                if catalog:
                    try:
                        point = tuple(float(row[key]) for key in columns)
                    except ValueError:
                        catalog_error = "Invalid Safe coordinate"
                        continue
                    if (
                        scene.exit_to is not None
                        and fallback is not None
                        and (scene.arrival_only or fallback == scene.spawn)
                    ):
                        point = private_arrival_point(scene.ground, point, scene.class_id)
                else:
                    point = fallback
                report = inspect_point(scene, point, catalog=catalog)
                if not report["restorable"]:
                    raise ValueError("Safe cannot be restored after entry")
                if not report["valid_return"]:
                    raise ValueError("Safe cannot be represented by a position correction")
                if not report["round_trip_steps"]:
                    raise ValueError("No restorable round trip")
            except ValueError as error:
                if catalog:
                    catalog_error = str(error)
                    continue
                setting = "recovery_points" if selection is not None else "safe_point_fallback"
                raise ValueError(f"Invalid {setting} for scene {scene.class_id}: {error}") from error
            scene = replace(scene, recovery_point=report["position"])
            selected = "catalog" if catalog else "fallback"
            if catalog:
                status = "usable"
            elif selection is not None:
                selected = "authored"
            break
        if report_recovery and scene.require_ground_contact:
            record(
                "acceptance_recovery",
                scene=scene.class_id,
                catalog=status,
                source=selected,
                catalog_error=catalog_error,
            )
        result.append(scene)
    return result


def recovery_routes_enabled(scenes):
    """Determine whether a loaded profile provides a recovery route.

    Args:
        scenes: Loaded public maps and private templates.

    Returns:
        Whether a map has a checked point or a group visit can return to its saved origin.
    """
    return any(
        getattr(scene, "recovery_point", None) is not None
        or (getattr(scene, "phoenix_readiness", False) and (scene.party_instance_size or scene.phoenix_admission_roles))
        for scene in scenes
    )


def recovery_cast_time(root, scenes, *, fallback=None):
    """Read the recovery skill cast duration when a recovery route exists.

    Args:
        root: Optional mounted profession resource directory.
        scenes: Resolved public scenes and private templates.
        fallback: Configured duration for missing skill data in milliseconds.

    Returns:
        Positive cast duration in milliseconds, or None without a recovery route or timing data.

    Raises:
        ValueError: The recovery skill ID, duration or localization is invalid.
    """
    if not recovery_routes_enabled(scenes):
        return None
    if fallback is not None and (type(fallback) is not int or not 0 < fallback < 2**31):
        raise ValueError("Invalid recovery_cast_fallback_ms")
    if root is None:
        return fallback
    row = localized_rows(root, "SkillXmlBase", {9009}, ("SkillXmlID", "LoadTime"), optional=True).get(9009)
    if row is None:
        return fallback
    try:
        skill_id = int(row["SkillXmlID"])
        duration = int(row["LoadTime"])
    except ValueError as error:
        raise ValueError("Invalid SkillXmlBase recovery cast ID or duration") from error
    if skill_id != 9009 or not 0 < duration < 2**31:
        raise ValueError("Invalid SkillXmlBase recovery cast ID or duration")
    return duration
