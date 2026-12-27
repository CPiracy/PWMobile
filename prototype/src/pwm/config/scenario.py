"""Standalone TOML envelopes for local exercises and their external inputs."""

from typing import Annotated, Literal

from pydantic import Field, NonNegativeInt, PositiveInt, field_validator, model_validator

from pwm.config import scenes, skills, trade
from pwm.config.base import Model, Name, resolve_configured_path
from pwm.config.class_training import ClassTraining
from pwm.config.combat import Combat
from pwm.config.homestead import HomeWork
from pwm.config.inventory import Bag
from pwm.config.mission_trade_cycle import TradeCycle
from pwm.config.practice import AirBus, Letter, Practice
from pwm.config.profile_fields import Amount, Count, Id, IdKey, IndexKey, NullMarker, Point, VoucherCode, Window
from pwm.config.progress import (
    BigWorldChat,
    ChatEnergy,
    Cultivation,
    CultivationProgression,
    CurrencyExchange,
    LevelGate,
    ProfessionSex,
    Progression,
    StartingStats,
    TournamentLottery,
)
from pwm.config.quests import Quest

Identifier = Annotated[str, Field(pattern=r"^[A-Za-z0-9_-]{1,64}$")]


class StoryTiming(Model):
    """Commands that control the tutorial's response window."""

    command: Identifier
    duration_seconds: Annotated[int, Field(gt=0, lt=2**31)]
    skip_command: Identifier | None = None

    @model_validator(mode="after")
    def distinct_commands(self):
        """Keep the wait and skip actions separate.

        Returns:
            Validated timing settings.

        Raises:
            ValueError: A single command would both wait and skip.
        """
        if self.command == self.skip_command:
            raise ValueError("skip_command must differ from command")
        return self


class RoundSeason(Window):
    """Optional reward within one tutorial round window."""

    ends_at: Annotated[int, Field(lt=2**63)]
    reward: Literal["tonic"] | None = None


class SceneProfile(Model):
    """Authored settings for one scene, with an external path for terrain."""

    class_id: Id
    spawn: Point | Literal["cdn", "cdn-surface"]
    start_professions: list[Count] | None = None
    intro_cutscene: Id | NullMarker | None = None
    instance: Annotated[int, Field(ge=0, lt=2**31)] | None = None
    extra_lines: Count | None = None
    line_limit: Id | NullMarker | None = None
    player_data_ids: dict[str, int] | None = None
    move_speed: int | float | NullMarker | None = None
    ground_mesh: Name | Annotated[list[Name], Field(min_length=1)] | NullMarker | None = None
    ground_poles: Name | NullMarker | None = None
    derive_spawn_height: bool | None = None
    require_ground_contact: bool | None = None
    arrival_only: bool | None = None
    personal_copy: bool | None = None
    exit_to: int | NullMarker | None = None
    npcs: list[scenes.Npc] | None = None
    environment_id: int | NullMarker | None = None
    mount_min_level: int | NullMarker | None = None
    duel: scenes.Duel | NullMarker | None = None
    practice_recovery: bool | None = None
    practice_flight: scenes.Flight | NullMarker | None = None
    practice_pet: scenes.Pet | NullMarker | None = None
    practice_admission: scenes.Admission | NullMarker | None = None
    practice_maze: bool | None = None
    phoenix_readiness: bool | None = None
    phoenix_admission_roles: list[int] | None = None
    party_floors: list[int] | None = None
    party_instance_size: int | NullMarker | None = None
    phoenix_min_level: int | None = None
    maze_phase_checkpoint: Point | NullMarker | None = None
    party_ground_loot: bool | None = None
    random_party_loot: bool | None = None
    share_experience: bool | None = None
    copy_deadline: int | NullMarker | None = None
    copy_progress: bool | None = None
    group_dungeon: dict[str, int | float | list[float]] | NullMarker | None = None
    copy_reward: scenes.CopyReward | NullMarker | None = None
    practice_jump: bool | None = None
    jump_landing: scenes.Landing | NullMarker | None = None
    wedding_scene_class: int | NullMarker | None = None
    wedding_booking_guest_id: int | NullMarker | None = None
    mission_portal: scenes.Portal | list[scenes.Portal] | NullMarker | None = None
    feitian_routes: list[scenes.FeitianRoute] | None = None
    home_function_upgrade: scenes.Upgrade | NullMarker | None = None
    home_stats: scenes.HomeStats | NullMarker | None = None
    home_furniture_id: int | NullMarker | None = None
    home_workshop: bool | None = None
    home_work: HomeWork | NullMarker | None = None
    home_grid_origin: Point | NullMarker | None = None
    ball_round_id: int | NullMarker | None = None
    shoot_at_opposing_goal: bool | None = None
    scene_activation: list[int] | None = None
    open_dynamic_level: int | NullMarker | None = None
    allow_pole_swim: bool | None = None
    max_slide_grade: Annotated[float, Field(ge=0, le=1)] | None = None
    safe_point_fallback: Point | NullMarker | None = None
    exit_position: Point | NullMarker | None = None
    solo_floor: scenes.SoloFloor | NullMarker | None = None
    abyssal_start: bool | None = None
    abyssal_ticket_item: int | NullMarker | None = None
    abyssal_event_id: int | NullMarker | None = None
    abyssal_entry_mission: PositiveInt | NullMarker | None = None
    abyssal_starter_keys: PositiveInt | NullMarker | None = None
    abyssal_stages: list[list[PositiveInt]] | None = None
    abyssal_gate: list[PositiveInt] | NullMarker | None = None
    heavenfall_start: bool | None = None
    heavenfall_bosses: list[PositiveInt] | None = None
    abyssal_start_scene: int | NullMarker | None = None


class Inputs(Model):
    """Paths only. The reader never opens any of these files."""

    accounts_file: Name | None = None
    tls_cert: Name | None = None
    tls_key: Name | None = None
    schemas: Name | None = None
    send_mask_file: Name | None = None
    profession_cdn_root: Name | None = None
    random_names: Name | None = None
    starter_rewards: Name | Annotated[list[Name], Field(min_length=1)] | None = None
    mission_rules: Name | Annotated[list[Name], Field(min_length=1)] | None = None
    bag_data: Name | None = None
    mount_skins: Name | None = None
    knapsack_catalog: Name | None = None


class Profiles(Model):
    """Authored tables or references to existing JSON fixtures."""

    story_timing: StoryTiming | Name | None = None
    partnership_appointment: Window | Name | None = None
    round_seasons: Annotated[list[RoundSeason], Field(min_length=1)] | Name | None = None
    scene: SceneProfile | Name | None = None
    extra_scene: list[SceneProfile | Name] | None = None
    home_scene: SceneProfile | Name | None = None
    recovery_points: dict[IdKey, Point | Literal["fallback"]] | None = None
    progression: Progression | Name | None = None
    level_gate: LevelGate | Name | None = None
    starting_stats: dict[ProfessionSex, StartingStats] | Name | None = None
    title_luck_bonuses: dict[IdKey, Id] | Name | None = None
    practice: Practice | Name | None = None
    cultivation: Cultivation | CultivationProgression | Name | None = None
    quest: (
        Quest | Annotated[list[Quest], Field(min_length=1)] | Name | Annotated[list[Name], Field(min_length=1)] | None
    ) = None
    mission_trade: TradeCycle | Name | None = None
    combat: Combat | Name | None = None
    bag: Bag | Name | None = None
    item_combine: skills.ItemCombine | Name | None = None
    meridians: skills.Meridians | Name | None = None
    sacred_books: dict[IdKey, skills.Book] | Name | None = None
    class_training: ClassTraining | Name | None = None
    shop: trade.Shop | Name | None = None
    mall: trade.Mall | Name | None = None
    exchange: trade.Exchange | Name | None = None
    currency_exchange: CurrencyExchange | Name | None = None
    token_shop: trade.TokenShop | Name | None = None
    common_limit_shop: trade.CommonLimitShop | Name | None = None
    limit_shop: trade.LimitShop | Name | None = None
    craft: skills.Craft | Name | None = None
    constellation: skills.Constellation | Name | None = None
    activeness: trade.Activeness | Name | None = None
    starplate: skills.Starplate | Name | None = None
    new_server_gift: trade.Gifts | Name | None = None
    daily_sign_in_calendar: trade.Calendar | Name | None = None
    vouchers: dict[VoucherCode, Amount] | Name | None = None
    test_recharges: trade.Recharges | Name | None = None
    airbus: list[AirBus] | Name | None = None
    tournament_lottery: TournamentLottery | Name | None = None
    card_formations: skills.CardFormation | Name | None = None
    eidolon_missions: skills.Companions | Name | None = None
    fate_charms: skills.FateCharms | Name | None = None
    guild_training: skills.Training | Name | None = None
    mail: list[Letter] | Name | None = None
    market: trade.Market | Name | None = None
    system_market: trade.SystemMarket | trade.MountedSystemMarket | Name | None = None
    auction: trade.Auction | Name | None = None
    bigworld_chat: BigWorldChat | Name | None = None
    chat_energy: ChatEnergy | Name | None = None
    talismans: dict[IndexKey, skills.Talisman] | Name | None = None
    artifacts: skills.Artifacts | Name | None = None

    @field_validator("*", mode="before")
    @classmethod
    def validate_markers(cls, value, info):
        """Check explicit null markers before validating the profile shape.

        Args:
            value: Input table, array or path.
            info: Field name identifying profiles that cannot contain nulls.

        Returns:
            Original value with its editable markers.

        Raises:
            ValueError: Null is ambiguous or would erase a profile.
        """
        if info.field_name == "vouchers" or value is None:
            return value
        decoded = decode_nulls(value)
        if decoded is None:
            raise ValueError("A profile cannot be null")
        return decoded if info.field_name == "mission_trade" else value


class Scenario(Model):
    """Optional test data and switches kept separate from the rules of the world."""

    inputs: Inputs = Field(default_factory=Inputs)
    profiles: Profiles = Field(default_factory=Profiles)
    party_follow: bool | None = None
    plot_presence: bool | None = None
    partnership_proposal_seconds: PositiveInt | None = None
    authored_scenes_only: bool | None = None
    local_derivatives: Annotated[list[Id], Field(min_length=1)] | None = None
    guide_delivery_limits: Annotated[list[Id], Field(min_length=1)] | None = None
    recovery_cast_fallback_ms: Id | None = None
    scene_players: bool | None = None
    world_id: Id | None = None
    sacred_book_first_slot_level: PositiveInt | None = None
    depot_slots: PositiveInt | None = None
    guild_storage_slots: PositiveInt | None = None
    account_storage_slots: PositiveInt | None = None
    daily_sign_in: bool | None = None
    recharge_catalog: bool | None = None
    request_diagnostics: bool | None = None
    homestead_map: bool | None = None
    guild_alliance_accept: bool | None = None
    guild_alliance_propose: bool | None = None
    league_rankings: bool | None = None
    mount_spirit_mission: PositiveInt | None = None
    fate_presets: bool | None = None
    fate_min_level: PositiveInt | None = None
    partnership_snapshots: bool | None = None
    partnership_share: bool | None = None
    home_min_level: PositiveInt | None = None
    test_bid_credits: NonNegativeInt | None = None
    test_guild_auction: bool | None = None
    test_guild_auction_membership_24h: bool | None = None
    world_chat_cooldown: NonNegativeInt | None = None
    voice_input: bool | None = None
    nearby_chat_radius: Annotated[float, Field(gt=0)] | None = None
    guild_horn: bool | None = None
    guild_horn_item_id: PositiveInt | None = None
    loudspeaker_item_id: PositiveInt | None = None


_HTTP_OPTIONS = frozenset(
    {
        "accounts_file",
        "tls_cert",
        "tls_key",
        "story_timing",
        "partnership_appointment",
        "round_seasons",
        "party_follow",
        "plot_presence",
        "partnership_proposal_seconds",
    }
)


def argument_name(key):
    """Match one scenario field to the existing parser destination.

    Args:
        key: Field name within a scenario, input or profile table.

    Returns:
        Legacy option destination.
    """
    return key if key in _HTTP_OPTIONS else f"game_{key}"


JSON_NULL = "json_null"


def decode_nulls(value):
    """Distinguish missing fields from explicit JSON null in authored fixtures.

    Args:
        value: Decoded TOML profile or one of its nested values.

    Returns:
        Plain profile values ready for the legacy domain parser.

    Raises:
        ValueError: A null marker is ambiguous.
    """
    if isinstance(value, dict):
        if JSON_NULL in value:
            if len(value) != 1 or value[JSON_NULL] is not True:
                raise ValueError("A json_null marker must be an isolated true flag")
            return None
        return {key: decode_nulls(child) for key, child in value.items()}
    if isinstance(value, list):
        return [decode_nulls(child) for child in value]
    return value


def _resolve_path(owner, source, value):
    """Resolve a local path with the defining document in any diagnostic.

    Args:
        owner: Configuration document supplying the value.
        source: Full field path within that document.
        value: Authored filename or relative path.

    Returns:
        Resolved local path.

    Raises:
        ValueError: The path cannot be resolved.
    """
    try:
        return resolve_configured_path(owner.parent / value)
    except (OSError, ValueError) as error:
        raise ValueError(f"{owner}: {'.'.join(source)}: invalid path {value!r}: {error}") from error


def _resolve_terrain_paths(value, owner, source):
    """Resolve one or more local terrain paths relative to their owning document.

    Args:
        value: Terrain path, path list or explicit null marker.
        owner: Configuration document supplying the terrain path.
        source: Full field path within that document.

    Returns:
        Absolute paths in the original shape, or the unchanged null marker.
    """
    if isinstance(value, str):
        return str(_resolve_path(owner, source, value))
    if isinstance(value, list):
        return [str(_resolve_path(owner, (*source, str(index)), path)) for index, path in enumerate(value)]
    return value


def resolve_scenario(files):
    """Prepare a separate launch snapshot without changing editable settings.

    Args:
        files: Merged settings and source paths.

    Returns:
        Scenario values grouped by their legacy argument names.

    Raises:
        ValueError: An authored path cannot be resolved.
    """
    values = files.model.scenario.model_dump(exclude_none=True)
    inputs = values.pop("inputs")
    profiles = values.pop("profiles")
    arguments = {argument_name(key): value for key, value in values.items()}
    for key, name in inputs.items():
        source = ("scenario", "inputs", key)
        owner = files.owners[source]
        arguments[argument_name(key)] = (
            [_resolve_path(owner, (*source, str(index)), item) for index, item in enumerate(name)]
            if isinstance(name, list)
            else _resolve_path(owner, source, name)
        )
    for key, profile in profiles.items():
        source = ("scenario", "profiles", key)
        if key == "extra_scene":
            owner = files.owners[source]
            for index, scene in enumerate(profile):
                item_source = (*source, str(index))
                if isinstance(scene, str):
                    profile[index] = _resolve_path(owner, item_source, scene)
                else:
                    for field in ("ground_poles", "ground_mesh"):
                        if field in scene:
                            scene[field] = _resolve_terrain_paths(scene[field], owner, (*item_source, field))
        elif key == "quest" and isinstance(profile, list) and all(isinstance(item, str) for item in profile):
            owner = files.owners[source]
            profile = [_resolve_path(owner, (*source, str(index)), item) for index, item in enumerate(profile)]
        elif isinstance(profile, str):
            profile = _resolve_path(files.owners[source], source, profile)
        elif key in ("scene", "home_scene"):
            for field in ("ground_poles", "ground_mesh"):
                if field in profile:
                    terrain_source = (*source, field)
                    profile[field] = _resolve_terrain_paths(
                        profile[field], files.owners[terrain_source], terrain_source
                    )
        elif key == "bigworld_chat" and isinstance(profile.get("relay_directory"), str):
            relay_source = (*source, "relay_directory")
            profile["relay_directory"] = str(
                _resolve_path(files.owners[relay_source], relay_source, profile["relay_directory"])
            )
        arguments[argument_name(key)] = profile if key == "vouchers" else decode_nulls(profile)
    return arguments
