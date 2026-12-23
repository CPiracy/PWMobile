"""Review mounted dialogue contact evidence without admitting missions."""

import math

from pwm.config.mission_catalog import localized_rows, read_mission_contacts, read_mission_links
from pwm.config.mission_dialogues import additional_conversation_checks, dialogue_line_groups, dialogue_membership


def _read_partitioned(keys, read):
    """Keep agreeing rows available when a selected localized record conflicts.

    Bound the number of reads when a table or its schema is unavailable for
    every selection. Unresolved partitions remain conflicts.

    Args:
        keys: IDs to read together.
        read: Callable returning a mapping for the selected IDs.

    Returns:
        The agreeing records and IDs that could not be verified.
    """
    result, conflicts = {}, set()
    remaining_reads = 1 + 4 * math.ceil(math.log2(max(1, len(keys))))

    def collect(selected):
        """Read a selection, dividing it after a catalog error within budget.

        Args:
            selected: IDs in the partition being reviewed.
        """
        nonlocal remaining_reads
        if not remaining_reads:
            conflicts.update(selected)
            return
        remaining_reads -= 1
        try:
            result.update(read(selected))
        except ValueError:
            if len(selected) == 1:
                conflicts.update(selected)
                return
            ordered = sorted(selected)
            middle = len(ordered) // 2
            collect(set(ordered[:middle]))
            collect(set(ordered[middle:]))

    if keys:
        collect(set(keys))
    return result, conflicts


def review_contacts(root, ids, *, catalog=None):
    """Review exact mounted delivery targets, speakers and script requirements.

    Contact evidence requires matching target and recipient positions and an
    NPC dialogue entry in every locale. Grounded indicates the authored mode,
    while terrain reachability, acceptance and script execution remain separate.
    A completely absent target can instead have report-only evidence when its
    valid recipient has dialogue membership and appears in the report speaker group.
    Report-only evidence never sets the exact target or its confirmation flags.

    Args:
        root: Mounted numeric resource root.
        ids: Mission IDs to review.
        catalog: Optional validated mission graph to reuse.

    Returns:
        Independent evidence and unresolved reasons for every requested ID.
    """
    ids = set(ids)
    result = {
        key: dict(
            target=None,
            position=None,
            scene=None,
            movement=None,
            membership=False,
            report_speaker=False,
            lone_report_speaker=False,
            ordinary_contact=False,
            script_required=None,
            script_id=None,
            script_only=False,
            script_only_lone=False,
            report_only=False,
            report_target=None,
            report_scene=None,
            report_position=None,
            report_only_membership=False,
            report_only_lone_speaker=False,
            report_only_ordinary_contact=False,
            report_only_script_only=False,
            auto_accept=None,
            auto_commit=None,
            trigger=None,
            reasons=[],
        )
        for key in ids
    }
    if not ids:
        return result
    if catalog is None:
        try:
            catalog = read_mission_links(root)
        except ValueError:
            catalog = {}
            for report in result.values():
                report["reasons"].append("catalog_inconsistent")
    server_ids = {key for key in ids if key in catalog and not catalog[key][0]}
    for key in ids - server_ids:
        result[key]["reasons"].append("missing_server_mission")
    contacts, contact_conflicts = _read_partitioned(server_ids, lambda keys: read_mission_contacts(root, keys))
    flags = ("ScriptID", "EventTriggerID", "LogicID1", "LogicID2", "AutoAccept", "AutoComit", "AutoAcceptTrigerType")
    metadata, metadata_conflicts = _read_partitioned(
        server_ids, lambda keys: localized_rows(root, "MisBase", keys, flags, canonical_integers=True)
    )
    exact, report_contacts = {}, {}
    for key in server_ids:
        report = result[key]
        if key in metadata_conflicts:
            report["reasons"].append("mission_fields_inconsistent")
        if key in metadata:
            row = metadata[key]
            script_id = int(row["ScriptID"])
            report.update(
                script_required=script_id > 0,
                script_id=script_id if script_id > 0 else None,
                auto_accept=int(row["AutoAccept"]),
                auto_commit=int(row["AutoComit"]),
                trigger=int(row["AutoAcceptTrigerType"]),
            )
            if report["auto_accept"] not in (0, 1) or report["auto_commit"] not in (0, 1):
                report["reasons"].append("invalid_acceptance_fields")
            if script_id > 0:
                report["reasons"].append("script_unconfirmed")
            if any(int(row[field]) > 0 for field in ("EventTriggerID", "LogicID1", "LogicID2")):
                report["reasons"].append("secondary_condition")
        if key in contact_conflicts:
            report["reasons"].append("contact_fields_inconsistent")
            continue
        row = contacts[key]
        try:
            scene, actor = (int(row["Comit" + field]) for field in ("NpcSceneID", "NpcDataID"))
            point = [float(row["ComitPos" + axis]) for axis in "XYZ"]
            flight = tuple(int(row[field]) for field in ("AceptIsFly", "ComitIsFly", "TarPosIsFly0"))
            target = tuple(
                float(row["Tar" + field + "0"]) for field in ("NpcSceneID", "NpcDataID", "PosX", "PosY", "PosZ")
            )
            matches = target == (scene, actor, *point)
        except ValueError:
            report["reasons"].append("invalid_contact_fields")
            continue
        if any(value not in (0, 1) for value in flight):
            report["reasons"].append("unknown_movement")
        else:
            report["movement"] = "flight" if any(flight) else "grounded"
            if any(flight):
                report["reasons"].append("flight")
        if not (scene > 0 and actor > 0 and all(math.isfinite(value) and value != -1 for value in point)):
            report["reasons"].append("missing_delivery_contact")
        elif target == (-1, -1, -1, -1, -1):
            report_contacts[key] = (actor,)
            report.update(report_target=actor, report_position=point, report_scene=scene)
            report["reasons"].append("target_absent")
        elif not matches:
            report["reasons"].append("target_delivery_mismatch")
        else:
            exact[key] = (actor,)
            report.update(target=actor, position=point, scene=scene)

    recipients = exact | report_contacts

    def memberships(keys):
        """Check every selected recipient against mounted dialogue membership.

        Args:
            keys: IDs with a mounted recipient.

        Returns:
            Whether each recipient lists the mission in its dialogue.
        """
        matched = dialogue_membership(root, {key: recipients[key] for key in keys})
        return {key: key in matched for key in keys}

    membership, membership_conflicts = _read_partitioned(recipients.keys(), memberships)
    members = {key for key, matched in membership.items() if matched}
    for key in recipients:
        report = result[key]
        report["membership" if key in exact else "report_only_membership"] = key in members
        if key not in members:
            report["reasons"].append("dialogue_inconsistent" if key in membership_conflicts else "dialogue_membership")
    refs, ref_conflicts = _read_partitioned(
        members, lambda keys: localized_rows(root, "MisDictionary", keys, ("ComitDesc",), canonical_integers=True)
    )
    groups = dialogue_line_groups(root, {int(row["ComitDesc"]) for row in refs.values() if int(row["ComitDesc"]) > 0})
    for key in members:
        report = result[key]
        if key in ref_conflicts:
            report["reasons"].append("dialogue_reference_inconsistent")
            continue
        speakers = {tuple(line[1:]) for line in groups.get(int(refs[key]["ComitDesc"]), ())}
        recipient = (0, recipients[key][0])
        matched = recipient in speakers
        lone = matched and not speakers - {recipient, (1, -1)}
        if key in exact:
            report["report_speaker"] = matched
            report["lone_report_speaker"] = lone
        else:
            report["report_only"] = matched
            report["report_only_lone_speaker"] = lone
        if not matched:
            report["reasons"].append("report_speaker_unconfirmed")
        elif not lone:
            report["reasons"].append("additional_report_speaker")

    for automatic in (False, True):
        selected = {key for key in members & metadata.keys() if metadata[key]["AutoAccept"] == str(int(automatic))}

        def ordinary(keys):
            """Review independent ordinary speaking conditions as a group.

            Args:
                keys: Selected IDs with confirmed dialogue membership.

            Returns:
                A rejection reason or None for each recipient.
            """
            rejected = additional_conversation_checks(
                root, catalog, {key: recipients[key] for key in keys}, automatic=automatic
            )
            return {key: rejected.get(key) for key in keys}

        checks, conflicts = _read_partitioned(selected, ordinary)
        for key in selected:
            report = result[key]
            failure = "ordinary_contact_inconsistent" if key in conflicts else checks[key]
            if failure:
                report["reasons"].append(failure)
            ordinary_contact = failure is None
            script_only = (
                ordinary_contact
                and report["script_required"]
                and report["movement"] == "grounded"
                and "secondary_condition" not in report["reasons"]
            )
            if key in exact:
                report["ordinary_contact"] = ordinary_contact
                report["script_only"] = script_only
                report["script_only_lone"] = script_only and report["lone_report_speaker"]
            else:
                report["report_only_ordinary_contact"] = ordinary_contact and report["report_only"]
                report["report_only_script_only"] = script_only and report["report_only"]
    return result
