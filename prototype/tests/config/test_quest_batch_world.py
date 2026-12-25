"""Exercise batch authoring against independent two-city fixtures and actual server loaders."""

import json
import sys
import tomllib
from collections import Counter
from pathlib import Path

import compile_quest_batches as batches
import pytest
from compile_authored_mission_rules import export_toml
from compile_quest_balance import BalancePlan, compile_balance
from compile_quest_batches import main as compile_batches
from inspect_missing_missions import main as inspect
from quest_batch_routes import Admissions
from test_mission_dialogues import extend_fields, set_field
from test_profession_starts import add_synthetic_continuation, setup_guide_deliveries
from test_profession_starts import world as world

from pwm.config.documents import ConfigFiles
from pwm.config.mission_rules import read_mission_rules, review_catalog_turn_in_dialogues
from pwm.config.scenario import resolve_scenario
from pwm.config.world import game_options, parse_options
from pwm.db.missions import COMPLETED, TURNED_IN
from pwm.game.global_missions import parse_missions


@pytest.fixture
def batch_world(world, tmp_path, capsys):
    """Prepare a seed mission and a separate two-step local NPC service.

    Args:
        world: Two-city profile with synthetic ground and NPC tables.
        tmp_path: Isolated generated data.
        capsys: Capture the clean baseline inspection.

    Returns:
        CLI inputs and output directory for the batch.
    """
    setup_guide_deliveries(world, tmp_path)
    for previous, key in [(831, 7100), (854, 7130), (7130, 7131), (7131, 7132), (7132, 7133)]:
        add_synthetic_continuation(tmp_path, previous, key, key + 100, key + 200, 3, 2.5, bonus_id=key + 300)
    for table in tmp_path.rglob("MisBase_JD.txt"):
        header, *rows = [line.split("\t") for line in table.read_text().splitlines()]
        header.append("AutoAcceptTrigerType")
        for row in rows:
            row.append("1")
            if row[0] == "854":
                row[header.index("NextMisID0")] = "-1"
            elif int(row[0]) >= 7130:
                row[header.index("MisType")] = "4"
            if row[0] == "7132":
                row[header.index("EventTriggerID")] = "902"
        table.write_text("\n".join("\t".join(row) for row in [header, *rows]) + "\n")

    base = tmp_path / "base.toml"
    base.write_text('[scenario]\nguide_delivery_limits=[71,72]\n[scenario.inputs]\nstarter_rewards="rewards.json"\n')
    profile = ["--profile", str(tmp_path / "world.toml"), "--profile", str(base)]
    inspect([*profile, "--references"])
    baseline = tmp_path / "baseline.json"
    baseline.write_text(capsys.readouterr().out)
    balance = tmp_path / "balance.toml"
    balance.write_text("""
# Preserve the operator's comment in the derived file.
goals=[{kind="speak", pay="local", ids=[7100,7130,7131,7132,7133]}]
[payouts.local]
experience=2
silver=5
[offers]
7100={}
""")
    draft = compile_balance(json.loads(baseline.read_text()), tomllib.loads(balance.read_text()))
    export_toml(tmp_path / "seed", draft)
    seed = tmp_path / "seed.toml"
    seed.write_text(
        "[scenario]\nguide_delivery_limits=[71,72]\n[scenario.inputs]\n"
        'starter_rewards=["rewards.json","seed/rewards.toml"]\nmission_rules=["seed/rules.toml"]\n'
    )
    policy = tmp_path / "roots.toml"
    policy.write_text("independent=[7130]\n")
    output = tmp_path / "batch"
    return [
        *profile[:-1],
        str(seed),
        "--baseline",
        str(baseline),
        "--balance",
        str(balance),
        "--policy",
        str(policy),
        "--output-dir",
        str(output),
    ], output


def test_compiled_chain_preserves_blocked_entries_and_rewards(batch_world, monkeypatch, capsys):
    """Reload the generated profile and require the exact released mission IDs.

    Args:
        batch_world: Batch files using the real compiler and mounted inputs.
        monkeypatch: Set the command line.
        capsys: Capture the post-load coverage report.
    """
    argv, output = batch_world
    monkeypatch.setattr(sys, "argv", ["compile_quest_batches", *argv])
    compile_batches()
    capsys.readouterr()
    batch = json.loads((output / "batch.json").read_text())
    assert batch["added"] == [7130, 7131]
    assert batch["pending"]["7132"]["reason"] == "script_or_secondary_action"
    assert batch["pending"]["7133"]["reason"] == "pending_parent"
    assert batch["matched"] == len(batch["added"]) + sum(row["offer"] is not None for row in batch["pending"].values())
    assert batch["reasons"] == Counter(row["reason"] for row in batch["pending"].values())
    assert batch["forecast"]["by_blocker"] == {"7132": [7133]}
    assert sum(batch["frontier"]["groups"].values()) + len(batch["frontier"]["unresolved"]) == batch["remaining"]
    assert "operator's comment" in (output / "balance.toml").read_text()
    rules = {rule.mission_id: rule for rule in read_mission_rules(output / "rules.toml").values()}
    assert rules[7130].open_at_npc and rules[7130].action.speak
    assert not rules[7131].open_at_npc and rules[7131].action.speak
    assert set(rules) == {7100, 7130, 7131}
    rewards = tomllib.loads((output / "rewards.toml").read_text())["rewards"]
    assert set(rewards) == {"7400", "7430", "7431"}
    profile = output / "world.toml"
    profile.write_text(
        "[scenario]\nguide_delivery_limits=[71,72]\n[scenario.inputs]\n"
        'starter_rewards=["../rewards.json","rewards.toml"]\nmission_rules=["rules.toml"]\n'
    )
    inspect([*argv[:2], "--profile", str(profile), "--references"])
    assert [row["mission_id"] for row in json.loads(capsys.readouterr().out)["missions"]] == [7132, 7133]


def test_author_cannot_open_an_event_child_as_an_independent_root(batch_world, monkeypatch, capsys):
    """Stop before publication when the approval contradicts a mounted link.

    Args:
        batch_world: Profile with a conditional dependency.
        monkeypatch: Set the command line.
        capsys: Capture the validation error.
    """
    argv, output = batch_world
    (output.parent / "roots.toml").write_text("independent=[7133]\n")
    monkeypatch.setattr(sys, "argv", ["compile_quest_batches", *argv])
    with pytest.raises(SystemExit) as exc:
        compile_batches()
    assert exc.value.code == 2
    assert "Standalone approvals" in capsys.readouterr().err
    assert not output.exists()


@pytest.mark.parametrize("condition", ["prerequisite_id=854", "prerequisite_any_of=[854,972]"])
def test_profile_fills_missing_route_without_opening_a_new_root(batch_world, monkeypatch, condition):
    """Run a local positive gate and a catalog descendant through the production compiler.

    Args:
        batch_world: Isolated catalog and world profiles.
        monkeypatch: Set the command line.
        condition: Local completion prerequisite from the playtest operator.
    """
    argv, output = batch_world
    (output.parent / "roots.toml").write_text(
        f"[conditions.7130]\n{condition}\n[conditions.7131]\nexcluded_missions=[7132]\n"
    )
    monkeypatch.setattr(sys, "argv", ["compile_quest_batches", *argv])
    compile_batches()
    batch = json.loads((output / "batch.json").read_text())
    assert batch["added"] == [7130, 7131]
    rules = {rule.mission_id: rule for rule in read_mission_rules(output / "rules.toml").values()}
    assert not rules[7130].open_at_npc
    assert rules[7130].local_parents == ([854] if "any" not in condition else [854, 972])
    assert rules[7131].excluded_missions == [7132]


@pytest.mark.parametrize("entry", ["independent=[7130]", "[conditions.7130]\nprerequisite_id=854"])
def test_repeat_batch_accepts_matching_existing_gates_only(batch_world, monkeypatch, capsys, entry):
    """Reuse an existing overlay without duplicating rewards or ignoring a changed local condition.

    Args:
        batch_world: Isolated catalog and profile.
        monkeypatch: Set the command line.
        capsys: Capture the repeated report.
        entry: Root approval or fallback prerequisite.
    """
    argv, output = batch_world
    policy = output.parent / "roots.toml"
    policy.write_text(entry + "\n")
    monkeypatch.setattr(sys, "argv", ["compile_quest_batches", *argv])
    compile_batches()
    profile = output / "world.toml"
    profile.write_text(
        "[scenario]\nguide_delivery_limits=[71,72]\n[scenario.inputs]\n"
        'starter_rewards=["../rewards.json","rewards.toml"]\nmission_rules=["rules.toml"]\n'
    )
    again = output.parent / "again"
    argv[3] = str(profile)
    argv[argv.index("--balance") + 1] = str(output / "balance.toml")
    argv[-1] = str(again)
    monkeypatch.setattr(sys, "argv", ["compile_quest_batches", *argv])
    compile_batches()
    assert json.loads((again / "batch.json").read_text())["added"] == []
    for name in ("balance.toml", "rewards.toml", "rules.toml"):
        assert (again / name).read_bytes() == (output / name).read_bytes()
    policy.write_text("[conditions.7130]\nprerequisite_id=972\n")
    with pytest.raises(SystemExit):
        compile_batches()
    assert "conflict" in capsys.readouterr().err


@pytest.mark.parametrize("automatic", [True, False])
def test_manual_area_beside_an_automatic_branch(batch_world, monkeypatch, capsys, automatic):
    """Require a proven automatic sibling before admitting a split area interaction.

    Args:
        batch_world: Isolated catalog and starter offers.
        monkeypatch: Set the command line.
        capsys: Collect the exact pre-batch catalog.
        automatic: Whether the companion is configured to start at the shared parent.
    """
    argv, output = batch_world
    data = output.parent
    for table in data.rglob("MisBase_JD.txt"):
        header, *rows = [line.split("\t") for line in table.read_text().splitlines()]
        header.append("NextMisID1")
        for row in rows:
            row.append("7132" if row[0] == "7130" else "-1")
            if row[0] in ("7131", "7132"):
                row[header.index("MisType")] = "2"
                row[header.index("NextMisID0")] = "-1"
            if row[0] == "7131":
                row[header.index("AutoComit")] = "1"
            if row[0] == "7132":
                row[header.index("AutoAccept")] = "1" if automatic else "0"
                row[header.index("EventTriggerID")] = "-1"
                row[header.index("LogicType")] = "8"
        table.write_text("\n".join("\t".join(row) for row in [header, *rows]) + "\n")
        table = table.with_name("MisDictionary_JD.txt")
        locale = table.parent.parent.name.upper()
        if locale in ("CN", "EN"):
            extend_fields(table, {"TraceText0": ""})
            set_field(table, 7132, "TraceText0", "升到1级" if locale == "CN" else "Reach Lv. 1")
        header, *rows = [line.split("\t") for line in table.read_text().splitlines()]
        for row in rows:
            if row[0] == "7131":
                row[header.index("ComitNpcDataID")] = "-1"
                for name in ("NpcDataID", "NpcSceneID", "PosX", "PosY", "PosZ"):
                    row[header.index("Tar" + name + "0")] = row[header.index("Comit" + name)]
            if row[0] == "7132":
                for name in ("NpcDataID", "NpcSceneID", "PosX", "PosY", "PosZ"):
                    row[header.index("Acept" + name)] = "-1"
        table.write_text("\n".join("\t".join(row) for row in [header, *rows]) + "\n")
    inspect([*argv[:2], "--profile", str(data / "base.toml"), "--references"])
    (data / "baseline.json").write_text(capsys.readouterr().out)
    (data / "balance.toml").write_text("""
goals = [
    {kind="speak", pay="local", ids=[7100,7130,7133]},
    {kind="reach", pay="local", ids=[7131], radius=0.5},
    {kind="reach_level", pay="gate", ids=[7132], level=1, stage=0},
]
[payouts.local]
experience=2
silver=5
[payouts.gate]
experience=0
silver=5
[offers]
7100={}
""")
    monkeypatch.setattr(sys, "argv", ["compile_quest_batches", *argv])
    compile_batches()
    batch = json.loads((output / "batch.json").read_text())
    assert batch["added"] == ([7130, 7132, 7131] if automatic else [7130])
    if not automatic:
        assert batch["pending"]["7131"]["reason"] == "pending_automatic"
        return
    rules = {rule.mission_id: rule for rule in read_mission_rules(output / "rules.toml").values()}
    assert rules[7131].turn_in_on_interaction and rules[7131].action.reach.requires_interaction
    assert rules[7132].automatic_from[0].mission_id == 7130
    assert rules[7132].automatic_from[0].column == "NextMisID1"
    world = output / "world.toml"
    world.write_text(
        "[scenario]\nguide_delivery_limits=[71,72]\n[scenario.inputs]\n"
        'starter_rewards=["../rewards.json","rewards.toml"]\nmission_rules=["rules.toml"]\n'
    )
    capsys.readouterr()
    inspect([*argv[:2], "--profile", str(world), "--references"])
    assert [row["mission_id"] for row in json.loads(capsys.readouterr().out)["missions"]] == [7133]


def test_catalog_scans_do_not_grow_with_each_route(batch_world, monkeypatch):
    """Check that extending a chain uses the same mounted snapshot throughout the pass.

    Args:
        batch_world: Two contact missions in one batch.
        monkeypatch: Observe table reads during route verification only.
    """
    argv, output = batch_world
    opened = Counter()
    bind = batches.bind_chains
    original = Path.open

    def track(path, *args, **kwargs):
        """Count reads per physical input table.

        Args:
            path: Input file path.
            *args: Positional open options.
            **kwargs: Named open options.

        Returns:
            The ordinary file handle.
        """
        if path.name.endswith("_JD.txt"):
            opened[path] += 1
        return original(path, *args, **kwargs)

    def verify(*args, **kwargs):
        """Observe only the dry run of the mounted route prefixes.

        Args:
            *args: Compiler inputs.
            **kwargs: Named route options.

        Returns:
            Selected missions with all rejection reasons.
        """
        with monkeypatch.context() as patch:
            patch.setattr(Path, "open", track)
            return bind(*args, **kwargs)

    monkeypatch.setattr(batches, "bind_chains", verify)
    monkeypatch.setattr(sys, "argv", ["compile_quest_batches", *argv])
    compile_batches()
    assert json.loads((output / "batch.json").read_text())["added"] == [7130, 7131]
    assert all(count <= 1 for count in opened.values()), opened


@pytest.mark.parametrize("trigger", [3, 11])
@pytest.mark.parametrize("parent", [7100, 854])
def test_local_completion_requires_exact_trigger_and_matching_actor(batch_world, monkeypatch, capsys, trigger, parent):
    """Offer a giverless story only after its local prerequisite is turned in.

    Args:
        batch_world: Isolated two-map quest profile.
        monkeypatch: Supply the batch command.
        capsys: Capture the adjusted numeric catalog.
        trigger: Mounted trigger, including an incompatible mail event.
        parent: Explicit prerequisite in the same or a different scene.
    """
    argv, output = batch_world
    for table in output.parent.rglob("MisBase_JD.txt"):
        header, *rows = [line.split("\t") for line in table.read_text().splitlines()]
        row = next(item for item in rows if item[0] == "7130")
        for field, value in (("MisType", "3"), ("AutoAccept", "1"), ("AutoAcceptTrigerType", str(trigger))):
            row[header.index(field)] = value
        table.write_text("\n".join("\t".join(item) for item in [header, *rows]) + "\n")
        location = table.with_name("MisDictionary_JD.txt")
        header, *rows = [line.split("\t") for line in location.read_text().splitlines()]
        row = next(item for item in rows if item[0] == "7130")
        for field in ("NpcDataID", "NpcSceneID", "PosX", "PosY", "PosZ"):
            row[header.index("Acept" + field)] = "-1"
            row[header.index("Tar" + field + "0")] = row[header.index("Comit" + field)]
        location.write_text("\n".join("\t".join(item) for item in [header, *rows]) + "\n")
    inspect([*argv[:3], str(output.parent / "base.toml"), "--references"])
    (output.parent / "baseline.json").write_text(capsys.readouterr().out)
    (output.parent / "roots.toml").write_text(f"[conditions.7130]\nprerequisite_id={parent}\nturn_in_trigger=3\n")
    monkeypatch.setattr(sys, "argv", ["compile_quest_batches", *argv])
    if trigger != 3:
        with pytest.raises(SystemExit) as exc:
            compile_batches()
        assert exc.value.code == 2 and not output.exists()
        return
    compile_batches()
    report = json.loads((output / "batch.json").read_text())
    if parent == 7100:
        assert not report["added"]
        assert report["pending"]["7130"]["reason"] == "Unconfigured cross-map route for mission 7130"
        assert report["pending"]["7131"]["reason"] == "pending_parent"
        return
    assert report["added"] == [7130, 7131], report["reasons"]
    rules = {rule.mission_id: rule for rule in read_mission_rules(output / "rules.toml").values()}
    assert rules[7130].prerequisite_id == parent and rules[7130].turn_in_trigger == 3
    assert rules[7130].action.speak and not rules[7130].open_at_delivery


@pytest.mark.parametrize(
    "problem, mode, mission_type",
    [
        (problem, "explicit", kind)
        for kind in (3, 5)
        for problem in ("none", "pickup", "membership", "other_parent", "fork")
    ]
    + [(problem, "family", kind) for kind in (3, 5) for problem in ("none", "pickup", "membership", "fork")]
    + [(problem, "story", 2) for problem in ("none", "pickup", "membership", "no_gate", "no_history", "unavailable")],
)
def test_catalog_completion_trigger_keeps_exact_server_edge(
    batch_world, monkeypatch, capsys, problem, mode, mission_type
):
    """Compile a checked mounted completion link or a locally gated story entry."""
    argv, output = batch_world
    for table in output.parent.rglob("MisBase_JD.txt"):
        for field, value in (
            ("MisType", mission_type),
            ("AutoAccept", int(mode != "story")),
            ("AutoAcceptTrigerType", 1 if mode == "story" else 3),
        ):
            set_field(table, 7130, field, value)
        if mode == "story":
            set_field(table, 7130, "AutoComit", 1)
        else:
            set_field(table, 854, "NextMisID0", 7130)
        if problem == "fork":
            extend_fields(table, {"NextMisID1": -1})
            set_field(table, 854, "NextMisID1", 7131)
        extend_fields(
            table,
            {
                "RealMisId": -1,
                "AddSpeedBuff": 0,
                "IsCanAskHelp": 0,
                "IsFriendMis": 0,
                "AutoSendMailWriterName": "",
                "AutoSendMailContent": "",
                **{f"MisStateNeedMove{index}": -1 for index in range(1, 5)},
            },
        )
        dictionary = table.with_name("MisDictionary_JD.txt")
        rows = [line.split("\t") for line in dictionary.read_text().splitlines()]
        header, *data = rows
        row = next(item for item in data if item[0] == "7130")
        for field in ("NpcDataID", "NpcSceneID", "PosX", "PosY", "PosZ"):
            row[header.index("Acept" + field)] = "-1"
            row[header.index("Tar" + field + "0")] = row[header.index("Comit" + field)]
        npc = int(row[header.index("ComitNpcDataID")])
        dictionary.write_text("\n".join("\t".join(item) for item in rows) + "\n")
        extend_fields(
            dictionary,
            {
                **{f"TarNpc{field}{index}": -1 for field in ("DataID", "SceneID") for index in (1, 2)},
                **{f"TarPos{axis}{index}": -1 for axis in "XYZ" for index in (1, 2)},
                "TarPosIsFly1": 0,
                "TarPosIsFly2": 0,
                "UsableItemID": -1,
                "UnhideNpcDataID": -1,
                "IsAutoPickUp": 0,
                "PrepareAutoPickupTime": 0,
                "IsAutoSearch": 0,
                "AutoBattleAfterSearch": 0,
                "SkipAcceptUI": 0,
                "SkipComitUI": 0,
                "SearchMove": 1,
            },
        )
        set_field(dictionary, 7130, "SkipAcceptUI", int(mode != "story"))
        if problem == "pickup":
            set_field(dictionary, 7130, "IsAutoPickUp", 1)
        actors = table.with_name("NpcAttr_JD.txt")
        extend_fields(
            actors,
            {
                "NpcType": 0,
                "CombatNPC": 0,
                "IsBoss": 0,
                "ScriptID": -1,
                "SkillstrategyIndex": -1,
                "MissionNpcFlag": 0,
                "DialogID": -1,
            },
        )
        set_field(actors, npc, "DialogID", 295)
        dialogs = table.with_name("NpcDialog_JD.txt")
        columns = ["Id", *(f"MisID{i}" for i in range(1, 101))]
        row = ["295", "7130" if problem != "membership" else "-1", *("-1" for _ in range(99))]
        dialogs.write_text("\t".join(columns) + "\n" + "\t".join(row) + "\n")

    inspect([*argv[:3], str(output.parent / "base.toml"), "--references"])
    (output.parent / "baseline.json").write_text(capsys.readouterr().out)
    declared = 7100 if problem == "other_parent" else 854
    if mode == "story":
        (output.parent / "roots.toml").write_text("[conditions.7130]\nstory_entry=true\n")
        if problem != "no_gate":
            with (output.parent / "balance.toml").open("a") as stream:
                stream.write("\n[access.7130]\nmin_level=1\n")
                if problem != "no_history":
                    stream.write(f"any_of=[{7132 if problem == 'unavailable' else 854}]\n")
    else:
        (output.parent / "roots.toml").write_text(
            "catalog_completion_family = true\n"
            if mode == "family"
            else f"[catalog_turn_in_triggers]\n7130={declared}\n"
        )
    monkeypatch.setattr(sys, "argv", ["compile_quest_batches", *argv])
    compile_batches()
    report = json.loads((output / "batch.json").read_text())
    if problem != "none":
        assert not report["added"]
        assert (
            report["pending"]["7130"]["reason"]
            == {
                "pickup": "dialogue_additional_condition",
                "membership": "dialogue_condition",
                "other_parent": "catalog_turn_in_dependency",
                "fork": "trigger" if mode == "family" else "catalog_turn_in_dependency",
                "no_gate": "story_entry_access",
                "no_history": "story_entry_access",
                "unavailable": "story_entry_access",
            }[problem]
        )
        if problem == "unavailable":
            assert report["pending"]["7130"]["dependency"]["parents"] == [7132]
        return
    assert report["added"] == [7130, 7131], report["reasons"]
    rules = {rule.mission_id: rule for rule in read_mission_rules(output / "rules.toml").values()}
    if mode == "story":
        assert report["admitted_routes"]["7130"]["parents"] == [854]
        assert rules[7130].story_entry and rules[7130].open_at_delivery
        assert rules[7130].access == {"min_level": 1, "any_of": [854]}
    else:
        assert rules[7130].turn_in_trigger == 3 and rules[7130].prerequisite_id is None
        assert [edge.model_dump() for edge in rules[7130].automatic_from] == [
            {"mission_id": 854, "column": "NextMisID0"}
        ]
    plan = BalancePlan.model_validate(tomllib.loads((output / "balance.toml").read_text()))
    if mode != "story":
        assert not Admissions(catalog_turn_in_triggers={"7130": 854}).remaining(plan.offers).catalog_turn_in_triggers
    capsys.readouterr()
    profile = output / "world.toml"
    profile.write_text(
        "[scenario]\nguide_delivery_limits=[71,72]\n[scenario.inputs]\n"
        'starter_rewards=["../rewards.json","rewards.toml"]\nmission_rules=["rules.toml"]\n'
    )
    inspect([*argv[:2], "--profile", str(profile), "--references"])
    assert [row["mission_id"] for row in json.loads(capsys.readouterr().out)["missions"]] == [7132, 7133]
    if mode == "story":
        _, arguments = parse_options(
            [],
            database=":memory:",
            api_port=0,
            game_port=0,
            allow_registration=False,
            require_game=True,
            scenario=resolve_scenario(ConfigFiles.load([Path(argv[1]), profile])),
        )
        _, settings = game_options(arguments)
        mission = parse_missions(settings["quest"])[7130]
        assert mission.npc == mission.turn_in_npc
        assert not mission.turn_in_on_interaction
        role = {"level": 1, "profession": 0}
        assert mission.access.reasons(role, {}) == ("any_of",)
        assert mission.access.reasons(role, {854: COMPLETED}) == ("any_of",)
        assert mission.access.reasons(role, {854: TURNED_IN}) == ()

    for path in output.parent.rglob("MisDictionary_JD.txt"):
        set_field(path, 7130, "IsAutoPickUp", 1)
    with pytest.raises(SystemExit) as exc:
        inspect([*argv[:2], "--profile", str(profile), "--references"])
    assert exc.value.code == 2


def test_catalog_completion_never_treats_a_client_only_parent_as_server_report():
    """Reject the exact link if the required source is client-only."""
    catalog = {2370: (True, {"NextMisID0": 2390}, (3, 14)), 2390: (False, {}, (3, 3))}
    assert review_catalog_turn_in_dialogues(None, catalog, {2390: {}}, {2390: 2370}) == {
        2390: "catalog_turn_in_dependency"
    }


@pytest.mark.parametrize("authorized", [True, False])
def test_follow_the_same_personal_recipient_across_handoffs(batch_world, monkeypatch, capsys, authorized):
    """Use a moved actor only for dependent jobs at the new location and only after approval."""
    argv, output = batch_world
    data = output.parent
    for table in data.rglob("MisBase_JD.txt"):
        set_field(table, 7131, "LogicType", 5)
        set_field(table, 7132, "EventTriggerID", -1)
        places = table.with_name("MisDictionary_JD.txt")
        for field in ("ComitPosX", "TarPosX0"):
            set_field(places, 7131, field, 0.25)
            set_field(places, 7132, field, 0.25)
        set_field(places, 7132, "AceptPosX", 0.25)
    inspect([*argv[:2], "--profile", str(data / "base.toml"), "--references"])
    (data / "baseline.json").write_text(capsys.readouterr().out)
    balance = data / "balance.toml"
    balance.write_text(
        balance.read_text().replace(
            "ids=[7100,7130,7131,7132,7133]",
            'ids=[7100,7130,7132,7133]},{kind="reach", pay="local", radius=0.5, ids=[7131]',
        )
    )
    if authorized:
        (data / "roots.toml").write_text("independent=[7130]\n[conditions.7131]\nmove_recipient=true\n")
    monkeypatch.setattr(sys, "argv", ["compile_quest_batches", *argv])
    compile_batches()
    capsys.readouterr()
    batch = json.loads((output / "batch.json").read_text())
    if not authorized:
        assert batch["added"] == [7130]
        assert batch["pending"]["7131"]["reason"] == "moving_contact"
        return
    assert batch["added"] == [7130, 7131, 7132], batch["pending"]
    assert "7133" in batch["pending"]
    rules = {rule.mission_id: rule for rule in read_mission_rules(output / "rules.toml").values()}
    assert rules[7131].move_recipient and not rules[7132].move_recipient
    profile = output / "world.toml"
    profile.write_text(
        "[scenario]\nguide_delivery_limits=[71,72]\n[scenario.inputs]\n"
        'starter_rewards=["../rewards.json","rewards.toml"]\nmission_rules=["rules.toml"]\n'
    )
    inspect([*argv[:2], "--profile", str(profile), "--references"])
    assert [row["mission_id"] for row in json.loads(capsys.readouterr().out)["missions"]] == [7133]


@pytest.mark.parametrize("problem", [None, "parent", "giver", "target", "trigger"])
def test_accept_search_at_verified_parent_report(batch_world, monkeypatch, capsys, problem):
    """Fill a completely missing acceptance point only at a direct predecessor's report."""
    argv, output = batch_world
    data = output.parent
    for table in data.rglob("MisBase_JD.txt"):
        set_field(table, 7131, "LogicType", 5)
        set_field(table, 7131, "AutoAcceptTrigerType", 1 if problem == "trigger" else 0)
        places = table.with_name("MisDictionary_JD.txt")
        for field in ("NpcDataID", "NpcSceneID", "PosX", "PosY", "PosZ"):
            set_field(places, 7131, "Acept" + field, -1)
            set_field(places, 7131, "Tar" + field + "0", -1)
        if problem == "giver":
            set_field(places, 7131, "AceptPosX", 0.75)
        if problem == "target":
            set_field(places, 7131, "TarPosX0", 0.25)
        set_field(places, 7131, "ComitNpcDataID", 39)
        set_field(places, 7131, "ComitPosX", 0.25)
    inspect([*argv[:2], "--profile", str(data / "base.toml"), "--references"])
    (data / "baseline.json").write_text(capsys.readouterr().out)
    balance = data / "balance.toml"
    balance.write_text(
        balance.read_text().replace(
            "ids=[7100,7130,7131,7132,7133]",
            'ids=[7100,7130,7132,7133]},{kind="reach", pay="local", radius=0.5, ids=[7131]',
        )
    )
    parent = 7100 if problem == "parent" else 7130
    (data / "roots.toml").write_text(f"independent=[7130]\n[conditions.7131]\naccept_at_report={parent}\n")
    monkeypatch.setattr(sys, "argv", ["compile_quest_batches", *argv])
    compile_batches()
    capsys.readouterr()
    batch = json.loads((output / "batch.json").read_text())
    if problem:
        assert batch["added"] == [7130]
        assert batch["pending"]["7131"]["reason"] == "report_handoff"
        return
    assert batch["added"] == [7130, 7131], batch["pending"]
    rules = {rule.mission_id: rule for rule in read_mission_rules(output / "rules.toml").values()}
    assert rules[7131].accept_at_report == 7130 and rules[7131].action.reach.point == "delivery"
    assert not rules[7131].automatic_from
    profile = output / "world.toml"
    profile.write_text(
        "[scenario]\nguide_delivery_limits=[71,72]\n[scenario.inputs]\n"
        'starter_rewards=["../rewards.json","rewards.toml"]\nmission_rules=["rules.toml"]\n'
    )
    inspect([*argv[:2], "--profile", str(profile), "--references"])
    assert [row["mission_id"] for row in json.loads(capsys.readouterr().out)["missions"]] == [7132, 7133]
    for table in data.rglob("MisDictionary_JD.txt"):
        set_field(table, 7131, "AceptNpcDataID", 52)
    with pytest.raises((ValueError, SystemExit)):
        inspect([*argv[:2], "--profile", str(profile), "--references"])
