"""Resolve earned cultivation transitions from persisted personal trials."""

from dataclasses import dataclass

from pwm.config.progress import PublicCultivationTrial
from pwm.db import missions as mission_store
from pwm.db import roles as role_store


@dataclass(frozen=True)
class RankTransition:
    """One cultivation rank and the explicitly authorized proofs for it."""

    rank_id: int
    level: int
    camp: int
    previous_rank: int
    trial_missions: tuple[int, ...]
    public_trials: tuple[PublicCultivationTrial, ...] = ()


class CultivationRanks:
    """Validate the rank graph and read each role's earned path from mission history."""

    def __init__(self, config, missions):
        """Validate all ranks, predecessor edges and assigned trial or report missions.

        Args:
            config: Ordered rank definitions, with a predecessor before its successors.
            missions: Parsed mission profiles indexed by mission ID.

        Raises:
            ValueError: A rank, predecessor, trial or report is ambiguous or invalid.
        """
        if not isinstance(config, list) or not config:
            raise ValueError("Cultivation ranks require a nonempty list")
        self.ranks = {}
        self.trials = {}
        self.public_trials = {}
        for value in config:
            rank = self.parse_rank(value, missions)
            self.ranks[rank.rank_id] = rank
            self.trials.update(dict.fromkeys(rank.trial_missions, rank))
            self.public_trials.update({trial.mission_id: trial for trial in rank.public_trials})
        for mission in missions.values():
            if mission.reach_cultivation is None:
                continue
            matching = [
                rank
                for rank in self.ranks.values()
                if rank.level == mission.reach_cultivation
                and (mission.cultivation_trial_id is None or mission.cultivation_trial_id in rank.trial_missions)
            ]
            if len(matching) != 1:
                raise ValueError("Cultivation report must identify one reachable rank transition")

    def parse_rank(self, value, missions):
        """Return one valid transition whose previous rank has already been defined.

        Args:
            value: Authored rank dictionary.
            missions: Parsed mission profiles indexed by mission ID.

        Returns:
            A validated rank transition.

        Raises:
            ValueError: Fields, order, camp or proof type are invalid.
        """
        required = {"rank_id", "level", "camp", "trial_missions"}
        if not isinstance(value, dict) or not required <= value.keys() <= required | {"previous_rank", "public_trials"}:
            raise ValueError("Invalid cultivation rank fields")
        rank_id, level, camp, trial_ids = (value[name] for name in ("rank_id", "level", "camp", "trial_missions"))
        previous_id = value.get("previous_rank", 0)
        if (
            type(rank_id) is not int
            or rank_id < 1
            or rank_id in self.ranks
            or type(level) is not int
            or not 1 <= level <= 2**31 - 1
            or type(camp) is not int
            or camp not in (-1, 0, 1)
            or type(previous_id) is not int
            or (self.ranks and previous_id not in self.ranks)
            or (not self.ranks and (previous_id != 0 or camp != -1))
            or not isinstance(trial_ids, list)
            or not trial_ids
            or any(type(key) is not int or key not in missions or key in self.trials for key in trial_ids)
            or len(trial_ids) != len(set(trial_ids))
        ):
            raise ValueError("Invalid cultivation rank transition")
        previous = self.ranks.get(previous_id)
        if previous is not None and (level <= previous.level or previous.camp != -1 and camp != previous.camp):
            raise ValueError("Cultivation transitions must increase level and preserve the chosen camp")
        public = parse_public_trials(value.get("public_trials", []), trial_ids, missions)
        if any(
            (copy := missions[key].copy_scene) is None
            or not (copy.defeat_targets or any(event.interaction is not None for event in copy.events))
            for key in trial_ids
            if key not in public
        ):
            raise ValueError("Cultivation rank requires a checked trial with combat or an interaction")
        return RankTransition(rank_id, level, camp, previous_id, tuple(trial_ids), tuple(public.values()))

    def trial_stages(self, database, role_id):
        """Read private results and public battles reported at an eligible current level.

        Args:
            database: Open game database connection.
            role_id: Character whose earned proofs are read.

        Returns:
            Persisted stages, with ineligible public proofs omitted.
        """
        stages = mission_store.access_stages(database, role_id, self.trials)
        if self.public_trials:
            role = role_store.mission_access_role(database, role_id)
            for trial_id, proof in self.public_trials.items():
                if (
                    stages.get(trial_id) != mission_store.TURNED_IN
                    or role is None
                    or role["level"] < proof.min_role_level
                    or role["profession"] not in proof.professions
                ):
                    stages.pop(trial_id, None)
        return stages

    def path(self, stages):
        """Collect the single earned path and stop if a fork has conflicting proofs.

        Args:
            stages: Persisted mission stages keyed by trial ID.

        Returns:
            Ordered transitions proved by the role's completed or turned-in trials.
        """
        path = []
        current = 0
        while True:
            candidates = [
                rank
                for rank in self.ranks.values()
                if rank.previous_rank == current
                and any(
                    stages.get(key) in (mission_store.COMPLETED, mission_store.TURNED_IN) for key in rank.trial_missions
                )
            ]
            if len(candidates) != 1:
                return path
            (rank,) = candidates
            path.append(rank)
            current = rank.rank_id

    def earned(self, database, role_id):
        """Return the last rank reached through completed assigned trials.

        Args:
            database: Open game database connection.
            role_id: Character whose trial history is being read.

        Returns:
            The highest rank on the earned path, or None before any transition.
        """
        path = self.path(self.trial_stages(database, role_id))
        return path[-1] if path else None

    def allows_trial(self, database, role_id, mission_id, *, entering=False):
        """Check the previous rank and reject a second assignment while one is active.

        Args:
            database: Open game database connection.
            role_id: Character requesting a trial.
            mission_id: Copy mission being accepted or entered.
            entering: Whether the character already accepted this exact mission.

        Returns:
            Whether the requested trial can follow the earned rank.
        """
        trial = self.trials.get(mission_id)
        if trial is None or trial.previous_rank == 0 and mission_id in self.public_trials:
            return True
        stages = self.trial_stages(database, role_id)
        path = self.path(stages)
        current = path[-1].rank_id if path else 0
        return trial.previous_rank == current and not any(
            stage == mission_store.ACCEPTED and (key != mission_id or not entering) for key, stage in stages.items()
        )

    def report_level(self, database, role_id, mission):
        """Check the specific earned rank and optional assigned proof for a report.

        Args:
            database: Open game database connection.
            role_id: Character claiming the report.
            mission: Configured mission with a cultivation progression objective.

        Returns:
            The report's qualifying threshold, or zero when its proof is missing.
        """
        stages = self.trial_stages(database, role_id)
        return self.report_level_from_stages(stages, mission)

    def report_level_from_stages(self, stages, mission):
        """Apply the same rank and trial requirements to a saved mission snapshot."""
        source = mission.cultivation_trial_id
        for rank in self.path(stages):
            if rank.level == mission.reach_cultivation and (
                source is None
                or source in rank.trial_missions
                and stages.get(source) in (mission_store.COMPLETED, mission_store.TURNED_IN)
            ):
                return rank.level
        return 0


def parse_public_trials(entries, trial_ids, missions):
    """Validate opt-in public proofs against assigned solo battle missions.

    Args:
        entries: Public trial IDs and minimum ordinary character levels.
        trial_ids: All quest IDs assigned to prove the rank.
        missions: Configured mission profiles indexed by mission ID.

    Returns:
        Admission rule indexed by public trial quest ID.

    Raises:
        ValueError: A public trial is missing, duplicated or lacks a solo victory.
    """
    if not isinstance(entries, list):
        raise ValueError("Public cultivation proofs must be a list")
    result = {}
    for fields in entries:
        proof = PublicCultivationTrial.model_validate(fields)
        mission_id = proof.mission_id
        if mission_id not in trial_ids or mission_id in result or len(proof.professions) != len(set(proof.professions)):
            raise ValueError("Invalid public cultivation proof assignment")
        mission = missions[mission_id]
        if (
            mission.copy_scene is not None
            or not mission.loot
            or not mission.loot.personal_targets
            or mission.loot.count != 1
            or mission.turn_in_npc is None
        ):
            raise ValueError("Public cultivation proof requires a reported solo victory")
        result[mission_id] = proof
    return result
