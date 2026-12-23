"""Persistent loopback game sessions for the isolated Global 1.799.0 client."""

import json
import math
import re
import secrets
import struct
from collections import Counter, deque
from contextlib import nullcontext, suppress
from contextvars import copy_context
from dataclasses import asdict, dataclass, field, replace
from functools import partial
from hashlib import sha256
from itertools import chain, count
from pathlib import Path
from socketserver import BaseRequestHandler, ThreadingTCPServer
from threading import Condition, Lock, Thread, Timer
from time import monotonic, time, time_ns
from weakref import WeakValueDictionary

from google.protobuf.message import Message
from google.protobuf.wrappers_pb2 import UInt64Value

from pwm.config.base import read_json_profile
from pwm.config.craft import complete_craft
from pwm.config.progress import ChatEnergy
from pwm.config.recovery import valid_return
from pwm.db import chat_energy as energy_store
from pwm.db import combat as combat_store
from pwm.db import copy_rewards, floors, visits
from pwm.db import errors as storage_errors
from pwm.db import flight as flight_store
from pwm.db import friends as friend_store
from pwm.db import gifts as gift_store
from pwm.db import ground_items as ground_store
from pwm.db import guild as guild_store
from pwm.db import inventory as bag_store
from pwm.db import missions as mission_store
from pwm.db import partners as partner_store
from pwm.db import party as party_store
from pwm.db import practice as practice_store
from pwm.db import practice_battle as battle_store
from pwm.db import roles as role_store
from pwm.db import rounds as round_store
from pwm.db import tames as tame_store
from pwm.db.inventory import load_receipt, save_receipt
from pwm.db.market import open_owner
from pwm.db.roles import character_name, get_role, insert_role, list_roles, owned_role
from pwm.db.shop import clear_buyback
from pwm.db.transaction import write_contention
from pwm.events import RequestDiagnostics, record
from pwm.game import (
    global_abyssal,
    global_achievements,
    global_auction,
    global_auto_sell,
    global_battle_standings,
    global_bigworld_chat,
    global_card_formation,
    global_character_names,
    global_chat_frames,
    global_constellation,
    global_costumes,
    global_currency_exchange,
    global_daily_sign_in,
    global_decompose,
    global_duels,
    global_eidolons,
    global_experience,
    global_fate_charms,
    global_fate_presets,
    global_guild_signup,
    global_guild_training,
    global_heavenfall,
    global_jump,
    global_league_ranking,
    global_limit_shop,
    global_meridians,
    global_party,
    global_party_matches,
    global_pet_feeding,
    global_phoenix,
    global_pneuma,
    global_practice,
    global_practice_battle,
    global_reputation,
    global_resale,
    global_sacred_books,
    global_solo_floor,
    global_starplate,
    global_study_bag,
    global_talismans,
    global_world_time,
    lab_gem_socket,
    lab_refinement,
    lab_test_recharges,
    lab_vouchers,
    local_auction_bid,
    local_campaign,
    local_friends,
    local_guild,
    local_partners,
    local_party,
    local_round,
    storage,
)
from pwm.game import global_common_limit_shop as limited_shop
from pwm.game import global_mount_spirit as spirit
from pwm.game import global_new_server_gift as gifts
from pwm.game.global_activeness import (
    ACTIVENESS_CLAIM,
    ACTIVENESS_REQUEST,
    ACTIVENESS_UPDATE,
    parse_activeness,
)
from pwm.game.global_airbus import (
    AIRBUS_DATA,
    BEGIN_AIRBUS,
    REQUEST_SEAMLESS_SCENE,
    AirBusRide,
    airbus_message,
    airbus_progress,
    boarding_line,
    parse_airbus,
    requested_seamless_scene,
)
from pwm.game.global_artifacts import (
    ARTIFACT_EQUIPPED,
    ARTIFACT_PACK,
    ARTIFACT_SYNC_DATA,
    EQUIP_ARTIFACT,
    UPGRADE_ARTIFACT,
    UPGRADE_ARTIFACT_SYNC,
    ArtifactPack,
    pack_position_request,
    reconcile_artifact_health,
    sync_request,
)
from pwm.game.global_combat import (
    ASSIGN_SKILL_BAR,
    BALL_SKILLS,
    BREAK_CURRENT_SKILL,
    BREAK_FINISH,
    DELETE_OBJECT,
    NORMAL_FINISH,
    NORMAL_SKILL_ID_RADIX,
    PRACTICE_RECOVERY_REQUEST,
    PRACTICE_SKILL_UPGRADE,
    RESET_PRACTICE_SKILLS,
    SHOW_DAMAGE,
    SKILL_BAR_SIZE,
    SKILL_FINISH,
    SYNC_SKILL_BAR,
    SYNC_SKILLS,
    TARGET_DAMAGE_FROM_PLAYER,
    TARGET_HP,
    USE_SKILL,
    USE_SKILL_RESULT,
    PreparedAttack,
    SharedSpawn,
    apply_attack,
    attack_arguments,
    attack_is_ready,
    ball_skill_action,
    copy_victory_gaps,
    known_skill_message,
    load_practice_skill_ranks,
    load_shared_spawns,
    load_target_health,
    parse_combat,
    practice_skill_upgrade_argument,
    recovery_type,
    remove_due_shared_corpses,
    reset_practice_skill_ranks,
    restore_due_shared_spawns,
    save_practice_skill_learn,
    save_practice_skill_rank,
    shared_defeat_count,
    shared_spawn_rooms_due,
    skill_bar_arguments,
    skill_bar_message,
    skill_bar_slots,
    skill_result_message,
    target_free_skill_id,
)
from pwm.game.global_craft import (
    COOKING,
    CREATE_GATHER,
    DELETE_GATHER,
    GATHER,
    GATHER_COUNT,
    GATHER_LIMIT_FIELD,
    GUILD_CONTRIBUTION_FIELD,
    HERB_GATHERING,
    LIFE_SKILL_COUNT,
    LIFE_SKILL_LEVEL_UP,
    LIFE_SKILL_LEVEL_UP_RESULT,
    LIFE_SKILL_LEVELS,
    MAKE,
    MAKE_COUNT,
    MAKE_LIMIT_FIELD,
    PRODUCT_DRUG,
    VIGOR_FIELD,
    advance_craft_rank,
    contribution_balance,
    craft_ranks,
    craft_state,
    gather_once,
    make_recipe,
    parse_craft,
    save_craft_contribution,
    save_craft_state,
    source_available,
)
from pwm.game.global_delivery import ItemDelivery, exchange_festival_item
from pwm.game.global_depot import (
    DEPOT_PACK,
    PUT_DEPOT_ITEM,
    QUICK_DEPOT_DEPOSIT,
    SET_DEPOT_FLAG,
    SYNC_DEPOT_FLAGS,
    TAKE_DEPOT_ITEM,
    depot_flags_message,
    depot_item_guid,
    guild_storage_eligible,
    load_depot,
    load_shared_storage,
    move_depot,
    move_quick_depot,
    move_shared_storage,
    set_depot_flag,
)
from pwm.game.global_equipment import (
    EQUIP_ITEM,
    EQUIPMENT_PACK,
    KIT_PACK_SLOTS,
    PUT_KIT_PACK,
    SACK_CLIENT_SLOT,
    START_KIT_PACK,
    SYNC_KIT_PACK,
    TAKE_KIT_PACK,
    UNEQUIP_ITEM,
    WEAPON_SLOT,
    equipment_guid,
    kit_pack_message,
    kit_pack_transfer,
    load_equipment,
    load_equipped_container,
    move_container_stack,
    move_equipment,
    weapon_visual_id,
)
from pwm.game.global_exchange import (
    EXCHANGE_BUY,
    EXCHANGE_COUNT,
    exchange_count_message,
    parse_exchange,
)
from pwm.game.global_flight import (
    AIR_STEP_LIMIT,
    AIRCRAFT_MARK,
    AIRCRAFT_MARK_RESULT,
    CLAIM_FLIGHT_TUTORIAL_REWARD,
    FAST_FLIGHT_RESULT,
    FLIGHT_DATA,
    LAND,
    SYNC_FLIGHT_TUTORIAL_REWARD,
    TAKEOFF,
    TOGGLE_FAST_FLIGHT,
    PracticeFlight,
    aircraft_mark_request,
    fast_flight_request,
    flight_data,
    flight_request,
    flight_reward_allows_aircraft,
    flight_state,
    flight_tutorial_claimed,
    load_flight_fashions,
    practice_air_move,
    practice_air_position,
    practice_surface,
    register_flight_fashion,
    save_flight_tutorial_reward,
)
from pwm.game.global_ground_items import (
    DROP_ITEM_INFO,
    PICKUP_ITEM,
    PICKUP_RESULT,
    claim_ground_drop,
    expire_ground_drops,
    load_ground_drops,
    pickup_object_id,
    place_ground_drop,
    record_contribution,
    transferable,
)
from pwm.game.global_homestead import (
    DECORATION_COUNT_LIMIT_FIELD,
    DECORATION_OPENED,
    DECORATION_TYPE_LIMIT_FIELD,
    ENTER_HOME,
    FREE_SETTLEMENT,
    HOME_FUNCTION_UPGRADED,
    MAP_REQUESTS,
    OPEN_DECORATION,
    OPEN_HOME_FIELD,
    OPEN_HOME_LEVEL,
    OPEN_HOME_LEVEL_FIELD,
    OPERATE_SCENE_BUILDING,
    REDWOOD_STOOL,
    SCENE_BUILDING_UPDATE,
    SETTLE_HOME,
    SYNC_HOME_DATA,
    UPGRADE_HOME_FUNCTION,
    WORKSHOP_BUILD,
    WORKSHOP_OPEN_FIELD,
    HomeFunctionUpgrade,
    HomeStats,
    apply_home_workshop,
    can_visit_home,
    free_home_settlement,
    home_furniture_counts,
    home_furniture_ownership,
    home_layout_message,
    map_reply,
    move_home_building,
    personal_home,
    personal_home_message,
    personal_home_owner,
    place_home_furniture,
    prepare_personal_home,
    requested_decoration_home,
    requested_home,
    requested_home_function,
    settle_home,
    workshop_home_stats,
)
from pwm.game.global_inventory import (
    AUTO_USE_A_SHARDS,
    AUTO_USE_ARTIFACT_SHARDS,
    AUTO_USE_BOUNTY,
    AUTO_USE_CONTRIBUTION,
    AUTO_USE_DRAGON_TREASURE,
    AUTO_USE_HONOR,
    AUTO_USE_INGOTS,
    AUTO_USE_MANUAL_PAGES,
    AUTO_USE_PAPERCLIP,
    AUTO_USE_RANK_ONE,
    AUTO_USE_REPUTATION,
    AUTO_USE_SILVER,
    AUTO_USE_SPIRIT,
    AUTO_USE_TALISMAN_SHARDS,
    DEFAULT_BACKPACK_SLOTS,
    DISCARD_ITEM,
    EQUIPPED_CONTAINER_SLOT,
    EXCHANGE_REWARD_BOX,
    KITBAG,
    KITBAG_SLOTS,
    MAX_BACKPACK_SLOTS_WITH_KITBAG,
    MAX_BAG_GUID,
    MAX_ITEM_INTEGER,
    MERGE_ITEM,
    OPEN_REWARD_BOX,
    RESIZE_BAG,
    SORT_BAG,
    UPDATE_COOLDOWN,
    UPDATE_ITEM,
    USE_ITEM,
    add_items,
    backpack_sort_request,
    consume_item_stack,
    consume_restorative,
    cooldown_message,
    item_for_use,
    item_message,
    item_use_arguments,
    load_bag,
    load_cooldowns,
    merge_stacks,
    move_bag_stack,
    owned_bag_stack,
    parse_bag,
    positive_item_integer,
    redeem_reward_box,
    resize_message,
    resolve_festivals,
    reward_box_exchange_arguments,
    sort_bag,
    spend_material,
    split_stack,
    stack_request_guid,
)
from pwm.game.global_item_combine import ITEM_COMBINE, combine_items, item_combine_request, parse_item_combine
from pwm.game.global_mail import CLAIM as CLAIM_MAIL
from pwm.game.global_mail import DELETE as DELETE_MAIL
from pwm.game.global_mail import (
    MAIL_DELETE,
    MAIL_OPERATION,
    MAIL_UPDATE,
    OPEN_MAIL_STORE,
    Mail,
    find_mail,
    mail_arguments,
    parse_mail,
    send_player_attachment,
    toggle_favorite,
)
from pwm.game.global_mail import READ as READ_MAIL
from pwm.game.global_mail import STORE as STORE_MAIL
from pwm.game.global_mail import claim as claim_mail
from pwm.game.global_mail import delete as delete_mail
from pwm.game.global_mail import inbox as mail_inbox
from pwm.game.global_mail import read as read_mail
from pwm.game.global_mall import MALL_BUY, mall_arguments, parse_mall
from pwm.game.global_market import (
    MarketClosedError,
    close_market,
    due_deals,
    load_lots,
    market_for_owner,
    market_quota,
    open_market,
    open_markets,
)
from pwm.game.global_market import approve as approve_market_purchase
from pwm.game.global_market import cancel as cancel_market_listing
from pwm.game.global_market import purchase_from_engine as purchase_market_item
from pwm.game.global_market import reserve as reserve_market_item
from pwm.game.global_market_profile import parse_market_lab
from pwm.game.global_missions import (
    ACCEPTED,
    COMPLETED,
    COPY_SCENE_EVENT_REQUESTS,
    COPY_SCENE_EVENTS,
    MAX_EXPERIENCE,
    MAX_MISSION_ID,
    MISSION_ABANDON,
    MISSION_ABANDON_RESULT,
    MISSION_ACCEPT,
    MISSION_ACCEPT_RESULT,
    MISSION_COMMIT,
    MISSION_COMMIT_RESULT,
    MISSION_LIST,
    MISSION_OPERATE_NPC,
    MISSION_PARAM,
    MISSION_SPECIAL_OPERATE,
    MISSION_STATE,
    MISSION_STATE_REQUEST,
    TURNED_IN,
    WAIT_ENTER_COPY_SCENE,
    MissionArea,
    MissionProfile,
    PickupAttempt,
    current_copy_event,
    interaction_mission_id,
    mission_is_turned_in,
    mission_parameter,
    mission_snapshot,
    mission_stage,
    mission_target_state,
    mission_timers,
    mount_ride_issues,
    parse_area,
    parse_missions,
    pickup_interaction,
    register_copy_route,
    requested_mission_id,
    validate_arrival_defeat,
    validate_arrival_scene,
    validate_arrival_walk,
    validate_mission_rewards,
    validate_pickup_scene,
    validate_transfer_scene,
)
from pwm.game.global_mount_skins import (
    FASHION_ADD,
    FASHION_COLOR,
    FASHION_DELETE,
    FASHION_SYNC,
    MOUNT_COLLECTED_FLAG,
    MOUNT_DATA,
    MOUNT_FASHION_PART,
    MOUNT_MARK,
    MOUNT_MARK_RESULT,
    MOUNT_MOUNT,
    MOUNT_UNMOUNT,
    NO_MOUNT,
    SYNC_CHARM,
    charm_sync,
    collect_mount_skin,
    fashion_sync,
    load_mount_skins,
    mark_owned_mount,
    mount_collected,
    mount_data,
    riding_mount_id,
    transient_mount_fashion,
    update_mount_riding,
)
from pwm.game.global_personal_chat import (
    RECEIVE_PERSONAL_CHAT,
    RECEIVE_WORLD_CHAT,
    SEND_PERSONAL_CHAT,
    SEND_WORLD_CHAT,
    chat_actor,
    chat_delivery,
    personal_chat_delivery,
    personal_chat_request,
    tell_chat_delivery,
    tell_chat_request,
)
from pwm.game.global_shop import (
    BOUND_INGOTS,
    BOUNTY_ORDERS,
    BUYBACK_PACK,
    CURRENCY_BALANCE_LIMITS,
    GED_COIN,
    GOLD_COIN,
    HONOR_COIN,
    MAX_BALANCE,
    SHOP_BUY,
    SHOP_BUYBACK,
    SHOP_SELL,
    SILVER_COIN,
    SILVER_INGOTS,
    SOULDUST,
    WALLET_FIELDS,
    YUANBAO,
    ZHENBAO_COIN,
    load_buyback,
    parse_shop,
    save_wallet_balance,
    shop_arguments,
    store_balances,
    wallet_balance,
)
from pwm.game.global_star_shift import (
    CONFIRM_STAR_SHIFT,
    REQUEST_STAR_SHIFT,
    STAR_SHIFT_PREVIEW,
    shift_request,
)
from pwm.game.global_titles import (
    BROADCAST_CURRENT_TITLE,
    EQUIP_TITLE,
    SYNC_TITLE_INFO,
    UNEQUIP_TITLE,
    UPDATE_TITLE,
    award_title,
    current_title,
    load_titles,
    parse_title_luck_bonuses,
    selected_title,
    title_choice_request,
    title_info,
    title_state,
    title_update,
)
from pwm.game.global_token_shop import (
    OPEN_TOKEN_SHOP,
    TOKEN_SHOP_BUY,
    TOKEN_SHOP_BUY_COINS,
    TOKEN_SHOP_REQUEST,
    TOKEN_SHOP_STATE,
    parse_token_shop,
    token_shop_arguments,
)
from pwm.game.local_rules import RuleError, require
from pwm.game.mesh_navigation import GroundMesh
from pwm.game.navigation import PoleGrid, wire_height
from pwm.game.system_market import parse_system_market
from pwm.protocol import catalog
from pwm.protocol.catalog import command_type, exact_arguments, first_argument
from pwm.protocol.global_market_wire import (
    BUY_MARKET_ITEM,
    CLOSE_MARKET,
    GET_MARKET,
    MARKET_INFO,
    MARKET_OBJECT_DATA_ID,
    MARKET_OBJECT_GROUP,
    MARKET_REQUESTS,
    MY_MARKET_INFO,
    OPEN_MARKET,
    RESERVE_MARKET_ITEM,
    RETURN_MARKET_ITEM,
    VISIT_MARKET,
    closed_market_message,
    market_arguments,
    own_market_message,
    public_market_message,
)
from pwm.protocol.global_wire import (
    CREATE_ROLE,
    CREATE_ROLE_RESULT,
    GAME_CONFIG,
    HEADER,
    LOGIN,
    LOGIN_RESULT,
    SESSION,
    close_game_socket,
    is_crypto_packet,
    read_frame,
    send_frame,
    transform,
    xor_with_mask,
)
from pwm.protocol.messages import message_type
from pwm.protocol.roles import CreateRoleResult, created_role, game_ticket, role_request

ENTER_SCENE = 10954
CREATE_PLAYER = 12507
CREATE_NPC = 10870
CONRAD_NPC = 3417
AcceptMissionResult = message_type("AcceptMissionResult")
CommitMissionResult = message_type("CommitMissionResult")
MissionAbandonResult = message_type("MissionAbandonResult")
DialogOptionToggle = message_type("DialogOptionToggle")
TournamentLotteryResult = message_type("TournamentLotteryResult")
EMPTY_TOURNAMENT_REQUEST = message_type("TournamentLotteryRequest")().SerializeToString()
REQUEST_TOURNAMENT_LOTTERY = 12993
TOURNAMENT_LOTTERY_RESULT = 11229
TOURNAMENT_DIALOG_OPTION_TOGGLE = 12794
TOURNAMENT_DIALOG_ID = 319
TOURNAMENT_LOTTERY_SCHEMA = gift_store.TOURNAMENT_SCHEMA
PRACTICE_MATCH_ENTRY_SCHEMA = battle_store.PRACTICE_MATCH_ENTRY_SCHEMA
PRACTICE_BATTLE_REWARD_SCHEMA = battle_store.PRACTICE_BATTLE_REWARD_SCHEMA
PRACTICE_BATTLE_RESULT_SCHEMA = battle_store.PRACTICE_BATTLE_RESULT_SCHEMA
CREATE_PET = 11851
PET_SUMMON_REQUEST = 10990
PET_SUMMON_RESULT = 11872
PET_TAME_NOTICE = 10662
PET_BASE_INFO = 12852
PET_SELECT_REQUEST = 13022
PET_SELECT_RESULT = 12044
NO_PET_SELECTED = (1 << 64) - 1
PET_TAME_SKILL_BASE = 513
PET_SUMMON_SKILL_BASE = 511
PET_TAME_SKILL_BASE_FIELD = 682
PET_SUMMON_SKILL_BASE_FIELD = 687
PRACTICE_TAME_SKILL = 51301
PRACTICE_SUMMON_SKILL = PET_SUMMON_SKILL_BASE * NORMAL_SKILL_ID_RADIX + 1
PRACTICE_TAME_RADIUS = 4
ENTER_SCENE_OK = 10276
PRACTICE_ADMISSION_REQUEST = 11449
PRACTICE_ADMISSION_DENIED = object()
GUILD_LEAGUE_SCENE = 147
CUJU_SCENE = 464
CUJU_SIGNUP = 10120
CUJU_SCORE = 13041
CUJU_RESULT = 10068
PRACTICE_BATTLE_START = 11155
GUILD_LEAGUE_MEMBER = global_practice_battle.GUILD_LEAGUE_MEMBER
PRACTICE_BATTLE_SCORE = 13057
PRACTICE_BATTLE_RESULT = 10943
PRACTICE_BATTLE_NO_WINNER = -1
PRACTICE_BATTLE_SECONDS = 900
PRACTICE_RECOVERY_SILVER = 500
PRACTICE_RECOVERY_RESULT = 12643
NPC_RECOVERY_REQUEST = 10531
AUTO_COMBAT_UPDATE = 11214
STUCK = 12537
TELEPORT_IN_SCENE = 11800
SYNC_CLIENT_MOVE_SERIAL = 11804
LEAVE_COPY_SCENE = 10449
CULTIVATION_TRIAL_ENTER = 12692
ENTER_COPY_ENVIRONMENT = 12908
BUFF_CLEAR = 10272
SEND_IMPACT = 10263
BUFF_SYNC_INFO = 11412
BUFF_REMOVE_INFO = 11858
COPY_MOUNT_BUFF_UID = 1
PRACTICE_COUNTER_BUFF_UID = 2
FORCE_POSITION = 12856
FACE_DIRECTION = 10534
SCENE_NOTICE = 10111
EXIT_COPY_ENVIRONMENT = 10167
STORY_FAILURE_EXIT_SECONDS = 30
COPY_SCENE_LEFT_TIME = 11461
COPY_SCENE_PROGRESS = 11038
COPY_SCENE_RESULT = 11977
SELECT_ROLE = 11271
SELECT_ROLE_RESULT = 12354
QUIT_GAME = 11386
QUIT_GAME_RESULT = 12737
QUIT_TO_ROLE_LIST = 2
OPEN_ABYSSAL_FIELD = 1911
ABYSSAL_TICKET_ITEM_FIELD = 1912
UNLOCK_FUNCTION = 10433
ENTER_MAZE = 11899
SCENE_TRIGGER = 11637
MAZE_SCENE_CLASS = 463
MAZE_MIN_LEVEL = 20
MAZE_LEAVE_TRIGGER = 283
MAZE_START_TRIGGER = 312
MAZE_PHASE_NOTICE = 10111
MAZE_AIRWALL_SYNC = 12456
MAZE_AIRWALL_GROUPS = ((311, 312, 321, 322), (421, 422, 411, 412))
MAZE_PHASE_SCHEMA = floors.MAZE_PHASE_SCHEMA


OPEN_GUILD = 40
OPEN_GUILD_ALLIANCE = 930
OPEN_ACHIEVEMENT = 448
OPEN_PARTNERSHIP_SHARE = 667
SEASON_PREPARE_START_LEVEL = 2084
OPEN_ZHIBO = 587
DAILY_LIMITED_GIFT_LEVEL_LIMIT = 1597
OPEN_TIANSHU = 1461
TIANSHU_FIRST_SLOT_LEVEL = 489
OPEN_PLANET = 1463
OPEN_STARPLATE = 1281
STARPLATE_WEEKLY_FEED_LIMIT = 1280
OPEN_FASHION = 801
OPEN_DYE_DEPOT = 803
OPEN_GOD_WEAPON = 942
OPEN_GOD_WEAPON_SYNC = 957
OPEN_KITPACK = 921
OPEN_KITBAG = 1946
OPEN_WORLD_CHAT = 223
OPEN_NEARBY_CHAT = 225
OPEN_VOICE_CHAT = 626
OPEN_CURRENCY_EXCHANGE = 228
EXCHANGE_TARGET_FIELDS = {SILVER_COIN: 229, GOLD_COIN: 230, SILVER_INGOTS: 231}
WORLD_CHAT_ENERGY_COST = 592
WORLD_CHAT_COOLDOWN = 733
REQUEST_CHAT_VOICE = 10212
RECEIVE_CHAT_VOICE = 12415
USE_LOUDSPEAKER = 11284
REQUEST_CHAT_PLAYER_INFO = 11926
CHAT_PLAYER_INFO = 11820
ADD_FRIEND = 12433
ADD_BLACKLIST = 10707
REMOVE_BLACKLIST = 12099
BLACKLIST_ADDED = 11112
BLACKLIST_REMOVED = 10141
FULL_BLACKLIST = 12261
FRIEND_APPLICATION = 10149
FRIEND_APPLICATION_REMOVED = 11407
FULL_FRIEND_LIST = 10615
FRIEND_ADDED = 12714
REMOVE_FRIEND = 12920
FRIEND_REMOVED = 10800
FRIEND_LIST_UPDATE = 10889
WORLD_CHAT_CHANNEL = 1
LOUDSPEAKER_CHANNEL = 6
TEAM_CHAT_CHANNEL = 2
GUILD_CHAT_CHANNEL = 3
GUILD_HORN_CHANNEL = 17
GUILD_HORN_CHANNEL_PARAMETER = 1
GUILD_INFO = global_guild_training.GUILD_INFO
PARTNERSHIP_SYNC = 12003
NO_PARTNER = 2**64 - 1
MARRIAGE_PROCESS = 11034
MARRIAGE_PROCESS_UPDATE = 12333
MARRIAGE_APPLY = 1
MARRIAGE_MESSAGEBOX = 2
MARRIAGE_OK = 3
MARRIAGE_REFUSE = 4
MARRIAGE_DIVORCE_APPLY = 5
MARRIAGE_DIVORCE_MESSAGEBOX = 6
MARRIAGE_DIVORCE_OK = 7
MARRIAGE_DIVORCE_REFUSE = 8
DEFAULT_PARTNERSHIP_DIVORCE_SECONDS = 300
ASK_WEDDING_LIST = 11557
CREATE_WEDDING = 11911
WEDDING_LIST = 11962
JOIN_WEDDING = 12013
EXIT_WEDDING = 11428
CHINESE_WEDDING_TYPE = 300
FREE_WEDDING_CUSTOM_IDS = (0, 1, 2, 3, 4, 5, 7, 8)
REQUEST_GUILD_LIST = 12474
GUILD_LIST = 11883
GUILD_ALLIANCE_APPLY = 12064
GUILD_ALLIANCE_RESPONSE = 12136
GUILD_ALLIANCE_APPLY_LIST = 10817
PROPOSE_GUILD_ALLIANCE = 0
ACCEPT_GUILD_ALLIANCE = 0
DECLINE_GUILD_ALLIANCE = 1
DISSOLVE_GUILD_ALLIANCE = 2
AUTHORED_GUILD_PROPOSAL_DAYS = 1
NO_GUILD = 2**64 - 1
NEARBY_CHAT_CHANNEL = 0
WORLD_CHAT_FIELDS = {1, 2, 9}
TEAM_CHAT_FIELDS = WORLD_CHAT_FIELDS | {7}
MAX_WORLD_CHAT_BYTES = 512
CHATLINK_DOWNLOAD = 10776
CHATLINK_ITEM_DOWNLOAD = 10253
CHATLINK_ITEM = 0
CHATLINK_INFO_FIELD = 10
MAX_WORLD_CHAT_LINKS = 256
WORLD_CHAT_LINK_TTL = 120
ASK_SELF_ROLE_VIEW = 12356
SELF_ROLE_VIEW = 10333
SYNC_ATTRIBUTES = 12432
RECHARGE_CATALOG_REQUEST = 10792
RECHARGE_CATALOG_VISIBILITY = 10289
RECHARGE_REQUEST = lab_test_recharges.RECHARGE_REQUEST
CENTRE_NOTICE = 10006
SYNC_RECHARGE_DATA = 12229
SYNC_COMMON_FLAGS = 12017
BIRTH_INTRO_PLAYED = 42
REQUEST_PRE_SEASON_INFO = 12721
PRE_SEASON_INFO = 10756
MANUAL_LEVEL_UP = 10381
BROADCAST_ATTRIBUTES = 10716
ACHIEVEMENT_VALUE_INFO = 12428
ACHIEVEMENT_LEVEL_TYPE = 0
BROADCAST_WEAPON_VISUAL = 9
GET_EXPERIENCE = 11468
MOVE = global_jump.MOVE
PLAYER_MOVE = 11542
MAX_PENDING_SCENE_MOVES = 64
MAX_PENDING_SCENE_REPLIES = 1024
MAX_PENDING_SCENE_REPLY_BYTES = 2 * 1024 * 1024
UPDATE_POSITION = 10049
HEARTBEAT = 1
HEARTBEAT_RESULT = 2
HEARTBEAT_SECONDS = 5
TICKET_SECONDS = 120  # prunes unused tickets; redeem does not check age
DEFAULT_VISUAL_MARKERS = (1, 1, 1)
DEFAULT_HAIR_VISUAL = 77
DEFAULT_FACE_VISUAL = 71
PROFESSION_BODY_VISUAL = -1
NO_WEAPON_VISUAL = -2
NO_TRANSFORMATION = -1
NO_TEAM_BIND_PARENT = -1
SKILL_SOUL_FIELD = 15
DIVINITY_FIELD = 125
PILL_LIMITS = {"skill_soul": MAX_ITEM_INTEGER, "divinity": MAX_BALANCE}
PILL_FIELDS = {"skill_soul": SKILL_SOUL_FIELD, "divinity": DIVINITY_FIELD}
SORT_AUTO_USE_SLOT_LIMIT = 30
PHYSICAL_ATTACK_FIELD = 39
LIVE_RATING_FIELD = 14
VIEW_RATING_FIELD = 34
ROLE_VIEW_ATTACK_ATTRIBUTES = ((67, "physical_attack_min"), (68, "physical_attack_max"))
ROLE_VIEW_METAL_ATTACK = 170
ROLE_VIEW_EARTH_ATTACK = 178
ROLE_VIEW_ELEMENT_ATTACK_ATTRIBUTES = (
    (ROLE_VIEW_METAL_ATTACK, "metal_attack"),
    (ROLE_VIEW_EARTH_ATTACK, "earth_attack"),
)
ROLE_VIEW_CRIT_RATE = (41, "physical_critical_rate")
ROLE_VIEW_PHYSICAL_CRITICAL = (21, "physical_critical")
ROLE_VIEW_MAGICAL_CRITICAL = (71, "magical_critical")
ROLE_VIEW_CRITICAL_FIELDS = dict.fromkeys((0, 2, 4, 6, 9, 11, 12, 14), ROLE_VIEW_PHYSICAL_CRITICAL[0]) | dict.fromkeys(
    (1, 3, 5, 7, 8, 10, 13),
    ROLE_VIEW_MAGICAL_CRITICAL[0],
)
ROLE_VIEW_ATTRIBUTES = (
    (1, "id"),
    (2, "profession"),
    (3, "level"),
    (6, "hp"),
    (7, "max_hp"),
    (8, "mp"),
    (9, "max_mp"),
    (12, "experience"),
    (13, "strength"),
    (14, "dexterity"),
    (15, "vitality"),
    (16, "magic"),
    (104, "luck"),
    (113, "skill_soul"),
    (160, "mount_charm_value"),
)
ROLE_VIEW_LEVEL_ATTRIBUTES = (
    (35, "server_level"),
    (37, "server_level"),
    (112, "max_auto_level"),
    (116, "unlock_time"),
    (117, "required_mission"),
    (118, "required_mission_complete"),
)
LIVE_ATTRIBUTES = (
    (1, "id"),
    (2, "hp"),
    (3, "mp"),
    (5, "max_hp"),
    (6, "max_mp"),
    (9, "experience"),
    (55, "luck"),
    (SKILL_SOUL_FIELD, "skill_soul"),
)
LIVE_LEVEL_ATTRIBUTES = ((8, "max_auto_level"), (79, "server_level"))
PROGRESSION_STATS = ("max_hp", "max_mp", "strength", "dexterity", "vitality", "magic")
MAX_STAT = 2**31 - 1
STAT_FIELDS = json.loads(Path(__file__).with_name("global-stat-fields.json").read_text(encoding="utf-8"))


@dataclass(frozen=True)
class ManualLevelGate:
    max_auto_level: int
    server_level: int
    season_prepare_start_level: int
    unlock_time: int
    required_mission: int | None

    @classmethod
    def parse(cls, config, progression, missions):
        if config is None:
            return None
        fields = {"max_auto_level", "server_level", "season_prepare_start_level", "unlock_time", "required_mission"}
        if not isinstance(config, dict) or config.keys() != fields:
            raise ValueError("A manual level gate requires three levels, an unlock time and an optional mission ID")
        auto, server, season = (
            config[field] for field in ("max_auto_level", "server_level", "season_prepare_start_level")
        )
        unlock = config["unlock_time"]
        mission = config["required_mission"]
        if (
            not all(type(level) is int and 0 < level <= MAX_STAT for level in (auto, server, season))
            or not auto < min(server, season)
            or auto not in progression
            or type(unlock) is not int
            or not 1 <= unlock <= MAX_EXPERIENCE
            or (mission is not None and (type(mission) is not int or mission not in missions))
        ):
            raise ValueError("Invalid manual level gate")
        return cls(**config)

    def is_mission_complete(self, database, role_id):
        return self.required_mission is None or mission_is_turned_in(database, role_id, self.required_mission)

    def view_fields(self, database, role_id):
        return {
            35: self.server_level,
            37: self.server_level,
            112: self.max_auto_level,
            116: self.unlock_time,
            117: self.required_mission or 0,
            118: self.is_mission_complete(database, role_id),
        }


def plain_chat_request(values, channel, *, channel_parameter=None):
    """Read plain chat text and the optional frame style for one channel.

    Native Guild Horn text includes a channel parameter. The paid profile
    accepts the observed value while continuing to choose recipients from the
    sender's membership.

    Args:
        values: Validated fields of a client chat request.
        channel: Channel that this handler accepts.
        channel_parameter: Accepted explicit channel parameter, if supported.

    Returns:
        Text and optional frame style, or None for an unsupported request.
    """
    allowed = TEAM_CHAT_FIELDS if channel == TEAM_CHAT_CHANNEL or channel_parameter is not None else WORLD_CHAT_FIELDS
    if values.get(2) != channel or not values.get(1) or not values.keys() <= allowed:
        return None
    if channel_parameter is not None and values.get(7, channel_parameter) != channel_parameter:
        return None
    return values[1], values.get(9)


def voice_chat_request(values, channel):
    """Read an optional caption and opaque recording reference without fetching any file."""
    allowed = TEAM_CHAT_FIELDS if channel == TEAM_CHAT_CHANNEL else WORLD_CHAT_FIELDS
    if values.get(2) != channel or not values.keys() <= allowed | {3, 4}:
        return None
    file_id = values.get(3, "")
    duration = values.get(4, 0)
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,256}", file_id) or not 0 < duration <= MAX_STAT:
        return None
    return (values.get(1) or "[Voice]", values.get(9)), file_id.encode("ascii"), duration


def item_link_chat_request(values, channel):
    """Accept a single valid link while ignoring client-supplied presentation metadata."""
    links = values.get(CHATLINK_INFO_FIELD, ())
    if values.get(2) != channel or len(links) != 1 or not values.keys() <= WORLD_CHAT_FIELDS | {CHATLINK_INFO_FIELD}:
        return None
    fields = {field.number: value for field, value in links[0].ListFields()}
    if fields.get(1) != CHATLINK_ITEM or len(fields.get(3, ())) != 1:
        return None
    item_guid = fields[3][0]
    item_id = fields.get(4)
    if (
        not positive_item_integer(item_id)
        or not 0 < item_guid <= MAX_BAG_GUID
        or any(not 0 <= value <= MAX_STAT for value in fields.get(5, ()))
    ):
        return None
    content = values.get(1, "")
    label, end_tag, _ = content.partition("<a^")[2].partition("^a>")
    if content.count("<a^") != 1 or content.count("^a>") != 1 or not end_tag or not label.strip():
        return None
    return content, values.get(9), item_id, item_guid


def world_chat_link_download_request(payload, *, decoded=None):
    """Validate a download request for a linked item in chat.

    Args:
        payload: Unmasked Protobuf payload.
        decoded: Protobuf model already parsed by the dispatcher, when present.

    Returns:
        The two positive link identifiers, or None for an unsupported request.
    """
    values = catalog.single_values(CHATLINK_DOWNLOAD, payload, decoded=decoded)
    if values and values.keys() == {1, 2, 4} and values[1] == CHATLINK_ITEM and values[2] > 0 and values[4] > 0:
        return values[2], values[4]
    return None


def validate_public_line_range(scene):
    """Check the final public line index on an authored scene template.

    Live line clones retain their source template's additional line count.
    Apply this check to registered profiles before deriving those instances.

    Args:
        scene: Authored scene template with its initial instance and line count.

    Raises:
        ValueError: The final configured line exceeds the signed int32 range.
    """
    if scene.instance + scene.extra_lines >= 2**31:
        raise ValueError("Public line range exceeds signed int32")


def scene_instance_routes(scenes, missions):
    """Resolve the configured destinations of mission copies and restricted admissions.

    Args:
        scenes: Scene profiles keyed by class ID.
        missions: Parsed mission profiles keyed by ID.

    Returns:
        Practice admissions by origin, mission copy destinations, and group visit maps.
    """
    for scene in scenes.values():
        if getattr(scene, "extra_lines", 0):
            validate_public_line_range(scene)
    admissions = {
        key: admission
        for key, scene in scenes.items()
        if (admission := getattr(scene, "practice_admission", None)) is not None
    }
    copies = {mission.copy_scene.scene_class for mission in missions.values() if mission.copy_scene is not None}
    copies.update(scene.class_id for scene in scenes.values() if getattr(scene, "arrival_only", False))
    visits = {global_phoenix.DESTINATION, *getattr(scenes.get(global_phoenix.SOURCE), "party_floors", ())}
    return admissions, copies, visits


def practice_group_route_issues(scenes, admissions, visit_maps):
    """Report practice routes whose origins cannot satisfy protected group entry.

    Args:
        scenes: Scene profiles keyed by class ID.
        admissions: Practice admissions keyed by origin scene ID.
        visit_maps: Destinations belonging to the configured group visit.

    Returns:
        Diagnostics for impossible external practice entries into protected maps.
    """
    phoenix = scenes.get(global_phoenix.SOURCE)
    if not getattr(phoenix, "phoenix_readiness", False) or not (
        getattr(phoenix, "phoenix_admission_roles", ()) or getattr(phoenix, "party_instance_size", None)
    ):
        return []
    return [
        f"Practice admission from scene {origin} cannot enter protected group visit scene {admission.scene_class}"
        for origin, admission in admissions.items()
        if origin not in visit_maps and admission.scene_class in visit_maps and admission.scene_class in scenes
    ]


def starting_routes(primary, scenes, missions):
    """Resolve profession starts and verify automatic missions before accepting a profile.

    Args:
        primary: Fallback scene for professions with no explicit start.
        scenes: Registered scenes keyed by class ID.
        missions: Parsed mission profiles keyed by ID.

    Returns:
        Explicit starting scenes keyed by profession.

    Raises:
        ValueError: A profession has multiple starts, a mission uses an unavailable scene,
            or a mandatory automatic mission excludes an earlier one.
    """
    starts = {}
    for profile in scenes.values():
        for profession in profile.start_professions:
            if profession in starts:
                raise ValueError(f"Multiple starting scenes for profession {profession}")
            starts[profession] = profile
    accepted = {}
    for quest in missions.values():
        if quest.scene_class not in scenes:
            raise ValueError("Mission scene is missing from the game profiles")
        for profession in quest.start_professions:
            initial = starts.get(profession, primary)
            if quest.scene_class != initial.class_id:
                raise ValueError(f"Starting mission {quest.mission_id} must use the initial scene {initial.class_id}")
            previous = accepted.setdefault(profession, set())
            if excluded := previous.intersection(quest.excluded_missions):
                raise ValueError(
                    f"Starting mission {quest.mission_id} excludes earlier starting mission "
                    f"{min(excluded)} for profession {profession}"
                )
            previous.add(quest.mission_id)
    return starts


def parse_starting_stats(config):
    if config is None:
        return {}
    if not isinstance(config, dict) or not config:
        raise ValueError("Starting stats require a nonempty object keyed by profession and sex")
    profiles = {}
    for key, stats in config.items():
        parts = key.split(":") if isinstance(key, str) else []
        if len(parts) != 2 or not all(part.isascii() and part.isdecimal() and len(part) <= 10 for part in parts):
            raise ValueError("Invalid profession and sex in starting stats")
        profile = tuple(map(int, parts))
        if list(map(str, profile)) != parts or any(value > MAX_STAT for value in profile):
            raise ValueError("Invalid profession and sex in starting stats")
        if (
            not isinstance(stats, dict)
            or stats.keys() - {"hp"} != set(PROGRESSION_STATS)
            or any(type(value) is not int or not 0 <= value <= MAX_STAT for value in stats.values())
            or not 0 < stats.get("hp", stats["max_hp"]) <= stats["max_hp"]
        ):
            raise ValueError("Invalid starting stats for profile " + key)
        profiles[profile] = {"hp": stats["max_hp"]} | stats
    return profiles


def parse_cultivation(config, missions):
    """Validate the authored advancement trial against the mission profile.

    Args:
        config: Optional trial mission ID and target level.
        missions: Configured mission profiles indexed by mission ID.

    Returns:
        The selected mission ID and target level, or two None values.

    Raises:
        ValueError: The profile is invalid or does not reference a copy mission.
    """
    if config is None:
        return None, None
    if (
        not isinstance(config, dict)
        or config.keys() != {"target_level", "mission_id"}
        or not all(positive_item_integer(value) for value in config.values())
    ):
        raise ValueError("Cultivation requires a positive target level and mission ID")
    mission_id = config["mission_id"]
    mission = missions.get(mission_id)
    if mission is None or mission.copy_scene is None:
        raise ValueError("Cultivation requires a configured mission with a copy scene")
    return mission_id, config["target_level"]


def progression_rules(config):
    """Resolve both progression modes without modifying the supplied profile.

    Args:
        config: Optional per-level transitions and automatic progression settings.

    Returns:
        Automatic progression settings and manual transitions keyed by level.

    Raises:
        ValueError: A transition or automatic progression setting is invalid.
    """
    automatic = None
    if isinstance(config, dict) and "automatic" in config:
        automatic = AutomaticProgression.parse(config["automatic"])
        config = {key: rule for key, rule in config.items() if key != "automatic"} or None
    return automatic, parse_progression(config)


def parse_progression(config):
    if config is None:
        return {}
    if not isinstance(config, dict) or not config:
        raise ValueError("Progression requires a nonempty object keyed by level")
    rules = {}
    for level, rule in config.items():
        if (
            not isinstance(level, str)
            or not level.isascii()
            or not level.isdecimal()
            or not 1 <= len(level) <= 10
            or level.startswith("0")
            or not 1 <= int(level) < MAX_STAT
        ):
            raise ValueError("Invalid progression level")
        if not isinstance(rule, dict) or rule.keys() != {"exp_required", "stat_increases"}:
            raise ValueError("A progression rule requires exp_required and stat_increases")
        needed, increases = rule["exp_required"], rule["stat_increases"]
        if type(needed) is not int or not 1 <= needed <= MAX_EXPERIENCE:
            raise ValueError("Invalid progression experience threshold")
        if not isinstance(increases, dict) or not all(
            name in PROGRESSION_STATS and type(value) is int and 0 <= value <= MAX_STAT
            for name, value in increases.items()
        ):
            raise ValueError("Invalid progression stat increases")
        rules[int(level)] = needed, increases.copy()
    return rules


@dataclass(frozen=True)
class AutomaticProgression:
    max_auto_level: int
    server_level: int
    rules: dict
    show_achievement_level: bool = False
    achievement_level_records: tuple[global_achievements.LevelRecord, ...] = ()
    achievement_point_rewards: dict[int, global_achievements.PointReward] = field(default_factory=dict)

    @classmethod
    def parse(cls, config):
        """Validate the authored automatic progression settings.

        Build profession-specific transition tables and verify that each
        transition starts below the configured automatic level limit.

        Args:
            config: Level limits, transition rows and optional display settings.

        Returns:
            The automatic progression settings for the game server.

        Raises:
            ValueError: A level limit, transition, or display setting is invalid.
        """
        if not isinstance(config, dict) or config.keys() - {
            "show_achievement_level",
            "achievement_level_records",
            "achievement_point_rewards",
        } != {"max_auto_level", "server_level", "levels"}:
            raise ValueError("Automatic progression requires two level limits and level rules")
        show_achievement_level = config.get("show_achievement_level", False)
        if type(show_achievement_level) is not bool:
            raise ValueError("show_achievement_level must be a boolean")
        records = global_achievements.parse_level_records(config.get("achievement_level_records", {}))
        point_rewards = global_achievements.parse_point_rewards(config.get("achievement_point_rewards", {}), records)
        auto, server, levels = config["max_auto_level"], config["server_level"], config["levels"]
        if (
            type(auto) is not int
            or type(server) is not int
            or not 1 < auto <= server <= MAX_STAT
            or not isinstance(levels, dict)
            or not levels
        ):
            raise ValueError("Invalid automatic progression limits or levels")
        by_profession = {}
        for level, row in levels.items():
            if not isinstance(row, dict) or row.keys() != {"exp_required", "stat_increases_by_profession"}:
                raise ValueError("An automatic level requires exp_required and stat_increases_by_profession")
            increases = row["stat_increases_by_profession"]
            if not isinstance(increases, dict) or not increases:
                raise ValueError("An automatic level requires at least one profession")
            for profession, stats in increases.items():
                if (
                    not isinstance(profession, str)
                    or not profession.isascii()
                    or not profession.isdecimal()
                    or len(profession) > 10
                    or str(int(profession)) != profession
                    or int(profession) > MAX_STAT
                ):
                    raise ValueError("Invalid profession in automatic progression")
                by_profession.setdefault(int(profession), {})[level] = {
                    "exp_required": row["exp_required"],
                    "stat_increases": stats,
                }
        rules = {profession: parse_progression(rows) for profession, rows in by_profession.items()}
        if any(max(rows) >= auto for rows in rules.values()):
            raise ValueError("An automatic transition must start below max_auto_level")
        return cls(auto, server, rules, show_achievement_level or bool(records), records, point_rewards)


def valid_position(position):
    return (
        isinstance(position, (list, tuple))
        and len(position) == 3
        and all(type(value) in (float, int) and math.isfinite(value) and abs(value) <= 1e7 for value in position)
    )


@dataclass(frozen=True)
class SceneNpc:
    server_id: int
    data_id: int
    position: tuple[float, float, float]
    level: int
    force: int
    recovery_silver: int | None = None

    def __post_init__(self):
        """Validate NPC identity, location, and optional recovery price."""
        if not all(type(value) is int and 0 < value < 2**31 for value in (self.server_id, self.data_id)):
            raise ValueError("Invalid NPC ID")
        if not valid_position(self.position):
            raise ValueError("Invalid NPC position")
        if not all(type(value) is int and 0 <= value < 2**31 for value in (self.level, self.force)):
            raise ValueError("Invalid NPC level or force")
        if self.recovery_silver is not None and not positive_item_integer(self.recovery_silver):
            raise ValueError("Invalid NPC recovery price")
        object.__setattr__(self, "position", tuple(self.position))


@dataclass(frozen=True)
class PracticePet:
    """Describe one scene-local pet and its optional tame target."""

    role_id: int
    data_id: int
    name: str
    tame_target_id: int | None = None
    food: global_pet_feeding.PracticePetFood | dict[str, int] | None = None

    def __post_init__(self):
        """Validate the pet identity and optional feeding rules.

        Raises:
            ValueError: A pet identifier, name, or food profile is invalid.
        """
        if (
            not all(positive_item_integer(value) for value in (self.role_id, self.data_id))
            or not isinstance(self.name, str)
            or not self.name.strip()
            or (self.tame_target_id is not None and not positive_item_integer(self.tame_target_id))
        ):
            raise ValueError("Invalid practice pet profile")
        if self.food is not None:
            if self.tame_target_id is None:
                raise ValueError("Practice pet food requires a persistent tame profile")
            if isinstance(self.food, dict):
                object.__setattr__(self, "food", global_pet_feeding.PracticePetFood(**self.food))
            elif not isinstance(self.food, global_pet_feeding.PracticePetFood):
                raise ValueError("Invalid practice pet food profile")


@dataclass(frozen=True)
class SummonedPet:
    """Hold the positive actor ID used by every viewer until recall."""

    object_id: int
    role_id: int
    data_id: int
    name: str

    def packet(self, owner_name, position):
        """Encode a pet object at its owner's current position.

        Args:
            owner_name: The current display name of the authenticated owner.
            position: The owner's current X, Y, and Z coordinates.

        Returns:
            The GC_CREATE_PET payload, including the pet and owner IDs.
        """
        x, y, z = position
        attributes = {"f1": self.object_id, "f2": self.data_id, "f3": x, "f4": y, "f5": z, "f7": self.name, "f11": 1}
        return command_type(CREATE_PET)(f1=attributes, f2=self.role_id, f3=owner_name).SerializeToString()


@dataclass(frozen=True)
class PracticeArmy:
    """Define one authored side and the home position sent to the client."""

    id: int
    name: str
    home: tuple[float, float, float]

    def __post_init__(self):
        """Validate the side identity and fix its position."""
        if (
            not positive_item_integer(self.id)
            or not isinstance(self.name, str)
            or not self.name.strip()
            or not valid_position(self.home)
        ):
            raise ValueError("Invalid practice army")
        self.name.encode("utf-8")
        object.__setattr__(self, "home", tuple(self.home))


@dataclass(frozen=True)
class PracticeBattle:
    """Keep the schedule and sides shared by all participants."""

    start_at: int
    armies: tuple[PracticeArmy | dict[str, object], PracticeArmy | dict[str, object]]
    score_target: int | None = None
    reward: dict[str, int] | None = None
    finish_on_target: bool = False
    home_safe_radius: float | None = None
    spawn_at_home: bool = False

    def __post_init__(self):
        """Validate the battle schedule, sides and optional target finish.

        Raises:
            ValueError: The schedule, army setup, target-finish flag or reward is invalid.
        """
        if (
            not positive_item_integer(self.start_at)
            or self.deadline >= 2**31
            or not isinstance(self.armies, (list, tuple))
            or len(self.armies) != 2
        ):
            raise ValueError("A practice battle requires a valid start time and two armies")
        armies = tuple(army if isinstance(army, PracticeArmy) else PracticeArmy(**army) for army in self.armies)
        if armies[0].id == armies[1].id:
            raise ValueError("Practice battle army IDs must differ")
        object.__setattr__(self, "armies", armies)
        if self.score_target is not None and not positive_item_integer(self.score_target):
            raise ValueError("A practice score target must be a positive actor ID")
        if type(self.finish_on_target) is not bool or (self.finish_on_target and self.score_target is None):
            raise ValueError("Finishing on target requires an explicit practice score target")
        if type(self.spawn_at_home) is not bool:
            raise ValueError("Practice spawn_at_home must be a boolean")
        if self.home_safe_radius is not None and (
            type(self.home_safe_radius) not in (int, float) or not 0 < self.home_safe_radius <= 1e7
        ):
            raise ValueError("A practice home safe radius must be positive and within scene bounds")
        if self.reward is not None and (
            not isinstance(self.reward, dict)
            or self.reward.keys() != {"item_id", "quantity"}
            or not all(positive_item_integer(self.reward[field]) for field in ("item_id", "quantity"))
        ):
            raise ValueError("A practice battle reward requires a positive item_id and quantity")
        if self.reward is not None:
            object.__setattr__(self, "reward", dict(self.reward))

    @property
    def deadline(self):
        """Return the end time derived by the ordinary client handler."""
        return self.start_at + PRACTICE_BATTLE_SECONDS

    def packet(self, now, *, second_side_first=False):
        """Encode the battle start and the current server time.

        Args:
            now: Current server epoch time in whole seconds.
            second_side_first: Present the second configured army as the player's side.

        Returns:
            The battle-start payload with each side's identity and home position.
        """
        first, second = reversed(self.armies) if second_side_first else self.armies
        x1, y1, z1 = first.home
        x2, y2, z2 = second.home
        return command_type(PRACTICE_BATTLE_START)(
            f1=first.id,
            f2=second.id,
            f3=self.start_at,
            f4=now,
            f5=first.name,
            f6=second.name,
            f7=x1,
            f8=y1,
            f9=z1,
            f10=x2,
            f11=y2,
            f12=z2,
        ).SerializeToString()


@dataclass(frozen=True)
class PracticeAdmission:
    """Configure two sides, a fixed pair or an active ball round."""

    scene_class: int
    role_ids: tuple[int, ...] | None = None
    battle: PracticeBattle | dict[str, object] | None = None
    guild_ids: tuple[int, int] | None = None
    use_active_round: bool = False
    match_parties: bool = False
    guild_rosters: tuple[tuple[int, ...], tuple[int, ...]] | None = None
    auction_reward: dict[str, int | bool] | None = None

    def __post_init__(self):
        """Validate the destination, invited roles and optional battle."""
        if type(self.match_parties) is not bool or (self.match_parties and not self.use_active_round):
            raise ValueError("Party signup requires active round routing")
        if type(self.use_active_round) is not bool:
            raise ValueError("Invalid active round setting")
        if self.auction_reward is not None:
            rule = self.auction_reward
            if (
                self.guild_rosters is None
                or not isinstance(rule, dict)
                or rule.keys() != {"item_id", "exclusive", "guild_duration", "world_duration"}
                or type(rule["exclusive"]) is not bool
                or not all(positive_item_integer(rule[k]) for k in ("item_id", "guild_duration", "world_duration"))
                or rule["guild_duration"] <= local_auction_bid.GUILD_LEAGUE_OPENING_SECONDS
            ):
                raise ValueError("Invalid guild auction reward")
        if self.guild_rosters is not None:
            sides = self.guild_rosters
            if (
                self.role_ids is not None
                or self.guild_ids is None
                or self.battle is None
                or not isinstance(sides, (list, tuple))
                or len(sides) != 2
                or any(
                    not isinstance(side, (list, tuple))
                    or not global_guild_signup.MIN_MEMBERS <= len(side) <= global_guild_signup.MAX_MEMBERS
                    for side in sides
                )
            ):
                raise ValueError("Guild League requires two rosters of 18 to 24 participants")
            sides = tuple(tuple(side) for side in sides)
            object.__setattr__(self, "guild_rosters", sides)
            object.__setattr__(self, "role_ids", sides[0] + sides[1])
        if self.use_active_round:
            if (
                self.scene_class != CUJU_SCENE
                or not positive_item_integer(self.scene_class)
                or self.role_ids is not None
                or self.guild_ids is not None
                or self.battle is not None
            ):
                raise ValueError("Active rounds require a dedicated Cuju route without fixed participants")
            return
        if (
            not positive_item_integer(self.scene_class)
            or not isinstance(self.role_ids, (list, tuple))
            or (self.guild_rosters is None and len(self.role_ids) != 2)
            or not all(map(positive_item_integer, self.role_ids))
            or len(set(self.role_ids)) != len(self.role_ids)
        ):
            raise ValueError("Practice admission requires a destination and distinct role IDs")
        object.__setattr__(self, "role_ids", tuple(self.role_ids))
        if self.guild_ids is not None:
            if (
                self.scene_class != GUILD_LEAGUE_SCENE
                or not isinstance(self.guild_ids, (list, tuple))
                or len(self.guild_ids) != 2
                or not all(map(positive_item_integer, self.guild_ids))
                or self.guild_ids[0] == self.guild_ids[1]
            ):
                raise ValueError("Guild League admission requires two distinct guild IDs")
            object.__setattr__(self, "guild_ids", tuple(self.guild_ids))
        if self.battle is not None and not isinstance(self.battle, PracticeBattle):
            object.__setattr__(self, "battle", PracticeBattle(**self.battle))
        if self.auction_reward and (self.battle.reward or self.battle.score_target is None):
            raise ValueError("Guild auction requires a score target and replaces the individual reward")
        if self.guild_rosters and self.battle.reward and not self.battle.finish_on_target:
            raise ValueError("A single roster reward requires a decisive objective")

    @property
    def sides(self):
        """Return both assignments in scoreboard order."""
        return self.guild_rosters or ((self.role_ids[0],), (self.role_ids[1],))

    def side_index(self, role_id):
        """Return the configured side of a roster member."""
        if role_id not in self.role_ids:
            raise ValueError("Unassigned role has no battle side")
        return int(role_id in self.sides[1])

    def second_side_first(self, role_id):
        """Select the side order for a recipient in Guild League.

        The client in class 147 treats the first side as its own. The
        authored match still stores sides and awards in configured order.

        Args:
            role_id: Invited role receiving the battle snapshot.

        Returns:
            Whether the second configured side goes first on the wire.
        """
        return self.scene_class == GUILD_LEAGUE_SCENE and self.side_index(role_id) == 1

    def battle_entry_key(self, scene):
        """Encode the timed match and ordered sides stored for a reconnect.

        Args:
            scene: Arena bound to this timed battle.

        Returns:
            The persistent match identity for the authorized scene entry.
        """
        return json.dumps(
            (
                scene.instance,
                self.battle.start_at,
                self.guild_rosters or self.role_ids,
                self.guild_ids,
                tuple(army.id for army in self.battle.armies),
            )
        )

    def restore_entry_roles(self, database, arena):
        """Resolve legacy spectator status once for the configured match.

        Old entries lack the reason for admission. Use the existing roster
        and guild check at migration, then keep the decision until departure.

        Args:
            database: Server startup transaction.
            arena: Configured arena for this match.
        """
        entries = battle_store.pending_entries(database, arena.class_id, self.battle_entry_key(arena))
        for (role_id,) in entries:
            observer = role_id not in self.role_ids or not self.has_assigned_guild(database, role_id)
            battle_store.mark_observer(database, role_id, observer)

    def has_assigned_guild(self, database, role_id):
        """Check accepted membership for a role in the configured roster."""
        if self.guild_ids is None:
            return True
        membership = local_guild.membership(database, role_id)
        return membership is not None and membership["id"] == self.guild_ids[self.side_index(role_id)]

    def accepts_army(self, guild, members):
        """Check a complete readiness vote against its guild's assigned side."""
        if self.guild_rosters is None:
            return True
        return guild in self.guild_ids and set(members) == set(self.guild_rosters[self.guild_ids.index(guild)])

    def rosters_ready(self, database, lobby, arena, role_id):
        """Require both assigned armies in the same lounge before the first participant enters.

        Args:
            database: Connection holding the scene transition transaction.
            lobby: Preparation room shared by both armies.
            arena: Target instance for this timed match.
            role_id: Participant requesting entry from the preparation room.

        Returns:
            Whether the match has begun admitting participants or both armies are ready.
        """
        if self.guild_rosters is None:
            return True
        if battle_store.started(database, arena.class_id, self.battle_entry_key(arena)):
            return battle_store.in_lobby(database, role_id, lobby)
        for members, guild in zip(self.guild_rosters, self.guild_ids, strict=True):
            count = guild_store.in_lobby(database, guild, members, lobby)
            if count != len(members):
                return False
        return True

    def allows_new_entry(self, database, role_id, scene, now, *, seasons=()):
        """Check an invited role against the match state in the write transaction.

        Args:
            database: Connection holding the scene transition transaction.
            role_id: Character requesting a new participant entry.
            scene: Destination match instance.
            now: World clock time in Unix seconds.
            seasons: Optional world season calendar for timed Guild League matches.

        Returns:
            Whether the requested new participant entry is allowed.
        """
        if self.use_active_round:
            return (
                scene.ball_round_id is not None
                and scene.instance == scene.ball_round_id
                and local_round.active_ball_round(database, role_id, now) == scene.ball_round_id
            )
        if role_id not in self.role_ids:
            return False
        if scene.class_id == CUJU_SCENE and scene.ball_round_id is not None:
            try:
                row = local_round.owned_round(database, role_id, scene.ball_round_id)
                return (
                    row["ball_version"] is not None
                    and {row["first_id"], row["second_id"]} == set(self.role_ids)
                    and local_round.active(database, row, now)
                )
            except RuleError:
                return False
        if not self.has_assigned_guild(database, role_id):
            return False
        battle = self.battle
        if battle is None:
            return True
        if now >= battle.deadline:
            return False
        if scene.class_id == GUILD_LEAGUE_SCENE and seasons:
            current = local_round.active_season(seasons, now)
            if current is None or current != local_round.active_season(seasons, battle.start_at):
                return False
        return (
            not battle.finish_on_target
            or battle_store.winner(database, (scene.class_id, scene.instance, battle.start_at)) is None
        )


@dataclass(frozen=True)
class PositionSaveResult:
    missions: tuple[int, ...]
    maze_event: int | None = None
    turn_ins: tuple[tuple[MissionProfile, tuple], ...] = ()


@dataclass(frozen=True)
class MissionPortal:
    """Define the entrance and destination of one same-scene mission transfer."""

    portal_id: int
    mission_id: int
    entrance: MissionArea
    destination: tuple[float, float, float]
    requires_clear: bool = False
    active_defeats: int | None = None

    @property
    def uses_copy_progress(self):
        """Return whether the door depends on the roster and shared fight."""
        return self.requires_clear or self.active_defeats is not None

    def opens_at(self, progress):
        """Check the committed fight status and exact number of defeated targets."""
        if self.requires_clear:
            return progress["status"] == "cleared"
        return progress["status"] == "active" and progress["cleared"] == self.active_defeats

    @classmethod
    def parse(cls, profile):
        """Validate a scene profile's portal IDs, entrance, and destination.

        Args:
            profile: Portal IDs and positions, with an optional shared fight requirement.

        Returns:
            A portal with a normalized entrance and a destination outside it.

        Raises:
            ValueError: The route is invalid or could be repeated at its destination.
        """
        if (
            not isinstance(profile, dict)
            or profile.keys() - {"requires_clear", "active_defeats"}
            != {"portal_id", "mission_id", "source", "radius", "destination"}
            or not positive_item_integer(profile["portal_id"])
            or not positive_item_integer(profile["mission_id"])
            or profile["mission_id"] > MAX_MISSION_ID
            or type(profile.get("requires_clear", False)) is not bool
            or (
                "active_defeats" in profile
                and (
                    profile.get("requires_clear")
                    or type(profile["active_defeats"]) is not int
                    or profile["active_defeats"] < 0
                )
            )
            or not valid_position(profile["destination"])
        ):
            raise ValueError("Invalid mission portal profile")
        entrance = parse_area(profile["source"], profile["radius"])
        destination = tuple(profile["destination"])
        if entrance.contains(destination):
            raise ValueError("Mission portal destination must be outside its entrance")
        return cls(
            profile["portal_id"],
            profile["mission_id"],
            entrance,
            destination,
            requires_clear=profile.get("requires_clear", False),
            active_defeats=profile.get("active_defeats"),
        )


@dataclass(frozen=True)
class Scene:
    class_id: int
    spawn: tuple[float, float, float]
    instance: int = 1
    extra_lines: int = field(default=0, kw_only=True)
    line_limit: int | None = field(default=None, kw_only=True)
    player_data_ids: dict[str, int] = field(default_factory=dict)
    move_speed: float | None = None
    ground: PoleGrid | None = None
    ground_mesh: GroundMesh | None = field(default=None, kw_only=True)
    require_ground_contact: bool = False
    exit_to: int | None = None
    arrival_only: bool = field(default=False, kw_only=True)
    npcs: tuple[SceneNpc, ...] = ()
    environment_id: int | None = None
    mount_min_level: int | None = None
    duel: global_duels.DuelTiming | dict[str, int] | None = None
    practice_recovery: bool = False
    practice_flight: PracticeFlight | dict[str, int] | None = None
    practice_pet: PracticePet | dict[str, int | str] | None = None
    practice_admission: PracticeAdmission | dict[str, object] | None = None
    practice_maze: bool = False
    phoenix_readiness: bool = False
    phoenix_admission_roles: tuple[int, ...] = ()
    party_instance_size: int | None = None
    party_floors: tuple[int, ...] = ()
    phoenix_min_level: int = 1
    maze_phase_checkpoint: tuple[float, float, float] | None = None
    party_ground_loot: bool = False
    random_party_loot: bool = False
    share_experience: bool = False
    copy_deadline: int | None = None
    copy_progress: bool = False
    copy_reward: dict[str, object] | None = None
    practice_jump: bool = False
    jump_landing: global_jump.LandingProfile | dict[str, object] | None = None
    wedding_scene_class: int | None = None
    wedding_booking_guest_id: int | None = None
    mission_portal: MissionPortal | dict[str, object] | list | tuple[MissionPortal, ...] | None = None
    home_function_upgrade: HomeFunctionUpgrade | dict[str, int] | None = None
    home_stats: HomeStats | dict[str, int] | None = None
    home_furniture_id: int | None = None
    home_workshop: bool = False
    home_grid_origin: tuple[float, float, float] | None = None
    ball_round_id: int | None = None
    shoot_at_opposing_goal: bool = False
    scene_activation: tuple[int, ...] = ()
    open_dynamic_level: int | None = None
    allow_pole_swim: bool = False
    max_slide_grade: float = field(default=1.0, kw_only=True)
    exit_position: tuple[float, float, float] | None = None
    solo_floor: global_solo_floor.SoloFloor | dict | None = None
    abyssal_start: bool = False
    abyssal_ticket_item: int | None = None
    abyssal_event_id: int | None = None
    heavenfall_start: bool = False
    abyssal_start_scene: int | None = None
    start_professions: tuple[int, ...] = ()
    intro_cutscene: int | None = None
    safe_point_fallback: tuple[float, float, float] | None = field(default=None, kw_only=True)
    recovery_point: tuple[float, float, float] | None = field(default=None, kw_only=True)
    ground_profile: str | None = field(init=False, default=None, repr=False)
    legacy_ground_profile: str | None = field(init=False, default=None, repr=False)

    def __post_init__(self):
        """Normalize scene profiles and validate their authored actors and rules.

        Raises:
            ValueError: A scene, actor, or configured rule has invalid data.
        """
        if (
            type(self.class_id) is not int
            or not 0 < self.class_id < 2**31
            or type(self.instance) is not int
            or not 0 <= self.instance < 2**31
        ):
            raise ValueError("Invalid scene class or instance")
        if type(self.extra_lines) is not int or not 0 <= self.extra_lines < 2**31:
            raise ValueError("Invalid extra line count")
        if self.line_limit is not None and (
            type(self.line_limit) is not int or not 0 < self.line_limit < 2**31 or not self.extra_lines
        ):
            raise ValueError("A positive line limit requires additional public lines")
        if (
            type(self.arrival_only) is not bool
            or self.arrival_only
            and (
                self.exit_to is None
                or self.exit_to == self.class_id
                or not self.require_ground_contact
                or self.extra_lines
                or self.start_professions
                or self.solo_floor is not None
                or self.abyssal_start
                or self.heavenfall_start
                or self.copy_progress
                or self.copy_deadline is not None
                or self.copy_reward is not None
                or self.practice_admission is not None
                or self.practice_recovery
                or self.practice_flight is not None
                or self.phoenix_readiness
            )
        ):
            raise ValueError("A private arrival scene requires checked ground, an exit and no other admission")
        if self.extra_lines and not self.supports_public_lines:
            raise ValueError("Additional lines require an open scene")
        if not isinstance(self.scene_activation, (list, tuple)) or any(
            type(value) is not int or not 0 <= value < 2**31 for value in self.scene_activation
        ):
            raise ValueError("Invalid scene activation values")
        if self.open_dynamic_level is not None and (
            type(self.open_dynamic_level) is not int or not -1 <= self.open_dynamic_level < 2**31
        ):
            raise ValueError("Invalid open dynamic level")
        object.__setattr__(self, "scene_activation", tuple(self.scene_activation))
        if (
            not isinstance(self.start_professions, (list, tuple))
            or not all(type(i) is int and 0 <= i < 2**31 for i in self.start_professions)
            or len(set(self.start_professions)) != len(self.start_professions)
        ):
            raise ValueError("Invalid starting professions")
        object.__setattr__(self, "start_professions", tuple(self.start_professions))
        if self.intro_cutscene is not None and not positive_item_integer(self.intro_cutscene):
            raise ValueError("Invalid introduction cutscene")
        if not valid_position(self.spawn):
            raise ValueError("Invalid scene spawn")
        if self.ball_round_id is not None and (
            type(self.ball_round_id) is not int or not 0 < self.ball_round_id < 2**63
        ):
            raise ValueError("A Cuju scene requires a positive authored round ID")
        if type(self.shoot_at_opposing_goal) is not bool or (
            self.shoot_at_opposing_goal and self.class_id != CUJU_SCENE
        ):
            raise ValueError("Assisted shots require an authored Cuju match")
        if self.wedding_scene_class is not None and (
            not positive_item_integer(self.wedding_scene_class) or self.wedding_scene_class == self.class_id
        ):
            raise ValueError("Wedding admission requires a different destination scene")
        if self.wedding_booking_guest_id is not None and (
            self.wedding_scene_class is None or not positive_item_integer(self.wedding_booking_guest_id)
        ):
            raise ValueError("Free wedding booking requires a wedding route and a configured guest role")
        if len({npc.server_id for npc in self.npcs}) != len(self.npcs):
            raise ValueError("Duplicate NPC ID in scene profile")
        if type(self.share_experience) is not bool:
            raise ValueError("Invalid shared experience flag")
        if type(self.party_ground_loot) is not bool:
            raise ValueError("Party ground loot must be explicitly enabled")
        if type(self.random_party_loot) is not bool or (self.random_party_loot and not self.party_ground_loot):
            raise ValueError("A party draw requires shared ground loot")
        if type(self.phoenix_readiness) is not bool or (
            self.phoenix_readiness and self.class_id != global_phoenix.SOURCE
        ):
            raise ValueError("Phoenix readiness requires explicit opt-in on scene 6")
        if not positive_item_integer(self.phoenix_min_level) or (
            self.phoenix_min_level != 1 and not self.phoenix_readiness
        ):
            raise ValueError("A Phoenix level requirement needs readiness and a positive level")
        if not isinstance(self.phoenix_admission_roles, (list, tuple)) or (
            self.phoenix_admission_roles
            and (
                not self.phoenix_readiness
                or not global_phoenix.MIN_MEMBERS <= len(self.phoenix_admission_roles) <= global_party.TEAM_SIZE
                or not all(positive_item_integer(role) for role in self.phoenix_admission_roles)
                or len(set(self.phoenix_admission_roles)) != len(self.phoenix_admission_roles)
            )
        ):
            raise ValueError("Phoenix admission requires readiness and three to six distinct role IDs")
        if (
            not isinstance(self.party_floors, (list, tuple))
            or self.party_floors
            and (
                not (self.phoenix_admission_roles or self.party_instance_size)
                or not all(positive_item_integer(item) for item in self.party_floors)
                or len(set(self.party_floors)) != len(self.party_floors)
                or {self.class_id, global_phoenix.DESTINATION}.intersection(self.party_floors)
            )
        ):
            raise ValueError("Group floors must be distinct additional scene IDs on an admission profile")
        object.__setattr__(self, "party_floors", tuple(self.party_floors))
        if self.party_instance_size is not None and (
            not self.phoenix_readiness
            or type(self.party_instance_size) is not int
            or not global_phoenix.MIN_MEMBERS <= self.party_instance_size <= global_party.TEAM_SIZE
            or (self.phoenix_admission_roles and self.party_instance_size > len(self.phoenix_admission_roles))
        ):
            raise ValueError("Party instance size must fit the configured admission roster")
        object.__setattr__(self, "phoenix_admission_roles", tuple(self.phoenix_admission_roles))
        if type(self.practice_maze) is not bool:
            raise ValueError("Practice maze entry must be explicitly enabled")
        if self.maze_phase_checkpoint is not None:
            if self.class_id != MAZE_SCENE_CLASS or not valid_position(self.maze_phase_checkpoint):
                raise ValueError("Maze phase checkpoint requires a valid maze-scene position")
            object.__setattr__(self, "maze_phase_checkpoint", tuple(self.maze_phase_checkpoint))
        if self.practice_pet is not None and not isinstance(self.practice_pet, PracticePet):
            object.__setattr__(self, "practice_pet", PracticePet(**self.practice_pet))
        if self.practice_admission is not None and not isinstance(self.practice_admission, PracticeAdmission):
            object.__setattr__(self, "practice_admission", PracticeAdmission(**self.practice_admission))
        if (
            self.practice_pet is not None
            and self.practice_pet.tame_target_id is not None
            and all(npc.server_id != self.practice_pet.tame_target_id for npc in self.npcs)
        ):
            raise ValueError("Practice pet tame target is missing from the scene")
        if not isinstance(self.player_data_ids, dict) or not all(
            type(value) is int and 0 <= value < 2**31 for value in self.player_data_ids.values()
        ):
            raise ValueError("Invalid player data IDs")
        if self.move_speed is not None and (
            type(self.move_speed) not in (float, int) or not 0 < self.move_speed <= 1e5
        ):
            raise ValueError("Invalid movement speed")
        if type(self.require_ground_contact) is not bool:
            raise ValueError("Invalid ground contact setting")
        if type(self.max_slide_grade) not in (int, float) or not 0 <= self.max_slide_grade <= 1:
            raise ValueError("Invalid maximum wall slide grade")
        if type(self.allow_pole_swim) is not bool or (self.allow_pole_swim and not self.require_ground_contact):
            raise ValueError("POLE swimming requires ground contact validation")
        if type(self.practice_jump) is not bool or (
            self.practice_jump
            and (
                not self.require_ground_contact
                or self.instance != 1
                or self.exit_to is not None
                or self.environment_id is not None
            )
        ):
            raise ValueError("Practice jump requires a standalone ground-checked scene")
        if type(self.practice_recovery) is not bool or (
            self.practice_recovery
            and (self.instance != 1 or self.exit_to is not None or self.environment_id is not None)
        ):
            raise ValueError("Practice recovery requires a standalone scene")
        if self.practice_flight is not None:
            if (
                not self.require_ground_contact
                or self.instance != 1
                or self.exit_to is not None
                or self.environment_id is not None
                or self.mount_min_level is not None
                or self.practice_recovery
                or self.jump_landing is not None
            ):
                raise ValueError("Practice flight requires a standalone ground-checked scene")
            if not isinstance(self.practice_flight, PracticeFlight):
                object.__setattr__(self, "practice_flight", PracticeFlight.parse(self.practice_flight))
        if self.mount_min_level is not None and not positive_item_integer(self.mount_min_level):
            raise ValueError("Invalid mount level requirement")
        if self.duel is not None and not isinstance(self.duel, global_duels.DuelTiming):
            object.__setattr__(self, "duel", global_duels.DuelTiming.parse(self.duel))
        if self.exit_to is not None and (
            type(self.exit_to) is not int or not 0 < self.exit_to < 2**31 or self.exit_to == self.class_id
        ):
            raise ValueError("Invalid scene exit destination")
        if self.exit_position is not None:
            if self.exit_to is None or not valid_position(self.exit_position):
                raise ValueError("A scene exit position requires valid XYZ coordinates and an exit destination")
            object.__setattr__(self, "exit_position", tuple(self.exit_position))
        if self.copy_deadline is not None and (not positive_item_integer(self.copy_deadline) or self.exit_to is None):
            raise ValueError("A copy deadline requires a positive epoch second and an exit destination")
        if type(self.abyssal_start) is not bool or (
            self.abyssal_start
            and (
                not 3501 <= self.class_id <= 3506
                or self.exit_to == self.class_id
                or self.copy_deadline is None
                or self.copy_progress
                or self.random_party_loot
                or self.solo_floor is not None
            )
        ):
            raise ValueError("An Abyssal start requires a private timed room with a return route")
        if self.abyssal_ticket_item is not None and (
            not self.abyssal_start or not positive_item_integer(self.abyssal_ticket_item)
        ):
            raise ValueError("An Abyssal ticket requires an Abyssal start and a positive item ID")
        if self.abyssal_event_id is not None and (
            self.abyssal_ticket_item is None or not positive_item_integer(self.abyssal_event_id)
        ):
            raise ValueError("An Abyssal event requires a ticketed start and a positive event ID")
        if self.abyssal_start_scene is not None and (
            type(self.abyssal_start_scene) is not int or not 3501 <= self.abyssal_start_scene <= 3506
        ):
            raise ValueError("An Abyssal start scene must be a class from 3501 to 3506")
        if type(self.heavenfall_start) is not bool or (
            self.heavenfall_start
            and (
                self.class_id != global_heavenfall.SCENE
                or self.exit_to != 6
                or not self.require_ground_contact
                or self.ground is None
                or self.ground.resolve_entry(self.spawn) != tuple(self.spawn)
                or self.solo_floor is not None
                or self.copy_progress
                or self.random_party_loot
            )
        ):
            raise ValueError("A Heavenfall start requires a private ground layer and a return route to class 6")
        if self.solo_floor is not None:
            floor = self.solo_floor
            if not isinstance(floor, global_solo_floor.SoloFloor):
                floor = global_solo_floor.SoloFloor.parse(floor)
            if (
                self.exit_to is None
                or self.copy_progress
                or self.random_party_loot
                or ((floor.doors or floor.season_id is not None) and self.copy_deadline is None)
                or (floor.season_start is not None and floor.season_start >= self.copy_deadline)
                or any(
                    not valid_position(d.position)
                    or (self.ground and not self.ground.on_surface(d.position))
                    or any(d.object_id == npc.server_id for npc in self.npcs)
                    for d in floor.doors
                )
            ):
                raise ValueError("Invalid solo floor exit, deadline or door placement")
            object.__setattr__(self, "solo_floor", floor)
        if type(self.copy_progress) is not bool or (self.copy_progress and self.copy_deadline is None):
            raise ValueError("Copy progress requires a configured copy deadline")
        if self.copy_reward is not None:
            reward = self.copy_reward
            if (
                not self.copy_progress
                or not isinstance(reward, dict)
                or reward.keys() - {"grant_on_clear"} != {"role_ids", "item_id", "quantity"}
                or type(reward.get("grant_on_clear", False)) is not bool
                or not positive_item_integer(reward["item_id"])
                or not positive_item_integer(reward["quantity"])
            ):
                raise ValueError("A copy reward requires a timed objective, recipients and a positive item grant")
            recipients = reward["role_ids"]
            if recipients != "participants":
                if (
                    not isinstance(recipients, (list, tuple))
                    or not 2 <= len(recipients) <= global_party.TEAM_SIZE
                    or not all(positive_item_integer(role_id) for role_id in recipients)
                    or len(set(recipients)) != len(recipients)
                ):
                    raise ValueError("A named copy reward requires two to six distinct roles")
                recipients = tuple(recipients)
            object.__setattr__(self, "copy_reward", {**reward, "role_ids": recipients})
        if self.environment_id is not None and (
            type(self.environment_id) is not int or not (self.environment_id == -1 or 0 < self.environment_id < 2**31)
        ):
            raise ValueError("Invalid scene environment ID")
        if self.require_ground_contact:
            if self.ground is None or not self.ground.on_surface(self.spawn):
                raise ValueError("Ground-contact scene requires a spawn on a base surface")
            digest = sha256(self.ground.payload)
            digest.update(struct.pack("<ii", self.class_id, self.instance))
            legacy = digest.copy()
            legacy.update(struct.pack("<3d", *self.spawn))
            object.__setattr__(self, "legacy_ground_profile", legacy.hexdigest())
            object.__setattr__(self, "ground_profile", digest.hexdigest())
            if (
                not self.accepts_entry_position(self.spawn, self.ground_profile)
                and self.correct_saved_entry(self.spawn, self.ground_profile) is None
            ):
                raise ValueError("Ground-contact scene requires a restorable spawn")
        elif self.ground is not None and not self.ground.allows_walk(self.spawn):
            raise ValueError("Scene spawn is outside the ground or below it")
        if (landing := self.jump_landing) is not None:
            if not self.practice_jump:
                raise ValueError("Jump landing requires practice jump")
            if not isinstance(landing, global_jump.LandingProfile):
                object.__setattr__(self, "jump_landing", global_jump.LandingProfile.parse(landing, self.ground))
        if self.mission_portal is not None:
            portals = tuple(
                entry if isinstance(entry, MissionPortal) else MissionPortal.parse(entry)
                for entry in self.mission_portals
            )
            if not portals or len({portal.portal_id for portal in portals}) != len(portals):
                raise ValueError("A scene requires distinct mission portal IDs")
            if not self.copy_progress and any(portal.uses_copy_progress for portal in portals):
                raise ValueError("A shared portal requires copy progress")
            if self.ground is None or not all(
                self.ground.on_surface(point)
                for portal in portals
                for point in (portal.entrance.position, portal.destination)
            ):
                raise ValueError("Mission portal requires ground surfaces at both ends")
            object.__setattr__(self, "mission_portal", portals[0] if len(portals) == 1 else portals)
        if self.home_function_upgrade is not None and not isinstance(self.home_function_upgrade, HomeFunctionUpgrade):
            object.__setattr__(self, "home_function_upgrade", HomeFunctionUpgrade.parse(self.home_function_upgrade))
        if self.home_furniture_id is not None and (
            type(self.home_furniture_id) is not int or not 0 < self.home_furniture_id < 2**31
        ):
            raise ValueError("Home decoration requires a positive furniture ID")
        if self.home_stats is not None and not isinstance(self.home_stats, HomeStats):
            object.__setattr__(self, "home_stats", HomeStats.parse(self.home_stats))
        if type(self.home_workshop) is not bool or (self.home_workshop and self.home_stats is None):
            raise ValueError("Home Workshop requires an explicit opt-in and home resource values")
        if self.safe_point_fallback is not None:
            if not self.require_ground_contact or not valid_position(self.safe_point_fallback):
                raise ValueError("Invalid safe_point_fallback or missing ground checks")
            object.__setattr__(self, "safe_point_fallback", tuple(self.safe_point_fallback))
        if self.home_grid_origin is not None:
            if not valid_position(self.home_grid_origin):
                raise ValueError("Invalid home grid origin")
            object.__setattr__(self, "home_grid_origin", tuple(self.home_grid_origin))

    @property
    def home_layout_origin(self):
        """Return the configured furniture origin or the scene spawn for legacy profiles."""
        return self.spawn if self.home_grid_origin is None else self.home_grid_origin

    @property
    def mission_portals(self):
        """Return all configured routes, including legacy single-door profiles."""
        if self.mission_portal is None:
            return ()
        if isinstance(self.mission_portal, (list, tuple)):
            return self.mission_portal
        return (self.mission_portal,)

    @property
    def requires_solo_admission(self):
        """Identify first floors entered through a dedicated challenge."""
        return (
            self.heavenfall_start or self.abyssal_start or (self.solo_floor is not None and self.solo_floor.layer == 1)
        )

    @property
    def supports_public_lines(self):
        """Identify ordinary map profiles without an instance admission or outcome."""
        return not self.phoenix_readiness and self.supports_public_recovery

    @property
    def supports_public_recovery(self):
        """Identify public maps permitting the ordinary recovery skill."""
        return self.supports_public_return and not self.mission_portal

    @property
    def supports_public_return(self):
        """Identify ordinary public maps allowing a previously admitted role to return."""
        return not (
            self.exit_to is not None
            or self.copy_deadline is not None
            or self.copy_progress
            or self.copy_reward
            or self.solo_floor is not None
            or self.abyssal_start
            or self.heavenfall_start
            or self.ball_round_id is not None
            or self.practice_maze
            or self.practice_admission is not None
            or self.wedding_scene_class is not None
        )

    def accepts_saved_position(self, position, ground_profile):
        if self.require_ground_contact:
            if ground_profile != self.ground_profile:
                return False
            supported = self.ground.on_ground_or_water if self.allow_pole_swim else self.ground.on_surface
            return supported(position) or (
                self.ground_mesh is not None and self.ground_mesh.supports(self.ground, position, position)
            )
        return self.ground is None or self.ground.allows_walk(position)

    def accepts_entry_position(self, position, ground_profile):
        """Check the saved position and its decoded float32 scene assignment.

        Args:
            position: Authoritative world coordinates.
            ground_profile: Identifier of the terrain used to validate the position.

        Returns:
            Whether the persisted position and the client's assigned position are restorable.
        """
        if not valid_position(position) or not self.accepts_saved_position(position, ground_profile):
            return False
        entry = tuple(wire_height(value) for value in position)
        return (
            self.accepts_saved_position(entry, ground_profile)
            and self.accepts_move(position, entry)
            and self.accepts_move(entry, position)
        )

    def correct_saved_entry(self, position, ground_profile):
        """Repair an unrepresentable saved position with the closest checked correction.

        Args:
            position: Previously saved world coordinates.
            ground_profile: Terrain identity recorded with the saved position.

        Returns:
            A checked centimetre in the same cell or an accessible neighboring cell, or None.
        """
        if not self.require_ground_contact or not valid_position(position):
            return None
        if ground_profile is None:
            if not self.accepts_legacy_saved_position(position):
                return None
            position = self.ground.resolve_entry(position)
            ground_profile = self.ground_profile
        elif ground_profile == self.legacy_ground_profile:
            ground_profile = self.ground_profile
        if not self.accepts_saved_position(position, ground_profile):
            return None
        corrected = tuple(wire_height(value / 100) for value in self.ground_correction(position))
        if (
            self.accepts_entry_position(corrected, ground_profile)
            and self.accepts_move(position, corrected)
            and self.accepts_move(corrected, position)
        ):
            return corrected
        return None

    def accepts_turn_in_from(self, scene_class):
        """Check that the interaction has a return route and needs no challenge admission.

        Args:
            scene_class: Origin of the mission interaction.

        Returns:
            Whether the character can enter this scene on turn-in.
        """
        return self.exit_to == scene_class and not self.requires_solo_admission

    def validate_exit(self, destination):
        """Check the authored exit position against the destination scene.

        Args:
            destination: Registered scene specified by the exit route.

        Raises:
            ValueError: The exit position is invalid for the destination.
        """
        if self.exit_position is not None and (
            destination is None
            or destination.class_id != self.exit_to
            or not destination.accepts_saved_position(self.exit_position, destination.ground_profile)
        ):
            raise ValueError("Scene exit position must be valid in its destination")

    def accepts_legacy_saved_position(self, position):
        if not self.require_ground_contact:
            return False
        try:
            x, _, z = self.ground.resolve_entry(position)
        except ValueError:
            return False
        return len(self.ground.surfaces_at(x, z)) == 1

    def accepts_legacy_entry_position(self, position):
        """Check the projected path between legacy saved and decoded coordinates.

        Args:
            position: Legacy coordinates without a verified terrain identity.

        Returns:
            Whether both coordinates select one connected, unconditional surface.
        """
        if not self.accepts_legacy_saved_position(position):
            return False
        entry = tuple(wire_height(value) for value in position)
        if not self.accepts_legacy_saved_position(entry):
            return False
        original = self.ground.resolve_entry(position)
        assigned = self.ground.resolve_entry(entry)
        return self.accepts_move(original, assigned) and self.accepts_move(assigned, original)

    def ground_correction(self, position):
        """Prefer a correction in the original cell when rounding to centimetres.

        The client decodes integer centimetres into float32 coordinates.
        Even a millimetre of rounding can place it on another terrain layer.

        Args:
            position: Last accepted world coordinates.

        Returns:
            Integer centimetres in the original cell if representable and
            walkable. Otherwise, a reachable neighbouring centimetre if one
            exists, or the ordinary nearest-centimetre correction.
        """
        x, y, z = rounded = tuple(round(value * 100) for value in position)
        cell = self.ground.cell_at(position[0], position[2])
        if cell is None:
            return rounded
        other_x, other_y, other_z = (
            value + (1 if coordinate * 100 > value else -1) for coordinate, value in zip(position, rounded)
        )
        neighbour = None
        for cy in (y, other_y):
            for cx, cz in ((x, z), (other_x, z), (x, other_z), (other_x, other_z)):
                point = (wire_height(cx / 100), wire_height(cy / 100), wire_height(cz / 100))
                if self.ground.cell_at(point[0], point[2]) == cell:
                    if self.accepts_move(position, point):
                        return cx, cy, cz
                elif (
                    neighbour is None
                    and self.accepts_move(position, point)
                    and self.accepts_move(point, position)
                    and self.accepts_saved_position(point, self.ground_profile)
                ):
                    neighbour = cx, cy, cz
        return neighbour or rounded

    def wall_slide(self, start, end):
        """Project a blocked diagonal step onto a single walkable axis.

        Keep the requested component without rescaling it. Only a unique
        supporting floor may determine the new height. Compare the grade on the
        original centimetre heights to preserve the exact boundary. A route
        counts only if it also permits retreat and a safe client correction.

        Args:
            start: Last confirmed position on this scene.
            end: Rejected target of an ordinary ground move.

        Returns:
            A reversible step with a restorable client correction, or None
            if both directions work, neither works or the move exceeds one cell.
        """
        x, y, z = start
        tx, ty, tz = end
        if not self.require_ground_contact or tx == x or tz == z or math.dist(start, end) > self.ground.step:
            return None
        candidates = []
        for px, pz in ((tx, z), (x, tz)):
            horizontal = (px, y, pz)
            if not self.accepts_move(start, horizontal) or not self.accepts_move(start, (px, ty, pz)):
                continue
            if self.ground.mesh_height_limit(start, horizontal) is None:
                continue
            origin = self.ground.base_surface(x, z)
            floor = self.ground.base_surface(px, pz)
            rise = abs(round(floor * 100) - round(origin * 100)) / 100
            if rise > self.max_slide_grade * math.hypot(px - x, pz - z):
                continue
            if abs(y - origin) > self.ground.step or abs(y - floor) > self.ground.step:
                continue
            point = (px, wire_height(floor), pz)
            if not self.accepts_move(start, point) or not self.accepts_move(point, start):
                continue
            if not self.accepts_saved_position(point, self.ground_profile):
                continue
            restored = tuple(wire_height(value / 100) for value in self.ground_correction(point))
            if (
                not self.accepts_move(point, restored)
                or not self.accepts_move(restored, point)
                or not self.accepts_saved_position(restored, self.ground_profile)
            ):
                continue
            candidates.append(point)
        return candidates[0] if len(candidates) == 1 else None

    def accepts_move(self, start, end):
        """Validate a walking segment with the scene's configured terrain.

        Even when the base grid confirms ground contact, actual obstacles in
        the configured mesh must not intersect the walking segment.

        Args:
            start: Last confirmed position.
            end: Proposed position.
        Returns:
            Whether the scene permits the movement.
        """
        if self.require_ground_contact:
            if self.ground.supports_grounded_move(start, end, allow_swim=self.allow_pole_swim):
                return self.ground_mesh is None or not self.ground_mesh.crosses_obstacle(start, end)
            return self.ground_mesh is not None and self.ground_mesh.supports(self.ground, start, end)
        return self.ground is None or self.ground.allows_walk(end)

    def reaches_objective(self, point, area, *, inclusive=True):
        """Check objective contact without credit across a gap in checked terrain.

        A mesh can support a path longer than the maximum single mesh step.
        Validate each part without relaxing the limit on player movement.

        Args:
            point: Accepted character coordinates.
            area: Position objective and its radius.
            inclusive: Whether the radius boundary counts as a reached objective.

        Returns:
            Whether the point lies in the area and has a supported path to its center.
        """
        if not area.contains(point, inclusive=inclusive):
            return False
        target = area.position
        if not self.require_ground_contact or self.accepts_move(point, target):
            return True
        if self.ground_mesh is None:
            return False
        delta = tuple(b - a for a, b in zip(point, target))
        span = max(map(abs, delta))
        if span <= self.ground.step:
            return False
        steps = math.floor(span / self.ground.step) + 1
        previous = point
        for index in range(1, steps):
            current = tuple(a + d * index / steps for a, d in zip(point, delta))
            if not self.accepts_move(previous, current):
                return False
            previous = current
        return self.accepts_move(previous, target)

    def allows_mount(self, role):
        return self.mount_min_level is not None and role["level"] >= self.mount_min_level and bool(role["hp"])


def validate_home(home_scene, home_min_level, scenes, bag):
    """Check that the personal home is separate from active scenes.

    Args:
        home_scene: Optional private template.
        home_min_level: Optional access threshold.
        scenes: Configured ordinary scenes by class.
        bag: Item catalog for upgrade materials.

    Raises:
        ValueError: The template, threshold or material is inconsistent.
    """
    if home_min_level is not None and (home_scene is None or not positive_item_integer(home_min_level)):
        raise ValueError("Personal home level requires a private scene and a positive level")
    if home_scene is not None and (
        not isinstance(home_scene, Scene)
        or home_scene.class_id in scenes
        or home_scene.extra_lines
        or (home_scene.exit_to is not None and home_scene.exit_to not in scenes)
        or home_scene.party_ground_loot
        or any((home_scene.practice_recovery, home_scene.practice_flight, home_scene.practice_pet, home_scene.duel))
        or home_scene.copy_deadline is not None
    ):
        raise ValueError("Personal homes require a separate scene without practice or duel rules")
    if home_scene is not None and (upgrade := home_scene.home_function_upgrade) is not None:
        if bag is None or upgrade.material_id not in bag.items:
            raise ValueError("A home function upgrade requires its material in the backpack profile")


def load_scene(path, *, grids=None):
    """Read an existing scene file with terrain relative to that file.

    Args:
        path: Local JSON profile.
        grids: Optional terrain cache scoped to one world load.

    Returns:
        Validated scene.
    """
    profile = read_json_profile(path)
    try:
        return parse_scene(profile, directory=path.parent, grids=grids)
    except (OSError, ValueError) as error:
        error.add_note(f"JSON profile: {path}")
        raise


def parse_scene(profile, *, directory=Path("."), grids=None):
    """Build a scene without consuming fields from the caller's profile.

    Args:
        profile: Decoded local scene settings.
        directory: Base directory for a relative terrain path.
        grids: Optional mapping of resolved paths to shared read-only grids.

    Returns:
        Validated scene.

    Raises:
        ValueError: Invalid profile or incompatible scene settings.
    """
    if not isinstance(profile, dict):
        raise ValueError("Expected a scene profile object")
    if "recovery_point" in profile:
        raise ValueError("Use safe_point_fallback for authored recovery coordinates")
    profile = profile.copy()
    poles = profile.pop("ground_poles", None)
    npcs = profile.pop("npcs", [])
    if poles is not None and (not isinstance(poles, str) or not poles):
        raise ValueError("Expected a path for ground_poles")
    if not isinstance(npcs, list):
        raise ValueError("Expected an NPC list")
    ground = None
    if poles is not None:
        path = (directory / poles).resolve(strict=True)
        if grids is None:
            grids = {}
        if path not in grids:
            grids[path] = PoleGrid(path.read_bytes())
        ground = grids[path]
    if (mesh := profile.pop("ground_mesh", None)) is not None:
        paths = [mesh] if isinstance(mesh, str) else mesh
        if (
            not isinstance(paths, list)
            or not paths
            or not all(isinstance(path, str) and path for path in paths)
            or not profile.get("require_ground_contact")
            or ground is None
        ):
            raise ValueError("Ground mesh requires local paths and ground contact")
        parts = [read_json_profile(directory / path) for path in paths]
        profile["ground_mesh"] = GroundMesh(parts[0], profile.get("class_id"), additional=parts[1:])
    derive_spawn = profile.pop("derive_spawn_height", False)
    if type(derive_spawn) is not bool and derive_spawn != "surface":
        raise ValueError("Invalid derive_spawn_height setting")
    if derive_spawn:
        if ground is None:
            raise ValueError("derive_spawn_height requires ground_poles")
        point = profile.get("spawn")
        if derive_spawn == "surface":
            if not valid_position(point):
                raise ValueError("Invalid surface entry")
            x, _, z = point
            heights = set(ground.surfaces_at(x, z))
            if len(heights) != 1:
                raise ValueError("Surface entry requires one base height")
            point = (x, heights.pop(), z)
        profile["spawn"] = ground.resolve_entry(point)
    try:
        scene = Scene(**profile, ground=ground, npcs=tuple(SceneNpc(**npc) for npc in npcs))
    except TypeError as error:
        raise ValueError("Invalid fields in scene profile") from error
    validate_public_line_range(scene)
    return scene


def appearance_values(role):
    return (value for (value,) in struct.iter_unpack("<I", role["appearance"]))


def visual_ids(role):
    hair, face, body = (role[part] for part in ("hair", "face", "body"))
    if (hair, face, body) == DEFAULT_VISUAL_MARKERS:
        return DEFAULT_HAIR_VISUAL, DEFAULT_FACE_VISUAL, PROFESSION_BODY_VISUAL
    return hair, face, body


def login_roles(roles, *, weapon_visuals=None):
    """Encode a successful GC_LOGIN_RET for the local home world."""
    login = command_type(LOGIN_RESULT)
    parts = [login(f1=0).SerializeToString()]
    weapon_visuals = weapon_visuals or {}
    for role in roles:
        hair, face, outfit = visual_ids(role)
        entry = login(
            f6=[role["id"]],
            f7=[role["name"]],
            f8=[role["profession"]],
            f9=[role["level"]],
            f10=[role["sex"]],
            f11=[hair],
            f12=[face],
            f13=[weapon_visuals.get(role["id"], NO_WEAPON_VISUAL)],
            f14=[outfit],
            f15=[0],
        )
        entry.f21.add(f1=list(appearance_values(role)))
        entry.f22.add()
        parts.append(entry.SerializeToString())
    parts.append(login(f38=True).SerializeToString())
    return b"".join(parts)


def scene_message(scene, role, *, seamless=False):
    """Encode a scene assignment with the profile's advertised phase.

    Global accepts instance zero in its public world. Publish activation
    and dynamic level only when the scene profile supplies them.

    Args:
        scene: Scene being assigned to the role.
        role: Saved role with the entry coordinates.
        seamless: Keep the active airbus transfer across scene boundaries.

    Returns:
        The encoded GC_ENTER_SCENE payload.
    """
    assignment = command_type(ENTER_SCENE)(
        f1=scene.class_id,
        f2=scene.instance,
        f3=1,
        f4=scene.scene_activation,
        f5=role["id"],
        f6=role["x"],
        f7=role["y"],
        f8=role["z"],
    )
    if seamless:
        assignment.f10 = 1
    if scene.open_dynamic_level is not None:
        assignment.f11 = scene.open_dynamic_level
    return assignment.SerializeToString()


def friend_info(role, *, online=None):
    """Build a role entry for Global's friendship and application lists.

    The client reads an empty reward-status entry along with the relationship.
    A character created over HTTP can lack the optional Global role attributes.

    Args:
        role: The saved character to include in a relationship update.
        online: Presence of a confirmed friend, or None for an application.

    Returns:
        Shared fields for the nested OneFriendInfo message.
    """
    fields = {"f1": role["id"], "f2": role["name"], "f18": {"f1": [0]}}
    for tag, value in (
        ("f3", role["level"]),
        ("f4", role["profession"]),
        ("f6", int(online) if online is not None else None),
        ("f12", role["sex"]),
    ):
        if value is not None:
            fields[tag] = value
    return fields


def confirmed_friend_roles(database, role_id):
    """Load stable entries for the selected role's confirmed friends.

    Args:
        database: Connection to the local game database.
        role_id: ID of the character whose friend list is visible.

    Returns:
        Friend records ordered by character ID, with optional native attributes.
    """
    return friend_store.confirmed_roles(database, role_id)


def blocked_friend_roles(database, role_id, target_id=None):
    """Load authoritative role details from the selected character's private block list.

    Args:
        database: Connection to the local game database.
        role_id: ID of the character who owns the block list.
        target_id: Optional ID of the blocked character to read.

    Returns:
        Matching blocked roles in character ID order.
    """
    return friend_store.blocked_roles(database, role_id, target_id)


def player_message(
    scene,
    role,
    *,
    weapon_visual=NO_WEAPON_VISUAL,
    title_id=None,
    membership=None,
    mount_skin=None,
    costume_visual=None,
    costume_color=None,
    airbus_ride=None,
    clear_aircraft=False,
    world_id=None,
):
    """Encode a role's initial scene object.

    An explicit team-follow sentinel lets the client apply movement updates
    to a role that is not following another player.

    Args:
        scene: Scene supplying the instance, role appearance, and move speed.
        role: Saved role attributes and coordinates.
        weapon_visual: Display identifier for the equipped weapon.
        title_id: Equipped title identifier, if any.
        membership: Current party membership, if any.
        mount_skin: Current visible mount skin, if any.
        costume_visual: Authored visual ID of the equipped body costume, if any.
        costume_color: Saved color index of the visible costume, if dyed.
        airbus_ride: Active transfer with line and stop numbers.
        clear_aircraft: Explicitly clear any previously visible aircraft.
        world_id: World of an already visible player, when requested.

    Returns:
        The encoded GC_CREATE_PLAYER payload.
    """
    hair, face, body = visual_ids(role)
    if costume_visual is not None:
        body = costume_visual
    team_id = membership["id"] if membership is not None else global_party.NO_TEAM
    player = command_type(CREATE_PLAYER)(
        f2=scene.instance,
        f3=scene.class_id,
        f4=role["id"],
        f5=role["profession"],
        f10=role["sex"],
        f11=body,
        f12=weapon_visual,
        f13=face,
        f21=NO_TRANSFORMATION,
        f22=NO_TEAM_BIND_PARENT,
        f29=hair,
        f35=team_id,
        f44=list(appearance_values(role)),
        f45=NO_TRANSFORMATION,
        f46=NO_TRANSFORMATION,
        f52=global_party.NO_ARMY,
    )
    base = player.f1
    base.f1 = role["id"]
    base.f3, base.f4, base.f5 = role["x"], role["y"], role["z"]
    base.f7 = role["name"]
    base.f11 = role["level"]
    data_id = scene.player_data_ids.get(f"{role['profession']}:{role['sex']}")
    if data_id is not None:
        base.f2 = data_id
    if scene.move_speed is not None:
        base.f10 = scene.move_speed
    if title_id is not None:
        player.f8 = title_id
    if membership is not None:
        player.f36 = membership["leader_id"] == role["id"]
        if membership["is_group"]:
            player.f52 = team_id
            player.f53 = player.f36
    if mount_skin is not None:
        if mount_skin.riding:
            player.f7 = mount_skin.auto_mount_id
        player.f58 = mount_skin.fashion_id
        player.f59 = mount_skin.color_compose
    if costume_visual is not None:
        player.f54 = costume_visual
    if costume_color is not None:
        player.f55 = costume_color
    if airbus_ride is not None:
        player.f71 = airbus_ride.line_id
        player.f72 = airbus_ride.next_index
    elif clear_aircraft:
        player.f47 = -1
    if world_id is not None:
        player.f43 = world_id
    return player.SerializeToString()


@dataclass(frozen=True, eq=False)
class ScenePlayer:
    scene: Scene
    role: dict
    weapon_visual: int
    parent_copy: Scene | None = None

    @property
    def assignment(self):
        """Return the public scene identifiers used by group messages."""
        return self.scene.class_id, self.scene.instance

    @property
    def room(self):
        """Include the owner when routing visibility in a private instance."""
        if self.scene.solo_floor is not None or self.scene.abyssal_start or self.scene.heavenfall_start:
            return (*self.assignment, self.role["id"])
        return self.assignment

    def packet(
        self, position, level, world_id, membership, mount_skin=None, *, costume_visual=None, costume_color=None
    ):
        """Encode a visible player's current position, level and appearance.

        Args:
            position: Coordinates in the current scene.
            level: Committed character level.
            world_id: World hosting the character.
            membership: Current party membership, if any.
            mount_skin: Current visible mount skin, if any.
            costume_visual: Current body costume visual ID, if authored.
            costume_color: Saved color index of the visible costume, if dyed.

        Returns:
            Encoded player creation payload.
        """
        role = self.role | dict(zip("xyz", position), level=level)
        return player_message(
            self.scene,
            role,
            weapon_visual=self.weapon_visual,
            membership=membership,
            mount_skin=mount_skin,
            costume_visual=costume_visual,
            costume_color=costume_color,
            world_id=world_id,
        )


def attribute_values(role, fields):
    return {field: role[name] for field, name in fields if role[name] is not None}


def encode_attributes(values, *, message=SYNC_ATTRIBUTES):
    """Encode the attribute projection using the client field types."""
    fields = {f"f{tag}": value for tag, value in values.items()}
    packet = command_type(message)
    if message == SELF_ROLE_VIEW:
        return packet(f1=fields).SerializeToString()
    return packet(**fields).SerializeToString()


def npc_message(npc, *, hp=None, max_hp=None, name=None, owner_id=None):
    """Encode the visible NPC state with optional runtime overrides.

    Args:
        npc: Scene NPC definition.
        hp: Current health, if known.
        max_hp: Maximum health, if known.
        name: Runtime display name.
        owner_id: Character controlling the NPC, if any.

    Returns:
        Serialized scene creation message.
    """
    packet = command_type(CREATE_NPC)()
    base = packet.f1
    base.f1, base.f2 = npc.server_id, npc.data_id
    base.f3, base.f4, base.f5 = npc.position
    base.f6, base.f11 = npc.force, npc.level
    if name is not None:
        base.f7 = name
    if hp is not None:
        base.f12, base.f15 = hp, max_hp
    if owner_id is not None:
        packet.f14 = owner_id
    return packet.SerializeToString()


def live_attributes(role, limits):
    """Return the attributes available for a role's immediate update.

    Roles without a progression profile can still earn Spirit or authored luck.

    Args:
        role: Saved role attributes read from the world database.
        limits: Configured progression level limits, if any.

    Returns:
        The wire-tag mapping, or None when no live attributes are available.
    """
    if role["hp"] is not None:
        attributes = attribute_values(role, LIVE_ATTRIBUTES)
    else:
        attributes = attribute_values(role, ((1, "id"), (SKILL_SOUL_FIELD, "skill_soul"), (55, "luck")))
    if "divinity" in role.keys() and role["divinity"] is not None:
        attributes[DIVINITY_FIELD] = role["divinity"]
    if len(attributes) == 1:
        return None
    if limits is not None:
        attributes.update({8: limits.max_auto_level, 79: limits.server_level})
    return attributes


def describe_attributes(fields, mappings, values):
    sources = dict(mappings)
    result = {}
    for tag, definition in fields.items():
        number = int(tag)
        item = definition.copy()
        if number not in sources:
            item["status"] = "unimplemented"
        else:
            item["server_property"] = sources[number]
            if values is None:
                item["status"] = "packet_omitted"
            elif number not in values:
                item["status"] = "unset"
            else:
                item.update(status="sent", value=values[number])
        result[tag] = item
    return result


def role_property_report(role, attributes, current):
    """Describe the same attribute values serialized to the current client.

    Args:
        role: The saved role that owns the report.
        attributes: The Stats response values indexed by wire tag.
        current: The HUD update values indexed by wire tag, or None.

    Returns:
        The role attributes and a per-message summary of field availability.
    """
    view = STAT_FIELDS[str(SELF_ROLE_VIEW)]
    live = STAT_FIELDS[str(SYNC_ATTRIBUTES)]
    messages = {
        str(SELF_ROLE_VIEW): {
            "name": view["name"],
            "will_send": True,
            "container_tag": 1,
            "fields": describe_attributes(
                view["fields"],
                ROLE_VIEW_ATTRIBUTES
                + ROLE_VIEW_LEVEL_ATTRIBUTES
                + ROLE_VIEW_ATTACK_ATTRIBUTES
                + ROLE_VIEW_ELEMENT_ATTACK_ATTRIBUTES
                + (
                    ROLE_VIEW_CRIT_RATE,
                    ROLE_VIEW_PHYSICAL_CRITICAL,
                    ROLE_VIEW_MAGICAL_CRITICAL,
                    (VIEW_RATING_FIELD, "combat_value"),
                ),
                attributes,
            ),
            "envelope_fields": describe_attributes(view["envelope_fields"], (), {}),
        },
        str(SYNC_ATTRIBUTES): {
            "name": live["name"],
            "will_send": current is not None,
            "fields": describe_attributes(
                live["fields"],
                LIVE_ATTRIBUTES
                + LIVE_LEVEL_ATTRIBUTES
                + ((PHYSICAL_ATTACK_FIELD, "physical_attack"), (LIVE_RATING_FIELD, "combat_value")),
                current,
            ),
        },
    }
    for message in messages.values():
        fields = (*message["fields"].values(), *message.get("envelope_fields", {}).values())
        message["status_counts"] = dict(Counter(item["status"] for item in fields))
    return {
        "character": {"id": role["id"], "name": role["name"]},
        "client_build": 17990,
        "messages": messages,
    }


@dataclass
class TeamInvitation:
    """One native offer waiting for, or shown to, the destination scene entry."""

    sign: int
    inviter_id: int
    team_id: int
    membership_id: str
    leadership_revision: int
    wait_until: float
    body: bytes
    recipient: ScenePlayer | None = None
    shown_until: float | None = None


@dataclass
class TeamJoinRequest:
    """Bind one in-memory application to the two scene entries and team leadership."""

    applicant: ScenePlayer
    leader: ScenePlayer
    team_id: int
    membership_id: str
    leadership_revision: int
    wait_until: float
    shown_until: float | None = None


@dataclass
class BackpackSort:
    """Collect slot changes and publish only final balances after a successful sort."""

    slots: dict = field(default_factory=dict)
    balances: dict = field(default_factory=dict)
    contribution: int | None = None
    pills: dict[str, int] = field(default_factory=dict)
    reputation: bytes | None = None
    pneuma: dict[int | None, bytes] = field(default_factory=dict)
    runes: bytes | None = None
    study: bytes | None = None
    temper: bytes | None = None
    manual: bytes | None = None
    kitbag_slots: dict = field(default_factory=dict)


@dataclass(frozen=True)
class PreparedLoudspeakerChat:
    """Defer bag confirmation, Horn acknowledgment and fanout after commit."""

    payload: bytes
    bag_slots: dict
    blocked_role_ids: frozenset


@dataclass(frozen=True)
class PreparedGuildHornChat:
    """Defer a committed Guild Horn charge and member-only delivery."""

    payload: bytes
    bag_slots: dict
    guild_id: int
    recipient_ids: frozenset


@dataclass(frozen=True)
class VoiceReceipt:
    """Bind a delivered voice index to the original audience and channel."""

    index: int
    author: int
    channel: int
    file_id: bytes
    expiry: float
    membership_id: str | None = None


@dataclass(frozen=True)
class PreparedWorldVoice:
    """Hold the file reference separately from the visible World message."""

    payload: bytes
    index: int
    file_id: bytes


@dataclass(frozen=True)
class PreparedItemLinkChat:
    content: str
    author: dict
    item_id: int
    item_guid: int
    sender_role_id: int
    sender: object
    style: int | None
    channel: int


@dataclass(frozen=True)
class CopyVictory:
    """Describe a committed result awaiting the return from a story copy."""

    quest: MissionProfile
    until_ms: int


@dataclass(frozen=True)
class RecoveryCast:
    """Bind the pending recovery to one role and scene."""

    role_id: int
    scene: Scene
    origin: tuple[float, float, float]
    visit: dict | None = None
    skill_id = 9009 * NORMAL_SKILL_ID_RADIX + 1


def diagnose_request(server, message, reason=None, *, accepted_transition=None, contact=None):
    """Report a request outcome without including request fields or session details.

    Args:
        server: The game listener holding the optional shared diagnostic state.
        message: Command number from the game frame.
        reason: Fixed reason if known; otherwise distinguish unknown commands
            from malformed requests based on reviewed schemas.
        accepted_transition: The state transition on successful acceptance.
        contact: Optional authoritative position and target area for a refused interaction.
    """
    diagnostics = getattr(server, "request_diagnostics", None)
    if diagnostics is None:
        return
    registry = getattr(server, "registry", None)
    if registry is None:
        descriptor = catalog.COMMANDS.get(message)
    else:
        model = registry.get(message)
        descriptor = model.DESCRIPTOR if model is not None else None
    known = descriptor is not None and descriptor.name.startswith("CG_")
    operation = {
        STUCK: "stuck",
        CREATE_ROLE: "create_role",
        MISSION_ACCEPT: "mission_accept",
        MISSION_COMMIT: "mission_commit",
        MISSION_OPERATE_NPC: "mission_dialogue",
        MISSION_STATE_REQUEST: "mission_interaction",
        OPEN_MARKET: "open_market",
        CLOSE_MARKET: "close_market",
        RESERVE_MARKET_ITEM: "reserve_market_item",
        RETURN_MARKET_ITEM: "return_market_item",
        GET_MARKET: "get_market",
        VISIT_MARKET: "visit_market",
        BUY_MARKET_ITEM: "buy_market_item",
        global_limit_shop.REQUEST: "list_limit_shop",
        global_limit_shop.BUY: "buy_limit_shop",
        global_currency_exchange.REQUEST: "exchange_coins",
    }.get(message, f"command_{message}" if known else "unknown")
    if accepted_transition is not None:
        diagnostics.report(operation, "accepted", transition=accepted_transition)
    else:
        reason = reason or ("invalid_request" if known else "unsupported_command")
        diagnostics.report(
            operation,
            "rejected",
            reason=reason,
            unsupported=message if reason == "unsupported_command" else None,
            transition="unchanged" if message == MISSION_ACCEPT else None,
            **({"proximity": (math.dist(contact[0], contact[1].position), contact[1].radius)} if contact else {}),
        )


def session_error_details(error, phase, command=None):
    """Classify a session failure without recording exception text or SQL.

    Args:
        error: Exception that ended the session.
        phase: Server operation active at the point of failure.
        command: Numeric native request ID, when dispatching a request.

    Returns:
        Stable diagnostic fields containing the exception type and SQLite category.
    """
    fields = {"reason": type(error).__name__}
    if isinstance(error, storage_errors.OperationalError):
        fields.update(phase=phase, sqlite_errorname=getattr(error, "sqlite_errorname", None))
        if command is not None:
            fields["command"] = command
    return fields


class GameHandler(BaseRequestHandler):
    def handle(self):
        """Serve the game session and refresh party presence when it closes.

        Detach the role from the scene before notifying remaining party members.
        Discard any cast still in preparation when the connection ends.
        """
        self.account = None
        self.role_id = None
        self.session_phase = "login"
        self.session_command = None
        self.unavailable_commands = set()
        self.scene_acknowledged = False
        self.restore_birth_intro_flag = False
        self.supreme_calendar_config = None
        self.supreme_calendar_active = False
        self.home_decoration_guid = None
        self.role_selection_pending = False
        self.entry_friend_list = None
        self.friend_presence_role = None
        self.scene_player = None
        self.active_practice_pet = None
        self.visible_practice_pet = None
        self.selected_mount_skin = None
        self.base_body_visual = PROFESSION_BODY_VISUAL
        self.costume_visual = None
        self.costume_color = None
        self.show_costume_visuals = False
        self.next_mount_skin_deadline = None
        self.scene_move_serial = 0
        self.client_move_serial = 1
        self.jump_attempt = None
        self.visible_scene_players = {}
        self.visible_shared_targets = {}
        self.visible_party_drops = set()
        self.visible_copy_progress = None
        self.story_deadline = None
        self.copy_result_sent = False
        self.scene_update_condition = Condition()
        self.scene_updates_closed = False
        self.scene_refresh_pending = False
        self.scene_tick_pending = False
        self.scene_replies = deque()
        self.scene_reply_bytes = 0
        self.scene_moves = {}
        self.scene_update_thread = None
        self.world_chat_author = None
        self.guild_chat_membership_announced = False
        self.mission_list_sent = False
        self.mission_function_ids = set()
        self.pickup_attempt = None
        self.achievement_level_seen = None
        self.fate_level_seen = None
        self.next_mission_deadline = None
        self.copy_victory = None
        self.next_practice_counter_buff_deadline = None
        self.bag_slots = set()
        self.entry_bag_updates = None
        self.bag_capacity = 0
        self.kitbag_slots = set()
        self.depot_slots = set()
        self.buyback_slots = set()
        self.equipment_slots = set()
        self.mail_expirations = {}
        self.entry_mail_guids = set()
        self.attack_sequence = None
        self.cuju_score_snapshot = None
        self.loudspeaker_sequence = None
        self.guild_horn_sequence = None
        self.paid_chat_sequence = None
        self.refine_sequence = None
        self.pending_cast = None
        self.practice_score_snapshot = None
        self.practice_result_player = None
        self.airbus_ride = None
        self.store_trade_sequence = None
        self.craft_sequence = None
        self.item_combine_sequence = None
        self.decompose_sequence = None
        self.reward_box_sequence = None
        self.sacred_book_compose_sequence = None
        self.constellation_upgrade_sequence = None
        self.star_shift_draft = None
        self.active_limit_shop_offers = set()
        self.limit_shop_level = None
        self.limit_shop_day = None
        self.exchange_day = None
        self.activeness_day = None
        self.daily_sign_in_day = None
        self.next_heavenfall_reset = None
        self.gift_day = None
        self.weekly_recharge_start = None
        self.copy_mount = None
        self.send_lock = Lock()
        self.voice_receipts = deque(maxlen=MAX_WORLD_CHAT_LINKS)
        self.nonce = secrets.randbelow(2**30 - 1) + 1
        self.request.settimeout(8)
        try:
            with self.request.makefile("rb") as stream:
                self.reply(SESSION, command_type(SESSION)(f1=self.nonce, f2=self.server.world_id))
                if self.login(read_frame(stream)):
                    self.request.settimeout(None)
                    with self.server.connections_lock:
                        if self.server.scene_connections_closed:
                            return
                        if self.server.scene_players:
                            self.scene_update_thread = Thread(
                                target=copy_context().run, args=(self.send_scene_updates,), daemon=True
                            )
                            self.scene_update_thread.start()
                        self.server.connections.add(self)
                    self.serve_session(stream)
        except (IndexError, ValueError, OSError, struct.error, storage_errors.Error) as error:
            record("game_session_closed", **session_error_details(error, self.session_phase, self.session_command))
        finally:
            self.star_shift_draft = None
            if self.account is not None:
                with self.account.lock:
                    self.clear_pending_cast()
                    if self.account.game_socket is self.request:
                        self.account.game_socket = None
                departing_player = self.scene_player
                with self.server.connections_lock:
                    self.server.connections.discard(self)
                self.server.cancel_partnership_divorces_for_handler(self)
                self.set_scene_player(None)
                if self.scene_update_thread is not None:
                    self.stop_scene_updates()
                    self.scene_update_thread.join()
                if self.role_id is not None:
                    self.server.clear_world_chat_links_for_handler(self)
                self.set_friend_presence(None)
                if departing_player is not None:
                    self.server.refresh_team(departing_player.role["id"])

    def reply(self, message, body, *, expected_player=None, guild_id=None, on_sent=None, voice_receipt=None):
        """Send a native response to the selected role.

        Chat requires an active scene entry. Guild deliveries also keep their
        membership condition through the outgoing queue.

        Args:
            message: Native server packet ID.
            body: A typed response or Protobuf payload bytes.
            expected_player: Scene entry that must still own the response.
            guild_id: Optional accepted guild membership required at delivery.
            on_sent: Callback invoked after a successful send.
            voice_receipt: Original recording permission to revalidate before a queued reply.
        """
        with self.send_lock:
            if expected_player is not None and self.scene_player is not expected_player:
                return
            if message == RECEIVE_WORLD_CHAT and (
                self.role_selection_pending
                or not self.scene_acknowledged
                or self.account.game_socket is not self.request
                or not self.server.session_valid(self.account, self.token)
            ):
                return
            self.write_reply(
                message,
                body,
                expected_player=expected_player,
                guild_id=guild_id,
                on_sent=on_sent,
                voice_receipt=voice_receipt,
            )

    def write_reply(
        self,
        message,
        body,
        *,
        expected_player=None,
        echo=None,
        visible_player=None,
        guild_id=None,
        expected_present_role=None,
        duel_health=None,
        on_sent=None,
        voice_receipt=None,
    ):
        """Queue a reply guarded by its optional scene and visibility requirements.

        Args:
            message: Outgoing wire opcode.
            body: A typed response or encoded payload, empty when restoring live Spar health.
            expected_player: Scene identity still required for the recipient.
            echo: Sender and scene identity for a private-chat echo.
            visible_player: Scene identity that the recipient must still see.
            guild_id: Guild membership required for the reply.
            expected_present_role: Selected role still receiving the reply.
            duel_health: Role and saved HP to revalidate before a Spar HP update.
            on_sent: Callback invoked after a successful send.
            voice_receipt: Recording permission to revalidate before the reply.
        """
        if isinstance(body, Message):
            body = catalog.response(message, body)
        if self.scene_update_thread is None:
            self.write_wire_frame(message, body)
            if on_sent is not None:
                on_sent()
            return
        size = HEADER.size + len(body)
        if duel_health is not None and duel_health.before is None:
            size += command_type(BROADCAST_ATTRIBUTES)(f1=duel_health.role_id, f38=MAX_STAT).ByteSize()
        with self.scene_update_condition:
            if self.scene_updates_closed:
                return
            if (
                len(self.scene_replies) >= MAX_PENDING_SCENE_REPLIES
                or self.scene_reply_bytes + size > MAX_PENDING_SCENE_REPLY_BYTES
            ):
                self.stop_scene_updates()
                return
            self.scene_replies.append(
                (
                    message,
                    body,
                    size,
                    expected_player,
                    echo,
                    visible_player,
                    guild_id,
                    expected_present_role,
                    duel_health,
                    on_sent,
                    voice_receipt,
                )
            )
            self.scene_reply_bytes += size
            self.scene_update_condition.notify()

    def write_wire_frame(self, message, body):
        if is_crypto_packet(message):
            body = xor_with_mask(body, self.server.send_mask)
        send_frame(self.request, message, body)

    def set_scene_player(self, player):
        """Update scene membership and release state tied to the previous participant.

        Args:
            player: New visible character, or None on departure.
        """
        if not self.server.scene_players:
            return
        with self.send_lock, self.server.connections_lock:
            previous = self.scene_player
            if previous is not player:
                self.jump_attempt = None
                if previous is not None:
                    if self.active_practice_pet is not None and self in self.server.connections:
                        pet = self.active_practice_pet
                        self.write_reply(DELETE_OBJECT, command_type(DELETE_OBJECT)(f1=pet.object_id))
                    if (duel := self.server.duels.detach(previous)) is not None:
                        self.server.publish_duel_state_locked(duel, global_duels.END_FIGHT, departed=previous)
                self.active_practice_pet = None
            self.scene_player = player
            if player is None and previous is None:
                return
            room = (player or previous).room
            listeners = [
                peer
                for peer in self.server.connections
                if peer is not self and peer.scene_player is not None and peer.scene_player.room == room
            ]
        for peer in listeners:
            peer.queue_scene_update(refresh=True)
        if player is not None:
            self.sync_scene_players()

    def sync_scene_players(self):
        """Refresh visible entities and deliver opted-in rewards after releasing the send lock.

        Inventory publication takes the account lock before the send lock.
        A later scene entry must not inherit the previous entry's pending grant.
        """
        recipient = None
        with self.send_lock:
            if (
                not self.scene_acknowledged
                or self.account.game_socket is not self.request
                or not self.server.session_valid(self.account, self.token)
            ):
                return
            with self.server.connections_lock:
                if self.scene_player is None:
                    return
                room = self.scene_player.room
                peers = {
                    player.role["id"]: (player, peer)
                    for peer in self.server.connections
                    if peer is not self
                    and (player := peer.scene_player) is not None
                    and player.room == room
                    and peer.account.game_socket is peer.request
                    and self.server.session_valid(peer.account, peer.token)
                }
                observed = next(
                    (
                        (player, peer.active_practice_pet)
                        for player, peer in peers.values()
                        if peer.scene_acknowledged and peer.active_practice_pet is not None
                    ),
                    None,
                )
                if self.visible_practice_pet is not None and (
                    observed is None
                    or self.visible_practice_pet[0] is not observed[0]
                    or self.visible_practice_pet[1] is not observed[1]
                ):
                    self.clear_visible_practice_pet()
            for role_id in sorted(self.visible_scene_players):
                if role_id not in peers or self.visible_scene_players[role_id] is not peers[role_id][0]:
                    with self.scene_update_condition:
                        del self.visible_scene_players[role_id]
                        self.scene_moves.pop(role_id, None)
                    self.write_reply(DELETE_OBJECT, command_type(DELETE_OBJECT)(f1=role_id))
            if room[0] in self.server.shared_targets:
                recipient = self.sync_shared_targets_locked(peers.keys() | {self.role_id})
            if self.scene_player.parent_copy is not None and not self.copy_result_sent:
                root = self.scene_player.parent_copy
                outcome = self.server.group_copy_result(self.account.id, self.role_id)
                if outcome is None:
                    self.copy_result_sent = True
                elif outcome["status"] != "active":
                    recipient = self.publish_copy_result_locked(root, outcome["status"] == "cleared")
            if self.scene.party_ground_loot or self.server.public_ground_items:
                self.sync_ground_drops_locked()
            newcomers = sorted(peers.keys() - self.visible_scene_players.keys())
            if newcomers:
                with self.server.world.transaction() as database:
                    memberships = {role_id: local_party.party_for(database, role_id) for role_id in newcomers}
                    levels = role_store.levels(database, newcomers)
                for role_id in newcomers:
                    player, peer = peers[role_id]
                    with self.server.connections_lock, self.scene_update_condition:
                        if peer.scene_player is not player:
                            continue
                        self.visible_scene_players[role_id] = player
                        self.write_reply(
                            CREATE_PLAYER,
                            player.packet(
                                peer.position,
                                levels.get(role_id, 1),
                                self.server.world_id,
                                memberships[role_id],
                                peer.selected_mount_skin,
                                costume_visual=peer.costume_visual,
                                costume_color=peer.costume_color,
                            ),
                        )
                        if (aircraft := peer.practice_aircraft) is not None:
                            self.write_reply(
                                FLIGHT_DATA,
                                flight_data(role_id, True, peer.position, aircraft),
                                expected_player=self.scene_player,
                                visible_player=player,
                            )
            snapshot = self.cuju_score_snapshot
            if newcomers and snapshot and snapshot[0] is self.scene_player and snapshot[4] in newcomers:
                self.sync_cuju_effects(None, snapshot[4], snapshot[5], int(self.server.world.clock()))
            if observed is not None and self.visible_practice_pet is None:
                pet_owner, pet = observed
                role_id = pet_owner.role["id"]
                _, peer = peers[role_id]
                with self.server.connections_lock:
                    if (
                        peer.scene_player is pet_owner
                        and peer.scene_acknowledged
                        and peer.active_practice_pet is pet
                        and self.visible_scene_players.get(role_id) is pet_owner
                    ):
                        self.visible_practice_pet = observed
                        self.write_reply(
                            CREATE_PET,
                            pet.packet(
                                pet_owner.role["name"],
                                peer.position,
                            ),
                            expected_player=self.scene_player,
                            visible_player=pet_owner,
                        )

        if recipient is not None:
            player, result = recipient
            with self.account.lock:
                if self.scene_player is not player or self.account.game_socket is not self.request:
                    return
                role_id = player.role["id"]
                try:
                    _, _, delivery = self.server.store_group_copy_reward(self.account, role_id)
                except storage_errors.Error:
                    record("group_copy_reward_deferred", role_id=role_id)
                    delivery = None
                self.reply(COPY_SCENE_RESULT, result, expected_player=player)
                if delivery is not None:
                    self.publish_copy_delivery(*delivery)

    def publish_copy_delivery(self, grant, slots):
        """Notify the selected character after committing a group reward.

        Args:
            grant: Completed delivery including any overflow letters.
            slots: Changes to the recipient's bag.
        """
        if grant.letters:
            self.sync_deliveries(grant.letters, grant.now)
        else:
            self.publish_bag_slots(slots)

    def clear_visible_practice_pet(self):
        """Remove the observed pet while holding the receiver's send lock."""
        if self.visible_practice_pet is not None:
            _, pet = self.visible_practice_pet
            self.visible_practice_pet = None
            self.write_reply(DELETE_OBJECT, command_type(DELETE_OBJECT)(f1=pet.object_id))

    def queue_scene_update(self, *, refresh=False, tick=False, move=None):
        with self.scene_update_condition:
            if self.scene_updates_closed:
                return
            if move is not None:
                player, _ = move
                role_id = player.role["id"]
                if self.visible_scene_players.get(role_id) is not player:
                    return
                if role_id not in self.scene_moves and len(self.scene_moves) == MAX_PENDING_SCENE_MOVES:
                    del self.scene_moves[next(iter(self.scene_moves))]
                self.scene_moves[role_id] = move
            self.scene_refresh_pending |= refresh
            self.scene_tick_pending |= tick
            self.scene_update_condition.notify()

    def send_scene_updates(self):
        """Publish queued scene updates while the recipient still has access."""
        try:
            while True:
                with self.scene_update_condition:
                    self.scene_update_condition.wait_for(
                        lambda: (
                            self.scene_updates_closed
                            or self.scene_refresh_pending
                            or self.scene_tick_pending
                            or self.scene_replies
                            or self.scene_moves
                        ),
                    )
                    if self.scene_updates_closed:
                        return
                    refresh, tick = self.scene_refresh_pending, self.scene_tick_pending
                    self.scene_refresh_pending = self.scene_tick_pending = False
                    frame = None
                    expected_player = echo = visible_player = guild_id = expected_present_role = None
                    duel_health = None
                    on_sent = voice_receipt = None
                    if not (refresh or tick):
                        if self.scene_replies:
                            (
                                message,
                                body,
                                size,
                                expected_player,
                                echo,
                                visible_player,
                                guild_id,
                                expected_present_role,
                                duel_health,
                                on_sent,
                                voice_receipt,
                            ) = self.scene_replies.popleft()
                            self.scene_reply_bytes -= size
                            frame = message, body
                        else:
                            role_id = next(iter(self.scene_moves))
                            player, body = self.scene_moves.pop(role_id)
                            if self.scene_acknowledged and self.visible_scene_players.get(role_id) is player:
                                frame = PLAYER_MOVE, body
                if refresh:
                    self.sync_scene_players()
                if tick:
                    self.periodic_update()
                if frame is not None:
                    if self.account.game_socket is not self.request or not self.server.session_valid(
                        self.account, self.token
                    ):
                        return
                    if expected_player is not None and not self.owns_scene_player(expected_player):
                        continue
                    if (
                        visible_player is not None
                        and self.visible_scene_players.get(visible_player.role["id"]) is not visible_player
                    ):
                        continue
                    if echo is not None:
                        sender, sender_player = echo
                        if not sender.owns_scene_player(sender_player):
                            continue
                        recipient_id = expected_player.role["id"]
                        sender_id = sender_player.role["id"]
                        with self.server.world.transaction() as database:
                            if local_friends.blocks_private_chat(database, recipient_id, sender_id):
                                continue
                    if guild_id is not None and not self.server.has_guild_membership(
                        expected_player.role["id"], guild_id
                    ):
                        continue
                    check_player = (
                        echo is not None
                        or guild_id is not None
                        or duel_health is not None
                        or voice_receipt is not None
                        or message
                        in (
                            FRIEND_APPLICATION,
                            FRIEND_APPLICATION_REMOVED,
                            FRIEND_ADDED,
                            GUILD_INFO,
                            global_party.RECEIVE_INVITE,
                            global_party.JOIN_REQUEST_PROMPT,
                            global_party.JOIN_APPLICANT_STATE,
                        )
                        or (
                            expected_player is not None
                            and message
                            in (
                                CREATE_NPC,
                                CREATE_PET,
                                TARGET_HP,
                                DELETE_OBJECT,
                                RECEIVE_WORLD_CHAT,
                                BROADCAST_ATTRIBUTES,
                                SYNC_ATTRIBUTES,
                                GET_EXPERIENCE,
                                DROP_ITEM_INFO,
                                COPY_SCENE_PROGRESS,
                                COPY_SCENE_RESULT,
                                SCENE_BUILDING_UPDATE,
                                PET_BASE_INFO,
                                PET_TAME_NOTICE,
                                FLIGHT_DATA,
                                global_jump.NOTIFY,
                                PRACTICE_BATTLE_START,
                                GUILD_LEAGUE_MEMBER,
                                PRACTICE_BATTLE_SCORE,
                                PRACTICE_BATTLE_RESULT,
                                CUJU_SCORE,
                                CUJU_RESULT,
                                global_pet_feeding.HUNGER_UPDATE,
                                global_pet_feeding.FEED_RESULT,
                                UPDATE_ITEM,
                            )
                        )
                    )
                    with self.send_lock if check_player or expected_present_role is not None else nullcontext():
                        if check_player and (
                            self.role_selection_pending or not self.owns_scene_player(expected_player)
                        ):
                            continue
                        if voice_receipt is not None and not self.voice_reference_allowed(voice_receipt):
                            continue
                        if expected_present_role is not None and self.friend_presence_role != expected_present_role:
                            continue
                        if message == global_party.RECEIVE_INVITE and not self.server.present_team_invite(
                            expected_player,
                            command_type(global_party.RECEIVE_INVITE).FromString(body).f3,
                        ):
                            continue
                        if message == SCENE_BUILDING_UPDATE and expected_player is not None:
                            with self.server.world.transaction() as database:
                                if not can_visit_home(
                                    database,
                                    expected_player.scene.instance,
                                    self.role_id,
                                    int(self.server.world.clock()),
                                ):
                                    continue
                        if duel_health is not None:
                            role = self.server.role(duel_health.account_id, duel_health.role_id)
                            if role is None or role["hp"] is None:
                                continue
                            if duel_health.before is None:
                                field = 2 if message == SYNC_ATTRIBUTES else global_duels.VISIBLE_HP_FIELD
                                frame = (
                                    message,
                                    encode_attributes({1: duel_health.role_id, field: role["hp"]}, message=message),
                                )
                            elif role["hp"] != duel_health.before:
                                continue
                        self.write_wire_frame(*frame)
                        if on_sent is not None:
                            on_sent()
                    if echo is not None:
                        sender.write_reply(*frame, expected_player=sender_player)
        except storage_errors.OperationalError as error:
            record("game_session_closed", **session_error_details(error, "scene_updates"))
        except (OSError, storage_errors.Error):
            pass
        finally:
            self.stop_scene_updates()

    def stop_scene_updates(self):
        with self.scene_update_condition:
            if self.scene_updates_closed:
                return
            self.scene_updates_closed = True
            self.scene_replies.clear()
            self.scene_reply_bytes = 0
            self.scene_moves.clear()
            self.scene_update_condition.notify()
        close_game_socket(self.request)

    def periodic_update(self):
        """Publish the session heartbeat and reconcile due character effects.

        Run under the active account lock so a pending tick cannot publish for
        a replaced game connection.
        """
        with self.account.lock:
            if (
                self.role_id is None
                or self.account.game_socket is not self.request
                or not self.server.session_valid(self.account, self.token)
            ):
                return
            wall_time = int(time())
            if self.scene_acknowledged:
                effect_time = self.server.world.clock()
                if self.story_timeout_due(effect_time):
                    self.expire_story(effect_time)
                    self.reply(HEARTBEAT, UInt64Value(value=wall_time).SerializeToString())
                    return
                if self.copy_victory_due(effect_time) and self.finish_copy_victory(effect_time):
                    self.reply(HEARTBEAT, UInt64Value(value=wall_time).SerializeToString())
                    return
                if self.mission_timer_due(effect_time):
                    self.sync_missions()
                if self.practice_counter_buff_due(effect_time):
                    self.sync_practice_counter_buff(int(effect_time * 1000))
                if self.practice_result_due(effect_time):
                    self.server.publish_practice_score(self.scene, listener=self)
                if self.cuju_deadline_due(effect_time):
                    self.sync_cuju_score(self.scene.ball_round_id)
                if self.next_mount_skin_deadline is not None and effect_time >= self.next_mount_skin_deadline:
                    self.sync_mount_wardrobe(int(effect_time))
                    selected = self.selected_mount_skin
                    if selected and selected.expires_at and selected.expires_at <= effect_time:
                        if self.copy_mount is None:
                            self.publish_mount(None)
                            self.reply(MOUNT_COLLECTED_FLAG, mount_collected(NO_MOUNT))
                        else:
                            with self.server.connections_lock:
                                self.selected_mount_skin = None
                self.expire_mail(int(effect_time))
                if self.server.limit_shop is not None:
                    active_offers = self.server.limit_shop.active_offer_indices(effect_time)
                    if active_offers != self.active_limit_shop_offers or (
                        active_offers and global_world_time.world_day(effect_time) != self.limit_shop_day
                    ):
                        self.sync_limit_shop()
                self.sync_exchange_count(effect_time)
                self.sync_activeness(effect_time)
                self.sync_daily_sign_in(effect_time)
                if (
                    self.server.heavenfall_tower
                    and self.next_heavenfall_reset is not None
                    and effect_time >= self.next_heavenfall_reset
                ):
                    self.send_heavenfall_attempts(effect_time)
                if self.server.new_server_gift and self.server.new_server_gift.day(effect_time) != self.gift_day:
                    self.new_server_gift_status()
                self.sync_weekly_recharge(effect_time)
                self.sync_supreme_calendar(effect_time)
                if self.server.scene_players:
                    self.server.refresh_team_invite(self)
                if self.scene.party_ground_loot:
                    self.queue_scene_update(refresh=True)
            self.reply(HEARTBEAT, UInt64Value(value=wall_time).SerializeToString())

    def sync_supreme_calendar(self, now):
        """Publish the new calendar state when crossing its outer bounds.

        Args:
            now: Current game time in UTC seconds.
        """
        if self.supreme_calendar_config is None:
            return
        start, end, _ = self.supreme_calendar_config
        active = start <= now < end
        if self.supreme_calendar_active != active:
            self.supreme_calendar_active = active
            self.reply(GAME_CONFIG, self.game_config_body(self.ordinary_shop_open))

    def game_config_body(self, ordinary_open):
        """Encode sale visibility together with the other scene settings.

        Args:
            ordinary_open: Include the ordinary sale flag when set.

        Returns:
            Encoded game settings for the current character.
        """
        config = self.base_game_config
        if ordinary_open is not None:
            tag = global_limit_shop.OPEN_LIMIT_SHOP_FIELD
            config += command_type(GAME_CONFIG)(**{f"f{tag}": int(ordinary_open)}).SerializeToString()
        if self.supreme_calendar_config is not None:
            fields = self.supreme_calendar_config[2]
            config += fields if self.supreme_calendar_active else global_league_ranking.clear_supreme_calendar()
        return config

    def publish_scene_movement(self):
        """Queue the active participant's movement for nearby connections."""
        player = self.scene_player
        if player is None:
            return
        role_id = player.role["id"]
        self.scene_move_serial = (self.scene_move_serial + 1) & 0x7FFFFFFF
        x, y, z = self.position
        body = command_type(PLAYER_MOVE)(
            f1=role_id, f2=1, f3=[self.scene_move_serial], f4=[x], f5=[y], f6=[z]
        ).SerializeToString()
        with self.server.connections_lock:
            listeners = [
                peer
                for peer in self.server.connections
                if peer is not self and peer.scene_player is not None and peer.scene_player.room == player.room
            ]
        for peer in listeners:
            peer.queue_scene_update(move=(player, body))

    def handle_jump_report(self, payload, *, decoded=None):
        """Publish the supported jump start to the actor and visible scene peers.

        Send the event against exact scene-player identities. Ordinary ground
        movement retains ownership of the live and saved position.

        Args:
            payload: Unmasked native jump report.
            decoded: Optional request model from the dispatcher.
        """
        player = self.scene_player
        if (
            not self.owns_scene_player(player)
            or self.role_selection_pending
            or not player.scene.practice_jump
            or self.airbus_ride is not None
            or self.practice_aircraft is not None
            or (self.selected_mount_skin is not None and self.selected_mount_skin.riding)
        ):
            return
        role_id = player.role["id"]
        report = global_jump.decode_report(payload, decoded=decoded)
        if report is None:
            self.jump_attempt = None
            return
        role = self.server.role(self.account.id, role_id)
        if role is None or (role["hp"] is not None and role["hp"] <= 0):
            self.jump_attempt = None
            return
        notice = self.landing_jump_report(report, role_id) if self.scene.jump_landing is not None else None
        if notice is None:
            notice = global_jump.start_notification(report, role_id, player.scene.ground, self.position)
        if notice is None:
            return
        with self.server.connections_lock:
            listeners = [
                (peer, receiver)
                for peer in self.server.connections
                if peer is not self and (receiver := peer.scene_player) is not None and receiver.room == player.room
            ]
        self.write_reply(global_jump.NOTIFY, notice, expected_player=player)
        for peer, receiver in listeners:
            peer.write_reply(global_jump.NOTIFY, notice, expected_player=receiver, visible_player=player)

    def landing_jump_report(self, report, role_id):
        """Acknowledge reports on the scoped route without moving the saved role.

        Args:
            report: Decoded native jump report.
            role_id: Public scene ID of the jumping role.

        Returns:
            The encoded confirmation for an accepted report, or None.
        """
        attempt, self.jump_attempt = self.jump_attempt, None
        profile, ground, now = self.scene.jump_landing, self.scene.ground, monotonic()
        if (
            self.copy_mount is not None
            or self.practice_aircraft is not None
            or ground.cell_at(report.position[0], report.position[2]) is None
        ):
            return None
        ground_contact = report.phase == global_jump.PHASES[-2]
        if ground_contact:
            landing = global_jump.surface(ground, report.position)
            if landing is None or not profile.landing.contains(landing):
                return None
        if (
            attempt is None
            or attempt.serial != self.client_move_serial
            or not attempt.advance(report, now, ground_contact=ground_contact)
        ):
            if (
                report.phase != global_jump.PHASES[0]
                or not profile.departure.contains(self.position)
                or math.dist(report.position, self.position) > 2
                or report.position[1] < self.position[1] - 0.02
                or not global_jump.departure_supported(ground, profile.departure, self.position, report.position)
                or not self.jump_mission_finished(profile)
            ):
                return None
            attempt = global_jump.JumpAttempt(
                self.client_move_serial, self.position, report, report.timestamp, now, now
            )
        self.jump_attempt = attempt
        return report.notification(role_id)

    def jump_mission_finished(self, profile):
        """Check the existing turned-in prerequisite for the active role."""
        with self.server.world.transaction() as database:
            return mission_is_turned_in(database, self.role_id, profile.mission_id)

    def jump_landing_position(self, attempt, payload, position, *, decoded=None):
        """Return the verified ground position for the consumed jump attempt."""
        if (
            self.position != attempt.origin
            or not attempt.matches_move(payload, position, self.client_move_serial, monotonic(), decoded=decoded)
            or not self.owns_scene_player(self.scene_player)
            or self.role_selection_pending
            or self.airbus_ride is not None
            or self.practice_aircraft is not None
            or self.copy_mount is not None
            or (self.selected_mount_skin is not None and self.selected_mount_skin.riding)
        ):
            return None
        role = self.server.role(self.account.id, self.role_id)
        if (
            role is not None
            and (role["hp"] is None or role["hp"] > 0)
            and self.jump_mission_finished(self.scene.jump_landing)
        ):
            return global_jump.surface(self.scene.ground, position)
        return None

    def handle_mount_mark(self, payload, *, decoded=None):
        """Store a valid selection from the character's mount collection.

        Args:
            payload: Unmasked Protobuf payload.
            decoded: Protobuf model already parsed by the dispatcher, when present.
        """
        command = MOUNT_MARK
        if (mount_id := riding_mount_id(payload, command=command, decoded=decoded)) is None:
            return
        skin = self.server.mark_mount(self.account.id, self.role_id, mount_id)
        if skin is not None:
            with self.server.connections_lock:
                self.selected_mount_skin = skin
            self.reply(MOUNT_MARK_RESULT, command_type(MOUNT_MARK_RESULT)(f1=mount_id, f2=0).SerializeToString())

    def handle_mount_request(self, payload, *, riding, decoded=None):
        """Apply a mount or dismount request to the current scene.

        Args:
            payload: Unmasked Protobuf payload.
            riding: True to mount, False to dismount.
            decoded: Protobuf model already parsed by the dispatcher, when present.
        """
        if riding and self.jump_attempt is not None:
            if monotonic() - self.jump_attempt.received <= global_jump.REPORT_TIMEOUT:
                return
            self.jump_attempt = None
        command = MOUNT_MOUNT if riding else MOUNT_UNMOUNT
        if (mount_id := riding_mount_id(payload, command=command, decoded=decoded)) is None:
            return
        rewards = []
        skin = self.server.change_mount(
            self.account.id, self.role_id, self.scene, mount_id, riding=riding, mission_rewards=rewards
        )
        if skin is None:
            selected = self.selected_mount_skin
            if not riding and selected is not None and not selected.riding and selected.auto_mount_id == mount_id:
                self.reply(MOUNT_DATA, mount_data(self.role_id))
            return
        self.publish_mount(skin)
        record("game_mount_changed", role_id=self.role_id, mount_id=mount_id, riding=riding)
        for quest, result in rewards:
            self.publish_completed_mission(quest.mission_id)
            record("game_mission_turned_in", role_id=self.role_id, mission_id=quest.mission_id)
            self.publish_mission_turn_in(quest, result)

    def publish_mount(self, skin):
        """Refresh the rider and visible peers after a change of mount or expiry.

        Args:
            skin: Current selection, or None when a temporary selection has expired.
        """
        packet = mount_data(self.role_id, skin if skin and skin.riding else None)
        with self.server.connections_lock:
            self.selected_mount_skin = skin
            player = self.scene_player
            listeners = [
                (peer, peer.scene_player)
                for peer in self.server.connections
                if peer is not self
                and player is not None
                and peer.scene_player is not None
                and peer.scene_player.room == player.room
            ]
        self.reply(MOUNT_DATA, packet)
        for peer, receiver in listeners:
            peer.write_reply(MOUNT_DATA, packet, expected_player=receiver, visible_player=player)

    def handle_pet_request(self, summoned, *, requires_selection=False):
        """Summon or recall the owner's pet and refresh observers in the scene.

        Args:
            summoned: Requested summon state or None for an invalid flag.
            requires_selection: Restrict the native skill to the selected, captured pet.
        """
        if summoned not in (False, True):
            return
        with self.send_lock, self.server.connections_lock:
            player = self.scene_player
            if (
                not self.scene_acknowledged
                or player is None
                or self.role_selection_pending
                or (pet := player.scene.practice_pet) is None
                or pet.role_id != self.role_id
                or (self.active_practice_pet is not None) == summoned
            ):
                return
            if requires_selection and (not self.owns_scene_player(player) or pet.tame_target_id is None):
                return
            if not summoned:
                pet = self.active_practice_pet
            elif pet.tame_target_id is not None:
                pets = self.server.practice_pet_roster(self.account.id, self.role_id)
                selected = next((p for p in pets if p["battle_selected"]), None)
                if selected is not None:
                    pet = self.server.tame_profiles.get((self.role_id, selected["data_id"]))
                    if pet is None:
                        return
                elif requires_selection or not any(p["data_id"] == pet.data_id for p in pets):
                    return
            if summoned:
                occupied = {npc.server_id for npc in player.scene.npcs}
                occupied.update(peer.role_id for peer in self.server.connections)
                actor_id = MARKET_OBJECT_GROUP - 1
                while actor_id in occupied:
                    actor_id -= 1
                pet = SummonedPet(actor_id, pet.role_id, pet.data_id, pet.name)
            self.active_practice_pet = pet if summoned else None
            listeners = [
                peer
                for peer in self.server.connections
                if peer is not self and peer.scene_player is not None and peer.scene_player.room == player.room
            ]
            if summoned:
                self.write_reply(CREATE_PET, pet.packet(player.role["name"], self.position), expected_player=player)
            else:
                self.write_reply(DELETE_OBJECT, command_type(DELETE_OBJECT)(f1=pet.object_id), expected_player=player)
            self.write_reply(
                PET_SUMMON_RESULT,
                command_type(PET_SUMMON_RESULT)(f1=summoned, f2=pet.object_id),
                expected_player=player,
            )
        for peer in listeners:
            peer.queue_scene_update(refresh=True)

    def tame_practice_pet(self, pet, target_id):
        """Award one authored companion and then publish its roster and notice.

        Args:
            pet: The capture profile in the role's current scene.
            target_id: The NPC ID from the skill request.
        """
        player = self.scene_player
        if (
            player is None
            or self.role_selection_pending
            or self.role_id != pet.role_id
            or target_id != pet.tame_target_id
        ):
            return
        target = next(npc for npc in player.scene.npcs if npc.server_id == target_id)
        if math.dist(self.position, target.position) > PRACTICE_TAME_RADIUS:
            return
        if self.server.grant_practice_tame(self.account.id, pet):
            self.sync_practice_pet_roster(expected_player=player)
            self.write_reply(PET_TAME_NOTICE, command_type(PET_TAME_NOTICE)(f1=pet.data_id), expected_player=player)

    def feed_practice_pet(self, payload, *, decoded=None):
        """Publish the backpack and pet updates after an authorized meal commits.

        Args:
            payload: Protobuf body with the pet GUID and food selection.
            decoded: Optional request model from the dispatcher.
        """
        player = self.scene_player
        if (
            not self.owns_scene_player(player)
            or self.role_selection_pending
            or (pet := player.scene.practice_pet) is None
            or pet.tame_target_id is None
        ):
            return
        result = self.server.feed_practice_pet(self.account.id, self.role_id, payload, decoded=decoded)
        if result is not None:
            slots, hunger, pet_guid, item_id = result
            self.publish_bag_slots(slots)
            self.write_reply(
                global_pet_feeding.HUNGER_UPDATE,
                command_type(global_pet_feeding.HUNGER_UPDATE)(f1=pet_guid, f2=hunger),
                expected_player=player,
            )
            self.write_reply(
                global_pet_feeding.FEED_RESULT,
                command_type(global_pet_feeding.FEED_RESULT)(f1=pet_guid, f2=item_id),
                expected_player=player,
            )

    def select_practice_pet(self, guid):
        """Save and acknowledge the authenticated role's battle selection.

        Args:
            guid: Owned slot GUID, clear value or None for invalid input.
        """
        if guid is None:
            return
        player = self.scene_player
        if not self.owns_scene_player(player) or self.role_selection_pending:
            return
        try:
            selected = self.server.select_owned_practice_pet(self.account.id, self.role_id, guid)
        except storage_errors.Error as error:
            record("game_pet_selection_rejected", role_id=self.role_id, reason=type(error).__name__)
            return
        if selected is None:
            return
        self.write_reply(PET_SELECT_RESULT, command_type(PET_SELECT_RESULT)(f1=guid), expected_player=player)
        if self.active_practice_pet is not None and self.active_practice_pet.data_id != selected:
            self.handle_pet_request(False)

    def sync_practice_pet_roster(self, *, expected_player=None):
        """Send the authenticated role's authored pet and its saved battle selection.

        Args:
            expected_player: The acknowledged scene player that must still own
                the connection when a capture update is delivered, if any.
        """
        pets = self.server.practice_pet_roster(self.account.id, self.role_id)
        selected_guid = next((p["pet_guid"] for p in pets if p["battle_selected"]), 0)
        roster = command_type(PET_BASE_INFO)(f2=selected_guid, f3=max(1, len(pets)))
        for pet in pets:
            roster.f1.add(f1=pet["data_id"], f2=pet["hunger"], f3=False, f4=pet["name"], f5=pet["pet_guid"])
        self.write_reply(PET_BASE_INFO, roster, expected_player=expected_player)

    def login(self, frame):
        """Admit a connection with a local ticket and return its owner's role list.

        Args:
            frame: First client packet after the world challenge, or None at end of stream.

        Returns:
            True once this socket is admitted, otherwise False.
        """
        if frame is None or frame[0] != LOGIN:
            return False
        ticket = game_ticket(frame[1])
        principal = self.server.redeem_ticket(ticket, self.request)
        if principal is None:
            self.reply(LOGIN_RESULT, command_type(LOGIN_RESULT)(f1=1))
            record("game_login_rejected")
            return False
        self.account, self.token = principal
        roles = self.server.roles(self.account.id)
        visuals = {role["id"]: self.server.weapon_visual(role["id"]) for role in roles}
        self.reply(LOGIN_RESULT, login_roles(roles, weapon_visuals=visuals))
        record("game_login_accepted", roles=len(roles))
        return True

    def serve_session(self, stream):
        while frame := read_frame(stream, include_sequence=True):
            message, body, sequence = frame
            self.session_phase = "dispatch"
            self.session_command = message
            with self.account.lock:
                if self.account.game_socket is not self.request or not self.server.session_valid(
                    self.account, self.token
                ):
                    return
                deferred = self.dispatch(message, body, sequence=sequence)
            if isinstance(deferred, global_phoenix.Admission):
                self.server.phoenix_readiness.admit(self.server, deferred)
            elif isinstance(deferred, global_guild_signup.Signup):
                global_guild_signup.admit(self.server, deferred)
            elif isinstance(deferred, global_party_matches.PartyMatches):
                deferred.signup(self.server, self)
            elif isinstance(deferred, PreparedLoudspeakerChat):
                try:
                    self.publish_bag_slots(deferred.bag_slots)
                    self.reply(USE_LOUDSPEAKER, b"")
                finally:
                    for role_id, (peer, player) in self.server.team_peers().items():
                        if role_id not in deferred.blocked_role_ids:
                            peer.write_reply(RECEIVE_WORLD_CHAT, deferred.payload, expected_player=player)
            elif isinstance(deferred, PreparedGuildHornChat):
                try:
                    self.publish_bag_slots(deferred.bag_slots)
                finally:
                    peers = self.server.team_peers()
                    for role_id in deferred.recipient_ids:
                        if role_id in peers:
                            peer, player = peers[role_id]
                            peer.write_reply(
                                RECEIVE_WORLD_CHAT, deferred.payload, expected_player=player, guild_id=deferred.guild_id
                            )
            elif isinstance(deferred, Mail):
                self.server.notify_market_seller(deferred)
            elif isinstance(deferred, PreparedItemLinkChat):
                self.server.broadcast_item_link_chat(deferred)
            elif deferred is not None:
                self.server.broadcast_public_chat(deferred, local_author_id=self.role_id)

    def dispatch(self, message, body, *, sequence=None):
        """Handle a game frame for the authenticated socket.

        Args:
            message: Numeric opcode of the client request.
            body: Payload bytes from the client frame.
            sequence: Sequence number of the client frame, when present.

        Returns:
            A chat message, seller payout or party admission to process after
            releasing the account lock, or None.
        """
        if message == HEARTBEAT:
            self.reply(HEARTBEAT_RESULT, b"")
            return
        payload = transform(body, self.nonce) if is_crypto_packet(message) else body
        registry = getattr(self.server, "registry", None)
        if message == CREATE_ROLE:
            if registry is None or catalog.request(message, payload, registry=registry, strict=True) is not None:
                self.create_role(payload)
            else:
                diagnose_request(self.server, message)
            return
        decoded = catalog.request(message, payload, registry=registry, strict=registry is not None)
        if decoded is None:
            diagnose_request(self.server, message)
            return
        if message == REQUEST_PRE_SEASON_INFO:
            if (
                self.role_id is not None
                and self.scene_acknowledged
                and (exact_arguments(decoded, payload, 1, 0) or exact_arguments(decoded, payload, 1))
            ):
                self.sync_pre_season()
            return
        if message in global_league_ranking.COMMANDS:
            global_league_ranking.publish(self, message, payload, decoded=decoded)
            return
        if message == global_character_names.REQUEST_NAMES:
            if not body and self.role_id is None:
                with self.server.world.transaction() as database:
                    suggestions = global_character_names.random_names_packet(database, self.server.name_groups)
                self.reply(global_character_names.NAME_SUGGESTIONS, suggestions)
            return
        if message == REQUEST_GUILD_LIST and self.server.guild_alliance_propose and self.server.guild_alliance_accept:
            if (
                not body
                and self.scene_acknowledged
                and not self.role_selection_pending
                and self.server.active_handler(self.account, self.role_id) is self
            ):
                self.publish_authored_guild_list()
            return
        request_alliance_info = (
            message == global_guild_training.REQUEST_GUILD_INFO
            and self.server.guild_alliance_propose
            and self.server.guild_alliance_accept
        )
        request_league_guild_info = (
            message == global_guild_training.REQUEST_GUILD_INFO and self.server.league_ranking_ui
        )
        training_message = message in (
            global_guild_training.SET_GUILD_ADDITION,
            global_guild_training.LEVEL_UP,
            global_guild_training.REQUEST_GUILD_INFO,
        )
        if (
            request_alliance_info
            or request_league_guild_info
            or (training_message and self.server.guild_training is not None)
        ):
            if (
                self.scene_acknowledged
                and not self.role_selection_pending
                and self.server.active_handler(self.account, self.role_id) is self
            ):
                if message == global_guild_training.SET_GUILD_ADDITION:
                    self.server.set_guild_addition(self.account.id, self.role_id, payload, decoded=decoded)
                elif message == global_guild_training.LEVEL_UP:
                    result = self.server.train_guild_rank(self.account.id, self.role_id, payload, decoded=decoded)
                    if result is not None:
                        self.reply(global_guild_training.TRAINING_RESULT, result)
                elif not payload:
                    self.publish_current_guild(include_alliance=request_alliance_info)
            return
        if message == GUILD_ALLIANCE_APPLY and self.server.guild_alliance_propose:
            if (
                self.scene_acknowledged
                and not self.role_selection_pending
                and self.server.active_handler(self.account, self.role_id) is self
            ):
                self.server.propose_guild_alliance(self.account.id, self.role_id, payload, decoded=decoded)
            return
        if message == GUILD_ALLIANCE_RESPONSE and self.server.guild_alliance_accept:
            if (
                self.scene_acknowledged
                and not self.role_selection_pending
                and self.server.active_handler(self.account, self.role_id) is self
            ):
                self.server.respond_to_guild_alliance(self.account.id, self.role_id, payload, decoded=decoded)
            return
        if message == global_card_formation.CARD_OPERATION:
            formation = self.server.card_formation
            if (
                formation is not None
                and self.scene_acknowledged
                and not self.role_selection_pending
                and self.role_id == formation.role_id
                and self.server.active_handler(self.account, self.role_id) is self
            ):
                values = catalog.field_values(message, payload, decoded=decoded)
                if values is None:
                    return
                active_change = formation.requested_active_array(values)
                if active_change is not None:
                    self.sync_card_formation(active_change=active_change)
                elif formation.requests_rank_up(values):
                    self.rank_up_rune()
                else:
                    change = formation.requested_change(values)
                    if change is not None:
                        self.sync_card_formation(change=change)
            return
        if message in (spirit.ASK_PACK, spirit.SET_BATTLE):
            if self.server.mount_spirit_mission and self.scene_acknowledged and not self.role_selection_pending:
                self.sync_mount_spirit(message, payload, decoded=decoded)
            return
        if message in (global_eidolons.LEARN, spirit.LEARN, spirit.REPLACE):
            profile = (
                self.server.eidolon_missions if message == global_eidolons.LEARN else self.server.mount_spirit_mission
            )
            if (
                profile
                and self.server.bag
                and self.scene_acknowledged
                and not self.role_selection_pending
                and self.server.active_handler(self.account, self.role_id) is self
            ):
                self.learn_companion_skill(message, payload, decoded=decoded)
            return
        if message == global_pneuma.REQUEST_OPERATION:
            if (
                self.server.pneuma
                and self.scene_acknowledged
                and not self.role_selection_pending
                and self.server.active_handler(self.account, self.role_id) is self
            ):
                self.upgrade_pneuma(payload, decoded=decoded)
            return
        if message == global_eidolons.REQUEST_PACK:
            if (
                self.server.eidolon_roster
                and self.scene_acknowledged
                and not self.role_selection_pending
                and not body
                and self.server.active_handler(self.account, self.role_id) is self
            ):
                self.sync_eidolon_pack(open_ui=True)
            return
        if message == global_eidolons.SELECT:
            if self.server.eidolon_missions and self.scene_acknowledged and not self.role_selection_pending:
                self.sync_eidolon(payload, decoded=decoded)
            return
        if message in (global_fate_charms.CHANGE_SLOT, global_fate_charms.UPGRADE_ITEM):
            if (
                self.server.native_fate_operations
                and self.scene_acknowledged
                and not self.role_selection_pending
                and self.server.active_handler(self.account, self.role_id) is self
            ):
                action = global_fate_charms.native_action(message, payload, decoded=decoded)
                if action is not None:
                    try:
                        self.server.fate_charm_state(self.account, self.role_id, native=action)
                    except RuleError:
                        pass
                    except storage_errors.Error as error:
                        record("game_fate_action_failed", role_id=self.role_id, reason=type(error).__name__)
            return
        if message == global_fate_presets.SELECT_PRESET:
            if self.server.fate_presets and self.scene_acknowledged and not self.role_selection_pending:
                selected = global_fate_presets.requested_preset(payload, decoded=decoded)
                if selected is not None:
                    try:
                        self.sync_fate_preset(selected=selected)
                    except storage_errors.Error as error:
                        record("game_preset_save_failed", role_id=self.role_id, reason=type(error).__name__)
            return
        if message in (PRACTICE_ADMISSION_REQUEST, CUJU_SIGNUP):
            if (
                not body
                and self.scene_acknowledged
                and not self.role_selection_pending
                and (admission := self.scene.practice_admission) is not None
                and (admission.use_active_round or self.role_id in admission.role_ids)
            ):
                destination = self.server.scenes[admission.scene_class]
                if admission.use_active_round:
                    if message != CUJU_SIGNUP:
                        return
                    if admission.match_parties:
                        return self.server.party_matches
                    try:
                        with self.server.world.transaction() as database:
                            match = local_round.active_ball_round(database, self.role_id, self.server.world.clock())
                    except storage_errors.Error:
                        return
                    if not positive_item_integer(match):
                        return
                    destination = replace(destination, instance=match, ball_round_id=match)
                cuju = destination.class_id == CUJU_SCENE and destination.ball_round_id is not None
                if (message == CUJU_SIGNUP) != cuju:
                    return
                role = self.server.role(self.account.id, self.role_id)
                if role is not None and role["scene_class"] == self.scene.class_id:
                    self.enter_scene(role, destination=destination, practice_lobby=self.scene)
            return
        if message == CULTIVATION_TRIAL_ENTER:
            if (
                self.server.cultivation_mission is not None
                and self.scene_acknowledged
                and not self.role_selection_pending
                and exact_arguments(decoded, payload, self.server.cultivation_target)
            ):
                self.enter_mission_copy_scene(self.server.cultivation_mission)
            return
        if message in (global_phoenix.OPEN, global_phoenix.ANSWER) and self.server.phoenix_readiness is not None:
            return self.server.phoenix_readiness.handle(self.server, self, message, payload, decoded=decoded)
        if message == global_heavenfall.CHALLENGE:
            tower = self.server.heavenfall_tower
            if (
                self.scene_acknowledged
                and not self.role_selection_pending
                and tower is not None
                and self.scene.class_id == tower.exit_to
                and exact_arguments(decoded, payload, global_heavenfall.FIRST_FLOOR)
            ):
                self.enter_solo_floor(tower, global_heavenfall.MIN_LEVEL, message)
            return
        if message == 12052:
            if (
                self.scene_acknowledged
                and not self.role_selection_pending
                and exact_arguments(decoded, payload, global_abyssal.FIRST_LAYER)
            ):
                self.enter_solo_floor(self.active_abyssal_start(), 99, message)
            return
        if message == global_solo_floor.REQUEST:
            if self.scene_acknowledged and not self.role_selection_pending:
                if self.scene.solo_floor:
                    self.choose_floor_door(payload, decoded=decoded)
                elif exact_arguments(decoded, payload, 0):
                    self.enter_solo_floor(self.active_solo_floor(), global_solo_floor.MIN_LEVEL, message)
            return
        if message == TELEPORT_IN_SCENE:
            if self.scene_acknowledged and self.scene.mission_portal is not None:
                self.use_mission_portal(catalog.only_argument(decoded, payload))
            return
        if message == global_practice.UPGRADE_REQUEST:
            if self.server.practice and self.scene_acknowledged and not self.role_selection_pending:
                self.upgrade_practice(payload, decoded=decoded)
            return
        if message == global_practice.BREAKTHROUGH_REQUEST:
            if self.scene_acknowledged and not self.role_selection_pending and self.server.practice_breakthroughs:
                self.break_practice(payload, decoded=decoded)
            return
        if message in (global_practice.BREAKTHROUGH_OPEN, global_practice.BREAKTHROUGH_CHARGE):
            if self.scene_acknowledged and not self.role_selection_pending and self.server.practice_breakthroughs:
                self.prepare_practice_breakthrough(message, payload, decoded=decoded)
            return
        if (
            message in (global_meridians.ACTIVATE, global_meridians.MANUAL_OPERATION)
            and self.server.meridians is not None
        ):
            if (
                self.scene_acknowledged
                and not self.role_selection_pending
                and self.server.active_handler(self.account, self.role_id) is self
            ):
                result = self.server.apply_meridian_request(
                    self.account.id,
                    self.role_id,
                    message,
                    payload,
                    decoded=decoded,
                )
                if result is not None:
                    slots, snapshot, operation = result
                    self.publish_bag_slots(slots)
                    self.reply(global_meridians.SYNC, snapshot)
                    if operation is not None:
                        self.reply(
                            global_meridians.MANUAL_OPERATION_RESULT,
                            command_type(global_meridians.MANUAL_OPERATION_RESULT)(f1=operation),
                        )
            return
        if message == PET_SELECT_REQUEST and self.server.has_practice_tames:
            self.select_practice_pet(catalog.only_argument(decoded, payload))
            return
        if message == PET_SUMMON_REQUEST and self.server.scene_players:
            self.handle_pet_request(catalog.only_argument(decoded, payload))
            return
        if message == global_pet_feeding.FEED_REQUEST and self.server.scene_players:
            self.feed_practice_pet(payload, decoded=decoded)
            return
        if message == PRACTICE_RECOVERY_REQUEST:
            if not (self.scene_acknowledged and not self.role_selection_pending and self.scene.practice_recovery):
                return
            mode = recovery_type(payload, decoded=decoded)
            if mode is None:
                return
            onsite = mode == 0
            recovered = self.server.recover_practice_role(self.account.id, self.role_id, self.scene, onsite=onsite)
            if recovered is None:
                return
            if onsite:
                result = command_type(PRACTICE_RECOVERY_RESULT)(
                    f1=self.role_id, f2=recovered["x"], f3=recovered["y"], f4=recovered["z"]
                )
                self.reply(PRACTICE_RECOVERY_RESULT, result)
                self.sync_attributes(recovered)
                self.sync_practice_life_state(recovered)
                self.publish_wallet({SILVER_COIN: recovered["revival_silver"]})
            else:
                self.enter_scene(recovered, destination=self.scene)
            return
        if message == NPC_RECOVERY_REQUEST:
            if (
                self.server.shop is not None
                and not self.role_selection_pending
                and self.server.active_handler(self.account, self.role_id) is self
            ):
                self.recover_at_vendor(catalog.only_argument(decoded, payload))
            return
        if (
            message in (TAKEOFF, LAND)
            and self.scene_acknowledged
            and not self.role_selection_pending
            and self.server.has_practice_flight
            and self.scene.practice_flight is not None
        ):
            self.change_practice_flight(message, payload, decoded=decoded)
            return
        if message == AIRCRAFT_MARK:
            if (
                self.scene_acknowledged
                and not self.role_selection_pending
                and self.server.has_practice_flight
                and self.server.active_handler(self.account, self.role_id) is self
            ):
                self.mark_practice_aircraft(payload, decoded=decoded)
            return
        if message == CLAIM_FLIGHT_TUTORIAL_REWARD:
            if (
                self.scene_acknowledged
                and not self.role_selection_pending
                and self.server.active_handler(self.account, self.role_id) is self
                and not payload
            ):
                self.claim_flight_tutorial_reward()
            return
        if message == TOGGLE_FAST_FLIGHT and self.server.has_fast_flight:
            if (
                self.scene_acknowledged
                and not self.role_selection_pending
                and self.server.active_handler(self.account, self.role_id) is self
            ):
                self.change_fast_flight(payload, decoded=decoded)
            return
        if self.role_id is not None and self.role_id == self.server.auto_probe_role_id:
            if message == AUTO_COMBAT_UPDATE:
                self.journal_auto_state(catalog.single_values(message, payload, decoded=decoded))
                return
            if message == USE_SKILL:
                arguments = attack_arguments(catalog.single_values(message, payload, decoded=decoded))
                record(
                    "game_auto_probe_attack_attempt",
                    role_id=self.role_id,
                    target_id=arguments[1] if arguments is not None else None,
                )
        if message == SEND_WORLD_CHAT and (
            self.server.scene_players
            or self.server.world_chat_cooldown is not None
            or self.server.bigworld_chat is not None
        ):
            values = catalog.field_values(message, payload, decoded=decoded, nested=True)
            if values is None:
                return
            if content := values.get(1):
                if (
                    not content.isprintable()
                    or not content.strip()
                    or len(content.encode("utf-8")) > MAX_WORLD_CHAT_BYTES
                ):
                    return
            if (
                self.server.scene_players
                and (linked_chat := item_link_chat_request(values, GUILD_CHAT_CHANNEL)) is not None
            ):
                return self.prepare_item_link_chat(linked_chat, GUILD_CHAT_CHANNEL)
            if (
                self.server.scene_players
                and self.server.nearby_chat_radius is not None
                and (linked_chat := item_link_chat_request(values, NEARBY_CHAT_CHANNEL)) is not None
            ):
                return self.prepare_item_link_chat(linked_chat, NEARBY_CHAT_CHANNEL)
            if (
                self.server.scene_players
                and self.server.world_chat_cooldown is not None
                and (linked_chat := item_link_chat_request(values, WORLD_CHAT_CHANNEL)) is not None
            ):
                return self.prepare_item_link_chat(linked_chat, WORLD_CHAT_CHANNEL, sequence=sequence)
            if (
                self.server.loudspeaker_item_id is not None
                and (horn := plain_chat_request(values, LOUDSPEAKER_CHANNEL)) is not None
            ):
                return self.prepare_loudspeaker_chat(horn, sequence)
            if self.server.scene_players and (tell := tell_chat_request(payload, values=values)) is not None:
                self.deliver_addressed_chat(*tell, message=RECEIVE_WORLD_CHAT)
            elif self.server.scene_players and (team_chat := plain_chat_request(values, TEAM_CHAT_CHANNEL)) is not None:
                self.server.send_team_chat(self, team_chat[0])
            elif (
                self.server.scene_players
                and self.server.voice_input
                and (voice := voice_chat_request(values, TEAM_CHAT_CHANNEL)) is not None
            ):
                (content, _), file_id, duration = voice
                self.server.send_team_chat(self, content, recording=(file_id, duration))
            elif (
                self.server.scene_players and (guild_chat := plain_chat_request(values, GUILD_CHAT_CHANNEL)) is not None
            ):
                self.server.send_guild_chat(self, guild_chat[0])
            elif (
                self.server.scene_players
                and self.server.voice_input
                and (voice := voice_chat_request(values, GUILD_CHAT_CHANNEL)) is not None
            ):
                (content, _), file_id, duration = voice
                self.server.send_guild_chat(self, content, recording=(file_id, duration))
            elif (
                self.server.guild_horn
                and (
                    horn := plain_chat_request(
                        values,
                        GUILD_HORN_CHANNEL,
                        channel_parameter=GUILD_HORN_CHANNEL_PARAMETER
                        if self.server.guild_horn_item_id is not None
                        else None,
                    )
                )
                is not None
            ):
                if self.server.guild_horn_item_id is not None:
                    if (
                        sequence is None
                        or self.guild_horn_sequence is not None
                        and not 0 < (sequence - self.guild_horn_sequence) % (2**32) < 2**31
                    ):
                        return
                    self.guild_horn_sequence = sequence
                    return self.server.send_guild_chat(
                        self,
                        horn[0],
                        channel=GUILD_HORN_CHANNEL,
                        material_item_id=self.server.guild_horn_item_id,
                    )
                self.server.send_guild_chat(self, horn[0], channel=GUILD_HORN_CHANNEL)
            elif (
                self.server.nearby_chat_radius is not None
                and (nearby_chat := plain_chat_request(values, NEARBY_CHAT_CHANNEL)) is not None
            ):
                self.server.send_nearby_chat(self, nearby_chat[0])
            elif (
                (bigworld := self.server.bigworld_chat) is not None
                and bigworld.server_level >= bigworld.minimum_server_level
                and (chat := plain_chat_request(values, global_bigworld_chat.CHANNEL)) is not None
            ):
                return self.prepare_public_chat(
                    chat,
                    global_bigworld_chat.CHANNEL,
                    bigworld.cooldown_seconds,
                    minimum_level=bigworld.minimum_role_level,
                    sequence=sequence,
                )
            elif (
                self.server.world_chat_cooldown is not None
                and (chat := plain_chat_request(values, WORLD_CHAT_CHANNEL)) is not None
            ):
                return self.prepare_public_chat(
                    chat, WORLD_CHAT_CHANNEL, self.server.world_chat_cooldown, sequence=sequence
                )
            elif (
                self.server.voice_input
                and self.server.world_chat_cooldown is not None
                and (voice := voice_chat_request(values, WORLD_CHAT_CHANNEL)) is not None
            ):
                chat, file_id, duration = voice
                message_body = self.prepare_public_chat(
                    chat, WORLD_CHAT_CHANNEL, self.server.world_chat_cooldown, sequence=sequence
                )
                if message_body is not None:
                    index = next(self.server.voice_indices)
                    return PreparedWorldVoice(
                        message_body + command_type(RECEIVE_WORLD_CHAT)(f3=index, f4=duration).SerializeToString(),
                        index,
                        file_id,
                    )
            return
        if message == REQUEST_CHAT_VOICE and self.server.voice_input:
            self.send_voice_reference(payload, decoded=decoded)
            return
        if message == CHATLINK_DOWNLOAD and self.server.scene_players:
            if (
                self.scene_acknowledged
                and not self.role_selection_pending
                and self.server.active_handler(self.account, self.role_id) is self
            ):
                pair = world_chat_link_download_request(payload, decoded=decoded)
                if pair is not None and (stack := self.server.resolve_world_chat_link(self, pair)) is not None:
                    item = {"f1": stack.item_id, "f2": stack.guid, "f3": int(stack.bound), "f4": stack.quantity}
                    self.reply(CHATLINK_ITEM_DOWNLOAD, command_type(CHATLINK_ITEM_DOWNLOAD)(f1=item))
            return
        if message == global_chat_frames.SET_CHAT_FRAME:
            if self.server.chat_frame and self.scene_acknowledged:
                self.change_chat_frame(payload, decoded=decoded)
            return
        if message == ADD_FRIEND:
            if self.scene_acknowledged:
                self.change_friend_application(payload, decoded=decoded)
            return
        if message == REMOVE_FRIEND:
            if self.scene_acknowledged:
                self.remove_friend(payload, decoded=decoded)
            return
        if message in (ADD_BLACKLIST, REMOVE_BLACKLIST):
            if (
                self.scene_acknowledged
                and not self.role_selection_pending
                and self.server.active_handler(self.account, self.role_id) is self
            ):
                self.change_chat_block(message, payload, decoded=decoded)
            return
        if message == SEND_PERSONAL_CHAT and self.server.scene_players:
            self.send_personal_chat(payload, decoded=decoded)
            return
        if message == global_guild_signup.LEAVE_LOUNGE:
            if (
                self.scene_acknowledged
                and not self.role_selection_pending
                and not body
                and self.scene.class_id == global_guild_signup.LOUNGE
            ):
                self.leave_scene()
            return
        if (
            message in (global_guild_signup.REQUEST, global_guild_signup.AGREE, global_guild_signup.REFUSE)
            and self.server.scene_players
            and self.scene_acknowledged
            and not self.role_selection_pending
        ):
            return global_guild_signup.handle(self.server, self, message, payload)
        if (
            message
            in (
                global_party.INVITE,
                global_party.RESPOND,
                global_party.LEAVE,
                global_party.KICK_MEMBER,
                global_party.CHANGE_LEADER,
                global_party.REQUEST_JOIN,
                global_party.ACCEPT_JOIN_REQUEST,
                global_party.AUTO_TEAM_REQUEST,
                global_party.CHANGE_TARGET,
                global_party.CONVERT_TO_GROUP,
            )
            and self.server.scene_players
        ):
            self.server.update_team(self, message, payload, decoded=decoded)
            return
        if (
            message in (global_duels.START_DUEL, global_duels.DUEL_REPLY)
            and self.scene_acknowledged
            and self.scene.duel is not None
        ):
            self.server.update_duel(self, message, payload, decoded=decoded)
            return
        if message == REQUEST_CHAT_PLAYER_INFO and self.server.world_chat_cooldown is not None:
            self.send_chat_player_info(payload, decoded=decoded)
            return
        if message == global_constellation.UPGRADE_SLOT:
            if self.server.constellation is not None and self.scene_acknowledged and not self.role_selection_pending:
                self.upgrade_constellation(payload, sequence, decoded=decoded)
            return
        if message in (REQUEST_STAR_SHIFT, CONFIRM_STAR_SHIFT):
            if self.server.constellation is not None and self.scene_acknowledged and not self.role_selection_pending:
                self.shift_constellation(message, payload, decoded=decoded)
            return
        if message in (EQUIP_TITLE, UNEQUIP_TITLE):
            if (
                self.scene_acknowledged
                and (choice := title_choice_request(message, payload, decoded=decoded)) is not None
            ):
                with suppress(RuleError):
                    self.server.role_title_state(self.account, self.role_id, choice)
            return
        if message in (global_talismans.REQUEST, global_talismans.ACTIVATE):
            if (
                self.server.talismans
                and self.scene_acknowledged
                and not self.role_selection_pending
                and self.server.active_handler(self.account, self.role_id) is self
            ):
                self.talisman_request(message, payload, decoded=decoded)
            return
        if message in (EQUIP_ARTIFACT, UPGRADE_ARTIFACT, UPGRADE_ARTIFACT_SYNC):
            if self.server.artifacts is not None and self.scene_acknowledged and not self.role_selection_pending:
                if message == EQUIP_ARTIFACT:
                    self.equip_artifact(payload, decoded=decoded)
                elif message == UPGRADE_ARTIFACT:
                    self.upgrade_artifact(payload, decoded=decoded)
                else:
                    self.upgrade_artifact_sync(payload, decoded=decoded)
            return
        if message in (
            global_costumes.EQUIP_COSTUME,
            global_costumes.DYE_COSTUME,
            global_costumes.TOGGLE_COSTUME_VISIBILITY,
        ):
            if self.server.costumes_enabled and self.scene_acknowledged and not self.role_selection_pending:
                if message == global_costumes.EQUIP_COSTUME:
                    self.change_body_costume(payload, decoded=decoded)
                elif message == global_costumes.DYE_COSTUME:
                    self.dye_body_costume(payload, decoded=decoded)
                else:
                    self.toggle_body_costume(payload, decoded=decoded)
            return
        if message in (PUT_DEPOT_ITEM, TAKE_DEPOT_ITEM) and self.server.depot is not None and self.scene_acknowledged:
            self.transfer_depot_item(payload, deposit=message == PUT_DEPOT_ITEM)
            return
        if message in (SET_DEPOT_FLAG, QUICK_DEPOT_DEPOSIT):
            depot = self.server.depot
            if depot is not None and depot.group_levels and self.scene_acknowledged and not self.role_selection_pending:
                self.handle_quick_depot(message, payload)
            return
        if message in MARKET_REQUESTS and self.server.market is not None and self.scene_acknowledged:
            return self.trade_at_market(message, market_arguments(message, payload, decoded=decoded))
        if message == global_auction.GUILD_INFO_REQUEST:
            if self.server.test_guild_auction and self.scene_acknowledged and not self.role_selection_pending:
                self.view_guild_auction(payload, decoded=decoded)
            return
        if message == global_auction.LOT_REFRESH:
            if self.server.test_bid_credits is not None and self.scene_acknowledged and not self.role_selection_pending:
                self.refresh_auction_lot(payload, decoded=decoded)
            return
        if message == global_auction.ASK_HISTORY:
            if self.scene_acknowledged and not self.role_selection_pending and not payload:
                self.view_auction_history()
            return
        if (
            message == global_auction.BUY
            and self.server.test_guild_auction
            and self.server.test_bid_credits is not None
            and self.scene_acknowledged
            and not self.role_selection_pending
        ):
            request = global_auction.guild_bid_arguments(payload, decoded=decoded)
            if request is not None:
                self.bid_on_guild_auction(request)
                return
        if (
            message == global_auction.BUY
            and self.server.test_bid_credits is not None
            and self.scene_acknowledged
            and not self.role_selection_pending
        ):
            request = global_auction.world_bid_arguments(payload, decoded=decoded)
            if request is not None:
                self.bid_on_world_auction(request)
                return
        if message in global_auction.WORLD_REQUESTS and self.server.auction is not None and self.scene_acknowledged:
            self.use_world_auction(message, payload, decoded=decoded)
            return
        if (
            message
            in (
                SHOP_BUY,
                SHOP_SELL,
                SHOP_BUYBACK,
                MALL_BUY,
                EXCHANGE_BUY,
                TOKEN_SHOP_BUY,
                TOKEN_SHOP_BUY_COINS,
                limited_shop.BUY_COMMON_LIMIT_SHOP,
                global_currency_exchange.REQUEST,
                global_limit_shop.BUY,
            )
            and self.scene_acknowledged
        ):
            self.trade_at_store(message, payload, sequence, decoded=decoded)
            return
        if (
            message == limited_shop.REQUEST_COMMON_LIMIT_SHOP
            and self.server.common_limit_shop is not None
            and self.scene_acknowledged
        ):
            self.sync_common_limit_shop(payload, decoded=decoded)
            return
        if message == global_limit_shop.REQUEST:
            if not self.scene_acknowledged or self.role_selection_pending:
                diagnose_request(self.server, message, "scene_not_ready")
            elif payload:
                diagnose_request(self.server, message, "invalid_request")
            elif self.server.limit_shop is None:
                diagnose_request(self.server, message, "profile_disabled")
            else:
                self.sync_limit_shop()
                diagnose_request(self.server, message, accepted_transition="catalog_sent")
            return
        if message in (GATHER, MAKE, LIFE_SKILL_LEVEL_UP) and self.server.craft is not None and self.scene_acknowledged:
            self.use_life_skill(message, payload, sequence, decoded=decoded)
            return
        if message == global_decompose.ITEM_DECOMPOSE:
            if self.server.decomposition and self.scene_acknowledged and not self.role_selection_pending:
                self.decompose_bag_items(payload, decoded, sequence)
            return
        if message == ITEM_COMBINE and self.server.item_combine and self.scene_acknowledged:
            self.combine_bag_items(payload, sequence, decoded=decoded)
            return
        if message == global_sacred_books.COMPOSE_BOOK:
            if self.server.sacred_books and self.scene_acknowledged and not self.role_selection_pending:
                self.compose_sacred_book(payload, sequence, decoded=decoded)
            return
        if message in (global_sacred_books.ACTIVATE_BOOK, global_sacred_books.UPGRADE_BOOK):
            if self.server.sacred_books and self.scene_acknowledged and not self.role_selection_pending:
                self.change_sacred_book(message, payload, decoded=decoded)
            return
        if message == global_sacred_books.SET_BOARD_SLOT:
            if (
                self.server.sacred_book_first_slot_level is not None
                and not self.role_selection_pending
                and self.server.active_handler(self.account, self.role_id) is self
            ):
                self.change_sacred_book_first_slot(payload, decoded=decoded)
            return
        if message == global_achievements.CLAIM_ACHIEVEMENT_RECORD_REWARD:
            if self.server.achievement_reward_requests and self.scene_acknowledged and not self.role_selection_pending:
                self.claim_achievement_reward(catalog.only_argument(decoded, payload))
            return
        if message == global_achievements.CLAIM_ACHIEVEMENT_POINT_REWARD:
            if (
                self.server.achievement_point_rewards
                and self.scene_acknowledged
                and not self.role_selection_pending
                and self.server.active_handler(self.account, self.role_id) is self
            ):
                self.claim_achievement_point_reward(catalog.only_argument(decoded, payload))
            return
        if message == TOKEN_SHOP_REQUEST and self.server.token_shop is not None and self.scene_acknowledged:
            if not payload:
                self.sync_token_shop()
            return
        if (
            message in (ACTIVENESS_REQUEST, ACTIVENESS_CLAIM)
            and self.server.activeness is not None
            and self.scene_acknowledged
        ):
            if message == ACTIVENESS_REQUEST and not payload:
                self.sync_activeness(self.server.world.clock(), force=True)
            elif message == ACTIVENESS_CLAIM:
                self.claim_activeness(catalog.only_argument(decoded, payload))
            return
        if message in (gifts.CLAIM, gifts.ASK_INFO, gifts.ASK_STATUS):
            if (
                self.server.new_server_gift
                and self.scene_acknowledged
                and not self.role_selection_pending
                and exact_arguments(decoded, payload, gifts.VERSION)
            ):
                if message == gifts.ASK_INFO:
                    self.reply(gifts.SYNC_INFO, self.server.new_server_gift.info())
                else:
                    self.new_server_gift_status(claim=message == gifts.CLAIM)
            return
        if (
            message == global_daily_sign_in.CLAIM_DAILY_SIGN_IN
            and self.server.daily_sign_in
            and self.scene_acknowledged
        ):
            self.claim_daily_sign_in(catalog.only_argument(decoded, payload))
            return
        if message == lab_test_recharges.CLAIM_WEEKLY_REWARD:
            if self.server.weekly_recharge is not None and self.scene_acknowledged and not self.role_selection_pending:
                self.claim_weekly_recharge(payload, decoded=decoded)
            return
        if message == RECHARGE_CATALOG_REQUEST and self.scene_acknowledged:
            if not payload:
                self.reply(
                    RECHARGE_CATALOG_VISIBILITY,
                    command_type(RECHARGE_CATALOG_VISIBILITY)(f1=bool(self.server.recharge_catalog)),
                )
            return
        if message == RECHARGE_REQUEST:
            if (
                self.scene_acknowledged
                and not self.role_selection_pending
                and lab_test_recharges.is_ordinary_recharge_request(payload, decoded=decoded)
            ):
                self.reply(CENTRE_NOTICE, command_type(CENTRE_NOTICE)(f1="#{154533}"))
            return
        if message == MAIL_OPERATION and self.server.mail is not None and self.scene_acknowledged:
            self.update_mailbox(payload, decoded=decoded)
            return
        if (
            message == USE_SKILL
            and self.scene_acknowledged
            and (self.server.attacks or self.server.has_practice_tames or self.scene.ball_round_id is not None)
        ):
            self.use_skill(catalog.single_values(message, payload, decoded=decoded), sequence)
            return
        if message == STUCK and self.scene_acknowledged and self.server.recovery_cast_ms is not None:
            if catalog.single_values(message, payload, decoded=decoded) == {1: 2}:
                self.begin_recovery()
            else:
                diagnose_request(self.server, message, "invalid_request")
            return
        if message == BREAK_CURRENT_SKILL and self.scene_acknowledged:
            if not body and (cast := self.clear_pending_cast()) is not None:
                self.publish_cast_break(cast)
            return
        if message == ASSIGN_SKILL_BAR and self.server.skill_bars and self.scene_acknowledged:
            self.assign_skill_bar(payload, decoded=decoded)
            return
        if message == global_starplate.STARPLATE_ACTION and self.server.starplate is not None:
            if (
                self.scene_acknowledged
                and not self.role_selection_pending
                and self.server.active_handler(self.account, self.role_id) is self
            ):
                self.apply_starplate_action(payload, decoded=decoded)
            return
        if message == PRACTICE_SKILL_UPGRADE and self.server.has_practice_upgrades and self.scene_acknowledged:
            self.upgrade_practice_skill(payload, decoded=decoded)
            return
        if message == RESET_PRACTICE_SKILLS and self.server.has_practice_upgrades:
            if (
                not body
                and self.scene_acknowledged
                and not self.role_selection_pending
                and self.server.active_handler(self.account, self.role_id) is self
            ):
                self.reset_practice_skills()
            return
        if message == REQUEST_SEAMLESS_SCENE:
            if self.scene_acknowledged and (ride := self.airbus_ride) is not None:
                self.request_airbus_transfer(ride, payload, decoded=decoded)
            return
        if message == BEGIN_AIRBUS and self.server.airbus and self.scene_acknowledged:
            if self.airbus_ride is None:
                self.board_airbus(payload, decoded=decoded)
            elif self.airbus_ride.arrival is not None:
                self.advance_airbus(self.airbus_ride, payload, decoded=decoded)
            return
        if message == REQUEST_TOURNAMENT_LOTTERY and self.server.tournament_lottery is not None:
            if (
                body == EMPTY_TOURNAMENT_REQUEST
                and self.scene_acknowledged
                and not self.role_selection_pending
                and self.server.active_handler(self.account, self.role_id) is self
            ):
                self.claim_tournament_pearl()
            return
        if message in COPY_SCENE_EVENT_REQUESTS and self.scene_acknowledged:
            if (
                message == SCENE_TRIGGER
                and self.scene.class_id == MAZE_SCENE_CLASS
                and self.server.maze_phase_checkpoint is not None
                and exact_arguments(decoded, payload, 1, MAZE_START_TRIGGER)
            ):
                self.start_maze_phase()
            elif (
                message == SCENE_TRIGGER
                and self.scene.class_id == MAZE_SCENE_CLASS
                and exact_arguments(decoded, payload, 1, MAZE_LEAVE_TRIGGER)
                and (source := self.server.scenes.get(self.scene.exit_to)) is not None
                and source.practice_maze
            ):
                self.use_practice_maze(enter=False)
            else:
                self.advance_copy_event(message, payload)
            return
        if message == MOUNT_MARK:
            if self.scene_acknowledged and self.copy_mount is None:
                self.handle_mount_mark(payload, decoded=decoded)
            return
        if message in (MOUNT_MOUNT, MOUNT_UNMOUNT) and self.scene_acknowledged and self.copy_mount is None:
            self.handle_mount_request(payload, riding=message == MOUNT_MOUNT, decoded=decoded)
            return
        if message in MAP_REQUESTS and self.server.homestead_map and self.scene_acknowledged:
            connection = self.server.world.transaction() if self.server.home_scene is not None else nullcontext()
            with connection as database:
                response = map_reply(message, payload, database, decoded=decoded)
            if response is not None:
                self.reply(*response)
            return
        if message == SETTLE_HOME:
            if (
                self.server.homestead_map
                and self.server.home_scene is not None
                and self.scene_acknowledged
                and not self.role_selection_pending
            ):
                with self.server.world.transaction(write=True) as database:
                    claimed = settle_home(database, self.role_id, payload, decoded=decoded)
                if claimed:
                    self.reply(FREE_SETTLEMENT, command_type(FREE_SETTLEMENT)(f1=False))
            return
        if message in (OPEN_DECORATION, OPERATE_SCENE_BUILDING, UPGRADE_HOME_FUNCTION, WORKSHOP_BUILD):
            if (
                self.scene_acknowledged
                and not self.role_selection_pending
                and self.server.home_scene is not None
                and self.scene.class_id == self.server.home_scene.class_id
                and self.scene.instance == self.role_id
                and self.server.active_handler(self.account, self.role_id) is self
            ):
                profile = self.server.home_scene
                if message == OPEN_DECORATION:
                    if profile.home_furniture_id is not None or profile.home_workshop:
                        self.change_home_decoration(payload, decoded=decoded)
                elif message == WORKSHOP_BUILD:
                    if profile.home_workshop:
                        self.sync_home_layout(craft=payload, decoded=decoded)
                elif message == OPERATE_SCENE_BUILDING:
                    self.sync_home_layout(payload, decoded=decoded)
                elif self.server.home_scene.home_function_upgrade is not None:
                    self.upgrade_home_function(payload, decoded=decoded)
            return
        if message == ENTER_HOME and self.server.home_scene is not None:
            if (
                self.scene_acknowledged
                and not self.role_selection_pending
                and self.scene.class_id == self.server.scene.class_id
                and self.practice_aircraft is None
                and self.server.active_handler(self.account, self.role_id) is self
            ):
                self.enter_home(payload, decoded=decoded)
            return
        if message == global_jump.REPORT:
            self.handle_jump_report(payload, decoded=decoded)
            return
        if message not in (
            SELECT_ROLE,
            QUIT_GAME,
            ENTER_SCENE_OK,
            LEAVE_COPY_SCENE,
            ASK_SELF_ROLE_VIEW,
            MARRIAGE_PROCESS,
            ASK_WEDDING_LIST,
            CREATE_WEDDING,
            JOIN_WEDDING,
            EXIT_WEDDING,
            ENTER_MAZE,
            MOVE,
            MANUAL_LEVEL_UP,
            MISSION_ACCEPT,
            MISSION_COMMIT,
            MISSION_OPERATE_NPC,
            MISSION_ABANDON,
            MISSION_SPECIAL_OPERATE,
            MISSION_STATE_REQUEST,
            SORT_BAG,
            MERGE_ITEM,
            DISCARD_ITEM,
            USE_ITEM,
            EXCHANGE_REWARD_BOX,
            PICKUP_ITEM,
            global_auto_sell.SELECT,
            global_auto_sell.SAVE,
            EQUIP_ITEM,
            UNEQUIP_ITEM,
            START_KIT_PACK,
            PUT_KIT_PACK,
            TAKE_KIT_PACK,
            lab_refinement.REFINE_EQUIPMENT,
            lab_refinement.INHERIT_REFINEMENT,
            lab_gem_socket.OPERATE_GEM,
        ):
            if self.scene_acknowledged:
                reason = "profile_disabled" if message in MARKET_REQUESTS else "unsupported_command"
                diagnose_request(self.server, message, reason)
                if message not in self.unavailable_commands:
                    self.unavailable_commands.add(message)
                    record("game_route_unavailable", command=message)
            return
        if message == SELECT_ROLE:
            self.select_role(first_argument(decoded))
        elif message == QUIT_GAME and self.role_id is not None and exact_arguments(decoded, payload, QUIT_TO_ROLE_LIST):
            self.return_to_role_list()
        elif message == ENTER_SCENE_OK and self.role_id is not None:
            if self.scene_acknowledged and (ride := self.airbus_ride) is not None and ride.transfer_requested:
                if first_argument(decoded) == 1:
                    ride.early_ack = body
                return
            first_ack = False
            entry_bag = None
            role = self.server.role(self.account.id, self.role_id)
            if first_argument(decoded) == 1:
                with self.send_lock:
                    first_ack = not self.scene_acknowledged
                    self.scene_acknowledged = True
                    self.role_selection_pending = False
                    if first_ack and self.server.bag is not None:
                        self.entry_bag_updates = set()
                record("game_scene_acknowledged", role_id=self.role_id, scene=self.scene.class_id)
                if first_ack:
                    if self.restore_birth_intro_flag:
                        self.reply(
                            SYNC_COMMON_FLAGS, command_type(SYNC_COMMON_FLAGS)(f1=[BIRTH_INTRO_PLAYED], f2=[True])
                        )
                    self.sync_pre_season()
                    if self.scene.jump_landing is not None:
                        self.reply(
                            SYNC_CLIENT_MOVE_SERIAL, command_type(SYNC_CLIENT_MOVE_SERIAL)(f1=self.client_move_serial)
                        )
                    if self.server.home_scene is not None and self.scene.class_id == self.server.home_scene.class_id:
                        self.sync_home_layout()
                    phase = victory = None
                    copy_quest = self.server.copy_event_quests.get(self.scene.class_id)
                    if copy_quest is not None:
                        with self.server.world.transaction() as database:
                            phase = current_copy_event(database, self.role_id, copy_quest.mission_id)
                            if copy_quest.copy_scene.victory_exit_seconds is not None:
                                deadline = self.server.copy_result_until(database, self.role_id, copy_quest)
                                if deadline is not None:
                                    victory = CopyVictory(copy_quest, deadline)
                    if phase is not None and copy_quest.copy_scene.time_limit_seconds is not None:
                        now = self.server.world.clock()
                        self.story_deadline = self.server.start_story_timer(self.role_id, copy_quest, now)
                        if self.story_timeout_due(now):
                            self.expire_story(now)
                            if not self.scene_acknowledged:
                                return
                            phase = None
                        else:
                            self.reply(COPY_SCENE_LEFT_TIME, command_type(COPY_SCENE_LEFT_TIME)(f1=self.story_deadline))
                    if victory is not None:
                        self.copy_victory = victory
                        now = self.server.world.clock()
                        if self.copy_victory_due(now) and self.finish_copy_victory(now):
                            return
                        self.publish_copy_victory(victory)
                    elif role is not None and self.scene.copy_deadline is not None:
                        self.reply(
                            COPY_SCENE_LEFT_TIME, command_type(COPY_SCENE_LEFT_TIME)(f1=self.scene.copy_deadline)
                        )
                    if role is not None and (floor := self.scene.solo_floor):
                        self.reply(global_solo_floor.SYNC, floor.sync())
                        if floor.doors:
                            with self.server.world.transaction() as database:
                                if self.floor_cleared(database, role):
                                    self.publish_floor_doors(floor)
                    elif role is not None and role["level"] >= global_solo_floor.MIN_LEVEL:
                        destination = self.active_solo_floor()
                        if destination and destination.solo_floor.season_id is not None:
                            self.reply(global_solo_floor.SYNC, destination.solo_floor.season_snapshot(role["level"]))
                    if role is not None:
                        self.sync_abyssal_floor()
                        self.sync_heavenfall(role)
                    if phase is not None and victory is None:
                        copy = copy_quest.copy_scene
                        early_announcement = phase == 0 and copy.announce_first_event_on_assignment
                        self.publish_copy_event(copy, phase, include_start=not early_announcement)
                    environment_id = self.scene.environment_id
                    if environment_id is not None:
                        self.reply(ENTER_COPY_ENVIRONMENT, command_type(ENTER_COPY_ENVIRONMENT)(f1=environment_id))
                        record(
                            "game_environment_sent",
                            role_id=self.role_id,
                            scene=self.scene.class_id,
                            environment_id=environment_id,
                        )
                    if self.server.artifacts is not None and role is not None:
                        with self.server.world.transaction() as database:
                            snapshot = self.server.artifacts.snapshot(database, self.role_id)
                            sync = self.server.artifacts.sync_snapshot(database, self.role_id)
                        self.reply(ARTIFACT_PACK, snapshot)
                        if sync is not None:
                            self.reply(ARTIFACT_SYNC_DATA, sync)
                    if copy_quest is None:
                        self.publish_scene_npcs()
                    if self.server.market is not None and self.scene.class_id == self.server.market.scene_class:
                        with self.server.world.transaction() as database:
                            stalls = open_markets(database)
                        for stall in stalls:
                            self.publish_market_stall(stall)
                    if role is not None:
                        self.sync_practice_battle(role)
                        self.sync_combat_skills(role)
                    if self.server.bag is not None:
                        entry_bag = self.sync_bag()
                        if self.server.wardrobe_enabled:
                            skins = self.sync_mount_wardrobe(int(self.server.world.clock()))
                            auto_mount = next((skin.auto_mount_id for skin in skins if skin.auto_mount_id), 0)
                            if self.copy_mount is None and (
                                auto_mount
                                or any(
                                    item.mount_skin and item.mount_skin.auto_mount_id
                                    for item in self.server.bag.items.values()
                                )
                            ):
                                selected = self.selected_mount_skin
                                current = (
                                    selected.auto_mount_id if selected is not None and selected.riding else NO_MOUNT
                                )
                                self.reply(MOUNT_COLLECTED_FLAG, mount_collected(auto_mount, current))
                            mount_charm = sum(skin.charm_value for skin in skins)
                            charm = self.server.wardrobe_charm(self.role_id, mount_charm=mount_charm)
                            if auto_mount or charm != mount_charm:
                                self.reply(SYNC_CHARM, charm_sync(charm))
                    if self.server.sacred_books and role is not None:
                        first_slot_level = self.server.sacred_book_first_slot_level
                        board = b""
                        with self.server.world.transaction() as database:
                            books = global_sacred_books.active_books(database, self.role_id, self.server.sacred_books)
                            if first_slot_level is not None and role["level"] >= first_slot_level:
                                board = global_sacred_books.first_slot_snapshot(
                                    database,
                                    self.role_id,
                                    self.server.sacred_books,
                                )
                        self.reply(global_sacred_books.BOOK_MASTER_INFO, global_sacred_books.book_master_info(books))
                        if first_slot_level is not None:
                            self.reply(global_sacred_books.BOARD_SETUP, board)
                    if self.server.meridians is not None and role is not None:
                        profile = self.server.meridians
                        snapshot = global_meridians.sync_payload()
                        if role["level"] >= profile.min_role_level:
                            with self.server.world.transaction() as database:
                                snapshot = global_meridians.manual_snapshot(
                                    database, self.role_id, profile, sync_type=global_meridians.INITIAL_SYNC
                                )
                        self.reply(global_meridians.SYNC, snapshot)
                    if self.server.craft is not None and role is not None:
                        self.sync_life_skills(role)
                    if self.server.wallet_defaults:
                        with self.send_lock:
                            with self.server.world.transaction() as database:
                                balances = {
                                    currency: wallet_balance(database, self.role_id, currency, initial)
                                    for currency, initial in sorted(self.server.wallet_defaults.items())
                                }
                                if self.server.mail is not None and YUANBAO not in balances:
                                    ordinary_ingots = wallet_balance(database, self.role_id, YUANBAO, None)
                                    if ordinary_ingots is not None:
                                        balances[YUANBAO] = ordinary_ingots
                                contribution = (
                                    contribution_balance(database, self.role_id, self.server.starting_contribution)
                                    if self.server.guild_training is not None
                                    else None
                                )
                            self.publish_wallet(balances, contribution=contribution, send_locked=True)
                    self.sync_limit_shop()
                    world_now = self.server.world.clock()
                    self.sync_exchange_count(world_now)
                    self.sync_activeness(world_now)
                    self.sync_daily_sign_in(world_now)
                    if self.server.new_server_gift:
                        self.new_server_gift_status()
                    self.sync_weekly_recharge(self.server.world.clock())
                    if self.server.recharge_catalog:
                        self.reply(SYNC_RECHARGE_DATA, command_type(SYNC_RECHARGE_DATA)(f36=True))
                    if self.server.mail is not None:
                        self.sync_mail()
                    if self.server.market is not None and self.scene.class_id == self.server.market.scene_class:
                        self.reply(MY_MARKET_INFO, self.market_snapshot(int(world_now)))
            if first_ack and self.practice_aircraft is not None:
                self.reply(FLIGHT_DATA, flight_data(self.role_id, True, self.position, self.practice_aircraft))
            if (
                first_ack
                and role is not None
                and (profile := self.scene.practice_flight) is not None
                and profile.tutorial_reward is not None
                and role["profession"] == profile.profession
            ):
                with self.server.world.transaction() as database:
                    claimed = flight_tutorial_claimed(database, self.role_id)
                self.reply(SYNC_FLIGHT_TUTORIAL_REWARD, command_type(SYNC_FLIGHT_TUTORIAL_REWARD)(f1=bool(claimed)))
            if first_ack and role is not None and (constellation := self.server.constellation) is not None:
                with self.server.world.transaction() as database:
                    ranks = constellation.slot_ranks(database, self.role_id)
                    snapshot = constellation.snapshot(database, role, ranks)
                self.reply(global_constellation.PLANET_INFO, snapshot)
            self.sync_attributes(role)
            if first_ack and role is not None:
                if self.server.starplate is not None:
                    self.sync_starplate(role)
                if self.server.partnership_snapshots:
                    self.sync_partnership()
                if self.server.mount_spirit_mission:
                    self.offer_mount_spirit(role)
                    self.sync_mount_spirit()
                if self.server.eidolon_roster:
                    self.sync_eidolon_pack()
                if self.server.eidolon_missions:
                    self.sync_eidolon()
                self.sync_fate_level(role, snapshot=True)
                if (formation := self.server.card_formation) is not None and self.role_id == formation.role_id:
                    self.sync_card_formation()
                if self.scene.maze_phase_checkpoint is not None:
                    self.sync_maze_phase()
                self.sync_practice_life_state(role)
                if self.server.has_practice_counter_buffs:
                    self.sync_practice_counter_buff(int(self.server.world.clock() * 1000))
                self.sync_achievement_level(role, snapshot=True)
            if (
                self.server.missions
                and role is not None
                and self.scene_acknowledged
                and (not self.mission_list_sent or (first_ack and self.server.has_mission_timers))
            ):
                self.sync_missions(send_list=not self.mission_list_sent)
            if first_ack and role is not None:
                if self.server.mission_function_unlocks or self.server.heavenfall_tower:
                    self.sync_mission_function_unlocks(role, snapshot=True)
                if self.server.mission_function_unlocks and self.server.pneuma:
                    with self.server.world.transaction() as database:
                        if update := global_pneuma.card_update(database, role):
                            self.reply(global_pneuma.SYNC_PNEUMA, update)
            if first_ack and role is not None:
                if self.server.reputation:
                    with self.server.world.transaction() as database:
                        if update := global_reputation.sync(database, self.role_id, self.server.world.clock()):
                            self.reply(global_reputation.SYNC, update)
                if self.server.scene_players:
                    visual = self.server.weapon_visual(self.role_id)
                    parent = None
                    if (
                        self.server.group_admission
                        and self.scene.class_id in self.server.visit_maps
                        and self.scene.class_id != global_phoenix.DESTINATION
                    ):
                        with self.server.world.transaction() as database:
                            root = self.server.assigned_copy(database, role)
                            if root is not None and root.copy_progress:
                                parent = root
                    self.set_scene_player(ScenePlayer(self.scene, dict(role), visual, parent))
                    self.server.publish_practice_score(self.scene, listener=self)
                    if self.scene.ball_round_id is not None:
                        self.sync_cuju_score(self.scene.ball_round_id)
                if self.server.scene_players or self.server.guild_training is not None or self.server.league_ranking_ui:
                    self.publish_current_guild()
                if self.server.guild_alliance_propose and self.server.guild_alliance_accept:
                    self.publish_pending_alliances(self.role_id)
                if self.server.scene_players:
                    self.server.refresh_team(self.role_id)
                    self.server.refresh_team_invite(self)
            if first_argument(decoded) == 1 and self.scene.arrival_only:
                self.complete_arrival_missions()
            if first_ack:
                if entry_bag is not None:
                    with self.send_lock:
                        pending_bag_updates = bool(self.entry_bag_updates)
                        if not pending_bag_updates:
                            self.entry_bag_updates = None
                    if pending_bag_updates:
                        self.publish_bag_slots(entry_bag, recipient_id=self.role_id, entry_refresh=True)
                if role is not None:
                    self.sync_tournament_lottery_option()
                    self.set_friend_presence(self.role_id)
                self.refresh_entry_friend_list()
        elif message == LEAVE_COPY_SCENE and not payload and self.scene_acknowledged:
            self.leave_scene()
        elif message == ENTER_MAZE and not payload and self.scene.practice_maze:
            self.use_practice_maze(enter=True)
        elif message == ASK_SELF_ROLE_VIEW and not payload and self.role_id is not None:
            role = self.server.role(self.account.id, self.role_id)
            if role is not None:
                self.send_role_view(role)
        elif (
            message == MARRIAGE_PROCESS
            and self.role_id is not None
            and self.scene_acknowledged
            and not self.role_selection_pending
            and self.server.partnership_snapshots
        ):
            self.change_partnership(payload, decoded=decoded)
        elif (
            message == ASK_WEDDING_LIST
            and not payload
            and self.role_id is not None
            and self.scene_acknowledged
            and not self.role_selection_pending
            and self.server.partnership_snapshots
            and self.server.world.partnership_appointment is not None
        ):
            self.send_wedding_list()
        elif (
            message == CREATE_WEDDING
            and self.server.wedding_route is not None
            and self.scene_acknowledged
            and not self.role_selection_pending
        ):
            self.book_free_wedding(payload, decoded=decoded)
        elif (
            message in (JOIN_WEDDING, EXIT_WEDDING)
            and self.server.wedding_route is not None
            and not self.role_selection_pending
            and self.server.active_handler(self.account, self.role_id) is self
        ):
            self.change_wedding_scene(payload, entering=message == JOIN_WEDDING, decoded=decoded)
        elif (
            message == MANUAL_LEVEL_UP
            and exact_arguments(decoded, payload, 0)
            and self.role_id is not None
            and self.scene_acknowledged
        ):
            role = self.server.advance_level(self.account.id, self.role_id)
            if role is not None:
                self.publish_level(role)
                self.sync_fate_level(role)
                self.sync_attributes(role)
                self.sync_mission_function_unlocks(role)
                if self.server.level_gate is not None:
                    self.send_role_view(role)
        elif message == MOVE and self.role_id is not None and (self.scene_acknowledged or len(self.server.scenes) == 1):
            self.move(payload, decoded=decoded)
        elif message in (MISSION_ACCEPT, MISSION_COMMIT):
            if self.server.missions:
                self.mission_request(message, payload)
            else:
                diagnose_request(self.server, message, "mission_not_found")
        elif message == MISSION_OPERATE_NPC:
            self.talk_to_mission_npc(payload, decoded)
        elif message == MISSION_ABANDON and self.server.missions:
            self.abandon_mission(payload)
        elif message == MISSION_SPECIAL_OPERATE and self.scene_acknowledged:
            if (mission_id := requested_mission_id(payload, message)) is not None:
                self.enter_mission_copy_scene(mission_id)
        elif message == MISSION_STATE_REQUEST and self.scene_acknowledged and self.role_id is not None:
            self.complete_mission_interaction(payload)
        elif (
            message in (global_auto_sell.SELECT, global_auto_sell.SAVE)
            and self.scene_acknowledged
            and self.server.bag is not None
        ):
            self.update_auto_sell(message, payload)
        elif (
            message == SORT_BAG
            and self.scene_acknowledged
            and self.server.bag is not None
            and (request := backpack_sort_request(payload)) is not None
        ):
            self.sort_backpack(*request)
        elif message == MERGE_ITEM and self.scene_acknowledged and self.server.bag is not None:
            self.merge_bag_item(payload)
        elif message == DISCARD_ITEM and self.scene_acknowledged and self.server.bag is not None:
            self.discard_bag_item(payload)
        elif message == USE_ITEM and self.scene_acknowledged and self.server.bag is not None:
            self.use_bag_item(payload)
        elif (
            message == EXCHANGE_REWARD_BOX
            and self.scene_acknowledged
            and self.server.bag is not None
            and self.server.bag.reward_box is not None
        ):
            self.exchange_reward_box(payload, sequence, decoded=decoded)
        elif message == PICKUP_ITEM and self.scene_acknowledged and self.server.bag is not None:
            self.pickup_item(payload, decoded=decoded)
        elif message in (EQUIP_ITEM, UNEQUIP_ITEM) and self.scene_acknowledged and self.server.bag is not None:
            self.change_equipment(payload, equip=message == EQUIP_ITEM, decoded=decoded)
        elif (
            message in (START_KIT_PACK, PUT_KIT_PACK, TAKE_KIT_PACK)
            and self.scene_acknowledged
            and self.server.bag is not None
        ):
            self.handle_kit_pack(message, payload, decoded=decoded)
        elif message == lab_refinement.REFINE_EQUIPMENT and self.scene_acknowledged and self.server.bag is not None:
            self.refine_equipment(payload, sequence, decoded=decoded)
        elif message == lab_refinement.INHERIT_REFINEMENT and self.scene_acknowledged and self.server.bag is not None:
            self.inherit_refinement(payload, decoded=decoded)
        elif message == lab_gem_socket.OPERATE_GEM and self.scene_acknowledged and self.server.native_role_socket:
            self.inlay_role_gem(payload, decoded=decoded)

    def personal_contact(self, npc):
        """Resolve a recipient from this role's persisted mission stage.

        Args:
            npc: Immutable scene actor before any personal route change.

        Returns:
            The same actor at its role-specific location, or the public actor.
        """
        binding = self.server.relocated_contacts.get((self.scene.class_id, npc.data_id))
        if not binding:
            return npc
        quest, _ = binding
        with self.server.world.transaction() as database:
            moved = mission_stage(database, self.role_id, quest.mission_id) is not None
        return replace(npc, position=quest.turn_in_npc.area.position) if moved else npc

    def refresh_recipient(self, quest):
        """Refresh one actor for the role that accepted or abandoned its route.

        Args:
            quest: Mission whose acceptance state just changed.
        """
        if self.scene.class_id != quest.scene_class:
            return
        _, actor = self.server.relocated_contacts[quest.scene_class, quest.turn_in_npc.data_id]
        self.reply(DELETE_OBJECT, command_type(DELETE_OBJECT)(f1=actor.server_id))
        self.reply(CREATE_NPC, npc_message(self.personal_contact(actor)))

    def publish_scene_npcs(self, *, npc_ids=None):
        """Publish the current scene's NPCs with their saved combat state.

        Both scene entry and event updates restore saved health. A single
        map can host several practice battles. Only send the active battle's
        targets so the client can select an opponent it can actually hit.

        Args:
            npc_ids: Actor IDs to publish, or None for the full scene.

        Raises:
            OSError: An update could not be sent to the client.
        """
        health = {}
        inactive_battles = set()
        if self.server.combat_targets:
            with self.server.world.transaction() as database:
                health = self.server.target_health(database, self.role_id, self.scene)
                inactive_battles = {
                    mission_id
                    for mission_id in self.server.copy_battle_missions.get(self.scene.class_id, ())
                    if mission_stage(database, self.role_id, mission_id) != ACCEPTED
                }
        for npc in self.scene.npcs:
            if npc.server_id == self.role_id or (npc_ids is not None and npc.server_id not in npc_ids):
                continue
            target = self.server.combat_targets.get((self.scene.class_id, npc.server_id))
            if target is None:
                self.reply(CREATE_NPC, npc_message(self.personal_contact(npc)))
            elif (
                target.shared_respawn_ms is None
                and target.requires_mission not in inactive_battles
                and target.available(health)
                and (hp := min(target.hp, health.get(npc.server_id, target.hp))) > 0
            ):
                self.reply(CREATE_NPC, npc_message(npc, hp=hp, max_hp=target.hp))

    def sync_shared_targets_locked(self, occupied_ids):
        """Publish the latest shared targets for the acknowledged scene.

        The caller holds the send lock and has retired departed players. Clear
        colliding NPC objects before new players are announced on the same IDs.

        Args:
            occupied_ids: Live player IDs in this room, including the receiver.

        Returns:
            The winning scene entry and pending result for an automatic claim, or None.
        """
        player = self.scene_player
        if self.scene.copy_progress and self.server.group_admission and self.scene.class_id in self.server.visit_maps:
            with self.server.world.transaction() as database:
                role = owned_role(database, self.account.id, self.role_id)
                room = self.server.assigned_copy(database, role)
            if room is None or (room.class_id, room.instance) != (self.scene.class_id, self.scene.instance):
                self.copy_result_sent = True
                return None
        expired = self.group_copy_timeout_due(self.server.world.clock()) if self.scene.copy_progress else False
        targets = self.server.shared_target_snapshot(self.scene, settle=expired)
        for npc, wire_id, current in targets:
            previous_id, previous = self.visible_shared_targets.get(npc.server_id, (None, None))
            visible = current.visible and wire_id is not None and wire_id not in occupied_ids
            same_life = previous is not None and previous_id == wire_id and previous.generation == current.generation
            if previous is not None and (not same_life or not visible):
                self.write_reply(DELETE_OBJECT, command_type(DELETE_OBJECT)(f1=previous_id), expected_player=player)
            if not visible:
                self.visible_shared_targets.pop(npc.server_id, None)
                continue
            if same_life:
                if previous != current:
                    state = command_type(TARGET_HP)(f1=wire_id, f2=current.hp).SerializeToString()
                    self.write_reply(TARGET_HP, state, expected_player=player)
            else:
                state = npc_message(replace(npc, server_id=wire_id), hp=current.hp, max_hp=current.max_hp)
                self.write_reply(CREATE_NPC, state, expected_player=player)
            self.visible_shared_targets[npc.server_id] = wire_id, current
        if self.scene.copy_progress:
            cleared = shared_defeat_count(state for _, _, state in targets)
            if cleared != self.visible_copy_progress:
                self.visible_copy_progress = cleared
                body = command_type(COPY_SCENE_PROGRESS)(
                    f1=cleared, f2=len(targets), f3=self.scene.class_id, f4=self.scene.copy_deadline, f5=False
                )
                self.write_reply(COPY_SCENE_PROGRESS, body, expected_player=player)
            won = bool(targets) and cleared == len(targets)
            if not self.copy_result_sent and (won or expired):
                return self.publish_copy_result_locked(self.scene, won)
        return None

    def publish_copy_result_locked(self, room, won):
        """Publish the outcome of the admission room even on a secondary floor.

        Args:
            room: Shared instance that owns the deadline and reward.
            won: Whether the group cleared all targets in time.

        Returns:
            The player and result to send after the automatic claim, or None.
        """
        remaining_ms = room.copy_deadline * 1000 - int(self.server.world.clock() * 1000)
        remaining_ms = min(global_party.INT32_MAX, max(0, remaining_ms)) if won else 0
        result = command_type(COPY_SCENE_RESULT)(f1=int(won), f2=room.class_id, f11=remaining_ms)
        self.copy_result_sent = True
        if won and room.copy_reward and room.copy_reward.get("grant_on_clear"):
            return self.scene_player, result
        self.write_reply(COPY_SCENE_RESULT, result, expected_player=self.scene_player)
        return None

    def group_copy_timeout_due(self, now):
        """Check the shared deadline for this room or any of its floors."""
        player = self.scene_player
        if not self.scene_acknowledged or player is None or self.copy_result_sent:
            return False
        room = player.parent_copy or player.scene
        return room.copy_progress and now >= room.copy_deadline

    def sync_ground_drops_locked(self):
        """Reconcile party membership and timed pickup access for the current room."""
        player = self.scene_player
        now = self.server.world.clock()
        drops = []
        with self.server.world.transaction() as database:
            if self.scene.party_ground_loot:
                drops.extend(load_ground_drops(database, self.role_id, self.scene, party=True, now=now))
            if self.server.public_ground_items:
                profile = self.server.bag if player.room == player.assignment else None
                drops.extend(load_ground_drops(database, self.role_id, self.scene, now=now, public_profile=profile))
        current = {drop.obj_id for drop in drops}
        for obj_id in sorted(self.visible_party_drops - current):
            self.write_reply(DELETE_OBJECT, command_type(DELETE_OBJECT)(f1=obj_id), expected_player=player)
        for drop in drops:
            if drop.obj_id not in self.visible_party_drops:
                self.write_reply(DROP_ITEM_INFO, drop.packet(), expected_player=player)
        self.visible_party_drops = current

    def sync_practice_battle(self, role):
        """Send the active battle snapshot for a match without scoring.

        Scored matches synchronize their start, score and result together.

        Args:
            role: Authenticated role with its saved scene.
        """
        admission = self.server.practice_battles.get(self.scene.class_id)
        if admission is None or admission.battle.score_target is not None or role["scene_class"] != self.scene.class_id:
            return
        now = int(self.server.world.clock())
        if not 0 <= now < admission.battle.deadline:
            return
        with self.server.world.transaction() as database:
            if not self.server.practice_player(database, self.scene, admission, role["id"]):
                return
        reverse = admission.second_side_first(role["id"])
        self.reply(PRACTICE_BATTLE_START, admission.battle.packet(now, second_side_first=reverse))

    def practice_result_due(self, now):
        """Check whether the current entry needs a finished match snapshot.

        Args:
            now: World clock in seconds.

        Returns:
            Whether an invited scene player has reached the scoring deadline.
        """
        player = self.scene_player
        if player is None or player is self.practice_result_player or not self.scene_acknowledged:
            return False
        admission = self.server.practice_scoring.get(player.scene.class_id)
        if admission is None or player.role["id"] not in admission.role_ids:
            return False
        if now < admission.battle.deadline and not admission.battle.finish_on_target:
            return False
        with self.server.world.transaction() as database:
            if not self.server.practice_player(database, player.scene, admission, player.role["id"]):
                return False
            if now >= admission.battle.deadline:
                return True
            return (
                battle_store.winner(database, (player.scene.class_id, player.scene.instance, admission.battle.start_at))
                is not None
            )

    def sync_combat_skills(self, role):
        """Publish learned skills and panel bindings with their active IDs.

        Args:
            role: Selected role whose profession and saved ranks define the panel.
        """
        if role["id"] == self.server.empty_probe_skills_role_id:
            self.reply(SYNC_SKILLS, b"")
            self.reply(SYNC_SKILL_BAR, command_type(SYNC_SKILL_BAR)(f1=[-1] * SKILL_BAR_SIZE))
            return
        if self.scene.ball_round_id is not None and self.scene.shoot_at_opposing_goal:
            slots = [-1] * SKILL_BAR_SIZE
            slots[1 : 1 + len(BALL_SKILLS)] = BALL_SKILLS
            self.reply(
                SYNC_SKILLS, b"".join(known_skill_message(skill, index) for index, skill in enumerate(BALL_SKILLS))
            )
            self.reply(SYNC_SKILL_BAR, skill_bar_message(slots, {}))
            return
        attack = self.server.basic_attack_for(role)
        profile = self.server.skill_bars.get(role["profession"])
        basic_skill = attack.skill_id if attack is not None else -1
        if profile is not None:
            with self.server.world.transaction() as database:
                if profile.unlocked(database, self.role_id):
                    ranks = load_practice_skill_ranks(database, self.role_id, profile)
                    active_ids = profile.active_skill_ids(ranks)
                    bar = skill_bar_slots(database, self.role_id, profile, basic_skill, active_ids.values())
                    levels = profile.known_skills | ranks
                else:
                    profile = None
        if profile is None:
            if attack is not None:
                self.reply(SYNC_SKILLS, known_skill_message(attack.skill_id, 0))
                self.reply(SYNC_SKILL_BAR, command_type(SYNC_SKILL_BAR)(f1=[attack.skill_id]))
            return
        known_skills = ((basic_skill, 1),) if basic_skill > 0 else ()
        known_skills += tuple((profile.skill_id_at_rank(skill, level), level) for skill, level in levels.items())
        self.reply(
            SYNC_SKILLS,
            b"".join(known_skill_message(skill, index, level) for index, (skill, level) in enumerate(known_skills)),
        )
        self.reply(SYNC_SKILL_BAR, skill_bar_message(bar, active_ids))

    def upgrade_practice_skill(self, payload, *, decoded=None):
        """Learn or upgrade an explicitly configured local skill.

        The rank and its configured costs are saved before publishing either
        the new skill state or the resulting balances.

        Args:
            payload: Encoded request containing the skill ID and active form.
            decoded: Optional request model from the dispatcher.

        Raises:
            storage_errors.IntegrityError: A balance or the new rank could not be saved.
        """
        skill = practice_skill_upgrade_argument(payload, decoded=decoded)
        if skill is None or self.role_id == self.server.empty_probe_skills_role_id:
            return
        with self.server.world.transaction(write=True) as database:
            role = owned_role(database, self.account.id, self.role_id)
            if role is None or not role["hp"] or self.server.basic_attack_for(role) is None:
                return
            profile = self.server.skill_bars.get(role["profession"])
            if profile is None or not profile.unlocked(database, self.role_id):
                return
            ranks = load_practice_skill_ranks(database, self.role_id, profile)
            if ranks.get(skill + 1) == 0:
                save_practice_skill_learn(database, self.role_id, skill + 1)
                attributes = None
            elif (upgrade := profile.practice_upgrades.get(skill)) is not None and ranks.get(skill, 1) == 1:
                attributes = self.buy_practice_skill_rank(database, role, skill, upgrade)
                if attributes is None:
                    return
            else:
                return
        if attributes is None:
            record("game_practice_skill_learned", role_id=self.role_id, skill_id=skill + 1, rank=1)
        else:
            record("game_practice_skill_upgraded", role_id=self.role_id, skill_id=skill, rank=2)
            self.reply(SYNC_ATTRIBUTES, encode_attributes(attributes))
        self.sync_combat_skills(role)

    def buy_practice_skill_rank(self, database, role, skill, upgrade):
        """Save the second rank and its costs in the active transaction.

        Args:
            database: Open game database transaction.
            role: Selected role whose Spirit balance can be spent.
            skill: Canonical rank-one skill ID.
            upgrade: Configured effect and cost for the second rank.

        Returns:
            Attributes to publish after saving, or None if either cost cannot be paid.

        Raises:
            storage_errors.IntegrityError: A cost or the new rank could not be saved.
        """
        balance = wallet_balance(database, self.role_id, SILVER_COIN, self.server.wallet_defaults[SILVER_COIN])
        if balance < upgrade.silver_cost:
            record(
                "game_practice_skill_upgrade_denied", role_id=self.role_id, skill_id=skill, reason="insufficient_silver"
            )
            return None
        spirit = (role["skill_soul"] or 0) - upgrade.spirit_cost
        if spirit < 0:
            record(
                "game_practice_skill_upgrade_denied", role_id=self.role_id, skill_id=skill, reason="insufficient_spirit"
            )
            return None
        remaining = balance - upgrade.silver_cost
        save_wallet_balance(database, self.role_id, SILVER_COIN, remaining)
        if upgrade.spirit_cost:
            role_store.save_pill_balance(database, self.role_id, "skill_soul", spirit)
        save_practice_skill_rank(database, self.role_id, skill)
        attributes = {1: self.role_id, WALLET_FIELDS[SILVER_COIN]: remaining}
        if upgrade.spirit_cost:
            attributes[SKILL_SOUL_FIELD] = spirit
        return attributes

    def reset_practice_skills(self):
        """Publish the new skill and backpack state after a committed authored reset.

        Raises:
            storage_errors.IntegrityError: A reset write failed and was rolled back.
        """
        if self.role_id == self.server.empty_probe_skills_role_id:
            return
        with self.server.world.transaction(write=True) as database:
            role = owned_role(database, self.account.id, self.role_id)
            if role is None or not role["hp"] or self.server.basic_attack_for(role) is None:
                return
            profile = self.server.skill_bars.get(role["profession"])
            if profile is None or profile.reset_item_id is None or not profile.unlocked(database, self.role_id):
                return
            slots = reset_practice_skill_ranks(database, self.role_id, profile)
        if slots is not None:
            self.publish_bag_slots(slots)
            self.sync_combat_skills(role)

    def journal_auto_state(self, values):
        """Record the selected probe role's reported Auto state."""
        if values and 1 in values and all(value in (0, 1) for value in values.values()):
            record("game_auto_probe_state", role_id=self.role_id, active=bool(values[1]))

    def assign_skill_bar(self, payload, *, decoded=None):
        """Update a single slot or restore the profile's default skill layout.

        Replace hidden saved assignments in the same transaction so the
        previous configuration can be restored if the new assignment fails.
        A profile can also allow moves from a visible editable slot. Resolve
        the requested ID under the same lock used to save its canonical binding.
        An opted-in full reset clears saved overrides for the selected character.

        Args:
            payload: Protobuf body containing the requested slot and skill.
            decoded: Optional request model from the dispatcher.

        Raises:
            storage_errors.IntegrityError: The new assignment was not saved.
        """
        if self.role_id == self.server.empty_probe_skills_role_id or (
            self.scene.ball_round_id is not None and self.scene.shoot_at_opposing_goal
        ):
            return
        arguments = skill_bar_arguments(payload, decoded=decoded)
        if arguments is None:
            return
        role = self.server.role(self.account.id, self.role_id)
        if role is None:
            return
        slot, skill_id, restore_defaults = arguments
        profile = self.server.skill_bars.get(role["profession"])
        if profile is None or (restore_defaults and not profile.allow_quick_config):
            return
        attack = self.server.basic_attack_for(role)
        basic_skill = attack.skill_id if attack is not None else -1
        with self.server.world.transaction(write=True) as database:
            if not profile.unlocked(database, self.role_id):
                return
            active_ids = profile.active_skill_ids(load_practice_skill_ranks(database, self.role_id, profile))
            if restore_defaults:
                combat_store.reset_bar(database, self.role_id)
            else:
                skill_id = active_ids.get(skill_id)
                if not profile.allows(slot, skill_id):
                    return
            bar = skill_bar_slots(database, self.role_id, profile, basic_skill, active_ids.values())
            if not restore_defaults:
                if bar[slot] != -1:
                    return
                if skill_id in bar:
                    previous = bar.index(skill_id)
                    if not profile.allow_slot_moves or previous not in profile.editable_slots:
                        return
                    bar[previous] = -1
                combat_store.assign_skill(database, self.role_id, slot, skill_id)
                bar[slot] = skill_id
        self.reply(SYNC_SKILL_BAR, skill_bar_message(bar, active_ids))

    def sync_starplate(self, role):
        """Publish the trait panel state after entering or changing equipment.

        Keep the saved trait when its item is unequipped. A closed panel does
        not expose the unavailable selection.

        Args:
            role: Authenticated character receiving the snapshot.
        """
        profile = self.server.starplate
        with self.server.world.transaction() as database:
            packet = profile.packet(database, role["id"], role["profession"], now=int(self.server.world.clock()))
        self.reply(global_starplate.SYNC_STARPLATE, packet)

    def apply_starplate_action(self, payload, *, decoded=None):
        """Apply a Starplate action and publish its committed state.

        Args:
            payload: Encoded request containing a star and operation.
            decoded: Optional request model from the dispatcher.
        """
        request = global_starplate.action_fields(payload, decoded=decoded)
        if request is None:
            return
        star, operation = request
        profile = self.server.starplate
        try:
            with self.server.world.transaction(write=True) as database:
                role = owned_role(database, self.account.id, self.role_id)
                if role is None:
                    return
                now = int(self.server.world.clock())
                slots = {}
                sync_type = global_starplate.TRAIT_CHANGED
                if operation in (global_starplate.FEED_EXPERIENCE, global_starplate.FEED_ONE_LEVEL):
                    slots = profile.add_experience(
                        database, self.role_id, star, now=now, gain_level=operation == global_starplate.FEED_ONE_LEVEL
                    )
                    if slots is None:
                        return
                    sync_type = global_starplate.EXPERIENCE_CHANGED
                elif operation == global_starplate.UPGRADE_STAR:
                    slots = profile.upgrade_balance(database, self.role_id, star)
                    if slots is None:
                        return
                    sync_type = global_starplate.LEVEL_CHANGED
                elif profile.change_selection(database, self.role_id, star, operation) is None:
                    return
                packet = profile.packet(database, self.role_id, role["profession"], now=now, sync_type=sync_type)
        except storage_errors.IntegrityError:
            return
        if slots:
            self.publish_bag_slots(slots)
        self.reply(global_starplate.SYNC_STARPLATE, packet)

    def use_skill(self, values, sequence):
        """Resolve one attack or an opted-in scene skill.

        A bound Cuju round and the selected companion handle native casts
        without a target. Spar handles its visible player targets before NPC combat.

        Args:
            values: Validated attack arguments from the acting role.
            sequence: The client's current attack sequence, or None if absent.
        """
        if sequence is None or (
            self.attack_sequence is not None and not 0 < (sequence - self.attack_sequence) % (2**32) < 2**31
        ):
            return
        self.attack_sequence = sequence
        if self.pending_cast is not None:
            return
        if self.scene.ball_round_id is not None and (action := ball_skill_action(values)) is not None:
            self.use_ball_skill(action)
            return
        if (
            self.scene.practice_pet is not None
            and target_free_skill_id(values, allow_selected_target=True) == PRACTICE_SUMMON_SKILL
        ):
            self.handle_pet_request(True, requires_selection=True)
            return
        if (arguments := attack_arguments(values)) is None:
            return
        skill_id, target_id = arguments
        if (
            skill_id == PRACTICE_TAME_SKILL
            and (pet := self.scene.practice_pet) is not None
            and pet.tame_target_id is not None
        ):
            self.tame_practice_pet(pet, target_id)
            return
        if not self.server.attacks:
            return
        if (
            self.scene.duel is not None
            and self.scene.duel.hit_damage is not None
            and target_id in self.visible_scene_players
        ):
            self.server.apply_spar_hit(self, skill_id, target_id)
            return
        shared = self.server.shared_targets.get(self.scene.class_id, {})
        seen = None
        if shared:
            with self.send_lock:
                seen = {
                    wire_id: state.generation for wire_id, state in self.visible_shared_targets.values() if state.hp
                }
        try:
            result = self.server.attack(
                self.account.id, self.role_id, self.scene, skill_id, target_id, visible_shared=seen
            )
        except storage_errors.OperationalError as error:
            if self.scene.class_id not in self.server.practice_scoring or not write_contention(error):
                raise
            record("game_practice_attack_busy", role_id=self.role_id, skill_id=skill_id)
            return
        if isinstance(result, PreparedAttack):
            timer = Timer(result.effect.cast_ms / 1000, copy_context().run, (self.finish_pending_cast, result))
            timer.daemon = True
            self.pending_cast = result, timer
            animation = skill_result_message(skill_id, self.role_id, target_id, result.direction, result.position)
            self.reply(USE_SKILL_RESULT, animation)
            self.publish_skill_animation((USE_SKILL_RESULT, animation))
            timer.start()
        elif result is not None:
            self.publish_attack(skill_id, target_id, result)

    def cuju_deadline_due(self, now):
        """Check whether a confirmed Cuju arena entry needs to settle its round.

        Args:
            now: World time in seconds used by the local round deadline.

        Returns:
            Whether the saved round is due in this scene entry.
        """
        if not self.scene_acknowledged or self.scene.class_id != CUJU_SCENE or self.scene.ball_round_id is None:
            return False
        snapshot = self.cuju_score_snapshot
        return (
            snapshot is not None
            and snapshot[0] is self.scene_player
            and any(deadline is not None and now >= deadline for deadline in (snapshot[3], snapshot[5]))
        )

    def sync_cuju_effects(self, previous, holder, protected_until, now):
        """Update effects only for actors already present on this connection.

        Args:
            previous: Last board sent for this entry, or None after an actor spawn.
            holder: Active carrier in a team match, or None when no ball is visible.
            protected_until: End of this carrier's active shield in world seconds.
            now: World time used to restore only the remaining protection.
        """
        old_holder, old_shield = previous[4:] if previous else (None, None)
        if old_holder and (old_holder == self.role_id or old_holder in self.visible_scene_players):
            if old_shield and (old_holder != holder or old_shield != protected_until):
                self.write_reply(BUFF_REMOVE_INFO, command_type(BUFF_REMOVE_INFO)(f1=old_holder, f3=4, f4=True))
            if old_holder != holder:
                self.write_reply(BUFF_REMOVE_INFO, command_type(BUFF_REMOVE_INFO)(f1=old_holder, f3=3, f4=True))
        if not holder or (holder != self.role_id and holder not in self.visible_scene_players):
            return
        buff = command_type(BUFF_SYNC_INFO)
        if old_holder != holder:
            self.write_reply(BUFF_SYNC_INFO, buff(f1=holder, f2=99637, f3=3, f4=1, f5=-1, f6=-1, f13=holder, f14=True))
        if protected_until and protected_until > now and (old_holder != holder or old_shield != protected_until):
            self.write_reply(
                BUFF_SYNC_INFO,
                buff(
                    f1=holder,
                    f2=99638,
                    f3=4,
                    f4=1,
                    f5=local_round.BALL_PROTECTION_SECONDS * 1000,
                    f6=(protected_until - now) * 1000,
                    f7=False,
                    f8=False,
                ),
            )

    def sync_cuju_score(self, round_id):
        """Publish the saved board and result for this confirmed Cuju scene entry."""
        with self.send_lock:
            player = self.scene_player
            if (
                not self.owns_scene_player(player)
                or self.scene.class_id != CUJU_SCENE
                or self.scene.ball_round_id != round_id
            ):
                return
            previous = self.cuju_score_snapshot
            if previous is not None and previous[0] is not player:
                previous = None
            try:
                with self.server.world.transaction(write=True) as database:
                    row = local_round.owned_round(database, self.role_id, round_id)
                    if row["ball_version"] is None or row["deadline"] is None:
                        return
                    now = int(self.server.world.clock())
                    if not row["finished"] and now >= row["deadline"]:
                        local_round.active(database, row, now)
                        row = local_round.owned_round(database, self.role_id, round_id)
                    _, red, blue = local_round.ball_scores(row)
                    scores = red, blue
                    finished = bool(row["finished"] and (row["left_by"] is None or row["ball_holder_id"] is not None))
                    deadline = None if row["finished"] else row["deadline"]
                    holder = None if row["finished"] else row["ball_holder_id"]
                    shield = row["ball_protected_until"]
                    if not holder or not shield or now >= shield:
                        shield = None
                    snapshot = player, scores, finished, deadline, holder, shield
                    if previous == snapshot:
                        return
                    roster = local_round.ball_roster(database, row)
                    ids = [role_id for role_id, _, _ in roster]
                    roles = role_store.participants(database, ids)
            except (RuleError, storage_errors.Error):
                return
            if len(roles) != len(roster):
                return
            for role_id, side, goals in roster:
                if previous is None or scores[side - 1] != previous[1][side - 1]:
                    role = roles[role_id]
                    packet = command_type(CUJU_SCORE)(
                        f1=role_id,
                        f2=role["profession"],
                        f3=role["name"],
                        f4=goals,
                        f5=side,
                        f6=red,
                        f7=blue,
                        f8=role["sex"],
                    )
                    self.write_reply(CUJU_SCORE, packet, expected_player=player)
            self.sync_cuju_effects(previous, holder, shield, now)
            if finished and (previous is None or not previous[2]):
                self.write_reply(CUJU_RESULT, b"", expected_player=player)
            self.cuju_score_snapshot = snapshot

    def use_ball_skill(self, action):
        """Apply one native scene cast to the selected role's authored round.

        Args:
            action: Recognized ball action from an acknowledged game socket.
        """
        if self.role_selection_pending or self.server.active_handler(self.account, self.role_id) is not self:
            return
        try:
            with self.server.world.transaction(write=True) as database:
                row = local_round.owned_round(database, self.role_id, self.scene.ball_round_id)
                now = int(self.server.world.clock())
                if action == "shoot_ball":
                    if not self.scene.shoot_at_opposing_goal:
                        return
                    local_round.shoot_ball(database, row, self.role_id, now)
                else:
                    local_round.contest_ball(
                        database, row, self.role_id, now, action, row["ball_version"], native_cooldown=True
                    )
            self.server.publish_cuju_score(self.scene.ball_round_id)
        except RuleError:
            return
        except storage_errors.Error:
            record("game_ball_skill_unavailable", role_id=self.role_id)

    def begin_recovery(self):
        """Show the recovery cast before resolving a checked destination.

        The client never supplies the destination. The existing skill slot
        serializes cancellation, scene changes and completion under the account lock.
        """
        scene = self.scene
        group_recovery = self.server.group_admission and scene.class_id in self.server.visit_maps
        if (
            self.pending_cast is not None
            or self.role_selection_pending
            or scene.duel is not None
            or (
                not group_recovery
                and (
                    scene.recovery_point is None
                    or not scene.supports_public_recovery
                    or scene.class_id in self.server.restricted_recovery_maps
                )
            )
            or self.practice_aircraft is not None
            or self.airbus_ride is not None
            or self.copy_mount is not None
            or self.server.active_handler(self.account, self.role_id) is not self
        ):
            diagnose_request(self.server, STUCK, "state_unavailable")
            return
        visit = None
        if group_recovery:
            with self.server.world.transaction() as database:
                role = owned_role(database, self.account.id, self.role_id)
                visit = visits.current(database, self.role_id)
                root = (
                    self.server._visit_scene(database, role, visit) if role is not None and visit is not None else None
                )
                if (
                    root is None
                    or role["hp"] == 0
                    or role["scene_class"] != scene.class_id
                    or role["scene_instance"] != scene.instance
                    or tuple(role[key] for key in "xyz") != self.position
                    or not self.server.visit_active(database, root)
                ):
                    diagnose_request(self.server, STUCK, "state_unavailable")
                    return
                visit = dict(visit)
        cast = RecoveryCast(self.role_id, scene, self.position, visit)
        timer = Timer(self.server.recovery_cast_ms / 1000, copy_context().run, (self.finish_pending_cast, cast))
        timer.daemon = True
        self.pending_cast = cast, timer
        animation = skill_result_message(
            cast.skill_id, self.role_id, self.role_id, (0, 0, 1), self.position, server_started=True
        )
        self.reply(USE_SKILL_RESULT, animation)
        timer.start()
        diagnose_request(self.server, STUCK, accepted_transition="preparing")

    def complete_recovery(self, cast):
        """Persist the validated return before correcting the player's position.

        If publication fails after committing the return, close the stale
        connection so its next login resumes the saved destination.

        Args:
            cast: Original role, scene, position and visit captured at preparation.
        """
        scene = self.scene
        restored = None
        if (
            self.scene_acknowledged
            and not self.role_selection_pending
            and self.role_id == cast.role_id
            and scene is cast.scene
            and self.position == cast.origin
            and self.practice_aircraft is None
            and self.airbus_ride is None
            and self.copy_mount is None
            and self.server.active_handler(self.account, self.role_id) is self
        ):
            restored = self.server.recover_stuck(self.account.id, cast)
        if restored is None:
            self.publish_cast_break(cast)
            return
        try:
            self.jump_attempt = None
            self.reply(SKILL_FINISH, command_type(SKILL_FINISH)(f1=self.role_id, f2=NORMAL_FINISH, f3=cast.skill_id))
            if (restored["scene_class"], restored["scene_instance"]) != (scene.class_id, scene.instance):
                self.enter_scene(restored)
            else:
                self.pickup_attempt = None
                self.position = tuple(restored[key] for key in "xyz")
                self.send_position_correction()
                self.publish_scene_movement()
        except (storage_errors.Error, OSError) as error:
            if self.account.game_socket is self.request:
                self.account.game_socket = None
            self.stop_scene_updates()
            record("game_recovery_assignment_interrupted", role_id=self.role_id, reason=type(error).__name__)
            return
        diagnose_request(self.server, STUCK, accepted_transition="recovered")

    def clear_pending_cast(self):
        """Discard the current cast while the caller owns the account lock.

        Returns:
            The discarded preparation, or None if there was no pending cast.
        """
        if self.pending_cast is None:
            return None
        cast, timer = self.pending_cast
        self.pending_cast = None
        timer.cancel()
        return cast

    def finish_pending_cast(self, cast):
        """Revalidate and finish the cast if its session still owns it.

        Holding the account lock orders expiration with cancel, logout, and
        scene transitions. A stale timer can never finish a later cast.

        Args:
            cast: The validated preparation belonging to this timer.
        """
        with self.account.lock:
            if self.pending_cast is None or self.pending_cast[0] is not cast:
                return
            self.pending_cast = None
            if (
                self.account.game_socket is not self.request
                or self.scene_updates_closed
                or not self.server.session_valid(self.account, self.token)
            ):
                return
            try:
                if isinstance(cast, RecoveryCast):
                    try:
                        self.complete_recovery(cast)
                    except OSError as error:
                        record("game_recovery_reply_failed", role_id=self.role_id, reason=type(error).__name__)
                    return
                result = self.server.attack(
                    self.account.id,
                    self.role_id,
                    self.scene,
                    cast.skill_id,
                    cast.target_id,
                    visible_shared=cast.visible_shared,
                    completing=cast,
                )
            except storage_errors.Error as error:
                record(
                    "game_skill_commit_failed",
                    role_id=self.role_id,
                    skill_id=cast.skill_id,
                    reason=type(error).__name__,
                )
                result = None
            try:
                if result is None:
                    self.publish_cast_break(cast)
                else:
                    self.publish_attack(cast.skill_id, cast.target_id, result, announced=True)
            except OSError as error:
                record(
                    "game_skill_reply_failed", role_id=self.role_id, skill_id=cast.skill_id, reason=type(error).__name__
                )

    def publish_cast_break(self, cast):
        """Publish the cast interruption using the base skill identifier.

        Args:
            cast: Interrupted preparation and its original audience.
        """
        body = command_type(SKILL_FINISH)(
            f1=self.role_id, f2=BREAK_FINISH, f3=cast.skill_id // NORMAL_SKILL_ID_RADIX
        ).SerializeToString()
        self.reply(SKILL_FINISH, body)
        if not isinstance(cast, RecoveryCast):
            self.publish_skill_animation((SKILL_FINISH, body))

    def publish_attack(self, skill_id, target_id, result, *, announced=False):
        """Publish the attack's committed damage, resources and rewards.

        Shared authored targets publish committed health to their scene.
        Private drops follow their owner. Shared awards follow the eligible recipients.
        Keep a counter buff before publication so a disconnect can restore its time.

        Args:
            skill_id: Outward ID of the committed attack.
            target_id: Primary target of the attack.
            result: Committed impacts and updates from the combat transaction.
            announced: Whether the preparation already sent the animation start.
        """
        (
            impacts,
            direction,
            position,
            progress,
            activeness,
            unlocked,
            return_route,
            award,
            changed_role,
            effect,
            buff,
            drops,
            peer_awards,
            turn_ins,
        ) = result
        shared = self.server.shared_targets.get(self.scene.class_id, {})
        buff_start_ms = None
        if buff is not None:
            now_ms = int(self.server.world.clock() * 1000)
            active = self.account.practice_counter_buffs.get(self.role_id)
            if active is None or now_ms >= active[1]:
                buff_start_ms = now_ms
                self.account.practice_counter_buffs[self.role_id] = (buff, now_ms + buff.duration_ms)
        if effect.cooldown_id is not None:
            self.reply(UPDATE_COOLDOWN, cooldown_message(effect.cooldown_id, effect.cooldown_ms))
        events = []
        if not announced:
            animation = skill_result_message(skill_id, self.role_id, target_id, direction, position)
            self.reply(USE_SKILL_RESULT, animation)
            events.append((USE_SKILL_RESULT, animation))
        changed_shared = False
        for npc, hp, damage, wire_id in impacts:
            record("game_skill_hit", role_id=self.role_id, skill_id=skill_id, target_id=wire_id, hp=hp, damage=damage)
            if npc.server_id in shared:
                changed_shared = True
            else:
                self.reply(TARGET_HP, command_type(TARGET_HP)(f1=wire_id, f2=hp))
            self.reply(SHOW_DAMAGE, command_type(SHOW_DAMAGE)(f1=wire_id, f2=TARGET_DAMAGE_FROM_PLAYER, f3=damage))
        completed = command_type(SKILL_FINISH)(f1=self.role_id, f2=NORMAL_FINISH, f3=skill_id).SerializeToString()
        self.reply(SKILL_FINISH, completed)
        self.publish_skill_animation(*events, (SKILL_FINISH, completed))
        if changed_shared:
            self.server.refresh_shared_rooms({(self.scene.class_id, self.scene.instance)})
        for npc, hp, _, _ in impacts:
            if hp == 0 and npc.server_id not in shared:
                self.reply(BROADCAST_ATTRIBUTES, command_type(BROADCAST_ATTRIBUTES)(f1=npc.server_id, f6=1))
                self.reply(DELETE_OBJECT, command_type(DELETE_OBJECT)(f1=npc.server_id))
        for mission_id, mission_count, stage in progress:
            if mission_count is not None:
                self.reply(MISSION_PARAM, mission_parameter(mission_id, mission_count))
            if stage == COMPLETED:
                self.publish_completed_mission(mission_id)

        if activeness is not None:
            self.reply(ACTIVENESS_UPDATE, activeness)
        for npc, hp in unlocked:
            self.reply(CREATE_NPC, npc_message(npc, hp=hp, max_hp=hp))
        if award is not None:
            role, amount, advanced = award
            self.publish_experience(role, amount, advanced=advanced)
        elif changed_role is not None:
            self.sync_attributes(changed_role)
            if changed_role["hp"] == 0:
                self.sync_practice_life_state(changed_role)
        if (
            (floor := self.scene.solo_floor)
            and floor.doors
            and any(npc.server_id == floor.boss_id and hp == 0 for npc, hp, _, _ in impacts)
            and (changed_role is None or changed_role["hp"] > 0)
        ):
            self.publish_floor_doors(floor)
        for peer, player, updated, gained, advanced in peer_awards:
            attributes = self.server.role_live_attributes(updated)
            if attributes:
                peer.write_reply(SYNC_ATTRIBUTES, encode_attributes(attributes), expected_player=player)
            if advanced:
                level = command_type(BROADCAST_ATTRIBUTES)(f1=updated["id"], f20=updated["level"]).SerializeToString()
                peer.write_reply(BROADCAST_ATTRIBUTES, level, expected_player=player)
            peer.write_reply(GET_EXPERIENCE, command_type(GET_EXPERIENCE)(f1=gained), expected_player=player)
        if buff_start_ms is not None:
            self.sync_practice_counter_buff(buff_start_ms)
        if (admission := self.server.practice_scoring.get(self.scene.class_id)) is not None and any(
            hp == 0 and npc.server_id == admission.battle.score_target for npc, hp, _, _ in impacts
        ):
            self.server.publish_practice_score(self.scene)
        for drop in drops:
            if self.server.public_ground_items:
                continue
            if drop.role_id == self.role_id:
                self.reply(DROP_ITEM_INFO, drop.packet())
                continue
            room = self.scene.class_id, self.scene.instance
            with self.server.connections_lock:
                recipients = [
                    (peer, player)
                    for peer in self.server.connections
                    if (player := peer.scene_player) is not None
                    and player.room == room
                    and player.role["id"] == drop.role_id
                    and peer.owns_scene_player(player)
                ]
            for peer, player in recipients:
                peer.write_reply(DROP_ITEM_INFO, drop.packet(), expected_player=player)
        for quest, reward in turn_ins:
            record("game_mission_turned_in", role_id=self.role_id, mission_id=quest.mission_id)
            self.publish_mission_turn_in(quest, reward)
        if isinstance(return_route, CopyVictory):
            self.publish_copy_victory(return_route)
        elif return_route is not None and (role := self.server.role(self.account.id, self.role_id)) is not None:
            return_scene, return_position = return_route
            self.enter_scene(role, destination=return_scene, entry_position=return_position)

    def publish_skill_animation(self, *events):
        """Queue skill animation events for peers that can see the acting role.

        The scene reply queue checks sender and receiver visibility again when
        sending. Personal story copies can have different targets in the same
        room, so their NPC animations stay with the acting role.

        Args:
            *events: Packet IDs and payloads in animation order.
        """
        with self.server.connections_lock:
            player = self.scene_player
            if player is None or player.scene.class_id in self.server.copy_event_quests:
                return
            listeners = [
                (peer, peer.scene_player)
                for peer in self.server.connections
                if peer is not self and peer.scene_player is not None and peer.scene_player.room == player.room
            ]
        for peer, receiver in listeners:
            for message, payload in events:
                peer.write_reply(message, payload, expected_player=receiver, visible_player=player)

    def recover_at_vendor(self, vendor_id):
        """Restore a living role's resources through an opted-in nearby vendor.

        The fee and resource change commit together before either becomes
        visible to the client.

        Args:
            vendor_id: Requested vendor object ID or None for an invalid selection.
        """
        scene, shop = self.scene, self.server.shop
        vendor = next(
            (npc for npc in scene.npcs if npc.recovery_silver is not None and vendor_id == npc.server_id),
            None,
        )
        if (
            vendor is None
            or not shop.nearby(scene, self.position, server_id=vendor.server_id)
            or scene.class_id in self.server.copy_event_quests
            or (scene.class_id, vendor.server_id) in self.server.combat_targets
        ):
            return
        try:
            with self.server.world.transaction(write=True) as database:
                role = owned_role(database, self.account.id, self.role_id)
                if (
                    role is None
                    or (role["hp"] or 0) <= 0
                    or (role["scene_class"], role["scene_instance"]) != (scene.class_id, scene.instance)
                    or (role["hp"] >= role["max_hp"] and role["mp"] >= role["max_mp"])
                ):
                    return
                balance = wallet_balance(
                    database, self.role_id, SILVER_COIN, self.server.wallet_defaults.get(SILVER_COIN)
                )
                if balance is None or balance < vendor.recovery_silver:
                    return
                remaining = balance - vendor.recovery_silver
                save_wallet_balance(database, self.role_id, SILVER_COIN, remaining)
                recovered = dict(role, hp=max(role["hp"], role["max_hp"]), mp=max(role["mp"], role["max_mp"]))
                role_store.save_stats(database, self.role_id, hp=recovered["hp"], mp=recovered["mp"])
        except storage_errors.IntegrityError:
            return
        self.publish_wallet({SILVER_COIN: remaining})
        self.sync_attributes(recovered)

    def trade_at_shop(self, message, payload):
        """Resolve a nearby NPC trade before publishing its committed changes.

        Args:
            message: Game message identifier selecting the trade operation.
            payload: Encoded arguments specific to the operation.
        """
        shop = self.server.shop
        if not shop.nearby(self.scene, self.position):
            return
        arguments = shop_arguments(message, payload)
        if arguments is None:
            return
        operation = {SHOP_BUY: "buy", SHOP_SELL: "sell", SHOP_BUYBACK: "buyback"}[message]
        shop_id = shop.shop_id if message == SHOP_SELL else arguments[0]
        try:
            with self.server.world.transaction(write=True) as database:
                if message == SHOP_BUY:
                    role = owned_role(database, self.account.id, self.role_id)
                    if role is None:
                        return
                    grant = self.item_delivery("purchase", "Shop")
                    result = shop.buy(
                        database,
                        role,
                        self.server.bag,
                        *arguments,
                        account_id=self.account.id,
                        clock=self.server.world.clock,
                        grant=grant,
                    )
                elif message == SHOP_SELL:
                    result = shop.sell(database, self.role_id, *arguments)
                else:
                    result = shop.repurchase(database, self.role_id, self.server.bag, *arguments)
        except storage_errors.Error as error:
            if message == SHOP_BUY or not shop.buyback:
                raise
            record("game_shop_trade_failed", role_id=self.role_id, operation=operation, reason=type(error).__name__)
            return
        if result is not None:
            record(
                "game_shop_trade",
                role_id=self.role_id,
                shop_id=shop_id,
                operation=operation,
                slots=list(result.bag_slots),
            )
            self.publish_bag_slots(result.bag_slots)
            if result.buyback_slots is not None:
                self.publish_buyback_slots(result.buyback_slots)
            self.publish_wallet({result.currency: result.balance})
            if message == SHOP_BUY and grant.letters:
                self.sync_deliveries(grant.letters, grant.now)

    def trade_at_store(self, message, payload, sequence, *, decoded=None):
        """Apply one ordered NPC shop transaction and publish its result.

        Args:
            message: Incoming command number.
            payload: Unmasked Protobuf payload.
            sequence: Client frame sequence used to reject duplicate operations.
            decoded: Protobuf model already parsed by the dispatcher, when present.
        """
        if sequence is None or (
            self.store_trade_sequence is not None and not 0 < (sequence - self.store_trade_sequence) % (2**32) < 2**31
        ):
            return
        if message in (SHOP_BUY, SHOP_SELL, SHOP_BUYBACK) and self.server.shop is not None:
            self.store_trade_sequence = sequence
            self.trade_at_shop(message, payload)
        elif message == MALL_BUY and self.server.mall is not None:
            self.store_trade_sequence = sequence
            self.buy_at_mall(payload, decoded=decoded)
        elif message == EXCHANGE_BUY and self.server.exchange is not None:
            self.store_trade_sequence = sequence
            self.buy_at_exchange(payload)
        elif message == global_currency_exchange.REQUEST and not self.role_selection_pending:
            self.store_trade_sequence = sequence
            self.exchange_coins(payload, decoded=decoded)
        elif message in (TOKEN_SHOP_BUY, TOKEN_SHOP_BUY_COINS) and self.server.token_shop is not None:
            self.store_trade_sequence = sequence
            self.buy_at_token_shop(message, payload, decoded=decoded)
        elif message == limited_shop.BUY_COMMON_LIMIT_SHOP and self.server.common_limit_shop is not None:
            self.store_trade_sequence = sequence
            self.buy_at_common_limit_shop(payload, decoded=decoded)
        elif message == global_limit_shop.BUY:
            if self.server.limit_shop is None:
                return diagnose_request(self.server, message, "profile_disabled")
            self.store_trade_sequence = sequence
            self.buy_at_limit_shop(payload, decoded=decoded)

    def sync_life_skills(self, role):
        """Publish vigor, crafting ranks and available gathering points.

        Args:
            role: Character state for the current operation.
        """
        profile = self.server.craft
        source = profile.source
        ranks_available = role["level"] >= profile.min_role_level
        with self.server.craft_lock, self.server.world.transaction() as database:
            if ranks_available or role["level"] in profile.ap_caps:
                vigor, gathered, made = craft_state(database, self.role_id, profile.starting_vigor)
                attributes = {1: self.role_id, VIGOR_FIELD: vigor}
                if ranks_available:
                    levels, contribution = craft_ranks(database, self.role_id, profile)
                    if profile.rank_up is not None:
                        attributes[GUILD_CONTRIBUTION_FIELD] = contribution
                self.reply(SYNC_ATTRIBUTES, encode_attributes(attributes))
            if ranks_available:
                fields = {2: levels[HERB_GATHERING], 4: levels[COOKING], 8: gathered, 9: made}
                if levels[PRODUCT_DRUG] or profile.recipe.skill_type == PRODUCT_DRUG:
                    fields[3] = levels[PRODUCT_DRUG]
                self.reply(LIFE_SKILL_LEVELS, encode_attributes(fields, message=LIFE_SKILL_LEVELS))
            if self.scene.class_id == source.scene_class and source_available(
                database, source, self.scene.instance, self.server.world.clock()
            ):
                self.reply(CREATE_GATHER, source.spawn_packet())

    def use_life_skill(self, message, payload, sequence, *, decoded=None):
        """Process a sequenced gathering or crafting request for this role.

        Args:
            message: Incoming command number.
            payload: Unmasked Protobuf payload.
            sequence: Client frame sequence used to reject duplicate operations.
            decoded: Protobuf model already parsed by the dispatcher, when present.
        """
        if (
            sequence is None
            or self.craft_sequence is not None
            and not 0 < (sequence - self.craft_sequence) % (2**32) < 2**31
        ):
            return
        self.craft_sequence = sequence
        profile = self.server.craft
        if message == LIFE_SKILL_LEVEL_UP:
            arguments = catalog.unsigned_arguments(message, payload, 1, decoded=decoded)
            if profile.rank_up is not None and arguments in ((HERB_GATHERING,), (COOKING,), (PRODUCT_DRUG,)):
                self.raise_life_skill(arguments[0])
            return
        source = profile.source
        recipe = profile.recipe
        gather = message == GATHER
        arguments = catalog.unsigned_arguments(message, payload, 2 if gather else 3, decoded=decoded)
        if arguments is None:
            return
        if gather:
            if (
                arguments != (source.pos_id, source.index)
                or self.scene.class_id != source.scene_class
                or math.dist(self.position, source.position) > source.radius
            ):
                return
            cost = source.vigor
        else:
            if arguments != (recipe.item_id, recipe.material_id, 1):
                return
            cost = recipe.vigor

        with self.server.craft_lock:
            with self.server.world.transaction(write=True) as database:
                role = owned_role(database, self.account.id, self.role_id)
                if role is None or not role["hp"] or role["level"] < profile.min_role_level:
                    return
                vigor, gathered, made = craft_state(database, self.role_id, profile.starting_vigor)
                count, limit = (gathered, profile.gather_limit) if gather else (made, profile.make_limit)
                if limit is not None and count >= limit:
                    return
                levels, _ = craft_ranks(database, self.role_id, profile)
                skill, requirement = (
                    (HERB_GATHERING, source.skill_level) if gather else (recipe.skill_type, recipe.skill_level)
                )
                if vigor < cost or levels[skill] < requirement:
                    return
                grant = self.item_delivery("craft", "Gathering" if gather else "Craft")
                if gather:
                    slots = gather_once(
                        database,
                        self.role_id,
                        self.server.bag,
                        source,
                        self.scene.instance,
                        self.server.world.clock(),
                        grant=grant,
                    )
                    gathered += 1
                else:
                    slots = make_recipe(database, self.role_id, self.server.bag, recipe, grant=grant)
                    made += 1
                if slots is None:
                    database.rollback()
                    return
                save_craft_state(database, self.role_id, (vigor - cost, gathered, made))
            operation = source if gather else recipe
            record(
                "game_gathered" if gather else "game_crafted",
                role_id=self.role_id,
                item_id=operation.item_id,
                quantity=operation.quantity,
                vigor=vigor - cost,
            )
            if slots:
                self.publish_bag_slots(slots)
            self.reply(SYNC_ATTRIBUTES, encode_attributes({1: self.role_id, VIGOR_FIELD: vigor - cost}))
            self.reply(
                LIFE_SKILL_COUNT,
                command_type(LIFE_SKILL_COUNT)(
                    f1=GATHER_COUNT if gather else MAKE_COUNT, f2=gathered if gather else made
                ),
            )
            if gather:
                self.server.broadcast_gather_removed(self.scene, source)
            if grant.letters:
                self.sync_deliveries(grant.letters, grant.now)

    def item_delivery(self, action, source, *, now=None):
        """Start an item grant for one game operation.

        Args:
            action: Delivery policy key, defaulting to bag delivery if unset.
            source: Sender name for items delivered by mail.
            now: World time already sampled for the transaction.

        Returns:
            A collector for the granted items.
        """
        return ItemDelivery.for_world(self.server.world, action, source, now=now)

    def raise_life_skill(self, skill):
        """Upgrade a crafting skill and publish the resulting rank and costs.

        Args:
            skill: Requested crafting skill identifier.
        """
        profile = self.server.craft
        with self.server.craft_lock:
            with self.server.world.transaction(write=True) as database:
                role = owned_role(database, self.account.id, self.role_id)
                if role is None or not role["hp"] or role["level"] < profile.min_role_level:
                    return
                result = advance_craft_rank(database, role, profile, skill, self.server.wallet_defaults[SILVER_COIN])
            if result is None:
                return
            level, contribution, silver = result
            record(
                "game_life_skill_raised",
                role_id=self.role_id,
                skill=skill,
                level=level,
                guild_contribution=contribution,
                silver=silver,
            )
            self.publish_wallet({SILVER_COIN: silver})
            self.reply(
                LIFE_SKILL_LEVEL_UP_RESULT,
                command_type(LIFE_SKILL_LEVEL_UP_RESULT)(f1=skill, f2=level, f3=contribution),
            )

    def sync_common_limit_shop(self, payload, *, decoded=None):
        """Publish the configured offers for the selected shop and role.

        Args:
            payload: Encoded shop type requested by the client.
            decoded: Optional request model from the dispatcher.
        """
        request = limited_shop.common_limit_arguments(payload, 1, decoded=decoded)
        if request is None:
            return
        with self.server.world.transaction() as database:
            role = owned_role(database, self.account.id, self.role_id)
            if role is None:
                return
            snapshot = self.server.common_limit_shop.snapshot(database, role, request[0], self.server.world.clock())
        self.reply(limited_shop.SYNC_COMMON_LIMIT_SHOP, snapshot)

    def buy_at_common_limit_shop(self, payload, *, decoded=None):
        """Publish item, balance, and quota after the purchase commits.

        Args:
            payload: Encoded goods index, unit count, and quoted cost.
            decoded: Optional request model from the dispatcher.
        """
        request = limited_shop.common_limit_arguments(payload, 3, decoded=decoded)
        if request is None:
            return
        try:
            with self.server.world.transaction(write=True) as database:
                role = owned_role(database, self.account.id, self.role_id)
                if role is None:
                    return
                grant = self.item_delivery("purchase", "Common Limit Shop")
                result = self.server.common_limit_shop.buy(
                    database,
                    role,
                    self.server.bag,
                    *request,
                    now=self.server.world.clock(),
                    grant=grant,
                )
                if result is None:
                    database.rollback()
                    return
        except storage_errors.Error:
            record("game_common_limit_shop_write_rejected", role_id=self.role_id)
            return
        trade, snapshot = result
        self.publish_bag_slots(trade.bag_slots)
        self.publish_wallet({trade.currency: trade.balance})
        self.reply(limited_shop.SYNC_COMMON_LIMIT_SHOP, snapshot)
        if grant.letters:
            self.sync_deliveries(grant.letters, grant.now)

    def sync_limit_shop(self):
        """Send the catalogue and, when needed, its Hourglass gate.

        The gate is emitted only for profiles with timed shop offers.
        """
        if self.server.limit_shop is None:
            return
        with self.server.world.transaction() as database:
            role = owned_role(database, self.account.id, self.role_id)
            if role is None:
                return
            now = self.server.world.clock()
            body = self.server.limit_shop.snapshot(database, role, now)
        self.publish_limit_shop(body, now, role["level"])

    def publish_limit_shop(self, body, now, level):
        """Publish matching visibility and catalog data for both storefronts.

        The client needs the ordinary gate while reading either catalogue.
        Restore the intended tab state after the Time Store update, keeping
        the sequence together under the same connection lock.

        Args:
            body: Snapshot from a catalog read or a committed order.
            now: World time used to build the snapshot.
            level: Character level used to build the snapshot.
        """
        shop = self.server.limit_shop
        ordinary_open = shop.ordinary_status(now, level)
        timed = [offer for offer in shop.offers.values() if offer.shop_type in global_limit_shop.TIMED_SHOP_TYPES]
        hourglass_open = any(offer.available_at(now, level) for offer in timed)
        catalog_open = ordinary_open or hourglass_open
        with self.send_lock:
            if self.ordinary_shop_open != catalog_open:
                self.write_reply(GAME_CONFIG, self.game_config_body(catalog_open))
            self.write_reply(global_limit_shop.SYNC, body)
            if timed:
                hourglass = command_type(global_limit_shop.HOURGLASS_SYNC)(f1=0, f6=hourglass_open)
                self.write_reply(global_limit_shop.HOURGLASS_SYNC, hourglass)
            if catalog_open != ordinary_open:
                self.write_reply(GAME_CONFIG, self.game_config_body(ordinary_open))
            self.ordinary_shop_open = ordinary_open
            self.active_limit_shop_offers = shop.active_offer_indices(now)
            self.limit_shop_level = level
            self.limit_shop_day = global_world_time.world_day(now)

    def buy_at_limit_shop(self, payload, *, decoded=None):
        """Publish the delivery, balance and quota after the purchase commits.

        Args:
            payload: Encoded order using the previously published list version.
            decoded: Optional request model from the dispatcher.
        """
        try:
            with self.server.world.transaction(write=True) as database:
                role = owned_role(database, self.account.id, self.role_id)
                if role is None:
                    return diagnose_request(self.server, global_limit_shop.BUY, "role_unavailable")
                grant = self.item_delivery("purchase", "Limit Shop")
                now = self.server.world.clock()
                result = self.server.limit_shop.buy(
                    database,
                    role,
                    self.server.bag,
                    payload,
                    decoded=decoded,
                    now=now,
                    grant=grant,
                )
        except storage_errors.Error as error:
            record("game_limit_shop_write_rejected", role_id=self.role_id, reason=type(error).__name__)
            return diagnose_request(self.server, global_limit_shop.BUY, "storage_error")
        if result is None:
            return diagnose_request(self.server, global_limit_shop.BUY, "transaction_rejected")
        diagnose_request(self.server, global_limit_shop.BUY, accepted_transition="purchase_committed")
        trade, body = result
        self.publish_bag_slots(trade.bag_slots)
        self.publish_wallet({trade.currency: trade.balance})
        self.publish_limit_shop(body, now, role["level"])
        if grant.letters:
            self.sync_deliveries(grant.letters, grant.now)

    def buy_at_mall(self, payload, *, decoded=None):
        """Validate a mall purchase and publish the resulting inventory changes.

        Args:
            payload: Unmasked Protobuf payload.
            decoded: Protobuf model already parsed by the dispatcher, when present.
        """
        arguments = mall_arguments(payload, decoded=decoded)
        if arguments is None:
            return
        with self.server.world.transaction(write=True) as database:
            grant = self.item_delivery("purchase", "Mall")
            result = self.server.mall.buy(
                database, self.role_id, self.server.bag, *arguments, now=self.server.world.clock(), grant=grant
            )
        if result is not None:
            record(
                "game_mall_purchase",
                role_id=self.role_id,
                goods_id=arguments[0],
                count=arguments[1],
                cost=arguments[3],
                slots=list(result.bag_slots),
            )
            self.publish_bag_slots(result.bag_slots)
            self.publish_wallet({result.currency: result.balance})
            if grant.letters:
                self.sync_deliveries(grant.letters, grant.now)

    def buy_at_exchange(self, payload):
        """Check and apply one exchange offer for the current purchase period.

        Args:
            payload: Unmasked Protobuf payload.
        """
        arguments = shop_arguments(EXCHANGE_BUY, payload)
        if arguments is None:
            return
        exchange = self.server.exchange
        with self.server.world.transaction(write=True) as database:
            now = self.server.world.clock()
            day = exchange.day(now)
            role = owned_role(database, self.account.id, self.role_id)
            if role is None:
                return
            grant = self.item_delivery("purchase", "Exchange")
            result = exchange.buy(database, role, self.server.bag, *arguments, day, grant=grant)
        if result is not None:
            trade, purchased = result
            record(
                "game_exchange_purchase",
                role_id=self.role_id,
                goods_id=arguments[0],
                count=arguments[1],
                purchased=purchased,
                slots=list(trade.bag_slots),
            )
            self.publish_bag_slots(trade.bag_slots)
            self.publish_wallet({trade.currency: trade.balance})
            if self.exchange_day == day:
                self.reply(EXCHANGE_COUNT, exchange_count_message(arguments[0], purchased))
            else:
                self.sync_exchange_count(now)
            if grant.letters:
                self.sync_deliveries(grant.letters, grant.now)

    def exchange_coins(self, payload, *, decoded=None):
        """Answer an exchange request and publish the committed wallet balances.

        Args:
            payload: Decoded packet carrying source, target, amount and reply index.
            decoded: Optional request model from the dispatcher.
        """
        message = global_currency_exchange.REQUEST
        if (arguments := global_currency_exchange.request_fields(payload, decoded=decoded)) is None:
            return diagnose_request(self.server, message, "invalid_request")
        source, target, amount, index = arguments
        profile = self.server.currency_exchange
        balances = None
        if profile is None:
            reason = "profile_disabled"
        elif target not in profile.targets:
            reason = "unsupported_target"
        else:
            try:
                with self.server.world.transaction(write=True) as database:
                    role = owned_role(database, self.account.id, self.role_id)
                    if role is None:
                        reason = "role_unavailable"
                    else:
                        balances = profile.settle(
                            database, self.role_id, self.server.wallet_defaults, source, amount, target=target
                        )
                        if balances is None:
                            reason = "transaction_rejected"
            except storage_errors.Error as error:
                balances = None
                reason = "storage_error"
                record("game_currency_exchange_failed", role_id=self.role_id, reason=type(error).__name__)
        if balances is None:
            diagnose_request(self.server, message, reason)
        else:
            diagnose_request(self.server, message, accepted_transition="wallet_committed")
            self.publish_wallet(balances)
        self.reply(
            global_currency_exchange.RESULT,
            command_type(global_currency_exchange.RESULT)(f1=balances is not None, f2=index),
        )

    def sync_exchange_count(self, now):
        """Refresh the exchange counters on entry or when a new period begins.

        Args:
            now: Current world time in seconds.
        """
        if (exchange := self.server.exchange) is None or self.exchange_day == (day := exchange.day(now)):
            return
        with self.server.world.transaction() as database:
            counts = [(key, exchange.purchased(database, self.role_id, day, key)) for key in sorted(exchange.offers)]
        for key, purchased in counts:
            self.reply(EXCHANGE_COUNT, exchange_count_message(key, purchased))
        self.exchange_day = day

    def sync_token_shop(self):
        """Send the token balance and versioned shop counters to the current role."""
        shop = self.server.token_shop
        with self.server.world.transaction() as database:
            role = owned_role(database, self.account.id, self.role_id)
            if role is None or not shop.open(role["level"], self.server.world.clock()):
                return
            snapshot = shop.status(database, self.role_id)
        self.reply(TOKEN_SHOP_STATE, snapshot)

    def buy_at_token_shop(self, message, payload, *, decoded=None):
        """Validate a coin purchase or an offer redemption before publishing the result.

        Args:
            message: Incoming command number.
            payload: Unmasked Protobuf payload.
            decoded: Protobuf model already parsed by the dispatcher, when present.
        """
        arguments = token_shop_arguments(message, payload, decoded=decoded)
        if arguments is None:
            return
        shop = self.server.token_shop
        coins = message == TOKEN_SHOP_BUY_COINS
        with self.server.world.transaction(write=True) as database:
            role = owned_role(database, self.account.id, self.role_id)
            if role is None or not shop.open(role["level"], self.server.world.clock()):
                return
            if coins:
                result = shop.buy_coins(database, self.role_id, *arguments)
            else:
                grant = self.item_delivery("purchase", "Token Shop")
                result = shop.buy_offer(database, role, self.server.bag, *arguments, grant=grant)
            if result is None:
                return
            state = shop.status(database, self.role_id)
        if coins:
            record("game_token_shop_coins", role_id=self.role_id, count=arguments[0])
            self.publish_wallet({YUANBAO: result})
        else:
            record(
                "game_token_shop_purchase",
                role_id=self.role_id,
                goods_id=arguments[0],
                count=arguments[1],
                cost=arguments[2],
                slots=list(result),
            )
            self.publish_bag_slots(result)
            if grant.letters:
                self.sync_deliveries(grant.letters, grant.now)
        self.reply(TOKEN_SHOP_STATE, state)

    def sync_activeness(self, now, *, force=False):
        """Publish the character's current activity period and claimed rewards.

        Args:
            now: Current world time in seconds.
            force: Send a fresh update even when the period has not changed.
        """
        if (activity := self.server.activeness) is None:
            return
        day = activity.day(now)
        if not force and self.activeness_day == day:
            return
        with self.server.world.transaction() as database:
            state = activity.progress(database, self.role_id, day)
        self.reply(ACTIVENESS_UPDATE, activity.packet(*state))
        self.activeness_day = day

    def claim_activeness(self, claim_id):
        """Publish the milestone and its delivery only after the claim commits."""
        activity = self.server.activeness
        reward = activity.claim_by_id(claim_id)
        if reward is None:
            return
        with self.server.world.transaction(write=True) as database:
            now = self.server.world.clock()
            day = activity.day(now)
            role = owned_role(database, self.account.id, self.role_id)
            if role is None:
                return
            grant = self.item_delivery("reward", "Activeness", now=now)
            result = activity.claim(database, role, day, self.server.bag, reward, grant=grant)
        if result is not None:
            slots, state = result
            record(
                "game_activeness_claim",
                role_id=self.role_id,
                claim_id=reward.claim_id,
                award_index=reward.award_index,
                item_id=reward.item_id,
                slots=list(slots),
            )
            if slots:
                self.publish_bag_slots(slots)
            if grant.letters:
                self.sync_deliveries(grant.letters, grant.now)
            self.reply(ACTIVENESS_UPDATE, state)
            self.activeness_day = day

    def new_server_gift_status(self, *, claim=False):
        """Publish the new server gift status and any committed changes for this role."""
        gift = self.server.new_server_gift
        grant = None
        try:
            with self.server.world.transaction(write=claim) as database:
                day = gift.day(self.server.world.clock())
                if claim:
                    delivery = self.item_delivery("reward", "New Server Gift")
                    grant = gift.claim(
                        database,
                        self.role_id,
                        day,
                        self.server.bag,
                        self.server.wallet_defaults.get(SILVER_COIN, 0),
                        deliver=delivery,
                    )
                status = gift.status(database, self.role_id, day)
        except storage_errors.Error as error:
            record("game_new_server_gift_unavailable", role_id=self.role_id, reason=type(error).__name__)
            return
        if grant is not None:
            slots, balance = grant
            if slots:
                self.publish_bag_slots(slots)
            if balance is not None:
                self.publish_wallet({SILVER_COIN: balance})
            if delivery.letters:
                self.sync_deliveries(delivery.letters, delivery.now)
        self.reply(gifts.SYNC_STATUS, status)
        self.gift_day = day

    def sync_pre_season(self):
        """Close the inactive pre-season entry and suppress the client's default countdown."""
        self.reply(PRE_SEASON_INFO, command_type(PRE_SEASON_INFO)(f1=False, f2=False))

    def sync_daily_sign_in(self, now):
        """Publish the calendar on scene entry or after a day change.

        Args:
            now: World clock time in Unix seconds.
        """
        if (calendar := self.server.daily_sign_in) is None:
            return
        day = calendar.day(now)
        if day == self.daily_sign_in_day:
            return
        with self.server.world.transaction() as database:
            claims = calendar.claims(database, self.role_id)
        self.reply(global_daily_sign_in.SYNC_DAILY_SIGN_IN, calendar.packet(day, claims))
        self.daily_sign_in_day = day

    def claim_daily_sign_in(self, selected):
        """Publish an eligible reward after the reward and claim mark commit.

        Args:
            selected: Requested calendar day index, or None for invalid input.
        """
        calendar = self.server.daily_sign_in
        if selected not in range(1, len(calendar.rewards) + 1):
            return
        grant = None
        with self.server.world.transaction(write=True) as database:
            role = owned_role(database, self.account.id, self.role_id)
            if role is None:
                return
            now = self.server.world.clock()
            day = calendar.day(now)
            claims = calendar.claims(database, self.role_id)
            activity_points = 0
            if selected < day and calendar.late_sign_in:
                activity = self.server.activeness
                completions, _ = activity.progress(database, self.role_id, activity.day(now))
                activity_points = activity.points(completions)
            if calendar.can_claim(day, selected, claims, activity_points):
                delivery = self.item_delivery("reward", "Daily Sign-In")
                grant = calendar.grant(
                    database,
                    self.role_id,
                    self.server.bag,
                    selected,
                    claimed_on=day,
                    deliver=delivery,
                    starting_silver=self.server.wallet_defaults.get(SILVER_COIN, 0),
                )
                if grant is not None:
                    claims[selected] = day
        if grant is not None:
            slots, balance = grant
            if slots:
                self.publish_bag_slots(slots)
            if balance is not None:
                self.publish_wallet({SILVER_COIN: balance})
            if delivery.letters:
                self.sync_deliveries(delivery.letters, delivery.now)
        self.reply(global_daily_sign_in.SYNC_DAILY_SIGN_IN, calendar.packet(day, claims))
        self.daily_sign_in_day = day

    def sync_weekly_recharge(self, now, *, force=False):
        """Publish the authored account state on entry or a test checkout change.

        The normal session tick refreshes the state after the week rolls over.

        Args:
            now: World clock time in Unix seconds.
            force: Refresh after a confirmed or refunded test checkout.
        """
        if self.server.weekly_recharge is None:
            return
        week = lab_test_recharges.week_start(now)
        if not force and week == self.weekly_recharge_start:
            return
        with self.server.world.transaction() as database:
            snapshot = lab_test_recharges.weekly_snapshot(database, self.account.id, week)
        self.reply(
            lab_test_recharges.SYNC_ACCOUNT_RECHARGES,
            command_type(lab_test_recharges.SYNC_ACCOUNT_RECHARGES)(f2=snapshot[1]),
        )
        self.reply(lab_test_recharges.SYNC_WEEKLY_REWARD, lab_test_recharges.weekly_packet(snapshot))
        self.weekly_recharge_start = week

    def claim_weekly_recharge(self, payload, *, decoded=None):
        """Publish the delivery and weekly progress only after a test bonus claim commits.

        Args:
            payload: Protobuf request containing the chosen weekly reward tab.
            decoded: Optional request model from the dispatcher.
        """
        now = self.server.world.clock()
        week = lab_test_recharges.week_start(now)
        try:
            with self.server.world.transaction(write=True) as database:
                grant = self.item_delivery("reward", "Weekly Bonus")
                slots, snapshot = lab_test_recharges.claim_weekly_bonus(
                    database,
                    self.account.id,
                    self.role_id,
                    week,
                    self.server.weekly_recharge,
                    self.server.bag,
                    payload,
                    decoded=decoded,
                    grant=grant,
                )
        except storage_errors.IntegrityError:
            self.sync_weekly_recharge(now, force=True)
            return
        if slots:
            self.publish_bag_slots(slots)
        if grant.letters:
            self.sync_deliveries(grant.letters, grant.now)
        self.reply(lab_test_recharges.SYNC_WEEKLY_REWARD, lab_test_recharges.weekly_packet(snapshot))
        self.weekly_recharge_start = week

    def publish_wallet(self, balances, *, contribution=None, pills=None, send_locked=False):
        """Publish the role's current wallet and optional Contribution balance.

        During entry the caller holds the send lock from the wallet read to
        publication, so a newer auction balance cannot precede this snapshot.

        Args:
            balances: Current amounts keyed by the wallet currency type.
            contribution: Optional shared Contribution amount.
            pills: Optional updated Spirit and Divinity balances.
            send_locked: Whether the caller already holds the send lock.
        """
        fields = {WALLET_FIELDS[currency]: balance for currency, balance in balances.items()}
        if contribution is not None:
            fields[GUILD_CONTRIBUTION_FIELD] = contribution
        if pills:
            fields.update((tag, pills[name]) for name, tag in PILL_FIELDS.items() if name in pills)
        body = encode_attributes({1: self.role_id} | fields)
        if send_locked:
            self.write_reply(SYNC_ATTRIBUTES, body)
        else:
            self.reply(SYNC_ATTRIBUTES, body)

    def publish_auction_balance(self, role_id):
        """Publish the current balance after a completed fixed-price sale.

        Buyers commit independently. Keep the read and send ordered on this
        connection without holding a second player's account lock.

        Args:
            role_id: Exact participant credited or charged by the sale.
        """
        with self.send_lock:
            if self.server.active_handler(self.account, role_id) is not self:
                return
            try:
                with self.server.world.transaction() as database:
                    balance = wallet_balance(database, role_id, YUANBAO, self.server.wallet_defaults[YUANBAO])
            except storage_errors.OperationalError as error:
                if not write_contention(error, include_locked=False):
                    raise
                record("game_auction_refresh_busy", role_id=role_id)
                return
            self.write_reply(SYNC_ATTRIBUTES, encode_attributes({1: role_id, WALLET_FIELDS[YUANBAO]: balance}))

    def publish_market_stall(self, market):
        object_id = MARKET_OBJECT_GROUP + market.id
        npc = SceneNpc(object_id, MARKET_OBJECT_DATA_ID, self.scene.spawn, 10, 1)
        self.reply(CREATE_NPC, npc_message(npc, name=market.name, owner_id=market.owner_id))

    def market_snapshot(self, now, owner_id=None):
        """Build a public stall view or the current owner's private view.

        Args:
            now: Current world time in seconds.
            owner_id: Public stall owner to inspect, or None for the current player's own view.

        Returns:
            Serialized market information, including a closure notice for an absent public stall.
        """
        lab = self.server.market
        with self.server.world.transaction() as database:
            market = market_for_owner(database, self.role_id if owner_id is None else owner_id)
            lots = load_lots(database, market.id) if market else ()
            if owner_id is not None:
                if market is None:
                    return closed_market_message(owner_id)
                owner_name = character_name(database, owner_id)
                return public_market_message(
                    market, owner_name, lab.catalog, self.scene.class_id, self.scene.spawn, lots
                )
            quota, quota_max = market_quota(database, self.role_id, lab.seller_quotas.get(self.role_id, 0))
            return own_market_message(
                market,
                quota,
                quota_max,
                lab.catalog,
                self.scene.class_id,
                self.scene.spawn,
                lots,
                available=lab.is_open(now),
            )

    def trade_at_market(self, message, request):
        """Check access to a player stall and apply the requested transaction.

        Args:
            message: Incoming command number.
            request: Validated market arguments, or None for an invalid command.

        Returns:
            An immediate payout to notify the seller about, or None.
        """
        lab = self.server.market
        now = int(self.server.world.clock())
        if request is None:
            return diagnose_request(self.server, message, "invalid_request")
        if self.scene.class_id != lab.scene_class:
            return diagnose_request(self.server, message, "wrong_scene")
        if not lab.is_open(now):
            return diagnose_request(self.server, message, "market_closed")
        if message in (GET_MARKET, VISIT_MARKET, BUY_MARKET_ITEM):
            if math.dist(self.position, self.scene.spawn) > 2:
                return diagnose_request(self.server, message, "out_of_range")
        elif not any(
            npc.data_id == lab.npc_data_id and math.dist(self.position, npc.position) <= lab.radius
            for npc in self.scene.npcs
        ):
            return diagnose_request(self.server, message, "out_of_range")
        if message == GET_MARKET:
            self.reply(MARKET_INFO, self.market_snapshot(now, request[0]))
            return
        if message == VISIT_MARKET:
            with self.server.world.transaction() as database:
                owner_id = open_owner(database, request[0] - MARKET_OBJECT_GROUP)
            if owner_id is None:
                return diagnose_request(self.server, message, "stall_unavailable")
            self.reply(MARKET_INFO, self.market_snapshot(now, owner_id))
            return
        quota = lab.seller_quotas.get(self.role_id, 0)
        if message != BUY_MARKET_ITEM and not quota:
            return diagnose_request(self.server, message, "seller_quota_missing")

        if message == BUY_MARKET_ITEM:
            try:
                owner_id, result = purchase_market_item(
                    self.server.world.account_store,
                    lab.catalog,
                    self.role_id,
                    *request,
                    self.server.world.clock,
                    is_open=lab.is_open,
                )
            except MarketClosedError:
                return diagnose_request(self.server, message, "market_closed")
            if result is not None:
                now = result.deal.bought_at
        else:
            with self.server.world.transaction(write=True) as database:
                now = int(self.server.world.clock())
                if not lab.is_open(now):
                    return diagnose_request(self.server, message, "market_closed")
                if message == OPEN_MARKET:
                    result = open_market(database, self.role_id, request[0], quota=quota)
                elif message == RESERVE_MARKET_ITEM:
                    result = reserve_market_item(database, lab.catalog, self.role_id, *request, now)
                elif message == RETURN_MARKET_ITEM:
                    result = cancel_market_listing(database, self.role_id, request[0], now)
                else:
                    closing_market = market_for_owner(database, self.role_id)
                    result = close_market(database, self.role_id, now)
        if result is None:
            return diagnose_request(self.server, message, "transaction_rejected")

        if message == RESERVE_MARKET_ITEM:
            self.publish_bag_slots(result.bag_slots)
            self.publish_wallet({SILVER_COIN: result.silver})
        elif message == BUY_MARKET_ITEM:
            self.publish_wallet({result.currency: result.balance})
            self.sync_deliveries([result.mail], now)
            self.reply(MARKET_INFO, self.market_snapshot(now, owner_id))
            return result.payout
        elif message in (RETURN_MARKET_ITEM, CLOSE_MARKET):
            self.sync_deliveries([result] if message == RETURN_MARKET_ITEM else result, now)
        self.reply(MY_MARKET_INFO, self.market_snapshot(now))
        if message == OPEN_MARKET:
            self.server.broadcast_market_stall(self.scene, result, opened=True)
        elif message == CLOSE_MARKET:
            self.server.broadcast_market_stall(self.scene, closing_market, opened=False)

    def view_guild_auction(self, payload, *, decoded=None):
        """Return the active authored lots of the role's current guild.

        Read membership and lots together. A queued reply also checks
        membership and role selection when it reaches the socket.

        Args:
            payload: Encoded guild activity and World favorite request fields.
            decoded: Optional request model from the dispatcher.
        """
        if not global_auction.guild_auction_request(payload, decoded=decoded):
            return
        with self.server.world.transaction() as database:
            member = local_guild.membership(database, self.role_id)
            if member is None:
                return
            guild_id = member["id"]
            now = int(self.server.world.clock())
            lots = local_auction_bid.active_guild_item_lots(database, guild_id, now)
            body = global_auction.guild_auction_message(lots, now)
        if self.scene_update_thread is None:
            self.reply(global_auction.GUILD_INFO_RESULT, body)
        elif self.scene_player is not None:
            self.write_reply(
                global_auction.GUILD_INFO_RESULT, body, expected_player=self.scene_player, guild_id=guild_id
            )

    def refresh_auction_lot(self, payload, *, decoded=None):
        """Return the committed state of one requested auction row.

        Its timer drives settlement in the authored bid ledger. Both native
        auction views can refresh a row and guild rows require current membership.

        Args:
            payload: Encoded auction type and item row GUID.
            decoded: Optional request model from the dispatcher.
        """
        refresh = global_auction.lot_refresh(payload, decoded=decoded)
        expected_player = self.scene_player
        if (
            refresh is None
            or self.account.character_id != self.role_id
            or (self.scene_update_thread is not None and expected_player is None)
        ):
            return
        auction_type, lot_id = refresh
        guild_auction = auction_type == global_auction.GUILD_WAR_ACTIVITY
        if guild_auction and not self.server.test_guild_auction:
            return
        clock = self.server.world.clock
        now = int(clock())
        try:
            with self.server.world.transaction() as database:
                member = local_guild.membership(database, self.role_id) if guild_auction else None
                if guild_auction and member is None:
                    return
                guild_id = member["id"] if member is not None else None
                lot = local_auction_bid.item_lot(database, lot_id, guild_id)
                if lot is None:
                    return
            if lot["closed_at"] is None and lot["expires_at"] <= now:
                self.server.settle_viewed_bid(self.account, self.role_id, lot_id, guild_id=guild_id)
            with self.server.world.transaction() as database:
                if guild_auction:
                    member = local_guild.membership(database, self.role_id)
                    if member is None or member["id"] != guild_id:
                        return
                lot = local_auction_bid.item_lot(database, lot_id, guild_id)
                if lot is None:
                    return
                state = global_auction.BIDDING_STATE
                if lot["closed_at"] is not None:
                    state = global_auction.FINISHED_STATE if lot["amount"] else global_auction.FAILED_STATE
                encode_row = (
                    global_auction.guild_auction_item if guild_auction else global_auction.world_bid_lot_message
                )
                body = command_type(global_auction.LOT_UPDATE)(
                    f1=auction_type, f2=encode_row(lot, now, state=state)
                ).SerializeToString()
        except RuleError:
            return
        except storage_errors.Error as error:
            record(
                "game_auction_refresh_failed",
                role_id=self.role_id,
                auction_type=auction_type,
                error=type(error).__name__,
            )
            return
        if self.scene_update_thread is None:
            self.reply(global_auction.LOT_UPDATE, body)
        else:
            self.write_reply(global_auction.LOT_UPDATE, body, expected_player=expected_player, guild_id=guild_id)

    def bid_on_guild_auction(self, request):
        """Apply an eligible native bid using the authored credit ledger.

        Apply the configured membership rule through the shared bid
        transaction. The authored ledger uses its own synthetic credit balance.

        Args:
            request: Validated fields from a native type-0 bid request.
        """
        lot_id = request[2] - MAX_BAG_GUID
        expected_player = self.scene_player
        if self.scene_update_thread is not None and expected_player is None:
            return
        now = int(self.server.world.clock())
        try:
            with self.server.world.transaction() as database:
                membership = local_guild.membership(database, self.role_id)
                if membership is None:
                    return
                guild_id = membership["id"]
                lot = next(
                    (
                        row
                        for row in local_auction_bid.active_guild_item_lots(database, guild_id, now)
                        if row["id"] == lot_id
                    ),
                    None,
                )
                if lot is None or lot["item_id"] != request[5]:
                    return
            local_auction_bid.place_bid(
                self.server.world.account_store,
                lot_id,
                self.role_id,
                request[3],
                self.server.world.clock,
                initial=self.server.test_bid_credits,
                bag=self.server.bag,
                role_selected=self.account.character_id == self.role_id,
                expected_guild_id=guild_id,
                guild_membership_24h=self.server.test_guild_auction_membership_24h,
            )
            now = int(self.server.world.clock())
            with self.server.world.transaction() as database:
                membership = local_guild.membership(database, self.role_id)
                if membership is None or membership["id"] != guild_id:
                    return
                updated = next(
                    (
                        row
                        for row in local_auction_bid.active_guild_item_lots(database, guild_id, now)
                        if row["id"] == lot_id
                    ),
                    None,
                )
                if updated is None:
                    return
                body = global_auction.guild_lot_update(updated, now)
        except RuleError:
            return
        except storage_errors.Error as error:
            record("game_guild_auction_bid_failed", role_id=self.role_id, error=type(error).__name__)
            return
        if self.scene_update_thread is None:
            self.reply(global_auction.LOT_UPDATE, body)
        else:
            self.write_reply(global_auction.LOT_UPDATE, body, expected_player=expected_player, guild_id=guild_id)

    def bid_on_world_auction(self, request):
        """Apply a World type-1 bid to the opt-in synthetic credit ledger."""
        guid, amount, item_id = request[2], request[3], request[5]
        lot_id = guid - local_auction_bid.WORLD_BID_GUID_BASE
        role_selected = self.account.character_id == self.role_id
        now = int(self.server.world.clock())
        try:
            lot = local_auction_bid.read_bid_lot_for(
                self.server.world.account_store,
                lot_id,
                self.role_id,
                role_selected=role_selected,
            )
            delivery = lot.get("delivery")
            if (
                lot.get("guild_id") is not None
                or lot["closed_at"] is not None
                or lot["expires_at"] <= now
                or delivery is None
                or delivery["item_id"] != item_id
            ):
                return
            local_auction_bid.place_bid(
                self.server.world.account_store,
                lot_id,
                self.role_id,
                amount,
                self.server.world.clock,
                initial=self.server.test_bid_credits,
                bag=self.server.bag,
                role_selected=role_selected,
            )
        except RuleError:
            return
        except storage_errors.Error as error:
            record("game_world_auction_bid_failed", role_id=self.role_id, error=type(error).__name__)
            return
        self.reply(global_auction.BUY_RESULT, global_auction.AuctionBuyResult(auction_guid=guid).SerializeToString())

    def view_auction_history(self):
        """Return the selected role's settlements from the enabled auction ledgers.

        The client uses one Records screen for sales and purchases. The bid
        ledger remains separate from the fixed-price ledger while serving it.
        """
        profile = self.server.auction
        buyouts = profile is not None and profile.buyout_starting_balance is not None
        bids = self.server.test_bid_credits is not None
        if not (buyouts or bids):
            return
        if bids:
            self.server.retry_auction_deliveries(self.account, self.role_id)
        with self.server.world.transaction() as database:
            role = owned_role(database, self.account.id, self.role_id)
            if role is None:
                return
            history = global_auction.sale_history_message(database, self.role_id, buyouts=buyouts, bids=bids)
        self.reply(global_auction.HISTORY_RESULT, history)

    def use_world_auction(self, message, payload, *, decoded=None):
        """Update auctions and publish committed changes to the current role.

        A seller refreshing the local fixed-price list collects unsold
        lots whose display windows have ended. A new listing collects
        the same returns before checking the quota and commits them only
        when the replacement listing succeeds.

        Args:
            message: Auction command received from the active session.
            payload: Encoded arguments for the command.
            decoded: Optional request model from the dispatcher.
        """
        request = global_auction.arguments(message, payload, decoded=decoded)
        if request is None:
            return
        profile = self.server.auction
        local_fixed_price = profile.buyout_starting_balance is not None
        if message == global_auction.BUY:
            if not local_fixed_price:
                return
            try:
                receipt = self.server.buy_out_auction(
                    self.account, self.role_id, request[2], request[3], item_id=request[5]
                )
            except RuleError:
                return
            except storage_errors.Error as error:
                record("game_auction_buyout_failed", role_id=self.role_id, error=type(error).__name__)
                return
            self.reply(
                global_auction.BUY_RESULT,
                global_auction.AuctionBuyResult(auction_guid=receipt["lot_id"]).SerializeToString(),
            )
            return
        auction_clock = self.server.world.clock
        if message in (global_auction.SELL_INFO, global_auction.LOOK):
            bids = (
                message == global_auction.LOOK
                and self.server.test_bid_credits is not None
                and request[2] == global_auction.BIDDING_VIEW
            )
            with self.server.world.transaction(write=bids) as database:
                if message == global_auction.SELL_INFO:
                    location = global_auction.eligible_stack(
                        database, profile, self.role_id, request[1], int(auction_clock())
                    )
                    response = (global_auction.SELL_QUOTE, profile.quote(location[1].item_id)) if location else None
                else:
                    now = int(auction_clock())
                    world_bids = None
                    if bids:
                        local_auction_bid.advance_event_rewards(
                            database, now, bag=self.server.bag, guild_storage_slots=self.server.guild_storage_slots
                        )
                        world_bids = local_auction_bid.active_world_item_lots(database, now).fetchall()
                    response = (
                        global_auction.LOOK_RESULT,
                        global_auction.look_message(
                            database,
                            request,
                            now,
                            fixed_price=local_fixed_price,
                            world_bids=world_bids,
                        ),
                    )
            if response is not None:
                self.reply(*response)
            return
        reserved = returned = None
        expired = []
        collect_expired = local_fixed_price and message in (global_auction.ASK_SELL_LIST, global_auction.SELL)
        writes = collect_expired or message in (global_auction.SELL, global_auction.CANCEL)
        with self.server.world.transaction(write=writes) as database:
            now = int(auction_clock())
            if collect_expired:
                expired = global_auction.expire_local_listings(database, self.role_id, now)
            if message == global_auction.SELL:
                reserved = global_auction.list_stack(
                    database, profile, self.role_id, request[1], request[2], request[3], now
                )
                if reserved is None:
                    database.rollback()
                    return
            elif message == global_auction.CANCEL:
                returned = global_auction.cancel_listing(database, self.role_id, request[1], now)
                if returned is None:
                    return
            lots = global_auction.owned_lots(database, self.role_id)
        if reserved is not None:
            slots, balance = reserved
            self.publish_bag_slots(slots)
            self.publish_wallet({SILVER_COIN: balance})
            record(
                "game_auction_listed",
                role_id=self.role_id,
                source_guid=request[1],
                base_price=request[2],
                buyout_price=request[3],
            )
        if returned is not None:
            self.publish_mail(returned)
            record("game_auction_cancelled", role_id=self.role_id, lot_guid=request[1], mail_guid=returned.guid)
        if expired:
            self.sync_deliveries(expired, now)
        self.reply(
            global_auction.SYNC_QUOTA, command_type(global_auction.SYNC_QUOTA)(f1=len(lots), f2=profile.max_lots)
        )
        self.reply(
            global_auction.SELL_LIST,
            command_type(global_auction.SELL_LIST)(f1=[global_auction.lot_message(lot, now) for lot in lots]),
        )

    def sync_deliveries(self, deliveries, now):
        """Publish newly delivered mail that is still visible to this character.

        Args:
            deliveries: Saved messages to look up in the current inbox.
            now: Current world time in seconds.
        """
        with self.server.world.transaction() as database:
            for delivery in deliveries:
                mail = find_mail(database, self.role_id, delivery.guid, now)
                if mail is not None:
                    self.publish_mail(mail)

    def publish_mail(self, mail):
        self.reply(MAIL_UPDATE, mail.packet())
        if mail.expires_at is not None:
            self.mail_expirations[mail.guid] = mail.expires_at

    def sync_mail(self):
        """Remove expired messages from view and publish the current inbox."""
        now = int(self.server.world.clock())
        self.expire_mail(now)
        with self.server.world.transaction() as database:
            inbox = mail_inbox(database, self.role_id, now)
        self.entry_mail_guids = {mail.guid for mail in inbox}
        for mail in inbox:
            self.publish_mail(mail)

    def expire_mail(self, now):
        """Notify the client about expired entries in the visible inbox.

        Args:
            now: Current world time in seconds.
        """
        for guid, expires_at in tuple(self.mail_expirations.items()):
            if now >= expires_at:
                self.reply(MAIL_DELETE, command_type(MAIL_DELETE)(f1=guid))
                del self.mail_expirations[guid]

    def update_mailbox(self, payload, *, decoded=None):
        """Apply the requested mailbox action to the selected character.

        Args:
            payload: Unmasked Protobuf payload.
            decoded: Protobuf model already parsed by the dispatcher, when present.
        """
        args = mail_arguments(payload, decoded=decoded)
        if args is None or self.role_id is None:
            return
        operation, guids = args
        if operation not in (READ_MAIL, CLAIM_MAIL, DELETE_MAIL, STORE_MAIL):
            return
        now = int(self.server.world.clock())
        with self.server.world.transaction(write=True) as database:
            if operation in (READ_MAIL, STORE_MAIL):
                update_mail = read_mail if operation == READ_MAIL else toggle_favorite
                updates = [update_mail(database, self.role_id, guid, now) for guid in guids]
            elif operation == CLAIM_MAIL:
                updates = [
                    claim_mail(database, self.role_id, guid, now, self.server.bag, self.server.wallet_defaults)
                    for guid in guids
                ]
            else:
                updates = [guid for guid in guids if delete_mail(database, self.role_id, guid, now)]
        for update in updates:
            if update is None:
                continue
            if operation in (READ_MAIL, STORE_MAIL):
                self.reply(MAIL_UPDATE, update.packet())
            elif operation == CLAIM_MAIL:
                self.publish_bag_slots(update.slots)
                if update.balances:
                    self.publish_wallet(update.balances)
                self.reply(MAIL_UPDATE, update.mail.packet())
            else:
                self.reply(MAIL_DELETE, command_type(MAIL_DELETE)(f1=update))
                self.mail_expirations.pop(update, None)

    def sync_bag(self):
        """Publish the selected role's inventory and active item cooldowns.

        Returns:
            Published backpack slots for comparison with deliveries committed during entry.
        """
        buyback = None
        depot = None
        depot_flags = None
        kitbag = None
        kit_pack = None
        with self.server.world.transaction() as database:
            slots = load_bag(database, self.role_id)
            preferences = global_auto_sell.settings(database, self.role_id)
            study = global_study_bag.snapshot(database, self.role_id)
            equipment = load_equipment(database, self.role_id)
            refinement_levels = self.refinement_levels(chain(slots.values(), equipment.values()), database=database)
            fate_items = self.fate_bag_items(slots.values(), database=database)
            cooldowns = load_cooldowns(database, self.role_id, time_ns() // 1_000_000)
            drops = (
                []
                if self.server.public_ground_items
                else load_ground_drops(database, self.role_id, self.scene, now=self.server.world.clock())
            )
            if self.server.shop is not None and self.server.shop.buyback:
                buyback = load_buyback(database, self.role_id)
            if self.server.depot is not None:
                depot = load_depot(database, self.role_id)
                if self.server.depot.group_levels:
                    depot_flags = depot_flags_message(database, self.role_id, self.server.depot)
            if self.server.kitbag_items is not None:
                kitbag = load_bag(database, self.role_id, kitbag=True)
            if (rule := self.native_kit_pack_rule()) is not None:
                kit_pack = self.equipped_kit_pack_message(database, rule, equipment.get(EQUIPPED_CONTAINER_SLOT))
        capacity = max(self.server.bag.slots, max(slots, default=-1) + 1)
        if kitbag is not None:
            self.bag_capacity = capacity = max(capacity, self.bag_capacity)
        self.reply(RESIZE_BAG, resize_message(capacity))
        if kitbag is not None:
            self.reply(RESIZE_BAG, resize_message(KITBAG_SLOTS, pack_type=KITBAG))
        slots.update(dict.fromkeys(self.bag_slots - slots.keys()))
        self.publish_bag_slots(slots, refinement_levels=refinement_levels, fate_items=fate_items)
        if kitbag is not None:
            kitbag.update(dict.fromkeys(self.kitbag_slots - kitbag.keys()))
            self.publish_bag_slots(kitbag, kitbag=True)
        if depot is not None:
            capacity = max(self.server.depot.slots, max(depot, default=-1) + 1)
            self.reply(RESIZE_BAG, resize_message(capacity, pack_type=DEPOT_PACK))
            depot.update(dict.fromkeys(self.depot_slots - depot.keys()))
            for slot, stack in sorted(depot.items()):
                self.publish_depot_slot(slot, stack)
        if depot_flags is not None:
            self.reply(SYNC_DEPOT_FLAGS, depot_flags)
        if study:
            self.reply(global_study_bag.SYNC, study)
        for preference in preferences.values():
            self.reply(global_auto_sell.SAVED, preference)
        if buyback is not None:
            buyback.update(dict.fromkeys(self.buyback_slots - buyback.keys()))
            self.publish_buyback_slots(buyback)
        for slot in sorted(self.equipment_slots | equipment.keys()):
            stack = equipment.get(slot)
            level = refinement_levels.get(stack.guid, 0) if stack is not None else 0
            self.publish_equipment_slot(slot, stack, refinement_level=level)
        if kit_pack is not None:
            self.reply(SYNC_KIT_PACK, kit_pack)
        for cooldown_id, milliseconds in cooldowns:
            self.reply(UPDATE_COOLDOWN, cooldown_message(cooldown_id, milliseconds))
        for drop in drops:
            self.reply(DROP_ITEM_INFO, drop.packet())
        return slots

    def refinement_levels(self, stacks, *, database=None):
        """Read saved refinement once for a set of inventory updates.

        Args:
            stacks: Item stacks being published, including any cleared slots.
            database: Existing connection when publishing a transactional snapshot.

        Returns:
            The saved refinement ranks keyed by eligible item GUID.
        """
        if self.server.bag is None or (rule := self.server.bag.refinement) is None:
            return {}
        targets = {stack.item_id for stack in stacks if stack is not None and stack.item_id in rule.eligible_item_ids}
        if not targets:
            return {}
        with nullcontext(database) if database is not None else self.server.world.transaction() as reader:
            return {
                guid: level
                for item_id in targets
                for guid, level in lab_refinement.refinement_levels(reader, self.role_id, item_id).items()
            }

    def fate_bag_items(self, stacks, *, database=None):
        """Read presentation fields for eligible native charms in the bag.

        Args:
            stacks: Backpack stacks about to be sent.
            database: An existing connection for a consistent entry snapshot.

        Returns:
            The saved Fate data keyed by item GUID.
        """
        rule = self.server.fate_charms
        if rule is None or not rule.native_wire:
            return {}
        with nullcontext(database) if database is not None else self.server.world.transaction() as reader:
            level = role_store.level(reader, self.role_id)
            return rule.wire_items(reader, self.role_id, stacks, level=level if level is not None else 1)

    def publish_bag_slots(
        self,
        slots,
        *,
        kitbag=False,
        refinement_levels=None,
        recipient_id=None,
        fate_items=None,
        entry_refresh=False,
        defer_entry=False,
    ):
        """Send changed slots from the selected role's backpack or Knapsack.

        Another session may deliver notifications out of commit order. Read
        its affected slots under the recipient's send lock and finish the
        read transaction before writing to the socket. When requested, defer
        physical stack changes during entry until the initial snapshot has
        been published and the scene player is ready.

        Args:
            slots: Changed stacks keyed by slot, with None for cleared slots.
            kitbag: Whether these slots belong to Knapsack.
            refinement_levels: Previously read refinement ranks by GUID for the main backpack.
            recipient_id: When publishing for another session, the exact role that may receive these slots.
            fate_items: Native Fate data read in the inventory transaction.
            entry_refresh: Reconcile deferred changes against the published entry snapshot.
            defer_entry: Defer a physical backpack change while the recipient is entering.
        """
        with self.send_lock if recipient_id is not None else nullcontext():
            player = None
            if recipient_id is not None:
                if (
                    self.role_id != recipient_id
                    or self.role_selection_pending
                    or not self.scene_acknowledged
                    or self.account.game_socket is not self.request
                    or not self.server.session_valid(self.account, self.token)
                ):
                    return
                pending = self.entry_bag_updates
                if entry_refresh:
                    self.entry_bag_updates = None
                    if not pending:
                        return
                elif defer_entry and pending is not None:
                    pending.update(slots)
                    return
                player = self.scene_player
                if self.scene_update_thread is not None and player is None:
                    return
                try:
                    with self.server.world.transaction() as database:
                        current = load_bag(database, recipient_id, kitbag=kitbag)
                        if entry_refresh:
                            slots = {
                                slot: current.get(slot) for slot in pending if current.get(slot) != slots.get(slot)
                            }
                        else:
                            slots = {slot: current.get(slot) for slot in slots}
                        refinement_levels = {} if kitbag else self.refinement_levels(slots.values(), database=database)
                        fate_items = {} if kitbag else self.fate_bag_items(slots.values(), database=database)
                except storage_errors.OperationalError as error:
                    if not write_contention(error, include_locked=False):
                        raise
                    record("game_inventory_refresh_busy", role_id=recipient_id, slots=sorted(slots))
                    return
            else:
                if refinement_levels is None:
                    refinement_levels = {} if kitbag else self.refinement_levels(slots.values())
                if fate_items is None:
                    fate_items = {} if kitbag else self.fate_bag_items(slots.values())
            occupied = self.kitbag_slots if kitbag else self.bag_slots
            offset = self.bag_capacity if kitbag else 0
            for slot, stack in sorted(slots.items()):
                level = refinement_levels.get(stack.guid) if stack is not None else None
                positions = None
                if stack is not None and stack.guid in fate_items:
                    positions, level = fate_items[stack.guid]
                body = item_message(offset + slot, stack, refinement_level=level, fate_positions=positions)
                if recipient_id is None:
                    self.reply(UPDATE_ITEM, body)
                else:
                    self.write_reply(UPDATE_ITEM, body, expected_player=player)
                if stack is None:
                    occupied.discard(slot)
                else:
                    occupied.add(slot)

    def native_kit_pack_rule(self):
        """Return the container rule when native KitPack exchange is enabled."""
        rule = self.server.bag.container
        if rule is not None and rule.advertise_kitpack and rule.native_sack_slot and rule.slots <= KIT_PACK_SLOTS:
            return rule
        return None

    @staticmethod
    def equipped_kit_pack_message(database, rule, sack):
        """Encode the equipped Sack's snapshot or clear all KitPack positions.

        Args:
            database: Connection reading the selected role's container contents.
            rule: Enabled native KitPack profile.
            sack: Stack in the role's Sack slot, or None if it is empty.

        Returns:
            A complete packet body for the equipped Sack or an empty slot.
        """
        if sack is None or sack.item_id != rule.item_id:
            return kit_pack_message(0, {})
        return kit_pack_message(rule.slots, load_equipped_container(database, sack.guid))

    def handle_kit_pack(self, message, payload, *, decoded=None):
        """Open the equipped Sack or move a whole stack between both packs.

        All actions use the active character's equipped item. Publish the bag
        and Sack snapshots after the selected stack has moved in one transaction.

        Args:
            message: Opcode for opening the pack, depositing, or withdrawing.
            payload: Encoded container GUID or transfer GUID and quantity.
            decoded: Optional request model from the dispatcher.
        """
        profile = self.server.bag
        if (rule := self.native_kit_pack_rule()) is None:
            return
        if message == START_KIT_PACK:
            guid, quantity = equipment_guid(payload, command=message, decoded=decoded), None
            if guid is None:
                return
        else:
            request = kit_pack_transfer(payload, command=message, decoded=decoded)
            if request is None:
                return
            guid, quantity = request
        changed = None
        try:
            with self.server.world.transaction(write=quantity is not None) as database:
                sack = load_equipment(database, self.role_id).get(EQUIPPED_CONTAINER_SLOT)
                if sack is None or sack.item_id != rule.item_id:
                    return
                if quantity is None and guid != sack.guid:
                    return
                if quantity is not None:
                    changed = move_container_stack(
                        database,
                        profile,
                        self.role_id,
                        sack.guid,
                        guid,
                        deposit=message == PUT_KIT_PACK,
                        quantity=quantity,
                    )
                    if changed is None:
                        return
                contents = load_equipped_container(database, sack.guid)
        except storage_errors.IntegrityError:
            return
        if changed is not None:
            self.publish_bag_slots(changed)
        self.reply(SYNC_KIT_PACK, kit_pack_message(rule.slots, contents))

    def publish_equipment_slot(self, slot, stack, *, refinement_level=0):
        """Send one changed slot from the selected role's equipment pack.

        Keep the authored container's storage index when publishing its
        native Sack index to the client.

        Args:
            slot: Zero-based stored equipment slot index.
            stack: Equipped item or None to clear the slot.
            refinement_level: Saved rank, or zero for an unrefined item.
        """
        container = self.server.bag.container
        client_slot = (
            SACK_CLIENT_SLOT
            if slot == EQUIPPED_CONTAINER_SLOT and container is not None and container.native_sack_slot
            else slot
        )
        self.reply(
            UPDATE_ITEM,
            item_message(
                client_slot,
                stack,
                pack_type=EQUIPMENT_PACK,
                refinement_level=refinement_level or None,
            ),
        )
        if stack is None:
            self.equipment_slots.discard(slot)
        else:
            self.equipment_slots.add(slot)

    def publish_depot_slot(self, slot, stack):
        self.reply(UPDATE_ITEM, item_message(slot, stack, pack_type=DEPOT_PACK))
        if stack is None:
            self.depot_slots.discard(slot)
        else:
            self.depot_slots.add(slot)

    def transfer_depot_item(self, payload, *, deposit):
        """Move a stack between backpack and depot when the character is nearby.

        Args:
            payload: Unmasked Protobuf payload.
            deposit: Move to the depot if true, otherwise return to the backpack.
        """
        guid = depot_item_guid(payload)
        if guid is None or not self.server.depot.nearby(self.scene.npcs, self.position):
            return
        kitbag = False
        result = None
        with self.server.world.transaction(write=True) as database:
            if not deposit and self.server.kitbag_items is not None:
                result = move_depot(
                    database,
                    self.role_id,
                    self.server.bag,
                    self.server.depot,
                    guid,
                    deposit=False,
                    destination_kitbag_items=self.server.kitbag_items,
                )
                kitbag = result is not None
            if result is None:
                result = move_depot(database, self.role_id, self.server.bag, self.server.depot, guid, deposit=deposit)
            if result is None and deposit and self.server.kitbag_items is not None:
                result = move_depot(
                    database, self.role_id, self.server.bag, self.server.depot, guid, deposit=True, source_kitbag=True
                )
                kitbag = result is not None
        if result is None:
            return
        source, destination, stack = result
        if deposit:
            self.publish_bag_slots({source: None}, kitbag=kitbag)
            self.publish_depot_slot(destination, stack)
        else:
            self.publish_depot_slot(source, None)
            self.publish_bag_slots({destination: stack}, kitbag=kitbag)
        record("game_depot_transfer", role_id=self.role_id, deposit=deposit, guid=guid, item_id=stack.item_id)

    def handle_quick_depot(self, message, payload):
        """Save a category selection or deposit the selected categories near a banker.

        Persist the whole transfer before sending client slot updates.

        Args:
            message: Native category change or quick Deposit message ID.
            payload: Decoded request body.
        """
        depot = self.server.depot
        if message == QUICK_DEPOT_DEPOSIT and (payload or not depot.nearby(self.scene.npcs, self.position)):
            return
        try:
            with self.server.world.transaction(write=True) as database:
                role = owned_role(database, self.account.id, self.role_id)
                if role is None:
                    return
                if message == SET_DEPOT_FLAG:
                    if not set_depot_flag(database, self.role_id, depot, role["level"], payload):
                        return
                    flags = depot_flags_message(database, self.role_id, depot)
                else:
                    moved = move_quick_depot(
                        database,
                        self.role_id,
                        self.server.bag,
                        depot,
                        role["level"],
                        include_kitbag=self.server.kitbag_items is not None,
                    )
        except storage_errors.IntegrityError:
            return
        if message == SET_DEPOT_FLAG:
            self.reply(SYNC_DEPOT_FLAGS, flags)
        else:
            for kitbag, source, destination, stack in moved:
                self.publish_bag_slots({source: None}, kitbag=kitbag)
                self.publish_depot_slot(destination, stack)

    def publish_buyback_slots(self, slots):
        for slot, stack in sorted(slots.items()):
            self.reply(UPDATE_ITEM, item_message(slot, stack, pack_type=BUYBACK_PACK))
            if stack is None:
                self.buyback_slots.discard(slot)
            else:
                self.buyback_slots.add(slot)

    def change_equipment(self, payload, *, equip, decoded=None):
        """Move an instance between the backpack and equipment and publish the saved slots.

        Args:
            payload: Encoded request containing the existing item GUID.
            decoded: Optional request model from the dispatcher.
            equip: Whether to equip rather than unequip the item.
        """
        if (guid := equipment_guid(payload, command=EQUIP_ITEM if equip else UNEQUIP_ITEM, decoded=decoded)) is None:
            return
        with self.server.world.transaction(write=True) as database:
            role = owned_role(database, self.account.id, self.role_id)
            if role is None:
                return
            change = move_equipment(database, self.server.bag, role, guid, equip=equip)
            if change is not None:
                refinement_levels = self.refinement_levels(change[2:], database=database)
        if change is not None:
            self.publish_equipment_change(change, equip=equip, refinement_levels=refinement_levels)

    def publish_equipment_change(self, change, *, equip, refinement_levels=None):
        """Publish the result of a committed equipment transaction.

        The native path reads refinement ranks in the movement transaction.
        Local callers can let the publisher read the committed ranks.

        Args:
            change: Source, destination, moved stack and any replaced stack.
            equip: Whether the moved item entered the equipment pack.
            refinement_levels: Previously read refinement ranks by GUID.
        """
        source, destination, stack, replaced = change
        if refinement_levels is None:
            refinement_levels = self.refinement_levels((stack, replaced))
        level = refinement_levels.get(stack.guid, 0)
        equip_slot = destination if equip else source
        record(
            "game_equipment_changed",
            role_id=self.role_id,
            guid=stack.guid,
            operation="equip" if equip else "unequip",
            slot=equip_slot,
        )
        if not equip:
            self.publish_equipment_slot(source, None)
            self.publish_bag_slots({destination: stack}, refinement_levels=refinement_levels)
        elif replaced is None:
            self.publish_bag_slots({source: None})
            self.publish_equipment_slot(destination, stack, refinement_level=level)
        if equip_slot == WEAPON_SLOT:
            visual = weapon_visual_id(self.server.bag, stack.item_id)
            if visual is not None or replaced is not None:
                active_visual = visual if equip and visual is not None else NO_WEAPON_VISUAL
                self.reply(
                    BROADCAST_ATTRIBUTES,
                    command_type(BROADCAST_ATTRIBUTES)(f1=self.role_id, f9=active_visual).SerializeToString(),
                )
        if replaced is not None:
            self.publish_equipment_slot(destination, stack, refinement_level=level)
            self.publish_bag_slots({source: replaced}, refinement_levels=refinement_levels)
        if equip_slot == EQUIPPED_CONTAINER_SLOT and (rule := self.native_kit_pack_rule()) is not None:
            with self.server.world.transaction() as database:
                kit_pack = self.equipped_kit_pack_message(database, rule, stack if equip else None)
            self.reply(SYNC_KIT_PACK, kit_pack)
        if equip_slot == WEAPON_SLOT and self.server.has_fixed_weapon_attack:
            self.sync_attributes(self.server.role(self.account.id, self.role_id))
        if equip_slot == global_starplate.STARPLATE_SLOT and self.server.starplate is not None:
            if (role := self.server.role(self.account.id, self.role_id)) is not None:
                self.sync_starplate(role)

    def refine_equipment(self, payload, sequence, *, decoded=None):
        """Handle an authored refinement step at its configured NPC.

        Require the selected refiner or one unambiguous nearby refiner for
        the Bag route. Reuse the transactional equipment and material update.

        Args:
            payload: Encoded request containing the NPC and item identifiers.
            decoded: Optional request model from the dispatcher.
            sequence: Client frame sequence used to reject repeated operations.
        """
        rule = self.server.bag.refinement
        if (
            rule is None
            or rule.npc_data_id is None
            or (request := lab_refinement.refine_request(payload, decoded=decoded)) is None
        ):
            return
        refiners = [
            npc
            for npc in self.scene.npcs
            if npc.data_id == rule.npc_data_id
            and npc.server_id != self.role_id
            and request.npc_id in (None, npc.server_id)
            and math.dist(self.position, npc.position) <= rule.npc_radius
        ]
        if (
            len(refiners) != 1
            or sequence is None
            or (self.refine_sequence is not None and not 0 < (sequence - self.refine_sequence) % (2**32) < 2**31)
        ):
            return
        self.refine_sequence = sequence
        with suppress(RuleError):
            self.server.item_refinement(self.account, self.role_id, request.guid, improve=True, request=request)

    def inherit_refinement(self, payload, *, decoded=None):
        """Publish both backpack ranks after an authored transfer commits.

        The request has no receipt identifier. Repeating the same request
        after a successful transfer finds an unranked source and does nothing.

        Args:
            payload: Encoded backpack destination and source GUIDs.
            decoded: Optional request model from the dispatcher.
        """
        rule = self.server.bag.refinement
        if (
            rule is None
            or not rule.allow_transfer
            or (request := lab_refinement.inherit_request(payload, decoded=decoded)) is None
        ):
            return
        source, destination = request
        try:
            with self.server.world.transaction(write=True) as database:
                if owned_role(database, self.account.id, self.role_id) is None:
                    return
                _, level = lab_refinement.move_refinement(database, self.role_id, source, destination, rule)
                slots = dict(owned_bag_stack(database, self.role_id, guid) for guid in request)
        except RuleError:
            return
        except storage_errors.Error:
            record("game_refinement_transfer_write_rejected", role_id=self.role_id)
            return
        self.publish_bag_slots(slots, refinement_levels={source: 0, destination: level})

    def inlay_role_gem(self, payload, *, decoded=None):
        """Publish the new weapon gem only after its material and slot commit together.

        Args:
            payload: Encoded client order selecting the role slot and stone GUID.
            decoded: Optional request model from the dispatcher.
        """
        gem_guid = lab_gem_socket.role_socket_gem_guid(payload, decoded=decoded)
        if gem_guid is None:
            return
        try:
            with self.server.world.transaction(write=True) as database:
                role = owned_role(database, self.account.id, self.role_id)
                if role is None:
                    return
                changes = lab_gem_socket.inlay_role_gem(database, role, self.server.gem_socket, gem_guid)
                if not changes:
                    return
                slots = lab_gem_socket.role_gem_slots(database, self.role_id)
        except storage_errors.Error:
            record("game_role_gem_write_rejected", role_id=self.role_id)
            return
        self.publish_bag_slots(changes)
        self.reply(lab_gem_socket.SYNC_GEM_SLOTS, slots)
        self.sync_attributes(role)
        self.reply(
            lab_gem_socket.OPERATE_GEM_RESULT,
            command_type(lab_gem_socket.OPERATE_GEM_RESULT)(f1=lab_gem_socket.INLAY_GEM),
        )
        record("game_role_gem_inlaid", role_id=self.role_id, gem_guid=gem_guid, gem_slot=lab_gem_socket.WEAPON_GEM_SLOT)

    def equip_artifact(self, payload, *, decoded=None):
        """Commit an owned artifact selection before publishing its active position.

        Args:
            payload: Encoded request containing a position in the artifact pack.
            decoded: Optional request model from the dispatcher.
        """
        pack = self.server.artifacts
        position = pack_position_request(payload, command=EQUIP_ARTIFACT, decoded=decoded)
        if position is None or position >= pack.capacity:
            return
        try:
            with self.server.world.transaction(write=True) as database:
                role = owned_role(database, self.account.id, self.role_id)
                if role is None or not pack.equip(database, role, position):
                    return
                health = reconcile_artifact_health(database, self.role_id, pack.artifacts)
                if health:
                    role = owned_role(database, self.account.id, self.role_id)
        except storage_errors.IntegrityError:
            record("game_artifact_equip_rejected", role_id=self.role_id, pack_pos=position)
            return
        record("game_artifact_equipped", role_id=self.role_id, pack_pos=position)
        self.reply(ARTIFACT_EQUIPPED, command_type(ARTIFACT_EQUIPPED)(f1=position))
        if health or pack.has_equipped_rating:
            self.sync_attributes(role)

    def upgrade_artifact(self, payload, *, decoded=None):
        """Commit a base-level increase and publish its Bag and artifact updates.

        Args:
            payload: Encoded request containing a position in the artifact pack.
            decoded: Optional request model from the dispatcher.
        """
        pack = self.server.artifacts
        position = pack_position_request(payload, command=UPGRADE_ARTIFACT, decoded=decoded)
        if position is None or position >= pack.capacity:
            return
        try:
            with self.server.world.transaction(write=True) as database:
                role = owned_role(database, self.account.id, self.role_id)
                if role is None:
                    return
                upgrade = pack.upgrade(
                    database, role, position, default_silver=self.server.wallet_defaults.get(SILVER_COIN, 0)
                )
                if upgrade is None:
                    return
                health = reconcile_artifact_health(database, self.role_id, pack.artifacts)
                if health:
                    role = owned_role(database, self.account.id, self.role_id)
        except storage_errors.IntegrityError:
            record("game_artifact_upgrade_rejected", role_id=self.role_id, pack_pos=position)
            return
        changes, balance, update = upgrade
        record("game_artifact_upgraded", role_id=self.role_id, pack_pos=position)
        self.publish_bag_slots(changes)
        if balance is not None:
            self.publish_wallet({SILVER_COIN: balance})
        self.reply(ARTIFACT_PACK, update)
        if health or pack.has_equipped_rating:
            self.sync_attributes(role)

    def upgrade_artifact_sync(self, payload, *, decoded=None):
        """Commit an artifact Sync step before publishing its new level.

        Args:
            payload: Encoded request containing a base ID and target Sync level.
            decoded: Optional request model from the dispatcher.
        """
        request = sync_request(payload, decoded=decoded)
        if request is None:
            return
        try:
            with self.server.world.transaction(write=True) as database:
                role = owned_role(database, self.account.id, self.role_id)
                if role is None:
                    return
                level = self.server.cultivation_level(self.role_id, database=database)
                upgrade = self.server.artifacts.upgrade_sync(
                    database,
                    role,
                    *request,
                    xiu_zhen=level,
                    default_silver=self.server.wallet_defaults.get(SILVER_COIN, 0),
                )
                if upgrade is None:
                    return
        except storage_errors.IntegrityError:
            record("game_artifact_sync_rejected", role_id=self.role_id, data_id=request[0])
            return
        changes, balance, update = upgrade
        if changes:
            self.publish_bag_slots(changes)
        if balance is not None:
            self.publish_wallet({SILVER_COIN: balance})
        self.reply(ARTIFACT_SYNC_DATA, update)
        artifact = self.server.artifacts.artifacts[request[0]]
        if artifact.sync_physical_attack or artifact.sync_rating:
            self.sync_attributes(role)

    def send_role_view(self, role):
        """Send the selected character's attributes for their own role view.

        Args:
            role: Character state for the current operation.
        """
        self.reply(SELF_ROLE_VIEW, encode_attributes(self.server.role_view_attributes(role), message=SELF_ROLE_VIEW))

    def rank_up_rune(self):
        """Commit and publish one prepared native Rune rank step."""
        try:
            with self.server.world.transaction(write=True) as database:
                snapshot = self.server.card_formation.snapshot(database, rank_up=True)
        except storage_errors.IntegrityError:
            return
        if snapshot is not None:
            self.reply(global_card_formation.SYNC_CARD, snapshot)

    def sync_card_formation(self, *, change=None, active_change=None):
        """Send the committed card placement to the role that owns it.

        Args:
            change: Validated placement or removal, or None when restoring state.
            active_change: Validated open or close operation for the authored array.
        """
        writing = change is not None or active_change is not None
        try:
            with self.server.world.transaction(write=writing) as database:
                snapshot = self.server.card_formation.snapshot(database, change=change, active_change=active_change)
        except storage_errors.Error as error:
            if not writing:
                raise
            record("game_card_formation_save_failed", role_id=self.role_id, reason=type(error).__name__)
            return
        if snapshot is not None:
            self.reply(global_card_formation.SYNC_CARD, snapshot)

    def offer_mount_spirit(self, role):
        """Add the merchant visit to the tracker once the character qualifies.

        The initial mission list already includes new entries. Later unlocks
        need a separate announcement when the client has that list.

        Args:
            role: Character entering the world or gaining a level.
        """
        quest = self.server.missions[self.server.mount_spirit_mission]
        if role["level"] < spirit.MIN_LEVEL:
            return
        accepted = self.server.change_mission(self.account.id, self.role_id, quest, commit=False)
        if accepted and self.mission_list_sent:
            self.publish_mission_acceptance(quest)

    def sync_mount_spirit(self, message=None, payload=b"", *, decoded=None):
        """Publish the Fairy roster or the committed Fight selection.

        Args:
            message: Request ID or None at scene entry or quest turn-in.
            payload: Decoded request from the current character.
            decoded: Optional request model from the dispatcher.
        """
        try:
            with self.server.world.transaction(write=message == spirit.SET_BATTLE) as database:
                replies = spirit.packets(
                    database, self.role_id, self.server.mount_spirit_mission, message, payload, decoded=decoded
                )
        except storage_errors.Error as error:
            record("game_mount_spirit_sync_failed", role_id=self.role_id, reason=type(error).__name__)
            return
        for code, body in replies:
            self.reply(code, body)

    def upgrade_pneuma(self, payload, *, decoded=None):
        """Publish the new star rank only after the shard debit commits."""
        card = global_pneuma.requested_star_up(payload, decoded=decoded)
        if card is None:
            return
        color = (
            2
            if card == global_pneuma.SNOWFOX
            else next(
                (
                    item.pneuma_color
                    for item in self.server.bag.items.values()
                    if item.pneuma_card == card and item.pneuma_color is not None
                ),
                None,
            )
        )
        try:
            with self.server.world.transaction(write=True) as database:
                result = global_pneuma.star_up(database, self.role_id, card, global_pneuma.STAR_COSTS.get(color))
        except storage_errors.Error as error:
            record("game_pneuma_upgrade_failed", role_id=self.role_id, reason=type(error).__name__)
            return
        if result is not None:
            self.reply(global_pneuma.SYNC_PNEUMA, result)

    def learn_companion_skill(self, message, payload, *, decoded=None):
        """Publish the new skill only after saving both the book and companion.

        Args:
            message: Fairy or Eidolon learning command.
            payload: Skill book request from the active character.
            decoded: Optional request model from the dispatcher.
        """
        try:
            with self.server.world.transaction(write=True) as database:
                if message in (spirit.LEARN, spirit.REPLACE):
                    result = spirit.learn(
                        database,
                        self.role_id,
                        self.server.mount_spirit_mission,
                        payload,
                        replace=message == spirit.REPLACE,
                        decoded=decoded,
                    )
                    reply = spirit.SYNC_PACK
                else:
                    result = global_eidolons.learn(
                        database,
                        self.role_id,
                        self.server.eidolon_missions,
                        self.server.eidolon_roster,
                        payload,
                        decoded=decoded,
                    )
                    reply = global_eidolons.LEARNED
        except storage_errors.Error as error:
            record("game_companion_learn_failed", message=message, role_id=self.role_id, reason=type(error).__name__)
            return
        if result is not None:
            slots, response = result
            self.publish_bag_slots(slots)
            self.reply(reply, response)
            if message == global_eidolons.LEARN and self.server.eidolon_roster:
                self.sync_eidolon_pack()

    def sync_eidolon_pack(self, *, open_ui=False):
        """Publish the role's committed companion roster without changing its selection."""
        try:
            with self.server.world.transaction() as database:
                pack = global_eidolons.pack(
                    database, self.role_id, self.server.eidolon_missions, self.server.eidolon_roster, open_ui=open_ui
                )
        except storage_errors.Error as error:
            record("game_eidolon_pack_failed", role_id=self.role_id, reason=type(error).__name__)
            return
        if pack is not None:
            self.reply(global_eidolons.SYNC_PACK, pack)

    def sync_eidolon(self, payload=None, *, decoded=None):
        """Publish the active quest companion only after the selection commits.

        Args:
            payload: Choice received from this role or None at scene entry.
            decoded: Optional request model from the dispatcher.
        """
        try:
            with self.server.world.transaction(write=payload is not None) as database:
                snapshot = global_eidolons.selection(
                    database, self.role_id, self.server.eidolon_missions, payload, decoded=decoded
                )
        except storage_errors.Error as error:
            record("game_eidolon_sync_failed", role_id=self.role_id, reason=type(error).__name__)
            return
        if snapshot is not None:
            self.reply(global_eidolons.SYNC, snapshot)

    def sync_fate_level(self, role, *, snapshot=False, refresh_items=True):
        """Publish Fate state at entry and when a level threshold is crossed.

        Args:
            role: Character with the committed level.
            snapshot: Restore all unlocked features on scene entry.
            refresh_items: Refresh changed positions unless quest rewards already include them.
        """
        if not self.server.fate_presets or not self.scene_acknowledged:
            return
        level = role["level"] or 1
        previous = self.fate_level_seen
        self.fate_level_seen = level
        minimum = self.server.fate_min_level or 1
        charms = self.server.fate_charms
        if level >= minimum and (snapshot or previous is None or previous < minimum):
            if self.server.native_fate_deployments:
                with self.server.world.transaction() as database:
                    deployed = charms.deployments(database, self.role_id)
                self.reply(global_eidolons.SYNC_FORMATION, global_eidolons.fate_formation(deployed))
            self.sync_fate_preset()
        if snapshot or previous is None or not refresh_items or not charms or not charms.native_wire:
            return
        if not any(previous < threshold <= level for threshold in charms.slot_levels.values()):
            return
        with self.server.world.transaction() as database:
            bag = load_bag(database, self.role_id)
            before = charms.wire_items(database, self.role_id, bag.values(), level=previous)
            after = charms.wire_items(database, self.role_id, bag.values(), level=level)
        changed = {slot: item for slot, item in bag.items() if before.get(item.guid) != after.get(item.guid)}
        self.publish_bag_slots(changed, fate_items=after)

    def sync_fate_preset(self, *, selected=None):
        """Publish the profile's preset after any selection commits.

        Args:
            selected: New preset for the active role, or None when restoring it.
        """
        with self.server.world.transaction(write=selected is not None) as database:
            minimum = self.server.fate_min_level
            if minimum is not None and ((level := role_store.level(database, self.role_id)) is None or level < minimum):
                return
            snapshot = global_fate_presets.snapshot(database, self.role_id, selected=selected)
        self.reply(global_fate_presets.SYNC_FATE, snapshot)

    def sync_partnership(self, *, role_id=None):
        """Send the committed partner for a confirmed role.

        The contract window builds the partner's model from their profession
        and appearance. Read both with the accepted relationship. An update
        published by another role stays bound to the original recipient.

        Args:
            role_id: Exact recipient for an update from another role, if supplied.
        """
        selected = self.role_id if role_id is None else role_id
        with self.server.world.transaction() as database:
            partner = partner_store.partner_details(database, selected)
        body = command_type(PARTNERSHIP_SYNC)(f1=NO_PARTNER if partner is None else partner["id"])
        if partner is not None:
            body.f2 = partner["name"]
            accepted_at = partner["accepted_at"]
            if accepted_at is not None:
                body.f3 = accepted_at
                body.f14 = accepted_at
            if partner["profession"] is not None:
                body.f8.f1.extend(appearance_values(partner))
                body.f9 = partner["profession"]
        if role_id is None:
            self.reply(PARTNERSHIP_SYNC, body)
        else:
            self.reply_to_friend_role(role_id, PARTNERSHIP_SYNC, body)

    def reply_to_friend_role(self, role_id, message, body):
        """Queue a relationship update only for the role currently assigned here.

        Keep the expected role on the queued frame so a later role change also
        invalidates the update.

        Args:
            role_id: Character that should receive the relationship update.
            message: Server opcode to send.
            body: Protobuf fields for that recipient.

        Returns:
            Whether the exact role was still present to receive the update.

        Raises:
            OSError: A synchronous write to the recipient failed.
        """
        with self.send_lock:
            if (
                self.friend_presence_role != role_id
                or self.request is not self.account.game_socket
                or not self.server.session_valid(self.account, self.token)
            ):
                return False
            self.write_reply(message, body, expected_present_role=role_id)
            return True

    def send_wedding_list(self):
        """Send the authorized part of the authored appointment list.

        The entrance window reads parallel arrays. The one configured
        reservation uses its persisted ID as the client's list index.
        """
        with self.server.world.transaction() as database:
            row = local_partners.active_ceremony(database, self.role_id, self.server.world.clock())
        body = command_type(WEDDING_LIST)()
        if row is not None and 0 < row["id"] < 2**31:
            body.f1.append(CHINESE_WEDDING_TYPE)
            body.f2.append(row["proposer_name"])
            body.f3.append(row["recipient_name"])
            body.f4.append(row["proposer_id"])
            body.f5.append(row["recipient_id"])
            body.f6.append(row["id"])
        self.reply_to_friend_role(self.role_id, WEDDING_LIST, body)

    def book_free_wedding(self, payload, *, decoded=None):
        """Reserve the authored free Chinese wedding for a confirmed couple.

        Use the party lock order and the existing appointment receipt. The
        calendar remains available through the ordinary list request.

        Args:
            payload: Wedding type, spouse ID, and the known free custom selections.
            decoded: Optional request model from the dispatcher.
        """
        source, _ = self.server.wedding_route
        guest_id = source.wedding_booking_guest_id
        slot = self.server.world.partnership_appointment
        if self.scene is not source or guest_id is None or slot is None:
            return

        fields = catalog.field_values(CREATE_WEDDING, payload, decoded=decoded)
        if (
            not fields
            or fields.get(1) != CHINESE_WEDDING_TYPE
            or 2 not in fields
            or fields.get(3) != FREE_WEDDING_CUSTOM_IDS
            or fields.get(4) != (0,) * len(FREE_WEDDING_CUSTOM_IDS)
        ):
            return
        spouse_id = fields[2]

        try:
            with self.server.team_lock:
                peers = self.server.team_peers()
                requester = peers.get(self.role_id)
                spouse = peers.get(spouse_id)
                if requester is None or requester[0] is not self or spouse is None or spouse[0].role_selection_pending:
                    return
                with self.server.world.transaction(write=True) as database:
                    now = self.server.world.clock()
                    pair = local_partners.snapshot(database, self.role_id, now)["partner"]
                    party = local_party.party_for(database, self.role_id)
                    if (
                        pair is None
                        or pair["role"]["id"] != spouse_id
                        or party is None
                        or party["leader_id"] != self.role_id
                        or {member["id"] for member in local_party.members(database, party["id"])}
                        != {self.role_id, spouse_id}
                    ):
                        return
                    key = f"wedding-{pair['id']}-{slot['starts_at']}-{slot['ends_at']}"
                    local_partners.appointment(
                        database,
                        self.role_id,
                        now,
                        slot,
                        {
                            "action": "reserve",
                            "guest_id": guest_id,
                            "request_id": key,
                        },
                    )
        except RuleError:
            return
        except storage_errors.Error as error:
            record("game_wedding_booking_unavailable", role_id=self.role_id, reason=type(error).__name__)

    def change_wedding_scene(self, payload, *, entering, decoded=None):
        """Join the exact reserved wedding instance or leave it for its source.

        Check the reservation and save the scene in one transaction. The
        reservation ID is the saved instance on which reentry depends.

        Args:
            payload: Unmasked native wedding request.
            decoded: Optional request model from the dispatcher.
            entering: Whether the request selects a wedding to join.
        """
        source, venue = self.server.wedding_route
        if entering:
            if (
                self.scene is not source
                or self.server.world.partnership_appointment is None
                or self.practice_aircraft is not None
                or self.airbus_ride is not None
            ):
                return
        elif payload or self.scene.class_id != venue.class_id:
            return
        try:
            with self.server.world.transaction(write=True) as database:
                role = owned_role(database, self.account.id, self.role_id)
                if (
                    role is None
                    or role["scene_class"] != self.scene.class_id
                    or (self.scene.practice_recovery and role["hp"] == 0)
                ):
                    return
                instance = role["scene_instance"]
                if entering and instance is None:
                    instance = source.instance
                if instance != self.scene.instance:
                    return
                destination = source
                if entering:
                    row = local_partners.active_ceremony(database, self.role_id, self.server.world.clock())
                    if row is None or not 0 < row["id"] < 2**31 or catalog.only_argument(decoded, payload) != row["id"]:
                        return
                    destination = replace(venue, instance=row["id"])
                role = self.server.save_copy_position(database, self.account.id, role, destination)
        except storage_errors.IntegrityError:
            return
        self.enter_scene(role, destination=destination)

    def change_partnership(self, payload, *, decoded=None):
        """Apply a native partnership proposal or recipient response.

        Persist the request through the HTTP relationship service's rules and
        notify an online recipient only after the proposal commits.

        Args:
            payload: Encoded marriage process and target role ID.
            decoded: Optional request model from the dispatcher.
        """
        args = catalog.unsigned_arguments(MARRIAGE_PROCESS, payload, 2, decoded=decoded)
        if not args:
            return
        action, target = args
        if (
            action
            not in (
                MARRIAGE_APPLY,
                MARRIAGE_OK,
                MARRIAGE_REFUSE,
                MARRIAGE_DIVORCE_APPLY,
                MARRIAGE_DIVORCE_OK,
                MARRIAGE_DIVORCE_REFUSE,
            )
            or not 0 < target < 2**63
        ):
            return
        now = self.server.world.clock()
        if action in (MARRIAGE_DIVORCE_OK, MARRIAGE_DIVORCE_REFUSE):
            try:
                result = self.server.settle_partnership_divorce(
                    self.account.id,
                    self.role_id,
                    target,
                    handler=self,
                    accept=action == MARRIAGE_DIVORCE_OK,
                )
            except RuleError:
                return
            except storage_errors.Error as error:
                record(
                    "game_partnership_divorce_failed",
                    role_id=self.role_id,
                    target_id=target,
                    error=type(error).__name__,
                )
                return
            if result is not None and result[0]:
                self.sync_partnership(role_id=self.role_id)
                if (partner := self.server.active_friend_handler(result[1], target)) is not None:
                    with suppress(OSError):
                        partner.sync_partnership(role_id=target)
                self.server.refresh_team(self.role_id)
            return
        proposal_notice = None
        divorce_notice = None
        accepted_partner_account = None
        try:
            with self.server.world.transaction(write=True) as database:
                author = owned_role(database, self.account.id, self.role_id)
                if author is None:
                    return
                if action == MARRIAGE_APPLY:
                    recipient = role_store.account_for_role(database, target)
                    if recipient is None or self.server.active_friend_handler(recipient, target) is None:
                        return
                    local_partners.propose(
                        database,
                        self.role_id,
                        self.account.id,
                        target,
                        now,
                        self.server.world.partnership_proposal_seconds,
                    )
                    proposal_notice = (
                        recipient,
                        target,
                        command_type(MARRIAGE_PROCESS_UPDATE)(
                            f1=MARRIAGE_MESSAGEBOX, f2=self.role_id, f3=author["name"]
                        ),
                    )
                elif action == MARRIAGE_DIVORCE_APPLY:
                    pair = partner_store.confirmed_pair(database, self.role_id, target)
                    recipient = role_store.account_for_role(database, target)
                    if (
                        pair is None
                        or recipient is None
                        or self.server.active_friend_handler(recipient, target) is None
                    ):
                        return
                    divorce_notice = (
                        pair["id"],
                        recipient,
                        target,
                        command_type(MARRIAGE_PROCESS_UPDATE)(
                            f1=MARRIAGE_DIVORCE_MESSAGEBOX, f2=self.role_id, f3=author["name"]
                        ),
                    )
                else:
                    proposal = partner_store.incoming(database, target, self.role_id, now)
                    if proposal is None:
                        return
                    if action == MARRIAGE_REFUSE:
                        local_partners.apply(
                            database,
                            self.role_id,
                            self.account.id,
                            {"action": "decline", "target": proposal["id"]},
                            now,
                            self.server.world.partnership_proposal_seconds,
                        )
                        return
                    local_partners.apply(
                        database,
                        self.role_id,
                        self.account.id,
                        {"action": "accept", "target": proposal["id"]},
                        now,
                        self.server.world.partnership_proposal_seconds,
                    )
                    accepted_partner_account = role_store.account_for_role(database, target)
        except RuleError:
            return
        except storage_errors.Error as error:
            record("game_partnership_change_failed", role_id=self.role_id, target_id=target, error=type(error).__name__)
            return
        if proposal_notice is not None:
            account_id, role_id, notification = proposal_notice
            if (peer := self.server.active_friend_handler(account_id, role_id)) is not None:
                with suppress(OSError):
                    peer.reply_to_friend_role(role_id, MARRIAGE_PROCESS_UPDATE, notification)
            return
        if divorce_notice is not None:
            partnership_id, account_id, role_id, notification = divorce_notice
            peer = self.server.active_friend_handler(account_id, role_id)
            if peer is None:
                return
            lifetime = self.server.world.partnership_proposal_seconds or DEFAULT_PARTNERSHIP_DIVORCE_SECONDS
            pending = self.server.begin_partnership_divorce(partnership_id, self, peer, lifetime)
            if pending is None:
                return
            try:
                delivered = peer.reply_to_friend_role(role_id, MARRIAGE_PROCESS_UPDATE, notification)
            except OSError:
                delivered = False
            if not delivered:
                self.server.cancel_partnership_divorce(pending)
            return
        self.sync_partnership(role_id=self.role_id)
        if (
            accepted_partner_account is not None
            and (partner := self.server.active_friend_handler(accepted_partner_account, target)) is not None
        ):
            with suppress(OSError):
                partner.sync_partnership(role_id=target)
        self.server.refresh_team(self.role_id)

    def sync_attributes(self, role):
        """Send the effective live attributes for a saved role.

        Args:
            role: Stored role attributes, or None if the role is unavailable.
        """
        if role is not None and (attributes := self.server.role_live_attributes(role)) is not None:
            self.reply(SYNC_ATTRIBUTES, encode_attributes(attributes))

    def upgrade_practice(self, payload, *, decoded=None):
        """Buy the requested Practice rank and publish its committed changes.

        A health rank changes the saved maximum, so the live update must read
        that maximum after the transaction writes it.

        Args:
            payload: Encoded request containing the selected Practice node.
            decoded: Optional request model from the dispatcher.
        """
        practice = self.server.practice.get(global_practice.upgrade_node(payload, decoded=decoded))
        if practice is None:
            return
        try:
            with self.server.world.transaction(write=True) as database:
                role = owned_role(database, self.account.id, self.role_id)
                if role is None:
                    return
                balance = practice.purchase(database, role, self.server.wallet_defaults[SILVER_COIN])
                if balance is None:
                    return
                rank = practice.rank(database, self.role_id)
                if "max_hp" in practice.bonus_for_rank(rank):
                    role = owned_role(database, self.account.id, self.role_id)
                stages = self.server.practice_breakthroughs.values()
                ranks = global_practice.learned_nodes(database, self.role_id) if stages else {}
                update = b"".join(
                    rule.snapshot(database, self.role_id, ranks)
                    for rule in stages
                    if practice.node_id in rule.required_nodes and rule.unlocked(database, self.role_id, ranks)
                )
        except storage_errors.IntegrityError:
            record("game_practice_write_rejected", role_id=self.role_id)
            return
        self.reply(global_practice.UPGRADE_RESPONSE, practice.rank_payload(rank))
        self.publish_wallet({SILVER_COIN: balance})
        self.sync_attributes(role)
        if update:
            self.reply(global_practice.BREAKTHROUGH_UPDATE, update)

    def prepare_practice_breakthrough(self, message, payload, *, decoded=None):
        """Apply the client's explicit Open or Charge Power to a native stage.

        Args:
            message: Native opening or charge command.
            payload: Cultivation stage and, for charging, optional batch count.
            decoded: Optional request model from the dispatcher.
        """
        opening = message == global_practice.BREAKTHROUGH_OPEN
        arguments = catalog.single_values(message, payload, decoded=decoded)
        if not arguments:
            return
        stage = arguments.get(1)
        count = arguments.get(2, 0)
        if stage is None or not 0 <= count <= 2**31 - 1:
            return
        rule = self.server.practice_breakthroughs.get(stage)
        if rule is None or not rule.native:
            return
        slots = {}
        try:
            with self.server.world.transaction(write=True) as database:
                role = owned_role(database, self.account.id, self.role_id)
                if role is None or not rule.eligible(database, role):
                    return
                if opening:
                    practice_store.open_stage(database, self.role_id, stage)
                    if not rule.opened(database, self.role_id):
                        raise storage_errors.IntegrityError("Could not open Practice breakthrough")
                    update = rule.state_payload(
                        learned=True, completed=False, charge=rule.charge(database, self.role_id)
                    )
                else:
                    if not rule.opened(database, self.role_id):
                        return
                    remaining = 100 - rule.charge(database, self.role_id)
                    needed = (remaining + rule.chance_per_pill - 1) // rule.chance_per_pill
                    available = sum(
                        stack.quantity
                        for stack in load_bag(database, self.role_id).values()
                        if stack.item_id == rule.pill_id
                    )
                    quantity = min(count or 1, needed, available)
                    if not quantity:
                        return
                    slots = spend_material(database, self.role_id, rule.pill_id, quantity)
                    update = rule.charge_with_pill(database, role, quantity)
                    if not slots or update is None:
                        raise storage_errors.IntegrityError("Could not save Practice charge and pill spend")
        except storage_errors.Error:
            record("game_practice_breakthrough_write_rejected", role_id=self.role_id)
            return
        if slots:
            self.publish_bag_slots(slots)
        self.reply(global_practice.BREAKTHROUGH_UPDATE, update)
        if not opening:
            self.reply(
                global_practice.BREAKTHROUGH_RESULT,
                command_type(global_practice.BREAKTHROUGH_RESULT)(f1=stage, f2=1, f3=0),
            )

    def break_practice(self, payload, *, decoded=None):
        """Complete an eligible Practice stage and publish the chosen node.

        Args:
            payload: Encoded request containing the selected cultivation stage.
            decoded: Optional request model from the dispatcher.
        """
        if decoded is None:
            decoded = catalog.request(global_practice.BREAKTHROUGH_REQUEST, payload)
        if decoded is None:
            return
        breakthrough = self.server.practice_breakthroughs.get(first_argument(decoded))
        if breakthrough is None or not exact_arguments(decoded, payload, breakthrough.stage):
            return
        try:
            with self.server.world.transaction(write=True) as database:
                role = owned_role(database, self.account.id, self.role_id)
                if role is None:
                    return
                result = breakthrough.purchase(database, role, self.server.wallet_defaults[SILVER_COIN])
                if result is None:
                    return
                chosen, balance = result
                update = breakthrough.state_payload(learned=True, completed=chosen is not None)
                if chosen is not None:
                    following = next(
                        (rule for rule in self.server.practice_breakthroughs.values() if rule.previous is breakthrough),
                        None,
                    )
                    if following is not None:
                        ranks = global_practice.learned_nodes(database, self.role_id)
                        if following.unlocked(database, self.role_id, ranks):
                            update += following.snapshot(database, self.role_id, ranks)
        except storage_errors.IntegrityError:
            record("game_practice_breakthrough_write_rejected", role_id=self.role_id)
            return
        if balance is not None:
            self.publish_wallet({SILVER_COIN: balance})
        self.reply(global_practice.BREAKTHROUGH_UPDATE, update)
        if chosen is not None:
            self.reply(global_practice.BREAKTHROUGH_RESULT, breakthrough.result_payload(chosen))

    def sync_practice_life_state(self, role):
        """Publish the saved life state for an authored recovery scene.

        The client updates its defeat interface from the actor state field.
        Live HP updates alone do not set that field.

        Args:
            role: Stored character attributes including the current HP.
        """
        if self.scene.practice_recovery:
            self.reply(BROADCAST_ATTRIBUTES, command_type(BROADCAST_ATTRIBUTES)(f1=role["id"], f6=int(role["hp"] == 0)))

    def upgrade_constellation(self, payload, sequence, *, decoded=None):
        """Commit a slot upgrade and publish the resulting Bag and planet.

        Args:
            payload: Encoded request containing a slot ID and blessing mode.
            decoded: Optional request model from the dispatcher.
            sequence: Client frame sequence used to reject a replay.
        """
        if (
            sequence is None
            or self.constellation_upgrade_sequence is not None
            and not 0 < (sequence - self.constellation_upgrade_sequence) % (2**32) < 2**31
        ):
            return
        constellation = self.server.constellation
        slot = global_constellation.upgrade_request(payload, decoded=decoded)
        if slot not in constellation.slots:
            return
        purchased = None
        try:
            with self.server.world.transaction(write=True) as database:
                role = owned_role(database, self.account.id, self.role_id)
                if role is not None:
                    purchased = constellation.upgrade(
                        database, role, slot, starting_silver=self.server.wallet_defaults.get(SILVER_COIN, 0)
                    )
        except storage_errors.IntegrityError:
            purchased = None
            record("game_constellation_write_rejected", role_id=self.role_id, slot_id=slot)
        if purchased is not None:
            self.constellation_upgrade_sequence = sequence
            rank, changes, snapshot, silver = purchased
            record("game_constellation_upgraded", role_id=self.role_id, slot_id=slot, rank=rank)
            self.publish_bag_slots(changes)
            if silver is not None:
                self.publish_wallet({SILVER_COIN: silver})
            self.reply(global_constellation.PLANET_INFO, snapshot)
        self.reply(
            global_constellation.UPGRADE_RESULT,
            command_type(global_constellation.UPGRADE_RESULT)(f1=int(purchased is not None), f2=slot),
        )

    def shift_constellation(self, message, payload, *, decoded=None):
        """Preview an authored Star Shift or confirm the matching session draft.

        Args:
            message: Preview or replacement opcode.
            payload: Encoded identifier of the slot to preview or confirm.
            decoded: Optional request model from the dispatcher.
        """
        constellation = self.server.constellation
        shift = constellation.star_shift
        slot = shift_request(payload, command=message, decoded=decoded)
        if shift is None or slot != shift.slot_id:
            return
        confirm = message == CONFIRM_STAR_SHIFT
        draft = (self.role_id, slot, shift.replacement)
        if confirm and self.star_shift_draft != draft:
            return
        try:
            with self.server.world.transaction(write=confirm) as database:
                role = owned_role(database, self.account.id, self.role_id)
                if role is None:
                    return
                ranks = constellation.slot_ranks(database, self.role_id)
                if (
                    not constellation.unlocked(role["level"], slot, ranks)
                    or shift.current(database, self.role_id, constellation.planet_id) == shift.replacement
                ):
                    return
                if confirm:
                    changes = shift.save(database, self.role_id, constellation.planet_id, self.star_shift_draft[2])
                    if changes is None:
                        return
                    snapshot = constellation.snapshot(database, role, ranks)
        except storage_errors.IntegrityError:
            record("game_star_shift_write_rejected", role_id=self.role_id, slot_id=slot)
            return

        if confirm:
            self.star_shift_draft = None
            record("game_star_shift_confirmed", role_id=self.role_id, slot_id=slot)
            if changes:
                self.publish_bag_slots(changes)
            self.reply(global_constellation.PLANET_INFO, snapshot)
        else:
            self.star_shift_draft = draft
            self.reply(STAR_SHIFT_PREVIEW, shift.preview())

    def update_auto_sell(self, message, payload):
        """Acknowledge changes to the current role's settings only after commit."""
        try:
            with self.server.world.transaction(write=True) as database:
                result = global_auto_sell.update(database, self.role_id, message, payload)
        except storage_errors.Error as error:
            record("game_auto_sell_settings_failed", role_id=self.role_id, reason=type(error).__name__)
            return
        for code, body in result or ():
            self.reply(code, body)

    def talisman_request(self, message, payload, *, decoded=None):
        """Publish the roster and any committed activation costs to its owner."""
        catalog = self.server.talismans
        level = self.server.level_limits.server_level
        result = None
        try:
            with self.server.world.transaction(write=message == global_talismans.ACTIVATE) as database:
                if message == global_talismans.ACTIVATE:
                    result = global_talismans.activate(
                        database,
                        self.role_id,
                        catalog,
                        level,
                        self.server.wallet_defaults[SILVER_COIN],
                        self.server.bag,
                        payload,
                        decoded=decoded,
                    )
                    if result is None:
                        return
                elif payload:
                    return
                roster = global_talismans.snapshot(database, self.role_id, catalog, level)
        except storage_errors.Error as error:
            record("game_talisman_failed", role_id=self.role_id, reason=type(error).__name__)
            return
        if result is not None:
            slots, balance, response = result
            self.publish_bag_slots(slots)
            self.publish_wallet({SILVER_COIN: balance})
            self.reply(global_talismans.ACTIVATED, response)
        self.reply(global_talismans.SYNC, roster)

    def sort_backpack(self, categories, sell):
        """Apply selected items and compact the remaining backpack atomically."""
        if sell and not self.server.bag.auto_sell:
            return
        result = BackpackSort()
        try:
            with self.server.world.transaction(write=True) as database:
                role = owned_role(database, self.account.id, self.role_id)
                if role is None:
                    return
                if categories:
                    self.apply_sort_items(database, role, categories, result)
                if sell:
                    self.sell_tagged_items(database, role, result)
                for currency, balance in result.balances.items():
                    save_wallet_balance(database, self.role_id, currency, balance)
                result.slots.update(sort_bag(database, self.role_id))
        except storage_errors.Error as error:
            record("game_bag_sort_failed", role_id=self.role_id, reason=type(error).__name__)
            return
        self.publish_bag_slots(result.slots)
        if result.kitbag_slots:
            self.publish_bag_slots(result.kitbag_slots, kitbag=True)
        if result.balances or result.contribution is not None or result.pills:
            self.publish_wallet(result.balances, contribution=result.contribution, pills=result.pills)
        if result.reputation is not None:
            self.reply(global_reputation.SYNC, result.reputation)
        if result.manual is not None:
            self.reply(global_meridians.SYNC, result.manual)
        if result.temper is not None:
            self.reply(ARTIFACT_SYNC_DATA, result.temper)
        if result.study is not None:
            self.reply(global_study_bag.SYNC, result.study)
        if result.runes is not None:
            self.reply(global_card_formation.SYNC_CARD, result.runes)
        for update in result.pneuma.values():
            self.reply(global_pneuma.SYNC_PNEUMA, update)
        record("game_bag_sorted", role_id=self.role_id, slots=sorted(result.slots))

    def sell_tagged_items(self, database, role, result):
        """Settle explicitly priced, unbound stacks inside the current Sort transaction."""
        offers = {}
        for shop, (enabled, ids) in global_auto_sell.selections(database, self.role_id).items():
            if not enabled:
                continue
            prices = self.server.bag.auto_sell.get(shop, {})
            for item_id in ids:
                if item_id in prices:
                    price, level = prices[item_id]
                    if role["level"] >= level:
                        offers[item_id] = (SILVER_INGOTS if shop == 0 else ZHENBAO_COIN, price)
        if not offers:
            return
        now = int(self.server.world.clock())
        for kitbag in (False, True):
            if kitbag and self.server.kitbag_items is None:
                continue
            for slot, stack in load_bag(database, self.role_id, kitbag=kitbag).items():
                if stack.bound or stack.item_id not in offers or global_resale.deadline(database, stack.guid) > now:
                    continue
                currency, price = offers[stack.item_id]
                if currency not in result.balances:
                    result.balances[currency] = wallet_balance(
                        database, self.role_id, currency, self.server.wallet_defaults[currency]
                    )
                result.balances[currency] += price * stack.quantity
                if result.balances[currency] > CURRENCY_BALANCE_LIMITS.get(currency, MAX_BALANCE):
                    raise storage_errors.IntegrityError("Automatic sale exceeds the wallet limit")
                if kitbag:
                    bag_store.set_quantity(database, self.role_id, stack.guid, 0, kitbag=True)
                    result.kitbag_slots[slot] = None
                else:
                    result.slots.update(consume_item_stack(database, self.role_id, slot, stack, stack.quantity))

    def apply_sort_items(self, database, role, categories, result):
        """Redeem eligible stacks in the caller's backpack transaction.

        Args:
            database: Connection holding the inventory write lock.
            role: Owner of the bag and wallet.
            categories: Validated automatic use selections.
            result: Pending changes for publication after commit.

        Raises:
            storage_errors.IntegrityError: A credit would exceed the balance limit.
        """
        mapping = {
            AUTO_USE_SILVER: SILVER_COIN,
            AUTO_USE_INGOTS: SILVER_INGOTS,
            AUTO_USE_HONOR: HONOR_COIN,
            AUTO_USE_BOUNTY: BOUNTY_ORDERS,
            AUTO_USE_DRAGON_TREASURE: GED_COIN,
        }
        selected = {mapping[key] for key in categories if key in mapping}
        slots, balances = result.slots, result.balances
        formation = self.server.card_formation
        runes_changed = False
        study_changed = False
        temper_changed = False
        pages_changed = False
        salvage_rewards = {}
        talismans = {}
        if self.server.talismans and AUTO_USE_TALISMAN_SHARDS in categories:
            owned = global_talismans.owned(database, role["id"])
            talismans = {
                rule.shard: rule
                for rule in self.server.talismans.values()
                if rule.data_id in owned and self.server.level_limits.server_level >= rule.server_level
            }
        manual = self.server.meridians
        books = manual.rank_one_salvage if manual and AUTO_USE_RANK_ONE in categories else None
        if books and (
            role["level"] < manual.min_role_level or not global_meridians.manual_level(database, role["id"], manual)
        ):
            books = None
        retained = 0
        artifacts = self.server.artifacts
        contribution = None
        now = self.server.world.clock()
        for slot, stack in load_bag(database, role["id"]).items():
            if len(slots) == SORT_AUTO_USE_SLOT_LIMIT:
                break
            item = self.server.bag.items.get(stack.item_id)
            if not item or (item.auto_use_category is not None and item.auto_use_category not in categories):
                continue
            if rule := talismans.get(stack.item_id):
                if item.min_level <= role["level"] <= item.max_level:
                    slots.update(consume_item_stack(database, role["id"], slot, stack, stack.quantity))
                    amount = rule.yield_per_shard * stack.quantity
                    salvage_rewards[rule.reward] = salvage_rewards.get(rule.reward, 0) + amount
                continue
            if books and stack.item_id == books.book_id:
                if stack.bound and item.min_level <= role["level"] <= item.max_level:
                    if retained < books.reserve:
                        retained += 1
                    else:
                        slots.update(consume_item_stack(database, role["id"], slot, stack, 1))
                        salvage_rewards[books.reward_id] = salvage_rewards.get(books.reward_id, 0) + 1
                continue
            if manual and stack.item_id == manual.page_item_id:
                if AUTO_USE_MANUAL_PAGES in categories:
                    count = global_meridians.collect_pages(database, role, manual, item, stack.quantity)
                    if count:
                        slots.update(consume_item_stack(database, role["id"], slot, stack, count))
                        pages_changed = True
                    elif (
                        manual.page_salvage
                        and role["level"] >= manual.min_role_level
                        and item.min_level <= role["level"] <= item.max_level
                        and global_meridians.manual_level(database, role["id"], manual)
                        == len(global_meridians.PAGE_COSTS)
                    ):
                        slots.update(consume_item_stack(database, role["id"], slot, stack, stack.quantity))
                        reward, count = manual.page_salvage
                        salvage_rewards[reward] = salvage_rewards.get(reward, 0) + count * stack.quantity
                continue
            if artifacts and stack.item_id in artifacts.temper:
                if AUTO_USE_ARTIFACT_SHARDS in categories and item.min_level <= role["level"] <= item.max_level:
                    limits = self.server.level_limits
                    server_level = limits.server_level if limits else 0
                    if recipe := artifacts.salvage_shards(database, role, stack, server_level):
                        reward, quantity = recipe
                        slots.update(consume_item_stack(database, role["id"], slot, stack, stack.quantity))
                        salvage_rewards[reward] = salvage_rewards.get(reward, 0) + quantity * stack.quantity
                    elif count := artifacts.store_shards(database, role, stack, server_level):
                        slots.update(consume_item_stack(database, role["id"], slot, stack, count))
                        temper_changed = True
                continue
            if item.auto_use_category == global_study_bag.CATEGORY:
                count = global_study_bag.store(database, role, item, stack)
                if count:
                    slots.update(consume_item_stack(database, role["id"], slot, stack, count))
                    study_changed = True
                continue
            is_contribution = (
                item.restore_resource == "contribution"
                and AUTO_USE_CONTRIBUTION in categories
                and self.server.starting_contribution is not None
            )
            is_reputation = item.restore_resource == "reputation" and AUTO_USE_REPUTATION in categories
            is_pill = item.restore_resource in PILL_FIELDS and AUTO_USE_SPIRIT in categories
            is_shard = (
                self.server.pneuma and item.restore_resource == "pneuma_shards" and item.auto_use_category in categories
            )
            is_rune = formation and item.exp_rune_card is not None and item.auto_use_category in categories
            if not (
                is_rune
                or is_shard
                or is_pill
                or is_contribution
                or is_reputation
                or (
                    item.wallet_credit
                    and (item.wallet_credit[0] in selected or item.auto_use_category == AUTO_USE_PAPERCLIP)
                )
            ):
                continue
            if not item_for_use(database, role, self.server.bag, stack.guid, stack.quantity):
                continue
            credit = self.server.item_credit(database, role, item)
            if is_shard and credit is None:
                update = global_pneuma.card_update(
                    database, role, item.pneuma_card, add_shards=stack.quantity, grade=item.pneuma_grade
                )
                if update is None:
                    continue
                result.pneuma[item.pneuma_card] = update
            elif is_rune:
                if not formation.grant_exp_runes(database, role["id"], item.exp_rune_card, stack.quantity):
                    continue
                runes_changed = True
            elif is_reputation:
                update = global_reputation.sync(database, role["id"], now, credit=item.restore_amount * stack.quantity)
                if update is None:
                    continue
                result.reputation = update
            elif is_pill:
                resource = item.restore_resource
                current = result.pills.get(resource, role[resource] or 0)
                amount = current + item.restore_amount * stack.quantity
                if amount > PILL_LIMITS[resource]:
                    raise storage_errors.IntegrityError("Sorted pills exceed the role limit")
                result.pills[resource] = amount
            elif is_contribution:
                if contribution is None:
                    contribution = contribution_balance(database, role["id"], self.server.starting_contribution)
                contribution += item.restore_amount * stack.quantity
                if contribution > MAX_ITEM_INTEGER:
                    raise storage_errors.IntegrityError("Sorted Contribution exceeds the role limit")
            if credit is not None:
                currency, amount = credit
                if currency not in balances:
                    balances[currency] = wallet_balance(
                        database, role["id"], currency, self.server.wallet_defaults[currency]
                    )
                balances[currency] += amount * stack.quantity
                if balances[currency] > CURRENCY_BALANCE_LIMITS.get(currency, MAX_BALANCE):
                    raise storage_errors.IntegrityError("Sorted currency exceeds the wallet limit")
            slots.update(consume_item_stack(database, role["id"], slot, stack, stack.quantity))
        for reward_id, amount in salvage_rewards.items():
            if amount > MAX_ITEM_INTEGER:
                raise storage_errors.IntegrityError("Sort salvage exceeds the item limit")
            added = add_items(database, role["id"], self.server.bag, reward_id, amount)
            if added is None:
                raise storage_errors.IntegrityError("Sort salvage does not fit in the bag")
            slots.update(added)
        if pages_changed:
            result.manual = global_meridians.manual_snapshot(database, role["id"], manual)
        if temper_changed:
            result.temper = artifacts.sync_snapshot(database, role["id"])
        if study_changed:
            result.study = global_study_bag.snapshot(database, role["id"])
        if runes_changed:
            result.runes = formation.snapshot(database)
        if contribution is not None:
            save_craft_contribution(database, role["id"], contribution)
        for resource, amount in result.pills.items():
            role_store.save_pill_balance(database, role["id"], resource, amount)
        result.contribution = contribution

    def merge_bag_item(self, payload):
        """Merge the selected stack with a compatible stack owned by this role.

        Args:
            payload: Encoded request containing a single stack GUID.
        """
        if (guid := stack_request_guid(payload)) is None:
            return
        with self.server.world.transaction(write=True) as database:
            role = owned_role(database, self.account.id, self.role_id)
            if role is None:
                return
            slots = merge_stacks(database, self.role_id, self.server.bag, guid)
        if slots is not None:
            record("game_bag_merged", role_id=self.role_id, guid=guid, slots=sorted(slots))
            self.publish_bag_slots(slots)

    def discard_bag_item(self, payload):
        """Remove an opted-in item stack from the selected role's backpack.

        Drop mode moves an eligible stack intact. Announce bag changes
        only after committing the original removal and any replacement.

        Args:
            payload: Encoded request containing a single stack GUID.

        Raises:
            storage_errors.IntegrityError: The validated stack could not be removed.
        """
        policy = self.server.world.settings.game.discard
        if policy == "deny" or (guid := stack_request_guid(payload)) is None:
            return
        with self.server.world.transaction(write=True) as database:
            role = owned_role(database, self.account.id, self.role_id)
            if role is None or (selected := owned_bag_stack(database, self.role_id, guid)) is None:
                return
            slot, stack = selected
            item = self.server.bag.items.get(stack.item_id)
            if item is None or not item.discardable:
                return
            if policy == "drop":
                if stack.bound or not transferable(self.server.bag, stack.item_id):
                    return
                drop = place_ground_drop(
                    database,
                    self.role_id,
                    self.scene,
                    stack.item_id,
                    stack.bound,
                    stack.quantity,
                    self.position,
                    source_guid=stack.guid,
                    expires_at=self.server.ground_deadline(),
                    public_at=self.server.ground_release(stack.item_id),
                )
                if drop is None:
                    return
            slots = consume_item_stack(database, self.role_id, slot, stack, stack.quantity)
        record("game_bag_discarded", role_id=self.role_id, guid=guid, slot=slot, quantity=stack.quantity)
        self.publish_bag_slots(slots)
        if policy == "drop":
            if self.server.public_ground_items:
                self.server.refresh_shared_rooms({(self.scene.class_id, self.scene.instance)})
            else:
                self.reply(DROP_ITEM_INFO, drop.packet())

    def decompose_bag_items(self, payload, decoded, sequence):
        """Apply one confirmed manual request and publish committed changes only."""
        previous = self.decompose_sequence
        if sequence is None or previous is not None and not 0 < (sequence - previous) % (2**32) < 2**31:
            return
        request = global_decompose.arguments(payload, decoded)
        if request is None:
            return
        grant = self.item_delivery("craft", "Decomposition")
        try:
            with self.server.world.transaction(write=True) as database:
                if owned_role(database, self.account.id, self.role_id) is None:
                    return
                changes = global_decompose.decompose(
                    database, self.role_id, self.server.bag, self.server.decomposition, *request, grant
                )
                if changes is None:
                    database.rollback()
                    return
        except storage_errors.IntegrityError:
            record("game_decompose_write_rejected", role_id=self.role_id)
            return
        self.decompose_sequence = sequence
        self.publish_bag_slots(changes)
        if grant.letters:
            self.sync_deliveries(grant.letters, grant.now)

    def combine_bag_items(self, payload, sequence, *, decoded=None):
        """Commit a configured Combine cycle and publish the resulting slots.

        Args:
            payload: Encoded Combine request.
            decoded: Optional request model from the dispatcher.
            sequence: The client's current sequence, or None if absent.
        """
        if (
            sequence is None
            or self.item_combine_sequence is not None
            and not 0 < (sequence - self.item_combine_sequence) % (2**32) < 2**31
        ):
            return
        if (request := item_combine_request(payload, decoded=decoded)) is None:
            return
        recipe_id, non_bound_only = request
        if (recipe := self.server.item_combine.get(recipe_id)) is None:
            return
        try:
            with self.server.world.transaction(write=True) as database:
                role = owned_role(database, self.account.id, self.role_id)
                if role is None:
                    return
                grant = self.item_delivery("craft", "Combine")
                changes = combine_items(
                    database, self.role_id, self.server.bag, recipe, non_bound_only=non_bound_only, grant=grant
                )
                if changes is None:
                    database.rollback()
                    return
        except storage_errors.IntegrityError:
            record("game_bag_combine_write_rejected", role_id=self.role_id, recipe_id=recipe_id)
            return
        self.item_combine_sequence = sequence
        record("game_bag_combined", role_id=self.role_id, recipe_id=recipe_id, product_id=recipe.product)
        self.publish_bag_slots(changes)
        if grant.letters:
            self.sync_deliveries(grant.letters, grant.now)

    def compose_sacred_book(self, payload, sequence, *, decoded=None):
        """Exchange configured materials and silver for one bound Sacred Book."""
        previous = self.sacred_book_compose_sequence
        if sequence is None or previous is not None and not 0 < (sequence - previous) % (2**32) < 2**31:
            return
        book_id = global_sacred_books.compose_request(payload, decoded=decoded)
        book = self.server.sacred_books.get(book_id)
        if book is None or book.compose is None:
            return
        self.sacred_book_compose_sequence = sequence
        result = None
        try:
            with self.server.world.transaction(write=True) as database:
                role = owned_role(database, self.account.id, self.role_id)
                if role is not None and role["level"] >= global_sacred_books.COMPOSE_MIN_LEVEL:
                    result = global_sacred_books.compose_book(
                        database,
                        self.role_id,
                        self.server.bag,
                        book.compose,
                        self.server.wallet_defaults[SILVER_COIN],
                    )
                if result is None:
                    database.rollback()
        except storage_errors.IntegrityError:
            result = None
        if result is not None:
            changes, silver = result
            self.publish_bag_slots(changes)
            self.publish_wallet({SILVER_COIN: silver})
        self.reply(
            global_sacred_books.COMPOSE_RESULT, command_type(global_sacred_books.COMPOSE_RESULT)(f1=result is not None)
        )

    def change_sacred_book(self, message, payload, *, decoded=None):
        """Commit a Sacred Book activation or upgrade and publish its effect.

        Args:
            message: Activation or upgrade opcode.
            payload: Encoded request containing a configured book ID.
            decoded: Optional request model from the dispatcher.
        """
        book_id = global_sacred_books.book_request(payload, command=message, decoded=decoded)
        if (book := self.server.sacred_books.get(book_id)) is None:
            return
        activating = message == global_sacred_books.ACTIVATE_BOOK
        changes = {}
        silver = None
        try:
            with self.server.world.transaction(write=True) as database:
                role = owned_role(database, self.account.id, self.role_id)
                if role is None:
                    return
                if activating:
                    if not global_sacred_books.activate_book(database, self.role_id, book_id, book):
                        return
                else:
                    upgrade = global_sacred_books.upgrade_book(
                        database,
                        self.role_id,
                        book_id,
                        book,
                        self.server.wallet_defaults.get(SILVER_COIN, 0),
                    )
                    if upgrade is None:
                        return
                    changes, silver = upgrade
                rank = 1 if activating else 2
                if global_sacred_books.apply_master_health(database, self.role_id, book_id, book, rank):
                    role = owned_role(database, self.account.id, self.role_id)
                books = global_sacred_books.active_books(database, self.role_id, self.server.sacred_books)
        except storage_errors.IntegrityError:
            record("game_sacred_book_write_rejected", role_id=self.role_id, book_id=book_id)
            return
        event = "game_sacred_book_activated" if activating else "game_sacred_book_upgraded"
        record(event, role_id=self.role_id, book_id=book_id, rank=1 if activating else 2)
        if changes:
            self.publish_bag_slots(changes)
        self.reply(global_sacred_books.BOOK_MASTER_INFO, global_sacred_books.book_master_info(books))
        if silver is not None:
            self.publish_wallet({SILVER_COIN: silver})
        self.sync_attributes(role)

    def change_sacred_book_first_slot(self, payload, *, decoded=None):
        """Commit a first-slot update and return the persisted Unformed board."""
        book_id = global_sacred_books.first_slot_request(payload, decoded=decoded)
        if book_id is None or (book_id and book_id not in self.server.sacred_books):
            return
        try:
            with self.server.world.transaction(write=True) as database:
                role = owned_role(database, self.account.id, self.role_id)
                if role is None or role["level"] < self.server.sacred_book_first_slot_level:
                    return
                if not global_sacred_books.set_first_slot(database, self.role_id, book_id):
                    return
                snapshot = global_sacred_books.first_slot_snapshot(database, self.role_id, self.server.sacred_books)
        except storage_errors.IntegrityError:
            record("game_sacred_book_slot_write_rejected", role_id=self.role_id)
            return
        self.reply(global_sacred_books.BOARD_SETUP, snapshot)
        if self.server.resolve_equip_bonus and role["profession"] == global_sacred_books.BLADEMASTER:
            self.sync_attributes(role)

    def pickup_item(self, payload, *, decoded=None):
        """Claim a ground item for the selected role if pickup is available.

        Roles defeated in a practice recovery scene must recover before
        claiming items there. A refusal leaves the item on the ground.

        Args:
            payload: Encoded request containing the ground object ID.
            decoded: Optional request model from the dispatcher.

        Raises:
            storage_errors.Error: A validated pickup could not be saved.
        """
        if (obj_id := pickup_object_id(payload, decoded=decoded)) is None:
            return
        pickup = None
        peers = {}
        positions = None
        with self.server.world.transaction(write=True) as database:
            role = owned_role(database, self.account.id, self.role_id)
            if self.scene.random_party_loot:
                with self.server.connections_lock:
                    peers = {
                        player.role["id"]: (peer, player)
                        for peer in self.server.connections
                        if (player := peer.scene_player) is not None
                        and player.scene is self.scene
                        and peer.owns_scene_player(player)
                    }
                    positions = {key: peer.position for key, (peer, _) in peers.items()}
                if self.server.group_admission and self.scene.class_id in self.server.visit_maps:
                    for key, (_, player) in peers.items():
                        if not self.server.permits_room_action(database, player.role, self.scene):
                            del positions[key]
            if (
                role is not None
                and not (self.scene.practice_recovery and role["hp"] == 0)
                and self.server.permits_room_action(database, role, self.scene)
            ):
                pickup = claim_ground_drop(
                    database,
                    self.role_id,
                    self.scene,
                    self.position,
                    self.server.bag,
                    obj_id,
                    kitbag_items=self.server.kitbag_items,
                    positions=positions,
                    now=self.server.world.clock(),
                    public=bool(
                        self.server.public_ground_items
                        and self.scene_player
                        and self.scene_player.room == self.scene_player.assignment
                    ),
                )
        if pickup is None:
            self.reply(PICKUP_RESULT, command_type(PICKUP_RESULT)(f1=obj_id, f2=1))
            return
        owner, slots, kitbag, party, remainder = pickup
        record(
            "game_bag_drop_picked_up",
            role_id=owner,
            picker=self.role_id,
            obj_id=obj_id,
            slots=sorted(slots),
            kitbag=kitbag,
        )
        if owner == self.role_id:
            self.publish_bag_slots(slots, kitbag=kitbag)
        else:
            peer, player = peers[owner]
            if slots:
                peer.publish_bag_slots(slots, kitbag=kitbag, recipient_id=owner)
            if remainder is not None and not self.server.public_ground_items:
                peer.write_reply(DROP_ITEM_INFO, remainder.packet(), expected_player=player)
        self.reply(PICKUP_RESULT, command_type(PICKUP_RESULT)(f1=obj_id, f2=0))
        if party or self.server.public_ground_items:
            self.server.refresh_shared_rooms({(self.scene.class_id, self.scene.instance)})
            if remainder is not None and owner == self.role_id and not self.server.public_ground_items:
                self.reply(DROP_ITEM_INFO, remainder.packet())

    def sync_mount_wardrobe(self, now):
        """Publish the active wardrobe and track the next mount expiration.

        Args:
            now: Current time in seconds from the world clock.

        Returns:
            Active mount entries used to publish the selected mount.
        """
        skins, costumes, worn, shown, aircraft_fashions = [], {}, -1, False, ()
        with self.server.world.transaction() as database:
            if self.server.bag.mount_skins_enabled:
                skins = load_mount_skins(database, self.role_id, now=now)
            if self.server.costumes_enabled:
                costumes, worn, shown = global_costumes.load_costumes(database, self.role_id)
            if self.server.flight_activations:
                aircraft_fashions = load_flight_fashions(database, self.role_id)
        self.next_mount_skin_deadline = min((skin.expires_at for skin in skins if skin.expires_at), default=None)
        transient_fashion = self.copy_mount[1] if self.copy_mount is not None else None
        visible = skins
        if transient_fashion is not None:
            visible = [skin for skin in skins if skin.fashion_id != self.copy_mount[0].fashion_id]
        self.reply(
            FASHION_SYNC,
            fashion_sync(
                visible,
                transient_fashion=transient_fashion,
                costumes=costumes,
                equipped_costume=worn,
                costume_shown=shown,
                aircraft_fashions=aircraft_fashions,
            ),
        )
        return skins

    def change_body_costume(self, payload, *, decoded=None):
        """Commit the wardrobe choice, then update the appearance for visible players.

        The wardrobe keeps its FashionBase ID. Scene packets use the visual
        ID configured for the chosen costume and are scoped to this room.

        Args:
            payload: Encoded request containing a body costume ID.
            decoded: Optional request model from the dispatcher.
        """
        if (fashion_id := global_costumes.costume_argument(payload, decoded=decoded)) is None:
            return
        visual = None
        if self.show_costume_visuals:
            visual = self.server.costume_visuals.get(fashion_id)
            if visual is None:
                return
        with self.server.world.transaction(write=True) as database:
            if (shown := global_costumes.equip_costume(database, self.role_id, fashion_id)) is None:
                return
            color = global_costumes.costume_color(database, self.role_id, fashion_id) if shown and visual else None
        self.reply(
            global_costumes.COSTUME_EQUIPPED,
            command_type(global_costumes.COSTUME_EQUIPPED)(
                f1=global_costumes.BODY_FASHION_PART, f2=fashion_id
            ).SerializeToString(),
        )
        self.publish_body_costume(visual if shown else None, color)

    def dye_body_costume(self, payload, *, decoded=None):
        """Apply a supported dye to an equipped male Blademaster outfit.

        Consume and save the color together before refreshing the wardrobe and
        players in the room.

        Args:
            payload: Encoded Fixed Dye request from the wardrobe.
            decoded: Optional request model from the dispatcher.
        """
        fashion = global_costumes.CHARMING_YOUTH
        visual = self.server.costume_visuals.get(fashion)
        dye = global_costumes.charming_youth_dye(payload, decoded=decoded)
        if not self.show_costume_visuals or visual != global_costumes.CHARMING_YOUTH_VISUAL or dye is None:
            return
        color, reagents = dye
        if not self.server.bag.items.keys() >= set(reagents):
            return
        try:
            with self.server.world.transaction(write=True) as database:
                if not global_costumes.can_dye(database, self.role_id, fashion):
                    return
                slots = {}
                for reagent in reagents:
                    spent = spend_material(database, self.role_id, reagent, global_costumes.CHARMING_YOUTH_DYE_COST)
                    if spent is None:
                        database.rollback()
                        return
                    slots.update(spent)
                global_costumes.save_dye(database, self.role_id, fashion, color)
                shown = global_costumes.costume_shown(database, self.role_id)
        except storage_errors.Error as error:
            record("game_costume_dye_failed", role_id=self.role_id, reason=type(error).__name__)
            return
        self.publish_bag_slots(slots)
        self.reply(
            FASHION_COLOR,
            command_type(FASHION_COLOR)(
                f1=fashion, f2=global_costumes.costume_entry(fashion, color)
            ).SerializeToString(),
        )
        self.reply(SYNC_CHARM, charm_sync(self.server.wardrobe_charm(self.role_id)))
        if shown:
            self.publish_body_costume(visual, color)

    def toggle_body_costume(self, payload, *, decoded=None):
        """Store and confirm visibility for the selected body costume.

        Args:
            payload: Encoded request containing the wardrobe part to toggle.
            decoded: Optional request model from the dispatcher.
        """
        if (
            global_costumes.costume_argument(
                payload, command=global_costumes.TOGGLE_COSTUME_VISIBILITY, decoded=decoded
            )
            != global_costumes.BODY_FASHION_PART
        ):
            return
        with self.server.world.transaction(write=True) as database:
            result = global_costumes.toggle_costume(database, self.role_id)
            if result is None:
                return
            fashion_id, shown = result
            visual = self.server.costume_visuals.get(fashion_id) if shown and self.show_costume_visuals else None
            color = global_costumes.costume_color(database, self.role_id, fashion_id) if visual else None
        self.reply(
            global_costumes.COSTUME_VISIBILITY,
            command_type(global_costumes.COSTUME_VISIBILITY)(
                f1=global_costumes.BODY_FASHION_PART, f2=shown
            ).SerializeToString(),
        )
        self.publish_body_costume(visual, color)

    def publish_body_costume(self, visual, color=None):
        """Update the model for the owner and players seeing it in the scene.

        Args:
            visual: Costume visual ID, or None to restore the normal model.
            color: Saved color index, or None for the outfit's default color.
        """
        body = self.base_body_visual if visual is None else visual
        attributes = command_type(BROADCAST_ATTRIBUTES)(f1=self.role_id, f8=body, f42=-1 if visual is None else visual)
        with self.server.connections_lock:
            if (visual, color) == (self.costume_visual, self.costume_color):
                return
            if color is not None or self.costume_color is not None:
                attributes.f43 = -1 if color is None else color
            announcement = attributes.SerializeToString()
            self.costume_visual = visual
            self.costume_color = color
            if (player := self.scene_player) is not None:
                for peer in self.server.connections:
                    receiver = peer.scene_player
                    if peer is self or receiver is None or receiver.room != player.room:
                        continue
                    with peer.scene_update_condition:
                        if peer.visible_scene_players.get(self.role_id) is player:
                            peer.write_reply(
                                BROADCAST_ATTRIBUTES, announcement, expected_player=receiver, visible_player=player
                            )
        self.reply(BROADCAST_ATTRIBUTES, announcement)

    def exchange_reward_box(self, payload, sequence, *, decoded=None):
        """Publish the updated bag after exchanging a single reward box.

        Args:
            payload: Encoded box GUID, exchange count and selected index.
            decoded: Optional request model from the dispatcher.
            sequence: The client's current sequence, or None if absent.
        """
        previous = self.reward_box_sequence
        if self.server.bag.reward_box.allow_stack and (
            sequence is None or previous is not None and not 0 < (sequence - previous) % (2**32) < 2**31
        ):
            return
        if (arguments := reward_box_exchange_arguments(payload, decoded=decoded)) is not None:
            changes = self.server.exchange_reward_box(self.account.id, self.role_id, *arguments)
            if changes is not None:
                self.reward_box_sequence = sequence
                self.publish_bag_slots(changes)

    def use_bag_item(self, payload):
        """Publish the backpack and effect updates after a committed use.

        Args:
            payload: Encoded request containing the bag, stack and quantity.
        """
        if (arguments := item_use_arguments(payload)) is None:
            return
        guid, count = arguments
        result = self.server.use_inventory_item(self.account.id, self.role_id, guid, count)
        if result is None:
            return
        role, slots, item, balances = result
        if "reward_box_guid" in role.keys():
            self.reply(OPEN_REWARD_BOX, command_type(OPEN_REWARD_BOX)(f1=role["reward_box_guid"]))
            return
        if "reputation_update" in role.keys():
            self.publish_bag_slots(slots)
            self.reply(global_reputation.SYNC, role["reputation_update"])
            return
        if "practice_charge" in role.keys():
            self.publish_bag_slots(slots)
            self.reply(global_practice.BREAKTHROUGH_UPDATE, role["practice_charge"])
            return
        if "manual_update" in role.keys():
            self.publish_bag_slots(slots)
            self.reply(global_meridians.SYNC, role["manual_update"])
            return
        if "rune_update" in role.keys():
            self.publish_bag_slots(slots)
            self.reply(global_card_formation.SYNC_CARD, role["rune_update"])
            return
        if "pneuma_update" in role.keys():
            self.publish_bag_slots(slots)
            self.reply(global_pneuma.SYNC_PNEUMA, role["pneuma_update"])
            return
        if "acquired_artifact" in role.keys():
            record("game_artifact_acquired", role_id=self.role_id, data_id=role["acquired_artifact"])
            self.publish_bag_slots(slots)
            self.reply(ARTIFACT_PACK, role["artifact_pack_update"])
            artifact = self.server.artifacts.artifacts[role["acquired_artifact"]]
            if artifact.sync_rating or artifact.sync_physical_attack:
                self.sync_attributes(role)
            return
        if "chat_frame_expires" in role.keys():
            expires = role["chat_frame_expires"]
            record("game_chat_frame_unlocked", role_id=self.role_id, guid=guid, expires_at=expires)
            self.publish_bag_slots(slots)
            self.reply(
                global_chat_frames.SYNC_CHAT_FRAME,
                global_chat_frames.server_chat_frame_info(
                    global_chat_frames.DEFAULT_STYLE,
                    expires,
                    newly_unlocked=True,
                ),
            )
            return
        if balances:
            record("game_wallet_item_used", role_id=self.role_id, guid=guid, count=count, balances=balances)
            self.publish_bag_slots(slots)
            self.publish_wallet(balances)
            return
        if "flight_fashion_base_id" in role.keys():
            fashion_base_id = role["flight_fashion_base_id"]
            record("game_flight_fashion_registered", role_id=self.role_id, fashion_base_id=fashion_base_id)
            self.publish_bag_slots(slots)
            self.reply(
                FASHION_ADD,
                command_type(FASHION_ADD)(f1=global_costumes.costume_entry(fashion_base_id)).SerializeToString(),
            )
            return
        if item.costume is not None:
            self.publish_bag_slots(slots)
            self.reply(
                FASHION_ADD,
                command_type(FASHION_ADD)(f1=global_costumes.costume_entry(item.costume)).SerializeToString(),
            )
            if (
                item.costume == global_costumes.CHARMING_YOUTH
                and self.server.has_charming_youth
                and role["profession"] == 4
                and role["sex"] == 0
            ):
                self.reply(SYNC_CHARM, charm_sync(self.server.wardrobe_charm(self.role_id)))
            return
        if (skin := item.mount_skin) is not None:
            record(
                "game_mount_skin_collected",
                role_id=self.role_id,
                fashion_id=skin.fashion_id,
                color_index=skin.color_index,
                auto_mount_id=skin.auto_mount_id,
            )
            if skin.expires_at and (
                self.next_mount_skin_deadline is None or skin.expires_at < self.next_mount_skin_deadline
            ):
                self.next_mount_skin_deadline = skin.expires_at
            if skin.auto_mount_id:
                if self.scene.mount_min_level is not None:
                    with self.server.connections_lock:
                        self.selected_mount_skin = skin
                self.reply(MOUNT_DATA, mount_data(self.role_id, skin, default_color=True))
                self.reply(MOUNT_COLLECTED_FLAG, mount_collected(skin.auto_mount_id))
                self.reply(FASHION_ADD, command_type(FASHION_ADD)(f1=skin.wardrobe_entry()).SerializeToString())
                charm = self.server.wardrobe_charm(self.role_id, mount_charm=role["mount_charm_value"])
                self.reply(SYNC_CHARM, charm_sync(charm))
                self.publish_bag_slots(slots)
            else:
                self.publish_bag_slots(slots)
                if (
                    self.copy_mount is None
                    or self.copy_mount[1] is None
                    or self.copy_mount[0].fashion_id != skin.fashion_id
                ):
                    self.reply(FASHION_ADD, command_type(FASHION_ADD)(f1=skin.wardrobe_entry()).SerializeToString())
            return
        resource = item.restore_resource
        record("game_item_used", role_id=self.role_id, guid=guid, slots=list(slots), **{resource: role[resource]})
        self.publish_bag_slots(slots)
        if resource == "vigor":
            self.reply(SYNC_ATTRIBUTES, encode_attributes({1: self.role_id, VIGOR_FIELD: role[resource]}))
        elif resource in PILL_FIELDS:
            self.publish_wallet({}, pills={resource: role[resource]})
        elif resource == "contribution":
            self.reply(SYNC_ATTRIBUTES, encode_attributes({1: self.role_id, GUILD_CONTRIBUTION_FIELD: role[resource]}))
        else:
            self.sync_attributes(role)
            self.reply(UPDATE_COOLDOWN, cooldown_message(item.cooldown_id, item.cooldown_ms))

    def mission_request(self, message, payload):
        """Apply a mission action and publish its result to the client.

        Preserve the ordering of the turn-in result, reward updates, and any
        automatic follow-up. Include Spirit in the existing attribute packet.
        A quest transfer saves the public destination before announcing
        acceptance and assigning the new scene.

        Args:
            message: Native request ID for acceptance or turn-in.
            payload: Protobuf request containing the mission ID.
        """
        if (mission_id := requested_mission_id(payload, message)) is None:
            diagnose_request(self.server, message, "invalid_request")
            return
        quest = self.server.missions.get(mission_id)
        commit = message == MISSION_COMMIT
        result = None
        reason = "mission_not_available"
        contact = None
        if quest is None:
            reason = "mission_not_found"
        elif not self.scene_acknowledged or (quest.transfers_on_accept and self.role_selection_pending):
            reason = "scene_not_ready"
        else:
            npc = quest.turn_in_npc if commit else quest.npc
            near_npc = (
                npc is not None
                and self.scene.class_id == npc.scene_class
                and self.scene.reaches_objective(self.position, npc.area)
            )
            client_accept = not commit and quest.client_accept is not None and self.scene.class_id == quest.scene_class
            starter = not commit and quest.start_professions and self.scene.class_id == quest.scene_class
            if near_npc or client_accept or starter:
                if commit and quest.countdown_seconds and self.mission_timer_due(self.server.world.clock()):
                    self.sync_missions()
                if not quest.transfers_on_accept:
                    result = self.server.change_mission(self.account.id, self.role_id, quest, commit=commit)
                else:
                    try:
                        result = self.server.change_mission(
                            self.account.id, self.role_id, quest, commit=commit, contact_scene=self.scene
                        )
                    except storage_errors.Error as error:
                        record("game_mission_transfer_failed", role_id=self.role_id, reason=type(error).__name__)
                if result is not None:
                    source = {}
                    if client_accept:
                        source["logic_id"] = quest.client_accept.logic_id
                    elif near_npc:
                        source["npc_data_id"] = npc.data_id
                    record(
                        "game_mission_turned_in" if commit else "game_mission_accepted",
                        role_id=self.role_id,
                        mission_id=mission_id,
                        **source,
                    )
                    if not commit:
                        diagnose_request(
                            self.server,
                            message,
                            accepted_transition="absent_to_completed"
                            if quest.complete_on_accept
                            else "absent_to_accepted",
                        )
            elif npc is not None:
                if self.scene.class_id != npc.scene_class:
                    reason = "wrong_scene"
                else:
                    reason = "path_blocked" if npc.area.contains(self.position) else "out_of_range"
                    contact = (self.position, npc.area)
            elif self.scene.class_id != quest.scene_class:
                reason = "wrong_scene"
        if result is None:
            diagnose_request(self.server, message, reason, contact=contact)
        if not commit:
            if isinstance(result, dict):
                if quest.transfers_on_accept:
                    self.publish_mission_acceptance(quest, include_state=True)
                    self.enter_scene(result, destination=self.server.scenes[quest.scene_class])
                    return
                self.publish_mission_acceptance(quest, entering_copy=True)
                self.enter_scene(
                    result, destination=self.server.scenes[quest.copy_scene.scene_class], copy_mission_id=mission_id
                )
                return
            self.publish_mission_acceptance(quest if result is not None else None)
            return
        if result is None:
            self.reply(MISSION_COMMIT_RESULT, CommitMissionResult(mission_id=mission_id, result=0).SerializeToString())
            return
        if quest.pay_silver is not None:
            self.publish_completed_mission(quest.mission_id)
        self.publish_mission_turn_in(quest, result)

    def publish_mission_turn_in(self, quest, result):
        """Publish the rewards and follow-up for a committed mission turn-in.

        NPC and interaction turn-ins share the reward packets and their order.
        The interaction handler publishes objective completion first because
        that request acknowledges the objective and turn-in together.

        Args:
            quest: Mission profile whose rewards were committed.
            result: Committed role, rewards, and progression from change_mission.
        """
        mission_id = quest.mission_id
        response = CommitMissionResult(mission_id=mission_id, result=1).SerializeToString()
        role, slots, balances, follow_up, advanced, title_acquired_at, grant = result
        experience_only = quest.experience and not advanced
        sends_full_attributes = advanced or (experience_only and quest.auto_accept_next is None)
        if title_acquired_at is not None:
            record("game_title_awarded", role_id=role["id"], mission_id=mission_id, title_id=quest.title_id)
            self.reply(UPDATE_TITLE, title_update(quest.title_id, title_acquired_at))
            with self.server.world.transaction() as database:
                follows_latest_award = selected_title(database, role["id"]) is None
            if follows_latest_award:
                self.reply(BROADCAST_CURRENT_TITLE, current_title(role["id"], quest.title_id))
                if self.server.title_luck_bonuses and not sends_full_attributes:
                    self.sync_attributes(role)
        if advanced:
            self.publish_experience(role, quest.experience, advanced=True, quest_turn_in=True)
        attributes = {WALLET_FIELDS[currency]: balance for currency, balance in balances.items()}
        if quest.skill_soul and not sends_full_attributes:
            attributes[SKILL_SOUL_FIELD] = role["skill_soul"]
        if quest.auto_accept_next is None:
            self.reply(MISSION_COMMIT_RESULT, response)
            if experience_only:
                self.publish_experience(role, quest.experience)
            self.publish_bag_slots(slots)
            if attributes:
                self.reply(SYNC_ATTRIBUTES, encode_attributes({1: self.role_id} | attributes))
        else:
            if experience_only:
                self.reply(GET_EXPERIENCE, command_type(GET_EXPERIENCE)(f1=quest.experience))
            self.publish_bag_slots(slots)
            if follow_up is not None:
                record(
                    "game_mission_accepted",
                    role_id=self.role_id,
                    mission_id=follow_up.mission_id,
                    predecessor_mission_id=mission_id,
                )
                self.publish_mission_acceptance(follow_up)
            if experience_only:
                attributes = {9: role["experience"]} | attributes
            if attributes:
                self.reply(SYNC_ATTRIBUTES, encode_attributes({1: self.role_id} | attributes))
            self.reply(MISSION_COMMIT_RESULT, response)
        if grant.letters:
            self.sync_deliveries(grant.letters, grant.now)
        formation = self.server.card_formation
        if formation is not None and formation.role_id == self.role_id and formation.reward_mission_id == mission_id:
            self.sync_card_formation()
        if self.server.eidolon_roster and mission_id in self.server.eidolon_missions.values():
            self.sync_eidolon_pack()
        if mission_id == self.server.mount_spirit_mission:
            self.sync_mount_spirit()
        if advanced or quest.unlock_function is not None:
            self.sync_mission_function_unlocks(role)

    def sync_mission_function_unlocks(self, role, *, snapshot=False):
        """Publish the functions earned by the role's quests and current level.

        Send a full snapshot on scene entry. During play, send each newly
        eligible function once, when either prerequisite is satisfied last.

        Args:
            role: Committed character with the latest progression level.
            snapshot: Whether the client is restoring the whole function list.
        """
        if not self.scene_acknowledged or not (self.server.mission_function_unlocks or self.server.heavenfall_tower):
            return
        with self.server.world.transaction() as database:
            available = [
                quest.unlock_function
                for quest in self.server.mission_function_unlocks
                if role["level"] >= quest.unlock_function_min_level
                and mission_is_turned_in(database, role["id"], quest.mission_id)
            ]
        if self.server.heavenfall_tower and role["level"] >= global_heavenfall.MIN_LEVEL:
            available.extend(function for function in global_heavenfall.FUNCTIONS if function not in available)
        announced = [
            function_id for function_id in available if snapshot or function_id not in self.mission_function_ids
        ]
        self.mission_function_ids = set(available)
        if snapshot or announced:
            self.reply(UNLOCK_FUNCTION, command_type(UNLOCK_FUNCTION)(f1=announced, f2=bool(snapshot)))

    def abandon_mission(self, payload):
        """Reply to a native request to abandon a quest.

        The client removes the entry only on success, so send the result
        after the removal has been committed.

        Args:
            payload: Protobuf body of the abandonment request.

        Raises:
            storage_errors.Error: The mission change could not be committed.
        """
        if (mission_id := requested_mission_id(payload, MISSION_ABANDON)) is None:
            return
        quest = self.server.missions.get(mission_id)
        abandoned = False
        if quest is not None and self.scene_acknowledged and self.role_id is not None:
            with self.server.world.transaction(write=True) as database:
                abandoned = quest.abandon(database, self.account.id, self.role_id)
        result = MissionAbandonResult(mission_id=mission_id, result=int(abandoned))
        self.reply(MISSION_ABANDON_RESULT, result.SerializeToString())
        if abandoned:
            if quest.move_recipient:
                self.refresh_recipient(quest)
            record("game_mission_abandoned", role_id=self.role_id, mission_id=mission_id)
            if quest.countdown_seconds is not None:
                self.sync_missions()

    def publish_mission_acceptance(self, quest, *, include_state=False, entering_copy=False):
        scene_class = quest.copy_scene.scene_class if entering_copy else self.scene.class_id
        result = AcceptMissionResult(result=int(quest is not None))
        if quest is not None:
            result.mission.CopyFrom(quest.entry(ACCEPTED, scene_class=scene_class))
        self.reply(MISSION_ACCEPT_RESULT, result.SerializeToString())
        if quest is not None and quest.move_recipient:
            self.refresh_recipient(quest)
        if (
            quest is not None
            and quest.turn_in_on_defeat
            and self.scene_acknowledged
            and self.scene.class_id == quest.scene_class
        ):
            targets = {
                actor.server_id
                for actor in self.scene.npcs
                if (target := self.server.combat_targets.get((self.scene.class_id, actor.server_id))) is not None
                and target.requires_mission == quest.mission_id
            }
            self.publish_scene_npcs(npc_ids=targets)
        if quest is not None and (
            include_state
            or entering_copy
            or quest.complete_on_accept
            or quest.countdown_seconds
            or quest.reach_level is not None
            or quest.pay_silver is not None
            or quest.client_accept is not None
            or quest.start_professions
        ):
            self.reply(MISSION_STATE, mission_target_state(quest.mission_id, ACCEPTED))
        if entering_copy:
            self.reply(MISSION_STATE, mission_target_state(quest.mission_id, WAIT_ENTER_COPY_SCENE))
        elif quest is not None and quest.complete_on_accept:
            self.publish_completed_mission(quest.mission_id)
        elif (
            quest is not None and (quest.countdown_seconds or quest.reach_level is not None) and self.scene_acknowledged
        ):
            self.sync_missions()

    def mission_timer_due(self, now):
        return self.scene_acknowledged and self.next_mission_deadline is not None and now >= self.next_mission_deadline

    def story_timeout_due(self, now):
        """Check the active attempt or its post-failure exit deadline."""
        return (
            self.scene_acknowledged
            and self.story_deadline is not None
            and now >= self.story_deadline + (STORY_FAILURE_EXIT_SECONDS if self.copy_result_sent else 0)
        )

    def expire_story(self, now):
        """Publish the failed result once and return to the waiting objective after the grace period.

        Args:
            now: World clock in seconds, including time spent disconnected.
        """
        remaining = self.story_deadline + STORY_FAILURE_EXIT_SECONDS - now
        if remaining <= 0:
            self.leave_scene()
        elif not self.copy_result_sent:
            self.reply(
                COPY_SCENE_RESULT,
                command_type(COPY_SCENE_RESULT)(f1=0, f2=self.scene.class_id, f11=int(remaining * 1000)),
            )
            self.copy_result_sent = True

    def copy_victory_due(self, now):
        """Check whether the current scene's committed result has finished."""
        return (
            self.server.has_copy_victories
            and self.scene_acknowledged
            and self.copy_victory is not None
            and int(now * 1000) >= self.copy_victory.until_ms
        )

    def publish_copy_victory(self, victory):
        """Report a committed victory with the remaining time until exit.

        The client takes an absolute deadline in the clock message and a
        relative duration in the result. Reconnection preserves the deadline.

        Args:
            victory: Saved quest result and deadline in Unix milliseconds.
        """
        self.copy_victory = victory
        remaining = max(0, victory.until_ms - int(self.server.world.clock() * 1000))
        self.reply(COPY_SCENE_LEFT_TIME, command_type(COPY_SCENE_LEFT_TIME)(f1=victory.until_ms // 1000))
        self.reply(COPY_SCENE_RESULT, command_type(COPY_SCENE_RESULT)(f1=1, f2=self.scene.class_id, f11=remaining))

    def finish_copy_victory(self, now):
        """Publish the mission objective and leave after their joint commit.

        Args:
            now: World clock value used to decide that the timer is due.

        Returns:
            Whether the active connection moved to the return scene.
        """
        quest = self.copy_victory.quest
        try:
            role = self.server.settle_copy_victory(self.account.id, self.role_id, quest, now=now)
        except storage_errors.Error as error:
            record("game_copy_victory_exit_delayed", role_id=self.role_id, reason=type(error).__name__)
            return False
        if role is None:
            self.copy_victory = None
            return False
        copy = quest.copy_scene
        self.reply(MISSION_PARAM, mission_parameter(quest.mission_id, len(copy.defeat_targets)))
        self.publish_completed_mission(quest.mission_id)
        self.enter_scene(
            role, destination=self.server.scenes[quest.copy_source_scene_class], entry_position=copy.return_position
        )
        return True

    def practice_counter_buff_due(self, now):
        """Check whether an acknowledged connection has a buff removal due.

        Args:
            now: World clock in seconds.

        Returns:
            True when the client has seen this effect and its deadline passed.
        """
        deadline = self.next_practice_counter_buff_deadline
        return self.scene_acknowledged and deadline is not None and int(now * 1000) >= deadline

    def sync_practice_counter_buff(self, now_ms):
        """Reconcile the character's effect with the acknowledged connection.

        The account lock serializes changes with combat and socket replacement.

        Args:
            now_ms: World clock in milliseconds.
        """
        shown_deadline = self.next_practice_counter_buff_deadline
        if shown_deadline is not None and now_ms >= shown_deadline:
            self.next_practice_counter_buff_deadline = None
            self.reply(
                BUFF_REMOVE_INFO, command_type(BUFF_REMOVE_INFO)(f1=self.role_id, f3=PRACTICE_COUNTER_BUFF_UID, f4=True)
            )
        buffs = self.account.practice_counter_buffs
        if (state := buffs.get(self.role_id)) is None:
            return
        buff, deadline = state
        if now_ms >= deadline:
            del buffs[self.role_id]
        elif deadline != shown_deadline:
            self.next_practice_counter_buff_deadline = deadline
            self.reply(
                BUFF_SYNC_INFO,
                command_type(BUFF_SYNC_INFO)(
                    f1=self.role_id,
                    f2=buff.id,
                    f3=PRACTICE_COUNTER_BUFF_UID,
                    f4=1,
                    f5=buff.duration_ms,
                    f6=deadline - now_ms,
                    f7=False,
                    f8=False,
                ),
            )

    def sync_missions(self, *, send_list=False):
        """Reconcile due mission timers and optionally refresh the full quest log.

        Args:
            send_list: Include the complete snapshot before updating timer parameters.
        """
        now = self.server.world.clock()
        completed, active = (), ()
        levels = ()
        with self.server.world.transaction(
            write=self.server.has_mission_timers or bool(self.server.level_missions)
        ) as database:
            if self.server.level_missions:
                role = owned_role(database, self.account.id, self.role_id)
                if role is not None:
                    levels = tuple(
                        mission.mission_id
                        for mission in self.server.level_missions
                        if mission.complete_level_objective(database, role)
                    )
            if self.server.has_mission_timers:
                completed, active = mission_timers(
                    database, self.role_id, now, mission_ids=self.server.timed_mission_ids
                )
            if send_list:
                snapshot = mission_snapshot(
                    database, self.server.missions, self.role_id, scene_class=self.scene.class_id
                )
        self.next_mission_deadline = min((deadline for _, deadline in active), default=None)
        if send_list:
            self.reply(MISSION_LIST, snapshot)
            self.mission_list_sent = True
        for mission_id in levels:
            self.publish_completed_mission(mission_id)
        for mission_id in completed:
            self.reply(MISSION_PARAM, mission_parameter(mission_id, 0))
            self.publish_completed_mission(mission_id)
        for mission_id, deadline in active:
            self.reply(MISSION_PARAM, mission_parameter(mission_id, math.ceil(deadline - now)))

    def enter_mission_copy_scene(self, mission_id):
        """Enter an accepted copy from its configured source scene.

        Check the NPC radius for NPC routes and the role requirements for
        client-accepted routes that do not have an entrance NPC. An automatic
        follow-up may define its own entrance area independently of acceptance.
        A confirmed flight can enter within the radius and will be cleared on
        arrival. Otherwise require continuous ground or water contact.
        Apply the configured counter buff restriction before changing scenes.

        Args:
            mission_id: Accepted mission whose copy scene was requested.

        Raises:
            storage_errors.Error: The role state could not be read or saved.
        """
        quest = self.server.missions.get(mission_id)
        if quest is not None and (quest.arrival_scene is not None or quest.arrival_continuation):
            self.enter_mission_arrival_scene(quest)
            return
        if (
            quest is None
            or quest.copy_scene is None
            or self.server.scenes[quest.copy_scene.scene_class].requires_solo_admission
            or self.scene.class_id != quest.copy_source_scene_class
        ):
            return
        with self.server.world.transaction() as database:
            role = owned_role(database, self.account.id, self.role_id)
            if (
                role is None
                or role["scene_class"] != self.scene.class_id
                or (self.scene.practice_recovery and role["hp"] == 0)
                or (quest.client_accept is not None and not quest.client_accept.admits(role))
                or not quest.copy_scene.admits(database, role)
                or not quest.prerequisite_met(database, self.role_id)
                or mission_stage(database, self.role_id, mission_id) != ACCEPTED
            ):
                return
        flying = (
            self.practice_aircraft is not None
            and self.server.scene_entry_flight(role, self.scene, transfer=False)[0] == self.practice_aircraft
        )
        position = tuple(role[axis] for axis in "xyz")

        for area in (quest.npc.area if quest.npc else None, quest.copy_scene.entry_area):
            if area is None:
                continue
            reached = area.contains(position) if flying else self.scene.reaches_objective(position, area)
            if not reached:
                return
        if quest.copy_scene.block_while_counter_buff_active:
            state = self.account.practice_counter_buffs.get(self.role_id)
            if state is not None:
                now_ms = int(self.server.world.clock() * 1000)
                if now_ms < state[1]:
                    return
                self.sync_practice_counter_buff(now_ms)
        self.enter_scene(role, destination=self.server.scenes[quest.copy_scene.scene_class], copy_mission_id=mission_id)

    def enter_mission_arrival_scene(self, quest):
        """Enter a private journey destination from its accepted source contact.

        Args:
            quest: Validated arrival mission that identifies the source and destination.
        """
        destination = self.server.scenes[quest.scene_class if quest.arrival_continuation else quest.arrival_scene]
        if (
            self.role_id is None
            or not self.scene_acknowledged
            or self.role_selection_pending
            or (
                self.scene.class_id != destination.exit_to
                if quest.arrival_continuation
                else self.scene.class_id != quest.scene_class
                or not self.scene.reaches_objective(self.position, quest.npc.area)
            )
            or self.practice_aircraft is not None
            or self.airbus_ride is not None
            or self.copy_mount is not None
            or self.server.active_handler(self.account, self.role_id) is not self
        ):
            return
        role = self.server.role(self.account.id, self.role_id)
        if role is not None:
            self.enter_scene(role, destination=destination, copy_mission_id=quest.mission_id)

    def complete_arrival_missions(self):
        """Settle accepted journey missions following a confirmed private scene entry."""
        for quest in self.server.arrival_quests.get(self.scene.class_id, ()):
            try:
                result = self.server.change_mission(
                    self.account.id, self.role_id, quest, commit=True, from_arrival=True
                )
            except storage_errors.Error as error:
                record("game_mission_arrival_write_rejected", role_id=self.role_id, reason=type(error).__name__)
                continue
            if result is not None:
                self.publish_completed_mission(quest.mission_id)
                record("game_mission_turned_in", role_id=self.role_id, mission_id=quest.mission_id)
                self.publish_mission_turn_in(quest, result)

    def publish_copy_event(self, copy, phase, previous_npc_ids=(), *, include_start=True):
        """Publish the active actors and, when needed, the event start.

        Args:
            copy: The scripted mission copy for the selected role.
            phase: Index of the pending event or the battle after the events.
            previous_npc_ids: Actor IDs already visible in the previous event.
            include_start: Whether to send the start message with the actor changes.

        Raises:
            OSError: An update could not be sent to the client.
        """
        npc_ids = copy.visible_npc_ids(phase)
        new_npc_ids = set(npc_ids).difference(previous_npc_ids)
        if new_npc_ids:
            self.publish_scene_npcs(npc_ids=new_npc_ids)
        for npc_id in previous_npc_ids:
            if npc_id not in npc_ids:
                self.reply(DELETE_OBJECT, command_type(DELETE_OBJECT)(f1=npc_id))
        if include_start and phase < len(copy.events) and (start := copy.events[phase].start) is not None:
            self.reply(*start)

    def advance_copy_event(self, message, payload):
        quest = self.server.copy_event_quests.get(self.scene.class_id)
        if quest is None:
            return
        progress = self.server.advance_copy_event(self.account.id, self.role_id, quest, (message, payload))
        if progress is None:
            return
        phase, role = progress
        copy = quest.copy_scene
        record(
            "game_copy_event",
            role_id=self.role_id,
            mission_id=quest.mission_id,
            scene=self.scene.class_id,
            phase=phase,
            message=message,
        )
        if role is None:
            self.publish_copy_event(copy, phase + 1, copy.visible_npc_ids(phase))
        else:
            self.publish_completed_mission(quest.mission_id)
            self.enter_scene(
                role, destination=self.server.scenes[self.scene.exit_to], entry_position=copy.return_position
            )

    def begin_copy_mount(self, quest, mount):
        """Publish a session-only mount for an active copy event.

        Args:
            quest: Mission containing the active copy event.
            mount: Temporary scene mount and appearance settings.
        """
        with self.server.world.transaction() as database:
            phase = current_copy_event(database, self.role_id, quest.mission_id)
            if phase is None or phase >= len(quest.copy_scene.events):
                return
            owned = (
                self.server.bag is not None
                and self.server.bag.mount_skins_enabled
                and any(
                    skin.fashion_id == mount.fashion_id and not skin.expires_at
                    for skin in load_mount_skins(database, self.role_id, now=int(self.server.world.clock()))
                )
            )
        deadline = min(MAX_ITEM_INTEGER, int(time()) + mount.fashion_lifetime_seconds)
        appearance = None if owned else transient_mount_fashion(mount.fashion_id, deadline)
        self.copy_mount = mount, appearance
        self.server.save_position(
            self.account.id, self.role_id, mount.position, scene=self.scene, ground_profile=self.scene.ground_profile
        )
        self.pickup_attempt = None
        self.position = mount.position
        role = self.role_id
        self.reply(MOUNT_COLLECTED_FLAG, mount_collected(mount.mount_id))
        self.reply(SEND_IMPACT, command_type(SEND_IMPACT)(f1=role, f2=role, f3=mount.impact_id))
        self.reply(
            BUFF_SYNC_INFO,
            command_type(BUFF_SYNC_INFO)(
                f1=role,
                f2=mount.buff_id,
                f3=COPY_MOUNT_BUFF_UID,
                f4=1,
                f5=-1,
                f6=-1,
                f9=-99,
                f10=True,
                f13=role,
                f14=True,
            ),
        )
        self.reply(MOUNT_DATA, command_type(MOUNT_DATA)(f1=role, f2=mount.mount_id, f3=mount.fashion_id, f4=-1))
        if appearance is not None:
            self.reply(FASHION_ADD, command_type(FASHION_ADD)(f1=appearance, f3=True))
            self.reply(FASHION_COLOR, command_type(FASHION_COLOR)(f1=mount.fashion_id, f2=appearance))
        x, y, z = mount.position
        self.reply(FORCE_POSITION, command_type(FORCE_POSITION)(f1=role, f2=x, f3=y, f4=z, f5=False, f6=-1))
        self.reply(FACE_DIRECTION, command_type(FACE_DIRECTION)(f1=role, f2=mount.facing, f3=True))
        self.reply(
            SCENE_NOTICE,
            command_type(SCENE_NOTICE)(f1=self.scene.class_id, f2=mount.notice_event, f3=1, f4=[0, 0, 0], f5="", f6=-1),
        )

    def clear_copy_mount(self):
        """Remove a temporary instance mount and its visual effects."""
        mount, appearance = self.copy_mount
        self.copy_mount = None
        self.reply(BUFF_REMOVE_INFO, command_type(BUFF_REMOVE_INFO)(f1=self.role_id, f3=COPY_MOUNT_BUFF_UID, f4=True))
        self.reply(MOUNT_DATA, mount_data(self.role_id))
        self.reply(MOUNT_COLLECTED_FLAG, mount_collected(-1))
        if appearance is not None:
            self.reply(FASHION_DELETE, command_type(FASHION_DELETE)(f1=MOUNT_FASHION_PART, f2=mount.fashion_id, f3=2))
        self.reply(BUFF_CLEAR, b"")

    def talk_to_mission_npc(self, payload, decoded):
        """Credit an accepted delivery when the player opens its contact dialogue.

        A player may already be inside the goal on acceptance or reconnection.
        Use the same terrain checks as walking and leave the reward for turn-in.
        A quest transfer also revalidates the stored location and admission.

        Args:
            payload: Original command bytes for checking field presence.
            decoded: NPC interaction decoded by the command dispatcher.
        """
        fields = catalog.single_values(MISSION_OPERATE_NPC, payload, decoded=decoded)
        if not fields or fields.keys() != {1, 3, 4} or fields[3] != 3:
            diagnose_request(self.server, MISSION_OPERATE_NPC, "invalid_request")
            return
        quest = self.server.missions.get(fields[1])
        if quest is None or not quest.allow_npc_talk:
            diagnose_request(self.server, MISSION_OPERATE_NPC, "mission_not_available")
            return
        if (
            not self.scene_acknowledged
            or self.role_id is None
            or (quest.transfers_on_accept and self.role_selection_pending)
        ):
            diagnose_request(self.server, MISSION_OPERATE_NPC, "scene_not_ready")
            return
        actor = next((npc for npc in self.scene.npcs if npc.server_id == fields[4]), None)
        if actor is not None:
            actor = self.personal_contact(actor)
        contact = quest.turn_in_npc if quest.speak else quest.npc
        if (
            quest.scene_class != self.scene.class_id
            or actor is None
            or actor.data_id != contact.data_id
            or actor.position[::2] != quest.action.position[::2]
            or not self.scene.reaches_objective(actor.position, quest.action)
        ):
            diagnose_request(self.server, MISSION_OPERATE_NPC, "wrong_contact")
            return
        if not contact.area.contains(self.position) or not quest.action.contains(self.position):
            diagnose_request(self.server, MISSION_OPERATE_NPC, "out_of_range")
            return
        if not self.scene.reaches_objective(self.position, quest.action):
            diagnose_request(self.server, MISSION_OPERATE_NPC, "path_blocked")
            return
        with self.server.world.transaction(write=True) as database:
            if quest.transfers_on_accept:
                role = owned_role(database, self.account.id, self.role_id)
                if not self.server.transfer_contact_reached(database, role, quest, self.scene, commit=True):
                    diagnose_request(self.server, MISSION_OPERATE_NPC, "mission_not_available")
                    return
            updated = (
                (not quest.speak or quest.prerequisite_met(database, self.role_id))
                and quest.pickup_met(database, self.role_id)
                and mission_store.dialogue_visit_met(database, self.role_id, quest.mission_id, quest.speech_visit_key)
                and quest.advance(database, self.role_id, ACCEPTED, COMPLETED)
            )
        if updated:
            self.publish_completed_mission(quest.mission_id)
            diagnose_request(self.server, MISSION_OPERATE_NPC, accepted_transition="accepted_to_completed")
        else:
            diagnose_request(self.server, MISSION_OPERATE_NPC, "mission_not_available")

    def collect_mission_pickup(self, quest, target_index, state):
        """Start or finish one timed object interaction for a local pickup prerequisite.

        An explicit start and completion bind the elapsed server clock to one
        stationary contact. Only distinct verified objects count, and their
        receipts survive the connection without carrying an unfinished attempt.

        Args:
            quest: Visible mission owning the pickup prerequisite.
            target_index: Requested local pickup target index.
            state: ACCEPTED to start an interaction or COMPLETED to finish it.
        """
        pickup = quest.pickup_prerequisite
        if (
            not self.scene_acknowledged
            or self.role_selection_pending
            or self.role_id is None
            or self.scene.class_id != pickup.scene_class
            or not 0 <= target_index < len(pickup.targets)
            or self.practice_aircraft is not None
            or self.airbus_ride is not None
            or self.server.active_handler(self.account, self.role_id) is not self
        ):
            self.pickup_attempt = None
            diagnose_request(self.server, MISSION_STATE_REQUEST, "mission_not_available")
            return
        scene = self.scene
        now = self.server.world.clock()
        recorded = False
        with self.server.world.transaction(write=True) as database:
            role = owned_role(database, self.account.id, self.role_id)
            obj, reason = self.server.pickup_contact(database, role, quest, scene, self.position, target_index)
            if obj is None:
                self.pickup_attempt = None
                diagnose_request(self.server, MISSION_STATE_REQUEST, reason)
                return
            attempt = PickupAttempt(
                self.role_id, pickup.pickup_mission_id, target_index, scene.instance, obj.object_id, self.position, now
            )
            previous = self.pickup_attempt
            same_attempt = previous is not None and replace(attempt, started_at=previous.started_at) == previous
            if state == ACCEPTED:
                if not same_attempt:
                    self.pickup_attempt = attempt
                diagnose_request(self.server, MISSION_STATE_REQUEST, accepted_transition="pickup_started")
                return
            if not same_attempt:
                self.pickup_attempt = None
                diagnose_request(self.server, MISSION_STATE_REQUEST, "pickup_not_started")
                return
            if now - previous.started_at < obj.seconds:
                diagnose_request(self.server, MISSION_STATE_REQUEST, "pickup_in_progress")
                return
            if self.account.game_socket is not self.request:
                self.pickup_attempt = None
                diagnose_request(self.server, MISSION_STATE_REQUEST, "mission_not_available")
                return
            recorded = mission_store.record_pickup_receipt(
                database, self.role_id, pickup.pickup_mission_id, obj.object_id, pickup.definition(target_index, obj)
            )
        self.pickup_attempt = None
        if recorded:
            record(
                "game_mission_pickup_completed",
                role_id=self.role_id,
                mission_id=pickup.pickup_mission_id,
                target_index=target_index,
                object_id=obj.object_id,
            )
            diagnose_request(self.server, MISSION_STATE_REQUEST, accepted_transition="pickup_completed")
        else:
            diagnose_request(self.server, MISSION_STATE_REQUEST, "mission_not_available")

    def complete_mission_interaction(self, payload):
        """Advance a copy event or complete an active objective at its interaction point.

        Some objectives also turn in the mission. Commit their rewards and
        follow-up in the same transaction before notifying the client.

        Args:
            payload: Protobuf state request identifying the completed objective.
        """
        pickup_quests = getattr(self.server, "pickup_quests", {})
        if pickup_quests and (local_pickup := pickup_interaction(payload)) is not None:
            pickup_id, target_index, state = local_pickup
            if (owner := pickup_quests.get(pickup_id)) is not None:
                try:
                    self.collect_mission_pickup(owner, target_index, state)
                except storage_errors.Error as error:
                    self.pickup_attempt = None
                    record("game_mission_pickup_failed", role_id=self.role_id, reason=type(error).__name__)
                return
        mission_id = interaction_mission_id(payload)
        copy_quest = self.server.copy_event_quests.get(self.scene.class_id)
        if copy_quest is not None and copy_quest.mission_id == mission_id:
            self.advance_copy_event(
                MISSION_STATE_REQUEST, command_type(MISSION_STATE_REQUEST)(f1=mission_id).SerializeToString()
            )
            return
        quest = self.server.missions.get(mission_id)
        if mission_id is None:
            return diagnose_request(self.server, MISSION_STATE_REQUEST, "invalid_request")
        if quest is None:
            return diagnose_request(self.server, MISSION_STATE_REQUEST, "mission_not_found")
        if not quest.requires_interaction:
            return diagnose_request(self.server, MISSION_STATE_REQUEST, "mission_not_available")
        if quest.scene_class != self.scene.class_id:
            return diagnose_request(self.server, MISSION_STATE_REQUEST, "wrong_scene")
        if not self.scene.reaches_objective(self.position, quest.action, inclusive=False):
            reason = "path_blocked" if quest.action.contains(self.position, inclusive=False) else "out_of_range"
            return diagnose_request(self.server, MISSION_STATE_REQUEST, reason, contact=(self.position, quest.action))
        if quest.turn_in_on_interaction:
            try:
                result = self.server.change_mission(
                    self.account.id, self.role_id, quest, commit=True, from_interaction=True
                )
            except storage_errors.Error as error:
                record("game_mission_interaction_failed", role_id=self.role_id, reason=type(error).__name__)
                return
            if result is None:
                return diagnose_request(self.server, MISSION_STATE_REQUEST, "mission_not_available")
            self.publish_completed_mission(quest.mission_id)
            record("game_mission_turned_in", role_id=self.role_id, mission_id=quest.mission_id)
            self.publish_mission_turn_in(quest, result)
            if quest.enter_scene_on_turn_in is not None:
                self.enter_scene(result[0], destination=self.server.scenes[quest.enter_scene_on_turn_in])
            return
        with self.server.world.transaction(write=True) as database:
            updated = quest.pickup_met(database, self.role_id) and quest.advance(
                database, self.role_id, ACCEPTED, COMPLETED
            )
        if updated:
            self.publish_completed_mission(quest.mission_id)
        else:
            diagnose_request(self.server, MISSION_STATE_REQUEST, "mission_not_available")

    def publish_completed_mission(self, mission_id):
        record("game_mission_completed", role_id=self.role_id, mission_id=mission_id)
        self.reply(MISSION_STATE, mission_target_state(mission_id, COMPLETED))
        if any(bar.unlock_mission == mission_id for bar in self.server.skill_bars.values()):
            role = self.server.role(self.account.id, self.role_id)
            profile = self.server.skill_bars.get(role["profession"]) if role is not None else None
            if profile is not None and profile.unlock_mission == mission_id:
                self.sync_combat_skills(role)

    def sync_achievement_level(self, role, *, snapshot=False):
        """Publish numeric level progress and any configured completion records.

        Use the same committed role row as the scene and level updates, so the
        display recovers its value on login and only advances after a save. The
        last level sent to this role identifies which thresholds were crossed.

        Args:
            role: Committed role row containing the current level.
            snapshot: Whether the scene entry needs all configured records.
        """
        if not self.server.show_achievement_level:
            return
        level = role["level"]
        self.reply(
            ACHIEVEMENT_VALUE_INFO, command_type(ACHIEVEMENT_VALUE_INFO)(f1=[ACHIEVEMENT_LEVEL_TYPE], f2=[level])
        )
        records = self.server.automatic_progression.achievement_level_records
        if not records or not self.scene_acknowledged:
            return
        with self.server.world.transaction() as database:
            claimed = global_achievements.claimed_records(database, role["id"])
            point_rewards = (
                global_achievements.point_reward_snapshot(database, role["id"])
                if snapshot and self.server.achievement_point_rewards
                else None
            )
        if snapshot:
            self.reply(
                global_achievements.SYNC_ACHIEVEMENT_INFO, global_achievements.level_snapshot(records, level, claimed)
            )
        elif (previous := self.achievement_level_seen) is not None and previous[0] == role["id"]:
            for body in global_achievements.level_updates(records, previous[1], level, claimed):
                self.reply(global_achievements.UPDATE_ACHIEVEMENT_INFO, body)
        if any(record.points for record in records):
            points = global_achievements.earned_points(records, level, claimed)
            self.reply(
                SYNC_ATTRIBUTES,
                encode_attributes(
                    {
                        1: role["id"],
                        global_achievements.ACHIEVEMENT_POINTS_FIELD: points,
                    }
                ),
            )
        if point_rewards is not None:
            self.reply(global_achievements.SYNC_ACHIEVEMENT_POINT_REWARDS, point_rewards)
        self.achievement_level_seen = role["id"], level

    def claim_achievement_reward(self, claim_id):
        """Publish the recorded claim and its rewards after the grant commits.

        Args:
            claim_id: Authored achievement record ID.
        """
        entry = self.server.achievement_reward_requests.get(claim_id)
        if entry is None:
            return
        try:
            with self.server.world.transaction(write=True) as database:
                role = owned_role(database, self.account.id, self.role_id)
                if role is None or role["level"] < entry.min_level:
                    return
                grant = self.item_delivery("reward", "Achievements")
                result = global_achievements.claim_record_reward(
                    database,
                    self.role_id,
                    self.server.bag,
                    entry,
                    grant=grant,
                    starting_silver=self.server.wallet_defaults.get(SILVER_COIN, 0),
                )
                if result is None:
                    database.rollback()
                    return
        except storage_errors.Error as error:
            record("game_achievement_claim_failed", role_id=self.role_id, reason=type(error).__name__)
            return
        slots, balance = result
        if slots:
            self.publish_bag_slots(slots)
        if grant.letters:
            self.sync_deliveries(grant.letters, grant.now)
        if balance is not None:
            self.publish_wallet({SILVER_COIN: balance})
        self.reply(
            global_achievements.UPDATE_ACHIEVEMENT_INFO,
            global_achievements.record_update(entry.record_id, claimed=True),
        )

    def claim_achievement_point_reward(self, claim_id):
        """Publish the backpack and milestone snapshot after the grant commits.

        Read the earned points and save the selected reward in one write
        transaction, independently of any individual record's item grant.

        Args:
            claim_id: Authored point reward ID.
        """
        entry = self.server.achievement_point_rewards.get(claim_id)
        if entry is None:
            return
        records = self.server.automatic_progression.achievement_level_records
        try:
            with self.server.world.transaction(write=True) as database:
                role = owned_role(database, self.account.id, self.role_id)
                if role is None:
                    return
                claimed = global_achievements.claimed_records(database, self.role_id)
                if global_achievements.earned_points(records, role["level"], claimed) < entry.min_points:
                    return
                now = int(self.server.world.clock())
                result = global_achievements.claim_point_reward(
                    database,
                    self.role_id,
                    self.server.bag,
                    entry,
                    mail_time=now if self.server.mail is not None else None,
                    policy=self.server.world.settings.economy.delivery.get("reward", "bag_or_mail"),
                )
                if result is None:
                    database.rollback()
                    return
                snapshot = global_achievements.point_reward_snapshot(database, self.role_id)
        except storage_errors.Error as error:
            record("game_achievement_point_reward_failed", role_id=self.role_id, reason=type(error).__name__)
            return
        slots, letters = result
        self.publish_bag_slots(slots)
        if letters:
            self.sync_deliveries(letters, now)
        self.reply(global_achievements.SYNC_ACHIEVEMENT_POINT_REWARDS, snapshot)

    def publish_level(self, role):
        """Publish the committed public level to the owner and visible scene peers.

        Args:
            role: Committed role row with the new level.
        """
        self.sync_achievement_level(role)
        if self.server.level_missions and self.scene_acknowledged:
            self.sync_missions()
        if self.server.mount_spirit_mission:
            self.offer_mount_spirit(role)
        record("game_level_advanced", role_id=role["id"], level=role["level"], experience=role["experience"])
        announcement = command_type(BROADCAST_ATTRIBUTES)(f1=role["id"], f20=role["level"]).SerializeToString()
        self.reply(BROADCAST_ATTRIBUTES, announcement)
        self.sync_heavenfall(role)
        if self.server.limit_shop is not None and self.limit_shop_level is not None:
            now = self.server.world.clock()
            if any(
                offer.available_at(now, self.limit_shop_level) != offer.available_at(now, role["level"])
                for offer in self.server.limit_shop.offers.values()
            ):
                self.sync_limit_shop()
        with self.server.connections_lock:
            player = self.scene_player
            if player is None:
                return
            listeners = [
                (peer, peer.scene_player)
                for peer in self.server.connections
                if peer is not self and peer.scene_player is not None and peer.scene_player.room == player.room
            ]
        for peer, receiver in listeners:
            peer.write_reply(BROADCAST_ATTRIBUTES, announcement, expected_player=receiver, visible_player=player)

    def publish_experience(self, role, amount, *, advanced=False, quest_turn_in=False):
        """Refresh character attributes after a committed experience award.

        Args:
            role: Character state for the current operation.
            amount: Experience awarded by the operation.
            advanced: Whether the character also gained a level.
            quest_turn_in: Quest completion publishes its own item and unlock changes.
        """
        self.sync_attributes(role)
        if advanced:
            self.publish_level(role)
            self.sync_fate_level(role, refresh_items=not quest_turn_in)
        self.reply(GET_EXPERIENCE, command_type(GET_EXPERIENCE)(f1=amount))
        if advanced and not quest_turn_in:
            self.sync_mission_function_unlocks(role)

    def accept_chat_charge(self, role, channel, sequence):
        """Debit an accepted request before any local or remote fanout.

        Args:
            role: Sender with a confirmed scene and validated channel access.
            channel: World or BigWorld channel.
            sequence: Request sequence on the current connection.

        Returns:
            Whether the message can be published. Listener count is irrelevant.
        """
        policy = self.server.chat_energy
        cost = policy.world_cost if channel == WORLD_CHAT_CHANNEL else policy.bigworld_cost
        if not cost:
            return True
        previous = self.paid_chat_sequence
        if sequence is None or previous is not None and not 0 < (sequence - previous) % (2**32) < 2**31:
            return False
        world = self.server.world
        try:
            with world.transaction(write=True) as database:
                if policy.daily_amount and role["level"] >= policy.daily_min_level:
                    day = global_world_time.world_day(world.clock())
                    energy_store.grant_daily(database, role["id"], day, policy.daily_amount, limit=policy.limit)
                if not energy_store.spend(database, role["id"], cost):
                    return False
        except storage_errors.Error as error:
            record("game_chat_charge_rejected", role_id=role["id"], reason=type(error).__name__)
            return False
        self.paid_chat_sequence = sequence
        return True

    def prepare_public_chat(self, chat, channel, cooldown, *, minimum_level=0, sequence=None):
        """Prepare a public message from the current role in a confirmed scene.

        Each channel has its own cooldown so sending in BigWorld leaves ordinary
        World available. Defer the fanout until the account lock is released.
        Only the copy sent to another world needs a composite ID. The client
        displays a matching local role ID as its own message.

        Args:
            chat: Validated text and optional frame style.
            channel: Channel to encode in the outgoing message.
            cooldown: Minimum interval in seconds for this channel and account.
            minimum_level: Lowest role level allowed to send in this channel.
            sequence: Connection sequence used for paid message deduplication.

        Returns:
            The broadcast payload, or None if the request was rejected.
        """
        now = monotonic()
        if not self.scene_acknowledged or now < self.account.public_chat_deadlines.get(channel, 0):
            return None
        content, style = chat
        role = self.server.role(self.account.id, self.role_id)
        if role is None or role["level"] < minimum_level:
            return None
        if self.server.chat_frame:
            with self.server.world.transaction() as database:
                style, _ = global_chat_frames.load_chat_frame(database, self.role_id, int(self.server.world.clock()))
        message = chat_delivery(content, channel, role, style=style)
        remote = None
        if channel == global_bigworld_chat.CHANNEL and self.server.chat_relay:
            if not 0 < role["id"] < 2**32:
                return None
            remote_id = (self.server.world_id << 32) | role["id"]
            remote = chat_delivery(content, channel, dict(role, id=remote_id), style=style)
        if not self.accept_chat_charge(role, channel, sequence):
            return None
        if channel == WORLD_CHAT_CHANNEL:
            self.world_chat_author = (role["id"], role["level"])
        if remote is not None:
            self.server.chat_relay.send(remote)
        self.account.public_chat_deadlines[channel] = now + cooldown
        return message

    def send_voice_reference(self, payload, *, decoded=None):
        """Return a delivered recording reference while the recipient can still hear its author."""
        values = catalog.single_values(REQUEST_CHAT_VOICE, payload, decoded=decoded)
        if not values:
            return
        channel = values.get(2)
        if (
            channel not in (WORLD_CHAT_CHANNEL, TEAM_CHAT_CHANNEL, GUILD_CHAT_CHANNEL)
            or values.get(4, 0) not in (0, -1)
            or not self.scene_acknowledged
            or self.role_selection_pending
        ):
            return
        index, author = values.get(1), values.get(3)
        now = monotonic()
        with self.send_lock:
            receipt = next(
                (
                    entry
                    for entry in reversed(self.voice_receipts)
                    if entry.index == index
                    and entry.author == author
                    and entry.channel == channel
                    and entry.expiry > now
                ),
                None,
            )
        if receipt is None or not self.voice_reference_allowed(receipt):
            return
        self.reply(
            RECEIVE_CHAT_VOICE,
            command_type(RECEIVE_CHAT_VOICE)(f1=index, f2=receipt.file_id),
            expected_player=self.scene_player,
            voice_receipt=receipt,
        )

    def voice_reference_allowed(self, receipt):
        """Check that a recording's original listener still has access.

        Args:
            receipt: Recording permission issued to this connection at delivery.

        Returns:
            Whether the original membership and author remain eligible.
        """
        if receipt.expiry <= monotonic():
            return False
        with self.server.world.transaction() as database:
            if local_friends.blocks_private_chat(database, self.role_id, receipt.author):
                return False
            if receipt.channel == WORLD_CHAT_CHANNEL:
                return True
            membership = local_party.party_for if receipt.channel == TEAM_CHAT_CHANNEL else local_guild.membership
            member = membership(database, self.role_id)
            return member is not None and member["membership_id"] == receipt.membership_id

    def prepare_item_link_chat(self, chat, channel, *, sequence=None):
        """Prepare one owned item link for Nearby, Guild or World chat.

        Args:
            chat: Validated text, frame style, item ID and bag GUID.
            channel: Nearby, Guild or World chat channel.
            sequence: Connection sequence for paid World links.

        Returns:
            The prepared link, or None when the role or item is invalid.
        """
        if (
            not self.scene_acknowledged
            or self.role_selection_pending
            or self.server.active_handler(self.account, self.role_id) is not self
        ):
            return None
        content, style, item_id, item_guid = chat
        now = monotonic() if channel == WORLD_CHAT_CHANNEL else None
        if now is not None and now < self.account.public_chat_deadlines.get(channel, 0):
            return None
        with self.server.world.transaction() as database:
            owned = owned_bag_stack(database, self.role_id, item_guid)
        if owned is None or owned[1].item_id != item_id:
            return None
        role = self.server.role(self.account.id, self.role_id)
        if role is None:
            return None
        if self.server.chat_frame:
            with self.server.world.transaction() as database:
                style, _ = global_chat_frames.load_chat_frame(database, self.role_id, int(self.server.world.clock()))
        if channel == WORLD_CHAT_CHANNEL:
            if not self.accept_chat_charge(role, channel, sequence):
                return None
            self.account.public_chat_deadlines[channel] = now + self.server.world_chat_cooldown
            self.world_chat_author = (role["id"], role["level"])
        return PreparedItemLinkChat(content, chat_actor(role), item_id, item_guid, role["id"], self, style, channel)

    def prepare_loudspeaker_chat(self, chat, sequence):
        """Spend one configured Horn and prepare its authored public message.

        Args:
            chat: Validated plain text and frame style from channel 6.
            sequence: Client frame sequence used to reject a replay.

        Returns:
            Bag changes and a public message for deferred delivery, or None when
            the role, request, item, cooldown or write is ineligible.
        """
        if (
            sequence is None
            or self.loudspeaker_sequence is not None
            and not 0 < (sequence - self.loudspeaker_sequence) % (2**32) < 2**31
        ):
            return None
        self.loudspeaker_sequence = sequence
        if (
            not self.scene_acknowledged
            or self.role_selection_pending
            or self.server.active_handler(self.account, self.role_id) is not self
        ):
            return None
        content, style = chat
        if style not in (1, 2, 3):
            return None
        now = monotonic()
        cooldown = self.server.world_chat_cooldown
        if cooldown is None or now < self.account.public_chat_deadlines.get(LOUDSPEAKER_CHANNEL, 0):
            return None
        try:
            with self.server.world.transaction(write=True) as database:
                role = owned_role(database, self.account.id, self.role_id)
                if role is None:
                    return None
                slots = spend_material(database, self.role_id, self.server.loudspeaker_item_id, 1)
                if slots is None:
                    return None
                blocked = local_friends.blocked_chat_recipient_ids(database, self.role_id)
        except storage_errors.Error as error:
            record("game_loudspeaker_failed", role_id=self.role_id, reason=type(error).__name__)
            return None
        self.account.public_chat_deadlines[LOUDSPEAKER_CHANNEL] = now + cooldown
        payload = chat_delivery(content, LOUDSPEAKER_CHANNEL, role, style=style)
        return PreparedLoudspeakerChat(payload, slots, frozenset(blocked))

    def change_chat_frame(self, payload, *, decoded=None):
        """Apply a valid frame selection for the active role and acknowledge it.

        Args:
            payload: Encoded frame selection request.
            decoded: Optional request model from the dispatcher.
        """
        if (style := global_chat_frames.request_chat_frame_style(payload, decoded=decoded)) is None:
            return
        try:
            with self.server.world.transaction(write=True) as database:
                saved = global_chat_frames.select_chat_frame(
                    database, self.role_id, style, int(self.server.world.clock())
                )
        except storage_errors.Error:
            return
        if saved:
            record("game_chat_frame_selected", role_id=self.role_id, style=style)
            self.reply(global_chat_frames.SYNC_CHAT_FRAME, global_chat_frames.server_chat_frame_info(style))

    def owns_scene_player(self, player):
        return (
            player is not None
            and self.scene_acknowledged
            and self.scene_player is player
            and self.account.game_socket is self.request
            and self.server.session_valid(self.account, self.token)
        )

    def publish_authored_guild_list(self):
        """Send the public directory for the member's authored alliance screen.

        Use only guilds with a Global chief. The authored guild view uses level
        one. The client matches the remaining parallel arrays by row index.
        """
        with self.server.world.transaction() as database:
            membership = local_guild.membership(database, self.role_id)
            if membership is None:
                return
            guilds = guild_store.directory(database)
        body = b"".join(
            command_type(GUILD_LIST)(
                f2=[guild_id], f3=[guild_name], f4=[chief_name], f5=[chief_id], f6=[profession], f7=[1], f8=[members]
            ).SerializeToString()
            for guild_id, guild_name, chief_name, chief_id, profession, members in guilds
        )
        self.write_reply(GUILD_LIST, body, expected_player=self.scene_player, guild_id=membership["id"])

    def publish_pending_alliances(self, role_id):
        """Send the current pending alliance lists to their eligible guild leader.

        Read the list while holding the send lock so concurrent updates for
        this session cannot publish an older snapshot after a newer one.

        Args:
            role_id: Exact confirmed role for this update.
        """
        with self.send_lock:
            if (
                self.role_id != role_id
                or not self.scene_acknowledged
                or self.role_selection_pending
                or self.account.game_socket is not self.request
                or not self.server.session_valid(self.account, self.token)
            ):
                return
            with self.server.world.transaction() as database:
                guild = local_guild.membership(database, role_id)
                if guild is None or guild["leader_id"] != role_id:
                    return
                guild_id = guild["id"]
                rows = guild_store.pending_alliances(database, guild_id)
            body = command_type(GUILD_ALLIANCE_APPLY_LIST)()
            for first, second, proposer in rows:
                proposals = body.f1 if proposer == guild_id else body.f2
                proposals.add(f1=second if first == guild_id else first, f2=AUTHORED_GUILD_PROPOSAL_DAYS)
            self.write_reply(GUILD_ALLIANCE_APPLY_LIST, body, expected_player=self.scene_player, guild_id=guild_id)

    def publish_current_guild(self, *, include_alliance=False):
        """Read and publish the current role's accepted guild, if any.

        Args:
            include_alliance: Include the unique active pact in a requested snapshot.
        """
        with self.server.world.transaction() as database:
            guild = local_guild.membership(database, self.role_id)
            guild_id = guild["id"] if guild is not None else None
            alliance = local_guild.single_active_alliance(database, guild_id) if include_alliance and guild else None
        fields = command_type(GUILD_INFO)(f44=alliance[0], f46=alliance[1]).SerializeToString() if alliance else b""
        self.publish_guild_chat_membership(guild_id, alliance_fields=fields)

    def publish_guild_chat_membership(self, guild_id, *, alliance_fields=b""):
        """Publish the confirmed guild and any authored training or alliance fields.

        A fresh session without membership uses the client's default state.
        Once a GUID has been queued, clear it explicitly to cover role changes.

        Args:
            guild_id: Confirmed local guild ID, or None without membership.
            alliance_fields: Optional encoded ally ID and name from the current snapshot.
        """
        if guild_id is None and not self.guild_chat_membership_announced:
            return
        self.guild_chat_membership_announced = True
        info = command_type(GUILD_INFO)(f1=NO_GUILD if guild_id is None else guild_id)
        expected_guild = guild_id if alliance_fields else None
        if self.server.league_ranking_ui and guild_id is not None:
            with self.server.world.transaction() as database:
                guild = local_guild.membership(database, self.role_id)
                if guild is None or guild["id"] != guild_id:
                    return
                info.f2 = guild["name"]
                info.f3 = guild["leader_id"]
                expected_guild = guild_id
        body = info.SerializeToString() + alliance_fields
        profile = self.server.guild_training
        if profile is not None and (cap := profile.guild_limits.get(guild_id)) is not None:
            with self.server.world.transaction() as database:
                rank = global_guild_training.personal_rank(database, self.role_id, profile.attribute_index)
                opened = global_guild_training.guild_addition_is_open(database, guild_id)
            hall_level = profile.guild_hall_levels.get(guild_id, cap)
            body += global_guild_training.guild_info_fields(profile.attribute_index, hall_level, rank, opened=opened)
            expected_guild = guild_id
        with self.send_lock:
            self.write_reply(GUILD_INFO, body, expected_player=self.scene_player, guild_id=expected_guild)

    def send_personal_chat(self, payload, *, decoded=None):
        """Validate a direct chat request and route it to the named recipient.

        Args:
            payload: Unmasked Protobuf payload.
            decoded: Protobuf model already parsed by the dispatcher, when present.
        """
        if (request := personal_chat_request(payload, decoded=decoded)) is not None:
            recipient, content, _ = request
            self.deliver_addressed_chat(recipient, content, message=RECEIVE_PERSONAL_CHAT)

    def deliver_addressed_chat(self, recipient, content, *, message):
        sender = self.scene_player
        if not self.owns_scene_player(sender):
            return
        if not content.isprintable() or not content.strip() or len(content.encode("utf-8")) > MAX_WORLD_CHAT_BYTES:
            return

        with self.server.connections_lock:
            for peer in self.server.connections:
                player = peer.scene_player
                if (
                    peer is not self
                    and player is not None
                    and player.role["id"] == recipient
                    and peer.owns_scene_player(player)
                ):
                    break
            else:
                return
        if message == RECEIVE_PERSONAL_CHAT:
            body = personal_chat_delivery(sender.role, player.role, content)
        else:
            author = self.server.role(self.account.id, sender.role["id"])
            target = self.server.role(peer.account.id, player.role["id"])
            if author is None or target is None:
                return
            body = tell_chat_delivery(author, target, content)
        peer.write_reply(message, body, expected_player=player, echo=(self, sender))

    def available_world_author(self, role_id):
        """Return the published World author while this session owns the role.

        Require a confirmed scene and no role selection in progress.

        Args:
            role_id: Requested author role GUID.

        Returns:
            The published GUID and level, or None if the author is unavailable.
        """
        author = self.world_chat_author
        if (
            author is not None
            and author[0] == role_id
            and self.role_id == role_id
            and not self.role_selection_pending
            and self.scene_acknowledged
            and self.account.game_socket is self.request
            and self.server.session_valid(self.account, self.token)
        ):
            return author
        return None

    def change_friend_application(self, payload, *, decoded=None):
        """Invite a friend or respond to an incoming application.

        Commit the relationship change before notifying the affected characters.

        Args:
            payload: Encoded request containing the other role and add mode.
            decoded: Optional request model from the dispatcher.
        """
        values = catalog.single_values(ADD_FRIEND, payload, decoded=decoded)
        if not values:
            return
        target, mode = values.get(1, 0), values.get(2)
        if not 0 < target < 2**63 or mode not in (0, 1, 2) or values.get(4) or values.get(5, 1) != 1:
            return
        try:
            with self.server.world.transaction(write=True) as database:
                author = owned_role(database, self.account.id, self.role_id)
                recipient_id = role_store.account_for_role(database, target)
                if author is None or recipient_id is None:
                    return
                if mode == 2:
                    local_friends.decline(database, author["id"], target)
                elif mode == 0:
                    peer = self.server.active_friend_handler(recipient_id, target)
                    if peer is None:
                        return
                    local_friends.apply(database, author["id"], self.account.id, {"action": "invite", "target": target})
                else:
                    inviter = owned_role(database, recipient_id, target)
                    if inviter is None:
                        return
                    local_friends.apply(database, author["id"], self.account.id, {"action": "accept", "target": target})
        except RuleError:
            return
        except storage_errors.Error as error:
            record("game_friend_application_failed", role_id=self.role_id, target_id=target, error=type(error).__name__)
            return

        if mode == 2:
            self.send_friend_updates(
                author["id"], (FRIEND_APPLICATION_REMOVED, command_type(FRIEND_APPLICATION_REMOVED)(f1=target))
            )
        elif mode == 0:
            peer.send_friend_updates(
                target, (FRIEND_APPLICATION, command_type(FRIEND_APPLICATION)(f1=friend_info(author)))
            )
        else:
            peer = self.server.active_friend_handler(recipient_id, target)
            self.send_friend_updates(
                author["id"],
                (FRIEND_APPLICATION_REMOVED, command_type(FRIEND_APPLICATION_REMOVED)(f1=target)),
                accepted_friend=(1, inviter),
            )
            if peer is not None:
                peer.send_friend_updates(target, accepted_friend=(3, author), covered_by_entry=True)

    def send_friend_updates(self, role_id, *updates, accepted_friend=None, covered_by_entry=False):
        """Queue committed friendship updates for the active role.

        Bind the updates to the ready scene player and resolve accepted
        friends' presence in the same queue order as presence changes.

        Args:
            role_id: The intended recipient's character ID.
            *updates: Ordered pairs of native message ID and encoded payload.
            accepted_friend: Optional pair of acceptance type and friend role.
            covered_by_entry: Whether the entry refresh can deliver the committed update.
        """
        with self.send_lock:
            if covered_by_entry and self.entry_friend_list is not None:
                return
            if not self.role_selection_pending and self.server.active_handler(self.account, role_id) is self:
                with suppress(OSError):
                    for message, body in updates:
                        self.write_reply(message, body, expected_player=self.scene_player)
                    if accepted_friend is not None:
                        mode, friend = accepted_friend
                        if not self.friendship_confirmed(role_id, friend["id"]):
                            return
                        online = self.server.friend_presence_handler(friend["id"]) is not None
                        body = command_type(FRIEND_ADDED)(f1=mode, f2=friend_info(friend, online=online))
                        self.write_reply(FRIEND_ADDED, body, expected_player=self.scene_player)

    def remove_friend(self, payload, *, decoded=None):
        """Remove the confirmed friendship and notify both roles after commit.

        The native confirmation applies to an existing friend. Pending requests
        remain available through the existing relationship actions.

        Args:
            payload: Protobuf body containing the friend's character ID.
            decoded: Optional request model from the dispatcher.
        """
        try:
            args = catalog.unsigned_arguments(REMOVE_FRIEND, payload, 1, decoded=decoded)
            if not args:
                return
            target = args[0]
            with self.server.world.transaction(write=True) as database:
                role = owned_role(database, self.account.id, self.role_id)
                if role is None:
                    return
                local_friends.apply(
                    database,
                    self.role_id,
                    self.account.id,
                    {"action": "remove", "target": target},
                    confirmed_removal_only=True,
                )
        except (IndexError, ValueError, RuleError):
            return
        except storage_errors.Error as error:
            record("game_friend_removal_failed", role_id=self.role_id, reason=type(error).__name__)
            return
        self.send_friend_removal(role["id"], target)
        if (peer := self.server.friend_presence_handler(target)) is not None:
            peer.send_friend_removal(target, role["id"])

    def change_chat_block(self, message, payload, *, decoded=None):
        """Apply one native block or unblock and acknowledge the acting role after commit.

        Args:
            message: Native add or delete blacklist packet ID.
            payload: Encoded request containing the other role's ID.
            decoded: Optional request model from the dispatcher.
        """
        adding = message == ADD_BLACKLIST
        values = catalog.single_values(message, payload, decoded=decoded)
        if not values:
            return
        try:
            target = values.get(1)
            with self.server.world.transaction(write=True) as database:
                action = "block" if adding else "unblock"
                local_friends.apply(database, self.role_id, self.account.id, {"action": action, "target": target})
                other = blocked_friend_roles(database, self.role_id, target).fetchone()
                if adding != (other is not None):
                    raise storage_errors.IntegrityError("Could not save blacklist change")
                response = (
                    (BLACKLIST_ADDED, command_type(BLACKLIST_ADDED)(f1=friend_info(other)))
                    if adding
                    else (BLACKLIST_REMOVED, command_type(BLACKLIST_REMOVED)(f1=target))
                )
        except (IndexError, ValueError, RuleError):
            return
        except storage_errors.Error as error:
            record("game_blacklist_change_failed", role_id=self.role_id, reason=type(error).__name__)
            return
        if adding:
            self.server.world.discard_blocked_voice(self.account, self.role_id, target)
        self.reply(*response)

    def send_friend_removal(self, observer_id, friend_id):
        """Remove one friend from the current observer's live role list.

        Scope the notification to the role across scene changes. Use the send
        lock to keep it ordered with later acceptance and presence updates.

        Args:
            observer_id: The intended recipient's character ID.
            friend_id: ID of the character removed from the list.
        """
        with self.send_lock:
            if (
                self.server.friend_presence_handler(observer_id) is self
                and self.friendship_confirmed(observer_id, friend_id) is False
            ):
                with suppress(OSError):
                    self.write_reply(
                        FRIEND_REMOVED, command_type(FRIEND_REMOVED)(f1=friend_id), expected_present_role=observer_id
                    )

    def send_chat_player_info(self, payload, *, decoded=None):
        """Report an online World chat author's current party in their menu data.

        Args:
            payload: Protobuf request containing the author's role GUID.
            decoded: Optional request model from the dispatcher.
        """
        if not self.scene_acknowledged:
            return
        values = catalog.single_values(REQUEST_CHAT_PLAYER_INFO, payload, decoded=decoded)
        if not values or values.keys() != {1}:
            return
        target = values[1]
        if target == self.role_id:
            return

        with self.server.connections_lock:
            connections = tuple(self.server.connections)
        for peer in connections:
            if peer.available_world_author(target) is None:
                continue
            team_id = global_party.NO_TEAM
            if self.server.scene_players:
                with self.server.world.transaction() as database:
                    membership = local_party.party_for(database, target)
                if membership is not None:
                    team_id = membership["id"]
            with self.server.connections_lock:
                author = peer.available_world_author(target) if peer in self.server.connections else None
            if author is None:
                continue
            self.reply(
                CHAT_PLAYER_INFO,
                command_type(CHAT_PLAYER_INFO)(
                    f1=target, f2=team_id, f3=-1, f4=author[1], f13=2**64 - 1, f16=True, f17=True, f18=1
                ),
            )
            return

    def create_role(self, payload):
        """Create and enter a new role with an empty friend list.

        Args:
            payload: Encoded character name and appearance request.
        """
        try:
            name, fields, appearance = role_request(payload)
            role = self.server.create_role(self.account.id, name, fields, appearance)
        except storage_errors.OperationalError as error:
            if write_contention(error, include_locked=False):
                record("game_role_creation_storage_busy", reason=type(error).__name__)
            raise
        except storage_errors.IntegrityError:
            self.reply(CREATE_ROLE_RESULT, CreateRoleResult(create_result=2).SerializeToString())
            return
        except ValueError:
            self.reply(CREATE_ROLE_RESULT, CreateRoleResult(create_result=1).SerializeToString())
            return
        adjusted_fields = fields | {tag: value for tag, value in zip((4, 5, 6), visual_ids(role)) if tag in fields}
        result = created_role(role, adjusted_fields, appearance)
        with self.send_lock:
            self.role_selection_pending = True
        self.set_friend_presence(None)
        self.set_scene_player(None)
        self.reply(CREATE_ROLE_RESULT, result)
        record("game_role_created", role_id=role["id"], profession=role["profession"])
        try:
            self.enter_scene(role, starting_missions=self.server.starting_missions(role["profession"]))
        except storage_errors.OperationalError as error:
            if write_contention(error, include_locked=False):
                record("game_role_initial_scene_storage_busy", role_id=role["id"], reason=type(error).__name__)
            raise
        if self.scene.intro_cutscene is not None:
            _, message = COPY_SCENE_EVENTS["cutscene"]
            self.reply(message, command_type(message)(f1=self.scene.intro_cutscene).SerializeToString())
        self.entry_friend_list = b""
        self.reply(FULL_FRIEND_LIST, self.entry_friend_list)
        self.reply(FULL_BLACKLIST, b"")

    def select_role(self, role_id):
        """Enter an owned role and synchronize its confirmed friends.

        Args:
            role_id: ID of the character requested by the client.
        """
        if type(role_id) is not int or not 0 < role_id < 2**31:
            self.reply(SELECT_ROLE_RESULT, command_type(SELECT_ROLE_RESULT)(f1=1))
            return
        role = self.server.role(self.account.id, role_id)
        if role is None:
            self.reply(SELECT_ROLE_RESULT, command_type(SELECT_ROLE_RESULT)(f1=1))
            return
        saved_class = role["scene_class"]
        if self.server.has_group_visits and saved_class is not None:
            try:
                role = self.server.restore_group_visit(self.account.id, role)
            except storage_errors.Error as error:
                record("game_visit_restore_rejected", role_id=role_id, reason=type(error).__name__)
                role = None
            if role is None:
                self.reply(SELECT_ROLE_RESULT, command_type(SELECT_ROLE_RESULT)(f1=1))
                return
            saved_class = role["scene_class"]
        home = self.server.home_scene
        arrival_return = None
        if (
            saved_class is not None
            and saved_class not in self.server.scenes
            and (home is None or home.class_id != saved_class)
        ):
            with self.server.world.transaction() as database:
                arrival_return = self.server.removed_arrival_return(database, role)
            if arrival_return is None:
                record("game_saved_scene_unavailable", role_id=role_id, scene_class=saved_class)
                self.reply(SELECT_ROLE_RESULT, command_type(SELECT_ROLE_RESULT)(f1=1))
                return
        if self.role_id is not None and self.role_id != role_id:
            self.server.clear_world_chat_links_for_handler(self)
        if self.server.shop is not None and self.server.shop.buyback:
            with self.server.world.transaction(write=True) as database:
                clear_buyback(database, role_id)
        with self.send_lock:
            self.role_selection_pending = True
        if self.friend_presence_role != role_id:
            self.set_friend_presence(None)
        self.set_scene_player(None)
        self.reply(SELECT_ROLE_RESULT, command_type(SELECT_ROLE_RESULT)(f1=0, f2=role_id))
        record("game_role_selected", role_id=role_id)
        if arrival_return is None:
            self.enter_scene(role)
        else:
            self.enter_scene(role, arrival_return=arrival_return)
        origin = self.server.start_scenes.get(role["profession"], self.server.scene)
        self.restore_birth_intro_flag = self.scene is origin and origin.intro_cutscene is not None
        self.entry_friend_list = self.full_friend_list(role_id)
        self.reply(FULL_FRIEND_LIST, self.entry_friend_list)
        with self.server.world.transaction() as database:
            blocked = command_type(FULL_BLACKLIST)(
                f1=[friend_info(role) for role in blocked_friend_roles(database, role_id)]
            )
        self.reply(FULL_BLACKLIST, blocked)

    def full_friend_list(self, role_id):
        """Encode the selected role's complete confirmed friend list.

        Args:
            role_id: ID of the character entering the assigned scene.

        Returns:
            The full friend-list payload, including an empty snapshot if needed.
        """
        with self.server.world.transaction() as database:
            friends = confirmed_friend_roles(database, role_id)
        payload = command_type(FULL_FRIEND_LIST)()
        for friend in friends:
            peer = self.server.friend_presence_handler(friend["id"])
            payload.f1.add(**friend_info(friend, online=peer is not None))
        return payload.SerializeToString()

    def refresh_entry_friend_list(self):
        """Publish friendship changes committed while the selected role entered.

        Read after registering this role's presence, so a change after the
        snapshot can still reach it. The send lock orders both updates.
        """
        with self.send_lock:
            if self.entry_friend_list is not None:
                latest = self.full_friend_list(self.role_id)
                if latest != self.entry_friend_list:
                    self.write_reply(FULL_FRIEND_LIST, latest)
                self.entry_friend_list = None

    def set_friend_presence(self, role_id):
        """Notify confirmed friends when this session enters or leaves a role.

        Keep presence across scene changes. Publish after committing the role
        change and release the sender lock before notifying other sessions.

        Args:
            role_id: Role that has entered the game, or None when leaving it.
        """
        with self.send_lock:
            previous = self.friend_presence_role
            if previous == role_id:
                return
            self.friend_presence_role = role_id
        for changed in (previous, role_id):
            if changed is None:
                continue
            try:
                role = self.server.role(self.account.id, changed)
                if role is None:
                    continue
                with self.server.world.transaction() as database:
                    friends = confirmed_friend_roles(database, changed)
                for friend in friends:
                    observer = self.server.friend_presence_handler(friend["id"])
                    if observer is not None:
                        observer.send_presence_update(friend["id"], role)
            except storage_errors.Error as error:
                record("game_friend_presence_failed", role_id=changed, error=type(error).__name__)

    def send_presence_update(self, observer_id, friend):
        """Refresh one relationship while its observer still owns the session.

        Resolve the latest presence under the observer's send lock so that a
        delayed notification cannot restore an older online state.

        Args:
            observer_id: The intended recipient's character ID.
            friend: Saved role attributes to include in the updated entry.
        """
        with self.send_lock:
            if self.server.friend_presence_handler(observer_id) is not self:
                return
            if self.friendship_confirmed(observer_id, friend["id"]):
                online = self.server.friend_presence_handler(friend["id"]) is not None
                body = command_type(FRIEND_LIST_UPDATE)(f1=0, f2=[friend_info(friend, online=online)])
                with suppress(OSError):
                    self.write_reply(FRIEND_LIST_UPDATE, body, expected_present_role=observer_id)

    def friendship_confirmed(self, role_id, friend_id):
        """Read whether the current relationship is an accepted friendship.

        Read under the recipient's send lock so stale notifications can be
        discarded without racing a newer notification in the same queue.

        Args:
            role_id: ID of one role in the pair.
            friend_id: ID of the other role.

        Returns:
            Whether the friendship is accepted, or None if the read failed.
        """
        first, second = sorted((role_id, friend_id))
        try:
            with self.server.world.transaction() as database:
                return friend_store.confirmed(database, first, second)
        except storage_errors.Error as error:
            record("game_friend_notification_failed", role_id=role_id, friend_id=friend_id, reason=type(error).__name__)
            return None

    def return_to_role_list(self):
        """Return to the list and update the departing role's party presence.

        Discard any pending cast and detach the role before refreshing the
        party roster. Keep the game connection.
        """
        self.clear_pending_cast()
        role_id = self.role_id
        had_scene_player = self.scene_player is not None
        with self.send_lock:
            self.scene_acknowledged = False
            self.entry_bag_updates = None
            self.restore_birth_intro_flag = False
            self.home_decoration_guid = None
            self.star_shift_draft = None
            self.entry_friend_list = None
            self.entry_mail_guids.clear()
            self.role_id = None
            self.voice_receipts.clear()
            self.world_chat_author = None
            self.selected_mount_skin = None
            self.costume_visual = None
            self.costume_color = None
            self.show_costume_visuals = False
            self.next_mount_skin_deadline = None
            self.next_practice_counter_buff_deadline = None
            self.copy_mount = None
            self.visible_practice_pet = None
            with self.scene_update_condition:
                self.visible_scene_players.clear()
                self.scene_moves.clear()
        self.set_scene_player(None)
        self.set_friend_presence(None)
        self.reply(QUIT_GAME_RESULT, command_type(QUIT_GAME_RESULT)(f1=QUIT_TO_ROLE_LIST))
        if had_scene_player:
            self.server.refresh_team(role_id)
        record("game_role_returned_to_list", role_id=role_id)

    def enter_home(self, payload, *, decoded=None):
        """Transfer the active role to its own or an authorized authored home.

        Args:
            payload: Protobuf body of an authorized session's entry request.
            decoded: Optional request model from the dispatcher.
        """
        guid = requested_home(payload, decoded=decoded)
        if guid is None:
            return
        with self.server.world.transaction() as database:
            owner = personal_home_owner(database, guid)
            if owner is None or not can_visit_home(database, owner, self.role_id, int(self.server.world.clock())):
                return
        role = self.server.role(self.account.id, self.role_id)
        if role is not None:
            self.enter_scene(role, destination=replace(self.server.home_scene, instance=owner))

    def change_home_decoration(self, payload, *, decoded=None):
        """Open or close Decoration for the selected owner's active session.

        Args:
            payload: Encoded native request to open or leave Decoration.
            decoded: Optional request model from the dispatcher.
        """
        request = requested_decoration_home(payload, self.role_id, decoded=decoded)
        if request is None:
            return
        guid, begin = request
        try:
            with self.server.world.transaction() as database:
                if personal_home(database, self.role_id) != guid:
                    return
                layout = local_campaign.load(database, self.role_id, int(self.server.world.clock()))
                layout.require_plot_access(self.role_id, self.role_id)
        except RuleError:
            return
        except storage_errors.Error:
            record("game_home_layout_unavailable", role_id=self.role_id)
            return
        self.home_decoration_guid = guid if begin else None
        if begin:
            self.reply(DECORATION_OPENED, command_type(DECORATION_OPENED)(f1=guid, f2=1, f3=1))

    def sync_home_layout(self, edit=None, *, craft=None, decoded=None):
        """Publish a scene-home snapshot or its committed object update.

        A full snapshot includes configured functions and supplied furniture.
        A placement publishes its identity and a craft publishes the debited resources.

        Args:
            edit: Optional editor operation from the confirmed master.
            craft: Optional Workshop request from the confirmed master.
            decoded: Optional request model from the dispatcher.
        """
        owner = self.scene.instance
        profile = self.server.home_scene
        changed = edit is not None or craft is not None
        try:
            with self.server.world.transaction(write=changed) as database:
                guid = personal_home(database, owner)
                if guid is None:
                    return
                layout = local_campaign.load(database, owner, int(self.server.world.clock()))
                layout.require_plot_access(owner, self.role_id)
                if craft is not None and not apply_home_workshop(
                    craft, guid, layout, profile.home_stats, decoded=decoded
                ):
                    return
                owned = home_furniture_counts(layout, profile.home_furniture_id, profile.home_workshop)
                grid_origin = profile.home_layout_origin
                placed = (
                    edit is not None
                    and owned
                    and self.home_decoration_guid == guid
                    and place_home_furniture(edit, guid, owner, layout, grid_origin, owned, decoded=decoded)
                )
                if edit is None or placed:
                    owner_name = character_name(database, owner)
                    stats = (
                        workshop_home_stats(layout, profile.home_stats) if profile.home_workshop else profile.home_stats
                    )
                    message = SYNC_HOME_DATA
                    payload = home_layout_message(
                        guid,
                        owner,
                        layout,
                        grid_origin,
                        profile.home_function_upgrade,
                        stats,
                        master_name=owner_name,
                    )
                else:
                    message = SCENE_BUILDING_UPDATE
                    payload = move_home_building(edit, guid, owner, layout, grid_origin, decoded=decoded)
                    if payload is None:
                        return
                if changed:
                    local_campaign.save(database, owner, layout)
                ownership = (
                    home_furniture_ownership(owned) if message == SYNC_HOME_DATA and owner == self.role_id else b""
                )
        except RuleError:
            return
        except storage_errors.Error:
            record("game_home_layout_unavailable", role_id=self.role_id)
            return
        self.reply(message, payload + ownership)
        if changed:
            self.server.broadcast_home_update(self, owner, message, payload)

    def upgrade_home_function(self, payload, *, decoded=None):
        """Commit the selected function upgrade and its configured material cost.

        A stale function GUID cannot spend materials again. Publish the
        replacement function before the receipt so the client can resolve it.

        Args:
            payload: Encoded request from the active owner in their home scene.
            decoded: Optional request model from the dispatcher.
        """
        request = requested_home_function(payload, decoded=decoded)
        upgrade = self.server.home_scene.home_function_upgrade
        if request is None or request[1] != upgrade.old_guid:
            return
        home_guid, old_guid = request
        owner = self.role_id
        try:
            with self.server.world.transaction(write=True) as database:
                if personal_home(database, owner) != home_guid:
                    return
                owner_name = character_name(database, owner)
                layout = local_campaign.load(database, owner, int(self.server.world.clock()))
                layout.require_plot_access(owner, owner)
                completed = layout.data.setdefault("home_function_upgrades", [])
                if old_guid in completed:
                    return
                slots = spend_material(database, owner, upgrade.material_id, upgrade.quantity)
                if slots is None:
                    return
                completed.append(old_guid)
                local_campaign.save(database, owner, layout)
                profile = self.server.home_scene
                stats = workshop_home_stats(layout, profile.home_stats) if profile.home_workshop else profile.home_stats
                snapshot = home_layout_message(
                    home_guid,
                    owner,
                    layout,
                    profile.home_layout_origin,
                    upgrade,
                    stats,
                    master_name=owner_name,
                )
                owned = home_furniture_counts(layout, profile.home_furniture_id, profile.home_workshop)
                ownership = home_furniture_ownership(owned)
        except RuleError:
            return
        except storage_errors.Error:
            record("game_home_upgrade_unavailable", role_id=owner)
            return
        try:
            self.reply(SYNC_HOME_DATA, snapshot + ownership)
            self.reply(
                HOME_FUNCTION_UPGRADED,
                command_type(HOME_FUNCTION_UPGRADED)(f1=0, f2=home_guid, f3=old_guid, f4=upgrade.new_guid),
            )
            self.publish_bag_slots(slots)
        finally:
            self.server.broadcast_home_update(self, owner, SYNC_HOME_DATA, snapshot)

    def publish_floor_doors(self, floor):
        """Create both exit actors before referencing their IDs in the choice panel."""
        for door in floor.doors:
            actor = SceneNpc(door.object_id, door.data_id, door.position, 1, 1)
            self.reply(CREATE_NPC, npc_message(actor))
        self.reply(global_solo_floor.DOORS, floor.choices(self.server.scenes))

    def floor_cleared(self, database, role):
        """Read only this character's saved completion in the current instance."""
        scene = self.scene
        return (
            role is not None
            and role["hp"] > 0
            and role["scene_class"] == scene.class_id
            and role["scene_instance"] == scene.instance
            and load_target_health(database, self.role_id, scene).get(scene.solo_floor.boss_id) == 0
        )

    def active_solo_floor(self):
        """Resolve the same unambiguous timed destination for the event card and entry."""
        now = self.server.world.clock()
        candidates = [
            scene
            for scene in self.server.scenes.values()
            if scene.solo_floor
            and scene.solo_floor.layer == 1
            and (scene.solo_floor.season_start or 0) <= now < (scene.copy_deadline or 0)
            and scene.exit_to == self.scene.class_id
            and 3551 <= scene.class_id <= 3557
        ]
        return candidates[0] if len(candidates) == 1 else None

    def active_abyssal_start(self):
        """Return the explicit active room or the city's only active candidate.

        Returns:
            The assigned room, or None if unavailable or ambiguous.
        """
        now = self.server.world.clock()
        if self.scene.abyssal_start_scene is not None:
            room = self.server.scenes[self.scene.abyssal_start_scene]
            return room if room.copy_deadline > now else None
        rooms = [
            room
            for room in self.server.scenes.values()
            if room.abyssal_start and room.exit_to == self.scene.class_id and room.copy_deadline > now
        ]
        return rooms[0] if len(rooms) == 1 else None

    def sync_abyssal_floor(self):
        """Publish the saved first-floor event after scene confirmation."""
        if self.scene.abyssal_event_id is not None:
            room = self.scene
        elif self.scene.class_id in self.server.abyssal_origins:
            room = self.active_abyssal_start()
        else:
            return
        with self.server.world.transaction() as database:
            event = room.abyssal_event_id if global_abyssal.explored(database, self.role_id, room) else None
        self.reply(global_abyssal.SYNC, global_abyssal.snapshot(event, active=room is self.scene and event is not None))

    def sync_heavenfall(self, role):
        """Restore the window's current floor and remaining attempts."""
        if self.server.heavenfall_tower is None or role["level"] < global_heavenfall.MIN_LEVEL:
            return
        self.send_heavenfall_attempts(self.server.world.clock())

    def send_heavenfall_attempts(self, now):
        """Refresh an unlocked Tower window and schedule the next world-day update.

        Args:
            now: World time in seconds shared by the snapshot and reset calculation.
        """
        with self.server.world.transaction() as database:
            snapshot = global_heavenfall.snapshot(database, self.role_id, now)
        self.reply(global_heavenfall.SYNC, snapshot)
        self.next_heavenfall_reset = global_world_time.next_world_reset(now)

    def enter_solo_floor(self, destination, min_level, request):
        """Enter a configured solo first floor from its city.

        A ticketed Abyssal entry saves the item change, event and arrival together.
        A new Heavenfall attempt resets only this role's private opponents in
        the entered room. A reconnect does not reserve another attempt.

        Args:
            destination: Unique active first room selected by the event, if any.
            min_level: Required character level for this event.
            request: Message that requested this floor.
        """
        if self.practice_aircraft is not None or self.airbus_ride is not None:
            return
        if destination is None:
            return
        activity_update = None
        slots = {}
        try:
            with self.server.world.transaction(write=True) as database:
                role = owned_role(database, self.account.id, self.role_id)
                if (
                    role is None
                    or role["scene_class"] != self.scene.class_id
                    or not role["hp"]
                    or role["level"] < min_level
                    or (destination.solo_floor and destination is not self.active_solo_floor())
                    or (destination.abyssal_start and destination is not self.active_abyssal_start())
                ):
                    return
                if destination.abyssal_ticket_item is not None:
                    slots = global_abyssal.admit(database, self.role_id, destination)
                    if slots is None:
                        return
                admitted_at = self.server.world.clock()
                if destination.heavenfall_start:
                    if not global_heavenfall.admit(database, self.role_id, admitted_at):
                        return
                    combat_store.reset_private_targets(database, self.role_id, destination)
                role = self.server.save_copy_position(database, self.account.id, role, destination)
                objectives = [
                    mission.mission_id
                    for mission in self.server.missions.values()
                    if mission.copy_scene is not None
                    and mission.copy_scene.scene_class == destination.class_id
                    and mission_stage(database, self.role_id, mission.mission_id) == ACCEPTED
                ]
                if activity := self.server.activeness:
                    activity_update = activity.award_solo_admission(
                        database, role, activity.day(admitted_at), destination.class_id
                    )
        except storage_errors.Error as error:
            record("game_floor_entry_rejected", role_id=self.role_id, reason=type(error).__name__)
            return
        ground = destination.ground
        record(
            "game_floor_admitted",
            role_id=self.role_id,
            request=request,
            source=self.scene.class_id,
            destination=destination.class_id,
            instance=destination.instance,
            position=destination.spawn,
            surfaces=ground.surfaces_at(destination.spawn[0], destination.spawn[2]) if ground is not None else None,
            scene_activation=destination.scene_activation,
            event_id=destination.abyssal_event_id,
            spent_key=bool(slots),
        )
        if slots:
            self.publish_bag_slots(slots)
        if activity_update is not None:
            self.reply(ACTIVENESS_UPDATE, activity_update)
        for mission_id in objectives:
            self.reply(MISSION_STATE, mission_target_state(mission_id, ACCEPTED))
        self.enter_scene(role, destination=destination)

    def choose_floor_door(self, payload, *, decoded=None):
        """Commit a personal route after checking the active instance and boss in one transaction."""
        door = self.scene.solo_floor.choose(payload, decoded=decoded)
        if door is None:
            return
        destination = self.server.scenes[door.scene_class]
        try:
            with self.server.world.transaction(write=True) as database:
                role = owned_role(database, self.account.id, self.role_id)
                if destination.copy_deadline is not None and self.server.world.clock() >= destination.copy_deadline:
                    return
                if not self.floor_cleared(database, role):
                    return
                role = self.server.save_copy_position(database, self.account.id, role, destination)
        except storage_errors.Error as error:
            record("game_floor_choice_rejected", role_id=self.role_id, reason=type(error).__name__)
            return
        self.enter_scene(role, destination=destination)

    def leave_scene(self):
        """Return the active role to the current scene's configured exit.

        Keep accepted copy missions waiting for reentry. Use the validated
        return position when the profile specifies one for the Leave action.
        """
        if self.scene.exit_to is None or self.copy_victory is not None:
            return
        role = self.server.role(self.account.id, self.role_id)
        if role is None:
            return
        destination = self.server.scenes[self.scene.exit_to]
        copy_missions = [
            mission.mission_id
            for mission in self.server.missions.values()
            if mission.copy_scene is not None
            and mission.copy_scene.scene_class == self.scene.class_id
            and mission.copy_source_scene_class == destination.class_id
        ]
        report_missions = self.server.arrival_report_quests.get(self.scene.class_id, ())
        waiting_missions = ()
        if copy_missions or report_missions:
            with self.server.world.transaction() as database:
                waiting_missions = tuple(
                    mission_id
                    for mission_id in copy_missions
                    if mission_stage(database, self.role_id, mission_id) == ACCEPTED
                ) + tuple(
                    mission.mission_id
                    for mission in report_missions
                    if mission_stage(database, self.role_id, mission.mission_id) in (ACCEPTED, COMPLETED)
                )
        copy_quest = self.server.copy_event_quests.get(self.scene.class_id)
        entry_position = self.server.copy_leave_positions.get(self.scene.class_id, self.scene.exit_position)
        if copy_quest is not None:
            entry_position = (
                copy_quest.npc.area.position if copy_quest.npc is not None else copy_quest.copy_scene.return_position
            )
        if self.server.has_group_visits and self.scene.class_id in self.server.visit_maps:
            try:
                with self.server.world.transaction() as database:
                    visit = visits.current(database, self.role_id)
            except storage_errors.Error as error:
                record("game_copy_leave_read_rejected", role_id=self.role_id, reason=type(error).__name__)
                return
            if visit is not None:
                destination = self.server.scenes.get(visit["origin"])
                entry_position = visits.return_point(visit, destination)
                if entry_position is None:
                    return
        self.enter_scene(
            role,
            destination=destination,
            waiting_missions=waiting_missions,
            entry_position=entry_position,
            explicit_leave=True,
        )

    def use_practice_maze(self, *, enter):
        """Apply a native entry or leave request on the configured practice route.

        Preserve the current scene until the position transaction completes.
        The authored route covers access and return without starting a phase.

        Args:
            enter: Whether to enter the maze from the configured world scene.
        """
        if (
            not self.scene_acknowledged
            or self.role_selection_pending
            or self.server.active_handler(self.account, self.role_id) is not self
        ):
            return
        try:
            if enter:
                if self.practice_aircraft is not None or self.airbus_ride is not None:
                    return
                role = self.server.role(self.account.id, self.role_id)
                if role is not None and role["level"] >= MAZE_MIN_LEVEL and role["hp"] != 0:
                    self.enter_scene(role, destination=self.server.scenes[MAZE_SCENE_CLASS])
            else:
                self.leave_scene()
        except storage_errors.Error as error:
            record("game_maze_scene_write_rejected", role_id=self.role_id, reason=type(error).__name__)

    def use_mission_portal(self, portal_id):
        """Move the active role within its scene after confirming mission eligibility.

        Persist the destination in the same transaction that checks the
        mission and any shared victory requirement. Publish the position
        and the next client movement serial without advancing the objective.

        Args:
            portal_id: Requested portal ID or None for invalid input.
        """
        scene, role_id = self.scene, self.role_id
        portal = next((route for route in scene.mission_portals if portal_id == route.portal_id), None)
        portal_quest = self.server.missions.get(portal.mission_id) if portal is not None else None
        if (
            portal is None
            or self.role_selection_pending
            or not portal.entrance.contains(self.position)
            or self.practice_aircraft is not None
            or self.airbus_ride is not None
            or self.copy_mount is not None
            or self.server.active_handler(self.account, role_id) is not self
        ):
            return
        try:
            with self.server.world.transaction(write=True) as database:
                role = owned_role(database, self.account.id, role_id)
                if (
                    role is None
                    or role["hp"] == 0
                    or (role["scene_class"], role["scene_instance"]) != (scene.class_id, scene.instance)
                    or not portal.entrance.contains((role["x"], role["y"], role["z"]))
                    or mission_stage(database, role_id, portal.mission_id)
                    not in (
                        (ACCEPTED, COMPLETED)
                        if portal_quest is not None and portal_quest.arrival_report
                        else (ACCEPTED,)
                    )
                ):
                    return
                if not self.server.permits_room_action(database, role, scene):
                    return
                if portal.uses_copy_progress:
                    roster = self.server.copy_rosters.get(scene.class_id)
                    if roster is not None and role_id not in roster:
                        return
                    if not portal.opens_at(self.server._group_copy_progress(database, scene)):
                        return
                if (
                    role_store.update_role_position(
                        database, self.account.id, role_id, portal.destination, scene, scene.ground_profile
                    )
                    != 1
                ):
                    return
        except storage_errors.Error as error:
            record("game_mission_portal_write_rejected", role_id=role_id, reason=type(error).__name__)
            return
        self.pickup_attempt = None
        self.position = portal.destination
        self.client_move_serial = self.client_move_serial % MAX_STAT + 1
        self.jump_attempt = None
        x, y, z = self.position
        with self.send_lock:
            self.write_reply(
                FORCE_POSITION,
                command_type(FORCE_POSITION)(f1=role_id, f2=x, f3=y, f4=z, f5=False, f6=-1),
                expected_player=self.scene_player,
            )
            self.write_reply(
                SYNC_CLIENT_MOVE_SERIAL,
                command_type(SYNC_CLIENT_MOVE_SERIAL)(f1=self.client_move_serial),
                expected_player=self.scene_player,
            )
        self.publish_scene_movement()
        record(
            "game_mission_portal_used",
            role_id=role_id,
            portal_id=portal.portal_id,
            mission_id=portal.mission_id,
            scene=scene.class_id,
            position=self.position,
        )

    def start_maze_phase(self):
        """Save the first maze checkpoint before publishing the layout."""
        if (
            self.server.maze_phase_checkpoint is None
            or self.scene.class_id != MAZE_SCENE_CLASS
            or not self.scene_acknowledged
            or self.role_selection_pending
            or self.server.active_handler(self.account, self.role_id) is not self
        ):
            return
        try:
            with self.server.world.transaction(write=True) as database:
                saved = floors.start_maze(database, self.role_id)
        except storage_errors.Error as error:
            record("game_maze_phase_write_rejected", role_id=self.role_id, reason=type(error).__name__)
            return
        if saved:
            self.publish_maze_phase(1)

    def sync_maze_phase(self):
        """Restore the saved maze layout on entry or reconnect."""
        if self.scene.maze_phase_checkpoint is None or self.scene.class_id != MAZE_SCENE_CLASS:
            return
        with self.server.world.transaction() as database:
            phase = floors.maze_phase(database, self.role_id)
        if phase is not None:
            self.publish_maze_phase(phase)

    def publish_maze_phase(self, phase):
        """Send the committed maze layout and its matching collision state.

        The notice selects a visible wall group. The client also needs the
        corresponding region operations to open and close physical gates.
        Every sync includes both groups for a resumed scene entry.

        Args:
            phase: Saved phase whose wall group is open.
        """
        notice = command_type(MAZE_PHASE_NOTICE)(f1=MAZE_SCENE_CLASS, f2=phase, f3=1)
        walls = command_type(MAZE_AIRWALL_SYNC)()
        for index, group in enumerate(MAZE_AIRWALL_GROUPS, start=1):
            walls.f1.extend(group)
            walls.f2.extend([int(index != phase)] * len(group))
        with self.send_lock:
            self.write_reply(MAZE_PHASE_NOTICE, notice)
            self.write_reply(MAZE_AIRWALL_SYNC, walls)

    def board_airbus(self, payload, *, decoded=None):
        """Start the configured ride at an eligible boarding point in this scene.

        Args:
            payload: Encoded boarding request from the current socket.
            decoded: Optional request model from the dispatcher.
        """
        if (line_id := boarding_line(payload, decoded=decoded)) is None:
            return
        points = self.server.airbus.get((self.scene.class_id, line_id), ())
        nearby = [point for point in points if point.area.contains(self.position)]
        if not nearby:
            return
        with self.server.world.transaction() as database:
            point = next((point for point in nearby if point.available(database, self.role_id)), None)
        if point is None:
            return
        departed_at_ms = int(self.server.world.clock() * 1000) if point.arrival is not None else 0
        self.airbus_ride = AirBusRide(line_id, point.arrival, departed_at_ms, point.transfer)
        self.reply(AIRBUS_DATA, airbus_message(self.role_id, line_id, self.position))
        record(
            "game_airbus_boarded",
            role_id=self.role_id,
            scene=self.scene.class_id,
            line_id=line_id,
            position=self.position,
        )

    def request_airbus_transfer(self, ride, payload, *, decoded=None):
        """Record the client request for the active route's next scene.

        Args:
            ride: Current socket's ride.
            payload: Encoded client destination selector.
            decoded: Optional request model from the dispatcher.
        """
        transfer = ride.transfer
        if (
            transfer is None
            or transfer.scene_class == self.scene.class_id
            or requested_seamless_scene(payload, decoded=decoded) != transfer.scene_class
        ):
            return
        ride.transfer_requested = True
        self.complete_airbus_transfer(ride)

    def complete_airbus_transfer(self, ride):
        """Commit a proved boundary and apply any ACK received before the assignment.

        The client can finish its local scene change before reporting the
        boundary. Preserve that ACK for the authorized destination on this
        socket. A failed position transaction leaves both proofs ready to retry.

        Args:
            ride: Route holding the authored boundary and any deferred ACK.
        """
        transfer = ride.transfer
        if (
            not ride.transfer_requested
            or not ride.transfer_reached
            or int(self.server.world.clock() * 1000) - ride.departed_at_ms < transfer.min_travel_ms
        ):
            return
        role = self.server.role(self.account.id, self.role_id)
        destination = self.server.scenes[transfer.scene_class]
        if (
            role is None
            or (role["scene_class"] or self.server.scene.class_id) != self.scene.class_id
            or role["scene_instance"] not in (None, self.scene.instance)
        ):
            return
        self.enter_scene(role, destination=destination, entry_position=transfer.destination.position, airbus_ride=ride)
        if self.scene is destination:
            ride.transfer_requested = False
            if (ack := ride.early_ack) is not None:
                ride.early_ack = None
                self.dispatch(ENTER_SCENE_OK, ack)

    def advance_airbus(self, ride, payload, *, decoded=None):
        """Track an opted-in ride and land at the authored point after completion.

        Reports at the authored boundary may precede or follow the request to
        change scenes. Terminal coordinates confirm proximity to the final stop.
        Save configured points so a failed write can be retried.

        Args:
            ride: Current scene's ride with an authored arrival rule.
            payload: Encoded progress or terminal request from the rider.
            decoded: Optional request model from the dispatcher.
        """
        progress = airbus_progress(payload, decoded=decoded)
        if progress is None:
            return
        line_id, next_index, position = progress
        transfer = ride.transfer
        if transfer is not None and self.scene.class_id != transfer.scene_class:
            if line_id == ride.line_id and ride.next_index <= next_index <= ride.arrival.last_index:
                if next_index < transfer.next_index:
                    ride.next_index = next_index
                elif next_index == transfer.next_index and (
                    transfer.source.contains(position)
                    or (ride.transfer_requested and transfer.destination.contains(position))
                ):
                    ride.next_index = next_index
                    ride.transfer_reached = True
                self.complete_airbus_transfer(ride)
            return
        arrival = ride.arrival
        if line_id == ride.line_id and ride.next_index <= next_index <= arrival.last_index:
            ride.next_index = next_index
        elif (
            line_id == next_index == -1
            and ride.next_index == arrival.last_index
            and int(self.server.world.clock() * 1000) - ride.departed_at_ms >= arrival.min_travel_ms
            and arrival.area.contains(position)
        ):
            endpoint = arrival.area.position
            try:
                self.server.save_position(
                    self.account.id, self.role_id, endpoint, scene=self.scene, ground_profile=self.scene.ground_profile
                )
            except storage_errors.Error as error:
                record("game_airbus_arrival_write_rejected", role_id=self.role_id, reason=type(error).__name__)
                return
            self.pickup_attempt = None
            self.position = endpoint
            self.airbus_ride = None
            self.reply(AIRBUS_DATA, airbus_message(self.role_id, -1, endpoint))
            self.send_position_correction()
            self.publish_scene_movement()
            record(
                "game_airbus_arrived",
                role_id=self.role_id,
                scene=self.scene.class_id,
                line_id=ride.line_id,
                position=endpoint,
            )

    def claim_tournament_pearl(self):
        """Grant the authored pearl once to a role within Conrad's scene and radius.

        Save the grant and receipt together before publishing the delivery
        and native lottery result.

        Raises:
            storage_errors.IntegrityError: The reward or its receipt could not be saved.
        """
        profile = self.server.tournament_lottery
        if self.scene.class_id != profile["scene_class"] or not any(
            npc.data_id == CONRAD_NPC and math.dist(self.position, npc.position) <= profile["radius"]
            for npc in self.scene.npcs
        ):
            return
        stone_id = profile["stone_id"]
        with self.server.world.transaction(write=True) as database:
            role = owned_role(database, self.account.id, self.role_id)
            if role is None or gift_store.claimed_pearl(database, self.role_id):
                return
            grant = self.item_delivery("reward", "Tournament")
            slots = grant(database, self.role_id, self.server.bag, stone_id, 1)
            if slots is None:
                return
            gift_store.claim_pearl(database, self.role_id, stone_id)
        if slots:
            self.publish_bag_slots(slots)
        if grant.letters:
            self.sync_deliveries(grant.letters, grant.now)
        self.reply(TOURNAMENT_LOTTERY_RESULT, TournamentLotteryResult(stone_id=stone_id).SerializeToString())
        self.sync_tournament_lottery_option()

    def sync_tournament_lottery_option(self):
        """Show Conrad's first option until this role has claimed its pearl.

        Read the receipt for the selected character so switching roles restores
        that character's dialogue even on the same connection.
        """
        profile = self.server.tournament_lottery
        if profile is None or self.scene.class_id != profile["scene_class"]:
            return
        with self.server.world.transaction() as database:
            claimed = gift_store.claimed_pearl(database, self.role_id)
        toggle = DialogOptionToggle(dialog_id=TOURNAMENT_DIALOG_ID, option_id=1, active=not claimed)
        self.reply(TOURNAMENT_DIALOG_OPTION_TOGGLE, toggle.SerializeToString())

    def enter_scene(
        self,
        role,
        *,
        destination=None,
        copy_mission_id=None,
        waiting_missions=(),
        entry_position=None,
        starting_missions=(),
        airbus_ride=None,
        practice_lobby=None,
        observe_match=False,
        explicit_leave=False,
        arrival_return=None,
    ):
        """Persist the scene entry and publish it to the client.

        Discard any cast from the previous scene. A copy that announces its
        first event during assignment sends the pending start after the scene
        and role. Restore a saved home instance only while its admission rule
        still allows entry. Actor updates wait for the scene acknowledgement.

        Args:
            role: Character entering the scene.
            destination: Explicit destination, if changing scenes.
            copy_mission_id: Accepted mission for a copy scene.
            waiting_missions: Missions returned to waiting on exit.
            entry_position: Explicit arrival position, if supplied.
            starting_missions: Missions to publish on entry.
            airbus_ride: Active authored ride to preserve across a checked boundary.
            practice_lobby: Source profile whose admission applies to a new match entry.
            observe_match: Whether a server transfer records entry to the current timed match.
            explicit_leave: Whether the player requested a retryable exit from the current scene.
            arrival_return: Verified public source of a private map removed from the profile.

        Raises:
            storage_errors.Error: Scene entry failed outside the retryable write.
        """
        saved_class = role["scene_class"]
        if (
            destination is None
            and (quest := self.server.copy_event_quests.get(saved_class)) is not None
            and quest.copy_scene.victory_exit_seconds is not None
        ):
            try:
                settled = self.server.settle_copy_victory(
                    self.account.id, role["id"], quest, now=self.server.world.clock()
                )
            except storage_errors.Error as error:
                record("game_copy_victory_exit_delayed", role_id=role["id"], reason=type(error).__name__)
            else:
                if settled is not None:
                    role = settled
                    saved_class = role["scene_class"]
        home_guid = None
        home_can_settle = False
        scene = destination or self.server.scenes.get(saved_class, self.server.scene)
        if arrival_return is not None:
            scene, entry_position = arrival_return
        if scene.arrival_only:
            if destination is None:
                with self.server.world.transaction() as database:
                    restore = self.server.can_restore_arrival(database, role, scene)
                scene = replace(scene, instance=role["id"]) if restore else self.server.scenes[scene.exit_to]
            else:
                scene = replace(scene, instance=role["id"])
        saved_public_line = False
        if destination is None and saved_class == scene.class_id and scene.supports_public_lines:
            with self.server.world.transaction() as database:
                saved_public_line = role_store.has_public_line(database, role["id"])
            if saved_public_line:
                restored = self.server.public_line_scene(scene, role["scene_instance"])
                if restored is not None:
                    scene = restored
                elif type(role["scene_instance"]) is int and 0 <= role["scene_instance"] < 2**31:
                    saved_position = tuple(role[axis] for axis in "xyz")
                    previous = replace(scene, instance=role["scene_instance"])
                    if previous.accepts_saved_position(saved_position, role["ground_profile"]):
                        if not previous.accepts_entry_position(saved_position, role["ground_profile"]):
                            saved_position = previous.correct_saved_entry(saved_position, role["ground_profile"])
                        if saved_position is not None and scene.accepts_entry_position(
                            saved_position, scene.ground_profile
                        ):
                            entry_position = saved_position
        if destination is None and self.server.group_admission and saved_class in self.server.visit_maps:
            with self.server.world.transaction() as database:
                root = self.server.assigned_copy(database, role)
                scene = self.server.visit_map(root, saved_class) if root is not None else None
            if scene is None:
                raise storage_errors.IntegrityError("Group visit changed during scene assignment")
        if destination is None and scene.class_id in self.server.match_lobbies:
            scene = self.server.restore_match_scene(role["id"], scene)
        if destination is None and self.server.wedding_route is not None and scene is self.server.wedding_route[1]:
            role, scene = self.server.restore_wedding_scene(self.account.id, role)
            saved_class = role["scene_class"]
        if destination is None and (home_scene := self.server.home_scene) is not None:
            with self.server.world.transaction() as database:
                home_guid = prepare_personal_home(
                    database,
                    role["id"],
                    eligible=role["level"] >= self.server.home_min_level,
                )
                if self.server.homestead_map and home_guid is not None:
                    home_can_settle = free_home_settlement(database, home_guid)
                if saved_class == home_scene.class_id:
                    owner = role["scene_instance"] or role["id"]
                    if personal_home(database, owner) is not None and can_visit_home(
                        database, owner, role["id"], int(self.server.world.clock())
                    ):
                        scene = replace(home_scene, instance=owner)
        arrival = entry_position or scene.spawn
        position = tuple(role[axis] for axis in "xyz")
        wrong_scene = saved_class is not None and (
            saved_class != scene.class_id or role["scene_instance"] not in (None, scene.instance)
        )
        aircraft, clear_flight = self.server.scene_entry_flight(
            role,
            scene,
            transfer=destination is not None or wrong_scene,
        )
        already_at_destination = (
            saved_class == scene.class_id and role["scene_instance"] == scene.instance and position == tuple(arrival)
        )
        position_to_save = None
        previous_position = None
        if (
            destination is None
            and not wrong_scene
            and saved_class is not None
            and (
                (role["ground_profile"] is None and scene.accepts_legacy_entry_position(position))
                or (
                    scene.legacy_ground_profile is not None
                    and role["ground_profile"] == scene.legacy_ground_profile
                    and scene.accepts_entry_position(position, scene.ground_profile)
                )
            )
        ):
            position_to_save = position
        elif aircraft is None and (
            wrong_scene
            or not (
                scene.accepts_entry_position(position, role["ground_profile"])
                if destination is None
                else scene.accepts_saved_position(position, role["ground_profile"])
            )
            or (destination is not None and not already_at_destination)
        ):
            if destination is None and not wrong_scene and saved_class is not None:
                arrival = scene.correct_saved_entry(position, role["ground_profile"]) or arrival
            match = self.server.practice_battles.get(scene.class_id)
            if match is not None and match.battle.spawn_at_home:
                participant = practice_lobby is not None
                if destination is None:
                    with self.server.world.transaction() as database:
                        participant = self.server.practice_player(database, scene, match, role["id"])
                if participant:
                    arrival = match.battle.armies[match.side_index(role["id"])].home
            position_to_save = arrival
            previous_position = position
            position = arrival
            role = dict(role) | dict(zip("xyz", position))
        elif (saved_public_line and not scene.extra_lines) or (
            role["scene_instance"] != scene.instance
            and (
                scene.extra_lines
                or scene.copy_progress
                or scene.solo_floor
                or scene.abyssal_start
                or scene.heavenfall_start
                or scene.mission_portal
            )
        ):
            position_to_save = position
        previous_phase = self.session_phase
        self.session_phase = "persist_scene_entry"
        try:
            scene_entry = self.server.persist_scene_entry(
                self.account.id,
                role,
                scene,
                position=position_to_save,
                clear_flight=clear_flight,
                reset_story=self.server.copy_event_quests.get(saved_class) if waiting_missions else None,
                clear_maze_phase=(
                    self.server.maze_phase_checkpoint is not None
                    and getattr(self, "scene", None) is not None
                    and self.scene.class_id == MAZE_SCENE_CLASS
                    and scene.practice_maze
                ),
                practice_lobby=practice_lobby,
                observe_match=observe_match,
                explicit_leave=explicit_leave,
                arrival_mission_id=copy_mission_id if scene.arrival_only else None,
                **({"restoring_removed_arrival": True} if arrival_return is not None else {}),
            )
        except storage_errors.Error as error:
            if not explicit_leave and airbus_ride is None:
                raise
            self.session_phase = previous_phase
            if explicit_leave:
                record("game_copy_leave_write_rejected", role_id=self.role_id, reason=type(error).__name__)
                return
            record("game_airbus_transfer_write_rejected", role_id=self.role_id, reason=type(error).__name__)
            return
        self.session_phase = previous_phase
        if scene_entry is PRACTICE_ADMISSION_DENIED:
            return
        selected_mount_skin, leaving_cuju_round_id = scene_entry
        self.clear_pending_cast()
        with self.send_lock:
            clear_environment = self.scene_acknowledged and self.scene.environment_id is not None
            self.scene_acknowledged = False
            self.entry_bag_updates = None
            self.restore_birth_intro_flag = False
            self.home_decoration_guid = None
            self.star_shift_draft = None
            self.visible_shared_targets.clear()
            self.visible_party_drops.clear()
            self.visible_copy_progress = None
            self.story_deadline = None
            self.copy_result_sent = False
            self.clear_visible_practice_pet()
            with self.scene_update_condition:
                previous_peers = sorted(self.visible_scene_players)
                self.visible_scene_players.clear()
                self.scene_moves.clear()
            for peer_id in previous_peers:
                self.write_reply(DELETE_OBJECT, command_type(DELETE_OBJECT)(f1=peer_id))
            self.exchange_day = None
            self.activeness_day = None
            self.daily_sign_in_day = None
            self.next_heavenfall_reset = None
            self.weekly_recharge_start = None
            if role["id"] != self.role_id:
                self.world_chat_author = None
                self.voice_receipts.clear()
                self.mail_expirations.clear()
                self.entry_mail_guids.clear()
        self.set_scene_player(None)
        if leaving_cuju_round_id is not None:
            self.server.publish_cuju_score(leaving_cuju_round_id)
        if destination is None and previous_position is not None:
            record("game_position_restored", role_id=role["id"], previous=previous_position, position=position)
        if destination is not None:
            record(
                "game_scene_transition",
                role_id=role["id"],
                source=self.scene.class_id,
                destination=scene.class_id,
                position=arrival,
            )
        if self.copy_mount is not None:
            self.clear_copy_mount()
        for mission_id in waiting_missions:
            waiting = mission_target_state(mission_id, WAIT_ENTER_COPY_SCENE)
            self.reply(MISSION_STATE, waiting)
            self.reply(MISSION_STATE, waiting)
        if clear_environment or waiting_missions:
            self.reply(EXIT_COPY_ENVIRONMENT, b"")
        copy_state = None
        if copy_mission_id is not None:
            copy_stage = ACCEPTED
            if self.server.missions[copy_mission_id].arrival_report:
                with self.server.world.transaction() as database:
                    copy_stage = mission_stage(database, role["id"], copy_mission_id)
            copy_state = mission_target_state(copy_mission_id, copy_stage)
            if scene.class_id not in self.server.copy_event_quests:
                self.reply(MISSION_STATE, copy_state)
        self.pickup_attempt = None
        self.role_id = role["id"]
        self.scene = scene
        self.position = position
        self.practice_aircraft = aircraft
        self.practice_fast_flight = False
        self.selected_mount_skin = selected_mount_skin
        self.next_mount_skin_deadline = None
        self.airbus_ride = airbus_ride
        self.next_mission_deadline = None
        self.copy_victory = None
        self.next_practice_counter_buff_deadline = None
        for quest in starting_missions:
            record("game_mission_accepted", role_id=self.role_id, mission_id=quest.mission_id)
            self.publish_mission_acceptance(quest, include_state=True)
        copy_quest = self.server.copy_event_quests.get(scene.class_id)
        early_event = None
        frame = None
        practice = self.server.practice if destination is None else {}
        practice_state = b""
        breakthrough_state = b""
        self.base_body_visual = visual_ids(role)[2]
        self.costume_visual = None
        self.costume_color = None
        self.show_costume_visuals = False
        with self.server.world.transaction() as database:
            if self.server.costume_visuals:
                costumes, worn, shown = global_costumes.load_costumes(database, self.role_id)
                self.show_costume_visuals = self.server.costume_visuals.keys() >= set(costumes)
                if self.show_costume_visuals and shown:
                    self.costume_visual = self.server.costume_visuals.get(worn)
                    self.costume_color = costumes.get(worn)
            titles = load_titles(database, role["id"])
            title_id = selected_title(database, role["id"], titles)
            membership = local_party.party_for(database, role["id"])
            if destination is None and self.server.chat_frame:
                frame = global_chat_frames.load_chat_frame(database, self.role_id, int(self.server.world.clock()))
            if practice:
                ranks = global_practice.learned_nodes(database, self.role_id)
                practice_state = command_type(global_practice.SYNC_PRACTICE)(
                    f1=[
                        {"f1": node.node_id, "f2": ranks[node.node_id]}
                        for node in practice.values()
                        if node.node_id in ranks
                    ]
                ).SerializeToString()
                breakthrough_state = b"".join(
                    rule.snapshot(database, self.role_id, ranks) for rule in self.server.practice_breakthroughs.values()
                )
            if copy_quest is not None and copy_quest.copy_scene.announce_first_event_on_assignment:
                if current_copy_event(database, role["id"], copy_quest.mission_id) == 0:
                    early_event = copy_quest.copy_scene.events[0].start
        if destination is None:
            options = {OPEN_ZHIBO: 0, DAILY_LIMITED_GIFT_LEVEL_LIMIT: MAX_STAT}
            extension = b""
            if self.server.mount_spirit_mission:
                options[spirit.OPEN_FAIRY] = 1
            if self.server.eidolon_roster:
                options[global_eidolons.OPEN_SKILL_FIELD] = 1
            if self.server.sacred_books:
                options[OPEN_TIANSHU] = 1
                if self.server.sacred_book_first_slot_level is not None:
                    options[TIANSHU_FIRST_SLOT_LEVEL] = self.server.sacred_book_first_slot_level
            if self.server.meridians is not None:
                options[global_meridians.OPEN_MERIDIAN_OPERATION] = 1
                options[global_meridians.OPEN_MANUAL] = 1
                options[global_meridians.OPEN_MERIDIANS] = 1
            if self.server.constellation is not None:
                options[OPEN_PLANET] = 1
            if (formation := self.server.card_formation) is not None:
                options[global_card_formation.OPEN_CARD_FIELD] = role["id"] == formation.role_id
            if (starplate := self.server.starplate) is not None:
                options[OPEN_STARPLATE] = 1
                if (feed := starplate.experience_feed) is not None and feed.weekly_limit is not None:
                    options[STARPLATE_WEEKLY_FEED_LIMIT] = feed.weekly_limit
            if self.server.fate_presets:
                options[global_fate_presets.OPEN_FATE_CHART] = 1
            if self.server.native_fate_operations:
                options[global_fate_charms.OPEN_FATE_OPERATIONS] = 1
            if self.server.new_server_gift:
                options[gifts.OPEN_COMMON_LOGIN_REWARDS] = 1
            if self.server.daily_sign_in:
                options[global_daily_sign_in.OPEN_DAILY_SIGN_IN] = 1
            if self.server.weekly_recharge is not None:
                options[lab_test_recharges.OPEN_WEEKLY_REWARD] = 1
            if self.server.partnership_share:
                options[OPEN_PARTNERSHIP_SHARE] = 1
            if self.server.show_achievement_level:
                options[OPEN_ACHIEVEMENT] = 1
            if self.server.wardrobe_enabled:
                options[OPEN_FASHION] = 1
            if self.server.dye_depot_enabled:
                options[OPEN_DYE_DEPOT] = 1
            if (artifacts := self.server.artifacts) is not None:
                options[OPEN_GOD_WEAPON] = 1
                if any(artifact.initial_sync_level is not None for artifact in artifacts.artifacts.values()):
                    options[OPEN_GOD_WEAPON_SYNC] = 1
            if self.server.kitbag_items is not None:
                options[OPEN_KITBAG] = 1
            if (bag := self.server.bag) is not None and bag.container is not None and bag.container.advertise_kitpack:
                options[OPEN_KITPACK] = 1
            if self.server.world_chat_cooldown is not None:
                options[OPEN_WORLD_CHAT] = 1
                options[WORLD_CHAT_ENERGY_COST] = self.server.chat_energy.world_cost
                options[WORLD_CHAT_COOLDOWN] = self.server.world_chat_cooldown
            if (bigworld := self.server.bigworld_chat) is not None:
                extension = bigworld.config_packet()
            if self.server.nearby_chat_radius is not None:
                options[OPEN_NEARBY_CHAT] = 1
            if self.server.voice_input:
                options[OPEN_VOICE_CHAT] = 1
            if self.server.limit_shop is None:
                options[global_limit_shop.OPEN_LIMIT_SHOP_FIELD] = 0
            if (exchange := self.server.currency_exchange) is not None:
                options[OPEN_CURRENCY_EXCHANGE] = 1
                for target in exchange.targets:
                    options[EXCHANGE_TARGET_FIELDS[target]] = 1
            if self.server.chat_frame:
                options[global_chat_frames.OPEN_CHAT_FRAME] = 1
            if self.server.pneuma:
                options[global_pneuma.OPEN_PNEUMA] = 1
            if (gate := self.server.level_gate) is not None:
                options[SEASON_PREPARE_START_LEVEL] = gate.season_prepare_start_level
            if (shop := self.server.token_shop) is not None:
                options[OPEN_TOKEN_SHOP] = shop.enabled
            if (limited := self.server.common_limit_shop) is not None and any(
                offer.shop_type == limited_shop.PAVILION_SHOP_TYPE for offer in limited.offers.values()
            ):
                options[limited_shop.OPEN_PAVILION_FIELD] = 1
            guild_training = self.server.guild_training is not None
            guild_alliance = self.server.guild_alliance_propose and self.server.guild_alliance_accept
            if guild_training or guild_alliance or self.server.league_ranking_ui:
                options[OPEN_GUILD] = 1
            if self.server.league_ranking_ui:
                options[global_league_ranking.OPEN_RANK_FIELD] = 1
                options[global_league_ranking.GUILD_CREATE_LEVEL_FIELD] = global_league_ranking.GUILD_LEVEL_REQUIREMENT
                options[global_league_ranking.GUILD_WAR_OPEN_TYPE_FIELD] = global_league_ranking.NORMAL_GUILD_WAR
            if guild_training:
                options[global_guild_training.OPEN_GUILD_TRAINING] = 1
            if guild_alliance:
                options[OPEN_GUILD_ALLIANCE] = 1
            if self.server.test_guild_auction:
                options[global_auction.OPEN_GUILD_AUCTION] = 1
            if self.server.auction is not None:
                options[global_auction.OPEN_WORLD_AUCTION] = 1
            if self.server.mail is not None:
                options[OPEN_MAIL_STORE] = 1
            if self.server.has_duels:
                options[global_duels.OPEN_DUEL_FIELD] = 1
                options[global_duels.OPEN_DUEL_LEVEL_FIELD] = global_duels.OPEN_DUEL_LEVEL
            if self.server.abyssal_ticket_item is not None:
                options[OPEN_ABYSSAL_FIELD] = 1
                options[ABYSSAL_TICKET_ITEM_FIELD] = self.server.abyssal_ticket_item
            if self.server.heavenfall_tower is not None:
                options[global_heavenfall.OPEN_FIELD] = 1
            if (craft := self.server.craft) is not None:
                if craft.gather_limit is not None:
                    options[GATHER_LIMIT_FIELD] = craft.gather_limit
                if craft.make_limit is not None:
                    options[MAKE_LIMIT_FIELD] = craft.make_limit
            if self.server.homestead_map or self.server.home_scene is not None:
                options[OPEN_HOME_FIELD] = 1
                options[OPEN_HOME_LEVEL_FIELD] = self.server.home_min_level
            if self.server.native_role_socket:
                options[lab_gem_socket.OPEN_GEM] = 1
                options[lab_gem_socket.GEM_MIN_LEVEL] = self.server.gem_socket.min_level
            if self.server.has_practice_tames:
                options[PET_TAME_SKILL_BASE_FIELD] = PET_TAME_SKILL_BASE
                options[PET_SUMMON_SKILL_BASE_FIELD] = PET_SUMMON_SKILL_BASE
            if (home := self.server.home_scene) is not None:
                if home.home_furniture_id is not None or home.home_workshop:
                    types = {home.home_furniture_id, REDWOOD_STOOL if home.home_workshop else None} - {None}
                    options[DECORATION_TYPE_LIMIT_FIELD] = len(types)
                    options[DECORATION_COUNT_LIMIT_FIELD] = 8
                if home.home_workshop:
                    options[WORKSHOP_OPEN_FIELD] = 1
            self.base_game_config = (
                command_type(GAME_CONFIG)(**{f"f{tag}": value for tag, value in options.items()}).SerializeToString()
                + extension
            )
            world = self.server.world
            shop = self.server.limit_shop
            self.ordinary_shop_open = shop.ordinary_status(world.clock(), role["level"]) if shop else None
            self.supreme_calendar_config = None
            if self.server.league_ranking_ui:
                calendar = global_league_ranking.supreme_calendar(world.round_seasons, self.server.world_id)
                if calendar is not None:
                    self.supreme_calendar_config = calendar
                    start, end, _ = calendar
                    self.supreme_calendar_active = start <= world.clock() < end
            self.reply(GAME_CONFIG, self.game_config_body(self.ordinary_shop_open))
            if bigworld is not None and bigworld.world_info:
                self.reply(global_bigworld_chat.SYNC_WORLD_INFO, bigworld.world_info)
            if self.server.native_role_socket:
                with self.server.world.transaction() as database:
                    self.reply(lab_gem_socket.SYNC_GEM_SLOTS, lab_gem_socket.role_gem_slots(database, role["id"]))
            if self.server.homestead_map:
                self.reply(FREE_SETTLEMENT, command_type(FREE_SETTLEMENT)(f1=home_can_settle))
            if home_guid is not None:
                self.reply(SYNC_HOME_DATA, personal_home_message(home_guid, role["id"]))
            if titles or self.server.has_title_rewards:
                self.reply(SYNC_TITLE_INFO, title_info(titles, title_id))
            self.mission_list_sent = False
        if practice:
            self.reply(global_practice.SYNC_PRACTICE, practice_state)
            if cleared_scenes := self.server.practice_cleared_scenes.get(self.role_id):
                self.reply(global_practice.XIU_ZHEN_COPY_SCENE_SYNC, cleared_scenes)
        if breakthrough_state:
            self.reply(global_practice.BREAKTHROUGH_SYNC, breakthrough_state)
        self.reply(ENTER_SCENE, scene_message(scene, role, seamless=airbus_ride is not None))
        visual = self.server.weapon_visual(role["id"])
        player = player_message(
            scene,
            role,
            weapon_visual=visual,
            title_id=title_id,
            membership=membership,
            mount_skin=self.selected_mount_skin,
            costume_visual=self.costume_visual,
            costume_color=self.costume_color,
            airbus_ride=airbus_ride,
            clear_aircraft=aircraft is None
            and (
                scene.jump_landing is not None
                or scene.mount_min_level is not None
                or ((profile := scene.practice_flight) is not None and role["profession"] == profile.profession)
            ),
        )
        self.reply(CREATE_PLAYER, player)
        if self.server.has_practice_tames:
            self.sync_practice_pet_roster()
        if frame is not None:
            self.reply(global_chat_frames.SYNC_CHAT_FRAME, global_chat_frames.server_chat_frame_info(*frame))
        if early_event is not None:
            self.reply(*early_event)
        if copy_quest is not None:
            if (mount := copy_quest.copy_scene.transient_mount) is not None:
                self.begin_copy_mount(copy_quest, mount)
            if copy_state is not None:
                self.reply(MISSION_STATE, copy_state)
        record(
            "game_scene_assigned",
            role_id=self.role_id,
            scene=scene.class_id,
            instance=scene.instance,
            position=self.position,
        )

    def send_position_correction(self):
        """Send the current position when the client has confirmed its scene.

        Returns:
            The integer centimetres sent, or None without a confirmed scene or safe correction.
        """
        if not self.scene_acknowledged:
            return None
        correction = self.position
        if self.scene.require_ground_contact and self.practice_aircraft is None:
            centimetres = self.scene.ground_correction(correction)
            if not valid_return(self.scene, correction, centimetres):
                return None
            x, y, z = centimetres
        else:
            x, y, z = (round(coordinate * 100) for coordinate in correction)
        body = command_type(UPDATE_POSITION)(f1=self.role_id, f2=x, f3=y, f4=z)
        self.reply(UPDATE_POSITION, body)
        return x, y, z

    def change_fast_flight(self, payload, *, decoded=None):
        """Acknowledge the manual speed mode for the active pilot.

        Args:
            payload: Encoded manual fast flight request.
            decoded: Optional request model from the dispatcher.
        """
        requested = fast_flight_request(payload, decoded=decoded)
        if requested is None:
            return
        profile = self.scene.practice_flight
        self.practice_fast_flight = bool(
            requested
            and profile is not None
            and profile.fast_step_limit is not None
            and self.practice_aircraft == profile.aircraft_id
        )
        self.reply(FAST_FLIGHT_RESULT, command_type(FAST_FLIGHT_RESULT)(f1=int(self.practice_fast_flight)))

    def change_practice_flight(self, message, payload, *, decoded=None):
        """Publish the committed flight state to the pilot and current observers.

        Use the room lock when updating the socket state so an observer entering
        the scene receives either the new snapshot or its subsequent change.

        Args:
            message: Takeoff or landing message identifier.
            payload: Proposed position and current aircraft from the pilot.
            decoded: Optional request model from the dispatcher.
        """
        request = flight_request(payload, command=message, decoded=decoded)
        if request is None:
            return
        aircraft, requested_position = request
        takeoff = message == TAKEOFF
        position = self.server.change_practice_flight(
            self.account.id,
            self.role_id,
            self.scene,
            aircraft,
            requested_position,
            takeoff=takeoff,
        )
        if position is None:
            return
        update = flight_data(self.role_id, takeoff, position, aircraft)
        was_fast = self.practice_fast_flight
        with self.server.connections_lock:
            self.pickup_attempt = None
            self.position = position
            self.practice_aircraft = aircraft if takeoff else None
            self.practice_fast_flight = False
            if (pilot := self.scene_player) is not None:
                for peer in self.server.connections:
                    receiver = peer.scene_player
                    if (
                        peer is not self
                        and receiver is not None
                        and receiver.room == pilot.room
                        and peer.visible_scene_players.get(self.role_id) is pilot
                    ):
                        peer.write_reply(FLIGHT_DATA, update, expected_player=receiver, visible_player=pilot)
        self.reply(FLIGHT_DATA, update)
        if was_fast:
            self.reply(FAST_FLIGHT_RESULT, command_type(FAST_FLIGHT_RESULT)(f1=0))

    def mark_practice_aircraft(self, payload, *, decoded=None):
        """Acknowledge only the aircraft authorized by the current practice profile.

        The authored scene provides one aircraft for an eligible profession.
        Enforce the opted-in ownership or the legacy tutorial prerequisite.

        Args:
            payload: Protobuf request from the wardrobe aircraft selector.
            decoded: Optional request model from the dispatcher.
        """
        aircraft = aircraft_mark_request(payload, decoded=decoded)
        profile = self.scene.practice_flight
        if aircraft is None or profile is None or aircraft != profile.aircraft_id:
            return
        role = self.server.role(self.account.id, self.role_id)
        if role is None or not role["hp"] or role["profession"] != profile.profession:
            return
        if profile.tutorial_reward is not None:
            with self.server.world.transaction() as database:
                if not flight_reward_allows_aircraft(database, self.role_id, profile.tutorial_reward):
                    return
        self.reply(AIRCRAFT_MARK_RESULT, command_type(AIRCRAFT_MARK_RESULT)(f1=aircraft))

    def claim_flight_tutorial_reward(self):
        """Publish the tutorial reward and completion flag after one durable grant.

        Keep the item and receipt in the same transaction so a client can
        retry after an interrupted response or a failed write.
        """
        profile = self.scene.practice_flight
        if profile is None or profile.tutorial_reward is None:
            return
        reward = profile.tutorial_reward
        try:
            with self.server.world.transaction(write=True) as database:
                role = owned_role(database, self.account.id, self.role_id)
                if (
                    role is None
                    or role["profession"] != profile.profession
                    or not role["hp"]
                    or role["scene_class"] != self.scene.class_id
                    or not mission_is_turned_in(database, self.role_id, reward.mission_id)
                ):
                    return
                grant = self.item_delivery("reward", "Flight Tutorial")
                slots = save_flight_tutorial_reward(database, self.role_id, self.server.bag, reward, grant=grant)
        except storage_errors.Error as error:
            record("game_flight_tutorial_claim_failed", role_id=self.role_id, reason=type(error).__name__)
            return
        if slots is not None:
            if slots:
                self.publish_bag_slots(slots)
            if grant.letters:
                self.sync_deliveries(grant.letters, grant.now)
            self.reply(SYNC_FLIGHT_TUTORIAL_REWARD, command_type(SYNC_FLIGHT_TUTORIAL_REWARD)(f1=True))

    def allows_wall_slide(self):
        """Limit ground projections to public routes and the current scripted ride.

        Returns:
            Whether the active scene permits a checked step along a wall.
        """
        scene = self.scene
        if scene.duel is not None:
            return False
        if self.copy_mount is not None:
            quest = self.server.copy_event_quests.get(scene.class_id)
            return quest is not None and quest.copy_scene.transient_mount is self.copy_mount[0]
        return scene.supports_public_lines and scene.class_id not in self.server.restricted_recovery_maps

    def move(self, payload, *, decoded=None):
        """Save valid movement before updating the player and notifying peers.

        A busy database leaves the position unchanged and allows the client to
        send another move on the same connection. While an authored AirBus
        arrival is pending, only the ride's completion can change the position.

        Args:
            payload: Unmasked movement request containing the proposed coordinates.
            decoded: Optional request model from the dispatcher.

        Raises:
            storage_errors.Error: The move could not be saved for a reason other than contention.
        """
        attempt, self.jump_attempt = self.jump_attempt, None
        if self.airbus_ride is not None and self.airbus_ride.arrival is not None:
            return
        if self.scene.practice_recovery:
            role = self.server.role(self.account.id, self.role_id)
            if role is not None and role["hp"] == 0:
                self.send_position_correction()
                return
        if decoded is None:
            decoded = catalog.request(MOVE, payload)
        if decoded is None:
            return
        fields = {field.number: value for field, value in decoded.ListFields()}
        if not {1, 2, 3} <= fields.keys():
            return
        position = fields[1], fields[2], fields[3]
        if not all(math.isfinite(value) and abs(value) <= 1e7 for value in position):
            return
        scene = self.scene
        landing = (
            self.jump_landing_position(attempt, payload, position, decoded=decoded) if attempt is not None else None
        )
        requested = position
        slide = None
        if landing is not None:
            position, allowed = landing, True
        elif self.practice_aircraft is not None:
            step_limit = scene.practice_flight.fast_step_limit if self.practice_fast_flight else AIR_STEP_LIMIT
            allowed = practice_air_move(scene.ground, self.position, position, step_limit=step_limit)
        else:
            allowed = scene.accepts_move(self.position, position)
            if (
                not allowed
                and self.scene_acknowledged
                and attempt is None
                and not fields.get(5, 0)
                and self.airbus_ride is None
                and self.allows_wall_slide()
            ):
                slide = scene.wall_slide(self.position, position)
                if slide is not None:
                    position, allowed = slide, True
        moved = position != self.position
        completed = None
        try:
            if allowed:
                completed = self.server.save_position(
                    self.account.id,
                    self.role_id,
                    position,
                    scene=scene,
                    ground_profile=scene.ground_profile,
                    mission_progress=landing is None and self.scene_acknowledged and moved,
                    move_from=self.position if landing is None else None,
                    maze_walk=landing is None and self.scene_acknowledged and moved and fields.get(5, 0) == 0,
                )
        except storage_errors.OperationalError as error:
            if not write_contention(error, include_locked=False):
                raise
            correction = self.send_position_correction()
            record(
                "game_position_storage_busy",
                role_id=self.role_id,
                scene=scene.class_id,
                instance=scene.instance,
                position=requested if slide is not None else position,
                corrected_to=self.position if correction is not None else None,
                correction_cm=correction,
                sqlite_error=getattr(error, "sqlite_errorname", type(error).__name__),
            )
            return
        if completed is None:
            if allowed:
                reason = "closed_passage"
            elif self.practice_aircraft is not None:
                reason = "air_move"
            elif not scene.require_ground_contact:
                reason = "walk_destination"
            elif not scene.accepts_saved_position(self.position, scene.ground_profile):
                reason = "ground_origin"
            elif not scene.accepts_saved_position(position, scene.ground_profile):
                reason = "ground_destination"
            else:
                reason = "ground_segment"
            correction = self.send_position_correction()
            record(
                "game_position_rejected",
                role_id=self.role_id,
                scene=scene.class_id,
                instance=scene.instance,
                position=requested if slide is not None else position,
                corrected_to=self.position if correction is not None else None,
                correction_cm=correction,
                reason=reason,
            )
            return
        if moved:
            self.pickup_attempt = None
        if moved and self.pending_cast is not None and isinstance(self.pending_cast[0], RecoveryCast):
            self.publish_cast_break(self.clear_pending_cast())
        self.position = position
        if slide is not None:
            correction = self.send_position_correction()
            record(
                "game_wall_slide",
                role_id=self.role_id,
                scene=scene.class_id,
                instance=scene.instance,
                requested=requested,
                position=position,
                correction_cm=correction,
            )
        if moved and fields.get(5, 0) == 0:
            self.publish_scene_movement()
        for mission_id in completed.missions:
            self.publish_completed_mission(mission_id)
        for quest, result in completed.turn_ins:
            self.publish_completed_mission(quest.mission_id)
            record("game_mission_turned_in", role_id=self.role_id, mission_id=quest.mission_id)
            self.publish_mission_turn_in(quest, result)
        if completed.maze_event is not None:
            self.publish_maze_phase(completed.maze_event)
        record(
            "game_position_saved",
            role_id=self.role_id,
            scene=scene.class_id,
            instance=scene.instance,
            position=position,
        )


PRACTICE_TAME_SCHEMA = tame_store.SCHEMA


def grow_role(role, rule, *, restore=False):
    needed, increases = rule
    if role["experience"] < needed:
        return None
    grown = {name: role[name] + increases.get(name, 0) for name in PROGRESSION_STATS}
    if any(value > MAX_STAT for value in grown.values()):
        return None
    updated = dict(role, level=role["level"] + 1, experience=role["experience"] - needed, **grown)
    if restore and role["hp"] > 0:
        updated.update(hp=updated["max_hp"], mp=updated["max_mp"])
    return updated


def pack_view(capacity, slots):
    """Describe occupied slots and total capacity for a JSON response.

    Args:
        capacity: Total number of slots in the pack.
        slots: Stacks keyed by their stored slot numbers.

    Returns:
        A JSON-compatible inventory view.
    """
    return {"capacity": capacity, "items": [{"slot": slot, **asdict(stack)} for slot, stack in slots.items()]}


class GlobalGameServer(ThreadingTCPServer):
    """Wait for session cleanup before releasing the world database on shutdown."""

    allow_reuse_address = True

    def __init__(
        self,
        world,
        port,
        scene,
        *,
        send_mask,
        registry=None,
        request_diagnostics=False,
        recovery_cast_ms=None,
        startup_database=None,
        world_id=9999,
        random_names=None,
        creation_models=None,
        extra_scenes=(),
        progression=None,
        quest=None,
        starting_stats=None,
        world_chat_cooldown=None,
        chat_energy=None,
        homestead_map=False,
        bag=None,
        shop=None,
        level_gate=None,
        combat=None,
        constellation=None,
        mail=None,
        market=None,
        system_market=None,
        mall=None,
        exchange=None,
        token_shop=None,
        craft=None,
        activeness=None,
        recharge_catalog=False,
        depot=None,
        airbus=None,
        scene_players=False,
        kitbag_items=None,
        daily_sign_in=False,
        new_server_gift=None,
        artifacts=None,
        talismans=None,
        item_combine=None,
        auction=None,
        auction_tables=None,
        vouchers=None,
        account_storage_slots=None,
        guild_storage_slots=None,
        title_luck_bonuses=None,
        test_recharges=None,
        nearby_chat_radius=None,
        voice_input=False,
        test_bid_credits=None,
        test_guild_auction=False,
        test_guild_auction_membership_24h=False,
        starplate=None,
        practice=None,
        sacred_books=None,
        sacred_book_first_slot_level=None,
        meridians=None,
        home_scene=None,
        home_min_level=None,
        common_limit_shop=None,
        limit_shop=None,
        guild_training=None,
        league_ranking_ui=False,
        guild_horn=False,
        guild_horn_item_id=None,
        loudspeaker_item_id=None,
        guild_alliance_accept=False,
        currency_exchange=None,
        partnership_snapshots=False,
        partnership_share=False,
        fate_presets=False,
        fate_min_level=None,
        fate_charms=None,
        eidolon_missions=None,
        mount_spirit_mission=None,
        guild_alliance_propose=False,
        cultivation=None,
        card_formations=None,
        tournament_lottery=None,
        bigworld_chat=None,
    ):
        """Initialize the game service with scene and feature profiles.

        Validate referenced maps and positions before opening the listener.
        Missions sharing a copy scene must agree on its Leave position.

        Args:
            world: Account and persistence service for this game world.
            port: Local game port, or zero to allocate an available port.
            scene: Default world scene.
            send_mask: Configured encoding mask for outgoing game frames.
            startup_database: Existing startup transaction when the API and game start together.
            registry: Optional reviewed Global schema map for validating gameplay requests.
            request_diagnostics: Enable rate-limited diagnostic events for request outcomes.
            recovery_cast_ms: Preparation duration from the mounted recovery skill, or None.
            world_id: Identifier advertised to clients for this game world.
            random_names: Optional localized name table on disk.
            creation_models: Optional allowed (profession, sex) pairs for new characters only.
            extra_scenes: Additional entrances, destinations, and copies.
            progression: Role progression rule profile.
            quest: Mission and copy-scene configuration.
            starting_stats: Initial role attributes by profession and profile.
            world_chat_cooldown: Minimum interval between World messages.
            chat_energy: Public channel rates, reset allowance and earning limits.
            bigworld_chat: Authored BigWorld chat levels and independent cooldown.
            homestead_map: Enable the homestead map branch on this server.
            bag: Backpack catalog and capacity.
            shop: NPC shop configuration.
            level_gate: Manual promotion rules.
            combat: Encounter and combat rules.
            constellation: Authored Constellation slots and their material costs.
            mail: Initial mailbox deliveries and availability.
            market: Riverside market rules.
            system_market: Independent system market item categories.
            mall: Mall offers and supported currencies.
            exchange: Daily Hero's Order and optional stone offers.
            currency_exchange: Authored virtual currency exchange terms.
            token_shop: Token shop offers.
            craft: Crafting recipes.
            activeness: Daily objectives and rewards.
            daily_sign_in: Enable the fixed first-day reward or supply an authored calendar.
            new_server_gift: Optional sequential per-character reward bundles.
            recharge_catalog: Enable the local Recharge catalog.
            depot: Personal storage rules.
            airbus: Configured transit lines.
            tournament_lottery: Authored Conrad scene, interaction radius and backpack pearl ID.
            talismans: Optional activation costs and surplus shard rewards by slot.
            artifacts: Authored catalog and capacity for the dedicated artifact pack.
            scene_players: Enable visibility of other actors and native parties.
            kitbag_items: Item IDs eligible for Knapsack.
            item_combine: Supported stack combination recipes.
            auction: Auction availability and listing rules.
            auction_tables: Client table directory for auction rules.
            vouchers: Authored test wallet credits by voucher code.
            account_storage_slots: Optional capacity for the account storage API.
            guild_storage_slots: Optional capacity for shared guild stacks.
            title_luck_bonuses: Optional luck bonuses keyed by authored title ID.
            test_recharges: Authored test checkout catalog and optional bonus, or None to disable checkout.
            nearby_chat_radius: Optional maximum distance for authored local Nearby chat.
            voice_input: Enable the microphone UI and World clip references without speech recognition.
            test_bid_credits: Starting credits for the standalone local bidding profile, or None to disable it.
            test_guild_auction: Enable the authored Guild League listings and bids.
            test_guild_auction_membership_24h: Require a full day of accepted membership for Guild League bids.
            guild_training: Optional authored rank costs and caps for personal guild training.
            league_ranking_ui: Advertise the Guild and Ranking entry points for authored leagues.
            starplate: Optional equipment-gated trait selection profile.
            guild_horn: Enable authored plain Guild Horn messages for accepted members.
            guild_horn_item_id: Backpack item charged for each accepted Guild Horn message.
            loudspeaker_item_id: Backpack item charged for authored normal Horn messages.
            partnership_snapshots: Enable accepted partnership snapshots for the selected role.
            partnership_share: Send snapshots and enable the client certificate export menu.
            eidolon_missions: Optional companion GUIDs unlocked by specific quests.
            mount_spirit_mission: Quest granting the level-one Fairy at character level 30.
            fate_charms: Optional authored slots, upgrade cost and active set bonuses.
            fate_presets: Enable the three selectable presets for each local role.
            fate_min_level: Optional minimum saved role level for viewing and selecting presets.
            card_formations: Optional authored owner, card and ordinary slot positions.
            guild_alliance_accept: Enable TCP responses to existing authored guild proposals.
            guild_alliance_propose: Allow guild leaders to submit authored alliance proposals over TCP.
            common_limit_shop: Optional dynamic offer and personal quota profile.
            limit_shop: Optional ordinary catalogue with bound-ingot offers and daily quotas.
            practice: Optional authored Practice node and rank purchase rules.
            cultivation: Optional authored stage ID and mission copy route.
            sacred_books: Authored first-rank activations and optional upgrades by book ID.
            sacred_book_first_slot_level: Optional player level for the first Unformed slot.
            meridians: Optional authored manual and material-only meridian rules.
            home_scene: Private scene template reserved for authored personal homes.
            home_min_level: Optional minimum level for the first personal home assignment.

        Raises:
            ValueError: A profile conflicts with the active maps or rules.
        """
        if not 0 < world_id < 2**31:
            raise ValueError("Invalid game world ID")
        if not isinstance(send_mask, bytes) or not 1 <= len(send_mask) <= 256:
            raise ValueError("Invalid game packet send mask")
        if world_chat_cooldown is not None and (
            type(world_chat_cooldown) is not int or not 0 <= world_chat_cooldown <= MAX_STAT
        ):
            raise ValueError("World chat cooldown must be between 0 and 2147483647 seconds")
        if nearby_chat_radius is not None and (
            not scene_players or type(nearby_chat_radius) not in (int, float) or not 0 < nearby_chat_radius < math.inf
        ):
            raise ValueError("Nearby chat requires scene players and a positive finite radius")
        if guild_horn and not scene_players:
            raise ValueError("Guild Horn requires scene players")
        if guild_horn_item_id is not None and (
            not positive_item_integer(guild_horn_item_id) or not scene_players or bag is None
        ):
            raise ValueError("Paid Guild Horn requires scene players and a configured backpack item")
        if loudspeaker_item_id is not None and (
            not positive_item_integer(loudspeaker_item_id)
            or loudspeaker_item_id > MAX_ITEM_INTEGER
            or not scene_players
            or world_chat_cooldown is None
        ):
            raise ValueError("Loudspeaker requires scene players, a configured item ID and World cooldown")
        self.world = world
        if recovery_cast_ms is not None and (type(recovery_cast_ms) is not int or not 0 < recovery_cast_ms <= MAX_STAT):
            raise ValueError("Invalid recovery preparation duration")
        self.recovery_cast_ms = recovery_cast_ms
        self.request_diagnostics = RequestDiagnostics() if request_diagnostics else None
        self.scene = scene
        self.scene_players = scene_players
        self.league_ranking_ui = league_ranking_ui
        self.guild_alliance_accept = guild_alliance_accept
        self.guild_alliance_propose = guild_alliance_propose
        self.partnership_snapshots = partnership_snapshots or partnership_share
        self.partnership_share = partnership_share
        if fate_min_level is not None and (not fate_presets or not positive_item_integer(fate_min_level)):
            raise ValueError("A Fate Chart level requires enabled presets and a positive level")
        self.fate_presets = fate_presets
        self.fate_min_level = fate_min_level
        self.card_formation = global_card_formation.CardFormation.parse(card_formations)
        self.nearby_chat_radius = nearby_chat_radius
        self.voice_input = voice_input
        self.scene_connections_closed = False
        self.automatic_progression, self.progression = progression_rules(progression)
        self.show_achievement_level = (
            self.automatic_progression is not None and self.automatic_progression.show_achievement_level
        )
        self.creation_models = creation_models
        self.starting_stats = parse_starting_stats(starting_stats)
        self.title_luck_bonuses = parse_title_luck_bonuses(title_luck_bonuses, MAX_STAT)
        self.missions = parse_missions(quest)
        if mount_spirit_mission is not None and (
            type(mount_spirit_mission) is not int
            or mount_spirit_mission not in self.missions
            or not self.missions[mount_spirit_mission].complete_on_accept
            or self.missions[mount_spirit_mission].start_professions
        ):
            raise ValueError("Mount Spirit requires a merchant visit without a starting profession trigger")
        self.mount_spirit_mission = mount_spirit_mission
        self.eidolon_missions, self.eidolon_roster = (
            global_eidolons.parse(eidolon_missions, self.missions) if eidolon_missions is not None else ({}, {})
        )
        if (
            self.card_formation is not None
            and self.card_formation.reward_mission_id is not None
            and self.card_formation.reward_mission_id not in self.missions
        ):
            raise ValueError("Rune reward requires a configured mission")
        self.mission_function_unlocks = tuple(
            mission for mission in self.missions.values() if mission.unlock_function is not None
        )
        self.cultivation_mission, self.cultivation_target = parse_cultivation(cultivation, self.missions)
        self.timed_mission_ids = tuple(
            mission.mission_id for mission in self.missions.values() if mission.countdown_seconds is not None
        )
        self.has_mission_timers = bool(self.timed_mission_ids)
        self.level_missions = tuple(mission for mission in self.missions.values() if mission.reach_level is not None)
        self.has_story_timers = any(
            mission.copy_scene is not None and mission.copy_scene.time_limit_seconds
            for mission in self.missions.values()
        )
        self.has_copy_victories = any(
            mission.copy_scene is not None and mission.copy_scene.victory_exit_seconds
            for mission in self.missions.values()
        )
        self.has_title_rewards = any(mission.title_id is not None for mission in self.missions.values())
        self.level_gate = ManualLevelGate.parse(level_gate, self.progression, self.missions)
        self.level_limits = self.level_gate or self.automatic_progression
        self.bigworld_chat = global_bigworld_chat.BigWorldChat.parse(bigworld_chat, world_id=world_id)
        if self.bigworld_chat and self.bigworld_chat.relay_directory and not scene_players:
            raise ValueError("BigWorld relay requires scene players for queued delivery")
        if (
            self.bigworld_chat is not None
            and self.level_limits is not None
            and self.bigworld_chat.server_level != self.level_limits.server_level
        ):
            raise ValueError("BigWorld chat and progression must use the same server level")
        self.bag = parse_bag(bag)
        self.refinement_missions = tuple(
            mission for mission in self.missions.values() if mission.refine_gear is not None
        )
        refinement = self.bag.refinement if self.bag is not None else None
        for mission in self.refinement_missions:
            target = mission.refine_gear
            if (
                refinement is None
                or not set(target.item_ids).issubset(refinement.eligible_item_ids)
                or target.level > 1 + len(refinement.ladder)
            ):
                raise ValueError(f"Mission {mission.mission_id} requires a supported refinement rank and items")
        self.festivals = resolve_festivals(self.bag, world.settings.events)
        self.pneuma = global_pneuma.enabled(self.missions, self.bag)
        self.reputation = self.bag is not None and any(
            item.restore_resource == "reputation" for item in self.bag.items.values()
        )
        self.fate_charms = None
        if fate_charms is not None:
            if not self.fate_presets:
                raise ValueError("Fate charms require enabled presets")
            self.fate_charms = global_fate_charms.CharmProfile.parse(
                fate_charms, self.bag, self.eidolon_missions, quests=self.missions
            )
        self.native_fate_operations = (
            self.fate_charms is not None
            and self.fate_charms.native_wire
            and (self.fate_min_level or 0) >= global_fate_charms.GLOBAL_FATE_LEVEL
        )
        self.native_fate_deployments = bool(
            self.native_fate_operations
            and self.fate_charms.companion_rates
            and self.fate_charms.companion_rates.keys() <= self.eidolon_roster.keys()
        )
        if guild_horn_item_id is not None and (self.bag is None or guild_horn_item_id not in self.bag.items):
            raise ValueError("Paid Guild Horn item is missing from the backpack catalogue")
        if loudspeaker_item_id is not None and (self.bag is None or loudspeaker_item_id not in self.bag.items):
            raise ValueError("Loudspeaker item is missing from the backpack catalogue")
        self.loudspeaker_item_id = loudspeaker_item_id
        if self.card_formation is not None and self.card_formation.upgrade_material_id is not None:
            material = self.bag.items.get(self.card_formation.upgrade_material_id) if self.bag is not None else None
            if material is None:
                raise ValueError("Card upgrades require a configured backpack material")
        achievement_level_records = (
            self.automatic_progression.achievement_level_records if self.automatic_progression is not None else ()
        )
        self.achievement_reward_requests = {
            entry.record_id: entry for entry in achievement_level_records if entry.reward is not None or entry.silver
        }
        self.achievement_point_rewards = (
            self.automatic_progression.achievement_point_rewards if self.automatic_progression is not None else {}
        )
        achievement_items = {entry.reward[0] for entry in achievement_level_records if entry.reward is not None}
        achievement_items.update(
            item_id for entry in self.achievement_point_rewards.values() for item_id, _ in entry.items
        )
        if achievement_items and (self.bag is None or not achievement_items <= self.bag.items.keys()):
            raise ValueError("Achievement rewards require items configured for the backpack")
        self.meridians = global_meridians.parse_profile(meridians, self.bag)
        self.costumes_enabled = self.bag is not None and any(
            item.costume is not None for item in self.bag.items.values()
        )
        self.costume_visuals = (
            {item.costume: item.costume_visual for item in self.bag.items.values() if item.costume_visual is not None}
            if self.costumes_enabled
            else {}
        )
        if self.costume_visuals and self.costume_visuals.keys() != {
            item.costume for item in self.bag.items.values() if item.costume is not None
        }:
            raise ValueError("An authored costume profile requires a visual ID for every costume")
        self.has_charming_youth = (
            self.costume_visuals.get(global_costumes.CHARMING_YOUTH) == global_costumes.CHARMING_YOUTH_VISUAL
        )
        self.dye_depot_enabled = global_costumes.dye_depot_enabled(self.bag)
        self.wardrobe_enabled = self.costumes_enabled or (self.bag is not None and self.bag.mount_skins_enabled)
        self.starplate = global_starplate.Starplate.parse(starplate, self.bag)
        self.daily_sign_in = global_daily_sign_in.parse_daily_sign_in(daily_sign_in, self.bag)
        self.new_server_gift = (
            gifts.NewServerGift.parse(new_server_gift, self.bag) if new_server_gift is not None else None
        )
        attack_base = self.bag.physical_attack_base if self.bag is not None else None
        refinement = self.bag.refinement if self.bag is not None else None
        if refinement is not None and refinement.physical_attack_bonus_by_rank:
            for item_id in refinement.eligible_item_ids:
                weapon = self.bag.equipment.get(item_id)
                if attack_base is None or weapon is None or weapon.slot != WEAPON_SLOT:
                    raise ValueError("Refinement physical attack requires a base range and a supported weapon")
                if (
                    attack_base[1] + weapon.physical_attack_bonus[1] + max(refinement.physical_attack_bonus_by_rank)
                    > MAX_STAT
                ):
                    raise ValueError("The refined physical attack range is out of bounds")
        self.has_fixed_weapon_attack = (
            attack_base is not None
            and attack_base[0] == attack_base[1]
            and all(
                rule.physical_attack_bonus[0] == rule.physical_attack_bonus[1] for rule in self.bag.equipment.values()
            )
        )
        self.gem_socket = self.bag.gem_socket if self.bag is not None else None
        self.native_role_socket = self.gem_socket is not None and self.gem_socket.native_role_slot
        if self.gem_socket is not None:
            socket_equipment = self.bag.equipment.get(self.gem_socket.item_id)
            if socket_equipment is None:
                raise ValueError("Gem socket requires a supported equipment item")
            if socket_bonus := self.gem_socket.physical_attack_bonus:
                if attack_base is None or socket_equipment.slot != WEAPON_SLOT:
                    raise ValueError("Gem socket physical attack requires a base range and a supported weapon")
                rank_bonus = 0
                if refinement is not None and self.gem_socket.item_id in refinement.eligible_item_ids:
                    rank_bonus = max(refinement.physical_attack_bonus_by_rank, default=0)
                if attack_base[1] + socket_equipment.physical_attack_bonus[1] + rank_bonus + socket_bonus > MAX_STAT:
                    raise ValueError("The socketed physical attack range is out of bounds")
        self.chat_frame = self.bag is not None and self.bag.chat_frame
        if self.chat_frame:
            item = self.bag.items.get(global_chat_frames.CHAT_FRAME_ITEM)
            if (
                world_chat_cooldown is None
                or item is None
                or item.restore_resource is not None
                or item.wallet_credit is not None
                or item.mount_skin is not None
            ):
                raise ValueError("Chat frames require World chat and the dedicated unlock item in the backpack")
        if account_storage_slots is not None and (self.bag is None or not positive_item_integer(account_storage_slots)):
            raise ValueError("Account storage needs a backpack and a positive capacity")
        self.account_storage_slots = account_storage_slots
        if guild_storage_slots is not None and (self.bag is None or not positive_item_integer(guild_storage_slots)):
            raise ValueError("Guild storage needs a backpack and a positive capacity")
        self.guild_storage_slots = guild_storage_slots
        craft, item_combine = complete_craft(world.settings.craft, craft, item_combine)
        self.item_combine = parse_item_combine(item_combine, self.bag)
        self.decomposition = global_decompose.resolve_decomposition(self.bag, world.settings.craft.decompose)
        self.sacred_books = global_sacred_books.parse_sacred_books(sacred_books, self.bag)
        if sacred_book_first_slot_level is not None and (
            not self.sacred_books or not positive_item_integer(sacred_book_first_slot_level)
        ):
            raise ValueError("The first Sacred Book slot needs a book profile and a positive level")
        self.sacred_book_first_slot_level = sacred_book_first_slot_level
        resolve = self.sacred_books.get(global_sacred_books.RESOLVE_ID)
        self.resolve_equip_bonus = resolve is not None and resolve.equip_physical_bonus
        if self.resolve_equip_bonus and (sacred_book_first_slot_level is None or attack_base is None):
            raise ValueError("Resolve Equip bonuses require the first slot and a physical attack base")
        self.kitbag_items = kitbag_items
        if kitbag_items is not None and (
            self.bag is None or not (DEFAULT_BACKPACK_SLOTS <= self.bag.slots <= MAX_BACKPACK_SLOTS_WITH_KITBAG)
        ):
            raise ValueError(
                f"Knapsack requires a regular backpack capacity between {DEFAULT_BACKPACK_SLOTS} "
                f"and {MAX_BACKPACK_SLOTS_WITH_KITBAG}"
            )
        self.artifacts = ArtifactPack.parse(artifacts, self.bag)
        self.talismans = global_talismans.parse_profile(talismans, self.bag, self.level_limits)
        self.depot = depot
        self.craft = parse_craft(craft, self.bag)
        self.craft_lock = Lock()
        self.guild_training = global_guild_training.parse_training(guild_training)
        if self.craft is not None and self.craft.rank_up is not None:
            self.starting_contribution = self.craft.rank_up.starting_contribution
        else:
            self.starting_contribution = 0 if self.guild_training is not None else None
        self.constellation = global_constellation.Constellation.parse(constellation, self.bag)
        bag_items = self.bag.items if self.bag is not None else {}
        validate_mission_rewards(self.missions, self.bag, delivery=world.settings.economy.delivery.get("reward", "bag"))
        self.shop = parse_shop(shop, self.bag, offers=world.settings.economy.shop)
        self.common_limit_shop = limited_shop.parse_common_limit_shop(common_limit_shop, self.bag)
        self.limit_shop = global_limit_shop.parse_limit_shop(limit_shop, self.bag)
        self.mall = parse_mall(mall, self.bag)
        self.exchange = parse_exchange(exchange, self.bag)
        ingot_rate = world.settings.economy.silver_per_ingot
        self.currency_exchange = global_currency_exchange.parse_profile(currency_exchange, silver_per_ingot=ingot_rate)
        self.token_shop = parse_token_shop(token_shop, self.bag)
        if chat_energy is None and world.settings.game.world_energy is not None:
            chat_energy = {"world_cost": world.settings.game.world_energy}
        self.chat_energy = ChatEnergy.model_validate({} if chat_energy is None else chat_energy)
        self.activeness = parse_activeness(activeness, self.bag)
        if self.activeness is not None and (world_chat_cooldown is not None or bigworld_chat is not None):
            self.activeness = replace(self.activeness, chat_energy=self.chat_energy)
        if self.daily_sign_in and self.daily_sign_in.late_sign_in and self.activeness is None:
            raise ValueError("Late Sign-in requires an authored Activeness profile")
        self.recharge_catalog = recharge_catalog
        self.vouchers = lab_vouchers.parse_vouchers(vouchers)
        self.test_recharges = lab_test_recharges.parse_test_recharges(test_recharges, self.bag)
        self.weekly_recharge = self.test_recharges.weekly_bonus if self.test_recharges is not None else None
        global_auction.validate_bid_settings(test_bid_credits, test_guild_auction, test_guild_auction_membership_24h)
        self.test_bid_credits = test_bid_credits
        self.test_guild_auction = test_guild_auction
        self.test_guild_auction_membership_24h = test_guild_auction_membership_24h
        self.system_market = parse_system_market(system_market, self.bag)
        self.market = parse_market_lab(
            market, self.bag, silver_per_ingot=ingot_rate, stall_commission=world.settings.economy.stall_commission
        )
        self.last_market_review = None
        self.last_ground_review = None
        self.timed_ground_items = False
        self.public_ground_items = (
            self.scene_players and self.bag is not None and world.settings.game.pickup_protection_seconds is not None
        )
        self.auction = global_auction.parse_auction(auction, self.bag, tables=auction_tables)
        profiles = (scene, *extra_scenes)
        grants = {
            "auction": self.test_bid_credits is not None and self.bag is not None,
            "event": self.festivals,
            "reward": self.daily_sign_in
            or self.new_server_gift
            or achievement_items
            or self.activeness
            or self.weekly_recharge
            or tournament_lottery
            or any(
                (admission := profile.practice_admission) and admission.battle and admission.battle.reward
                for profile in profiles
            )
            or any(profile.practice_flight and profile.practice_flight.tutorial_reward for profile in profiles)
            or any(profile.copy_reward for profile in profiles)
            or any(mission.items or mission.profession_items for mission in self.missions.values()),
            "craft": self.craft or self.item_combine or self.decomposition,
            "purchase": any(
                (self.shop, self.limit_shop, self.common_limit_shop, self.exchange, self.mall, self.token_shop)
            ),
        }
        item_mail = any(
            enabled and world.settings.economy.delivery.get(key, "bag") != "bag" for key, enabled in grants.items()
        )
        if mail is None and (self.market is not None or self.auction is not None or item_mail):
            mail = []
        self.mail = parse_mail(mail, self.bag, int(world.clock()))
        self.wallet_defaults = store_balances(
            bag=self.bag,
            shop=self.shop,
            common_limit_shop=self.common_limit_shop,
            limit_shop=self.limit_shop,
            market=self.market,
            mall=self.mall,
            token_shop=self.token_shop,
            auction=self.auction,
            exchange=self.exchange,
        )
        if self.currency_exchange is not None:
            for source, target in self.currency_exchange.rates:
                self.wallet_defaults.setdefault(source, 0)
                self.wallet_defaults.setdefault(target, 0)
        if (
            self.mail is not None
            or self.new_server_gift
            or self.talismans
            or any(quest.silver or quest.pay_silver for quest in self.missions.values())
            or any(entry.silver for entry in achievement_level_records)
            or (self.daily_sign_in and any(reward.silver for reward in self.daily_sign_in.rewards))
        ):
            self.wallet_defaults.setdefault(SILVER_COIN, 0)
        self.practice, self.practice_xiu_zhen = global_practice.parse_profile(
            practice, breakthrough_bonus=world.settings.game.breakthrough_bonus
        )
        self.practice_cleared_scenes = {}
        if self.practice_xiu_zhen is not None and (scenes := practice["xiu_zhen"].get("cleared_scenes")):
            self.practice_cleared_scenes[self.practice_xiu_zhen[0]] = global_practice.cleared_scene_snapshot(scenes)
        self.practice_breakthroughs = {
            rule.stage: rule for node in self.practice.values() for rule in node.breakthroughs
        }
        if self.practice or self.starting_contribution is not None:
            self.wallet_defaults.setdefault(SILVER_COIN, 0)
        if self.mail is not None or self.vouchers is not None or self.test_recharges is not None:
            self.wallet_defaults.setdefault(BOUND_INGOTS, 0)
        for item in bag_items.values():
            if self.pneuma and item.auto_use_category == AUTO_USE_A_SHARDS and item.pneuma_color == 4:
                self.wallet_defaults.setdefault(SOULDUST, 0)
            if item.wallet_credit is not None:
                self.wallet_defaults.setdefault(item.wallet_credit[0], 0)
        if any(book.compose or book.upgrade and book.upgrade.silver_cost for book in self.sacred_books.values()):
            self.wallet_defaults.setdefault(SILVER_COIN, 0)
        if self.constellation is not None and any(slot.silver_cost for slot in self.constellation.slots.values()):
            self.wallet_defaults.setdefault(SILVER_COIN, 0)
        if self.artifacts is not None and any(
            artifact.sync_cost or artifact.upgrade_material and artifact.upgrade_material.silver_cost
            for artifact in self.artifacts.artifacts.values()
        ):
            self.wallet_defaults.setdefault(SILVER_COIN, 0)
        self.world_chat_cooldown = world_chat_cooldown
        self.guild_horn = guild_horn or guild_horn_item_id is not None
        self.guild_horn_item_id = guild_horn_item_id
        self.homestead_map = homestead_map
        self.has_group_copy_results = any(profile.copy_progress for profile in profiles)
        self.has_cuju_round = any(
            profile.class_id == CUJU_SCENE and profile.ball_round_id is not None for profile in profiles
        )
        if not scene_players and any(profile.share_experience for profile in profiles):
            raise ValueError("Shared experience requires scene players")
        if any(profile.party_ground_loot for profile in profiles) and (self.bag is None or not scene_players):
            raise ValueError("Party ground loot requires a Bag and scene players")
        self.has_duels = any(profile.duel is not None for profile in profiles)
        if self.has_duels and not scene_players:
            raise ValueError("Global duels require scene players")
        if not scene_players and any(profile.practice_pet is not None for profile in profiles):
            raise ValueError("Practice pets require scene players")
        if any(
            (pet := profile.practice_pet) is not None
            and pet.food is not None
            and (self.bag is None or pet.food.item_id not in self.bag.items)
            for profile in profiles
        ):
            raise ValueError("Practice pet food requires the configured backpack item")
        tame_targets = [
            (profile.class_id, pet.tame_target_id)
            for profile in profiles
            if (pet := profile.practice_pet) is not None and pet.tame_target_id is not None
        ]
        self.has_practice_tames = bool(tame_targets)
        self.tame_profiles = {
            (pet.role_id, pet.data_id): pet
            for profile in profiles
            if (pet := profile.practice_pet) is not None and pet.tame_target_id is not None
        }
        self.scenes = {profile.class_id: profile for profile in profiles}
        if issues := mount_ride_issues(self.missions, self.bag, self.scenes):
            raise ValueError(issues[0])
        admissions, copy_destinations, self.visit_maps = scene_instance_routes(self.scenes, self.missions)
        self.public_lines = WeakValueDictionary()
        self.public_lines_lock = Lock()
        self.pending_line_switches = {}
        tower = self.scenes.get(global_heavenfall.SCENE)
        self.heavenfall_tower = tower if tower is not None and tower.heavenfall_start else None
        phoenix = self.scenes.get(global_phoenix.SOURCE)
        self.phoenix_readiness = None
        if phoenix is not None and phoenix.phoenix_readiness:
            destination = self.scenes.get(global_phoenix.DESTINATION)
            if not scene_players or destination is None:
                raise ValueError("Phoenix readiness requires scene players and a registered scene 43")
            admission = phoenix.phoenix_admission_roles or phoenix.party_instance_size
            if admission and (destination.exit_to != phoenix.class_id or scene is destination):
                raise ValueError("Phoenix admission requires a separate scene 43 with an exit to scene 6")
            if (
                admission
                and destination.copy_reward is not None
                and destination.copy_reward["role_ids"] != "participants"
                and set(destination.copy_reward["role_ids"]) != set(phoenix.phoenix_admission_roles)
            ):
                raise ValueError("Phoenix reward recipients must match the admitted roster")
            self.phoenix_readiness = global_phoenix.Readiness(
                phoenix.phoenix_admission_roles, phoenix.party_instance_size
            )
        self.group_admission = bool(self.phoenix_readiness and self.phoenix_readiness.party_size)
        if phoenix is not None:
            for floor_id in phoenix.party_floors:
                floor = self.scenes.get(floor_id)
                if (
                    floor is None
                    or floor is scene
                    or floor.exit_to != phoenix.class_id
                    or floor.start_professions
                    or floor.copy_deadline is not None
                    or floor.practice_admission is not None
                ):
                    raise ValueError("A group floor requires a separate map with an exit to the original world")
        if issues := practice_group_route_issues(self.scenes, admissions, self.visit_maps):
            raise ValueError(issues[0])
        self.copy_rosters = {}
        self.visit_rooms = WeakValueDictionary()
        self.visit_rooms_lock = Lock()
        if self.phoenix_readiness is not None and self.phoenix_readiness.admission_roles:
            self.copy_rosters[global_phoenix.DESTINATION] = frozenset(self.phoenix_readiness.admission_roles)
        for profile in profiles:
            live_reward = profile.copy_reward is not None and profile.copy_reward["role_ids"] == "participants"
            live_room = self.group_admission and profile.class_id == global_phoenix.DESTINATION
            if live_reward and not live_room:
                raise ValueError("A participant reward requires a group admission destination")
            if not any(portal.uses_copy_progress for portal in profile.mission_portals):
                continue
            if profile.copy_reward is not None and not live_reward:
                self.copy_rosters[profile.class_id] = frozenset(profile.copy_reward["role_ids"])
            if not live_room and profile.class_id not in self.copy_rosters:
                raise ValueError("A shared portal requires an explicit copy roster")
        if any(
            profile.copy_reward is not None
            and (self.bag is None or profile.copy_reward["item_id"] not in self.bag.items)
            for profile in profiles
        ):
            raise ValueError("Group-copy rewards require items configured for the backpack")
        validate_home(home_scene, home_min_level, self.scenes, self.bag)
        self.home_scene = home_scene
        self.home_min_level = home_min_level or (1 if home_scene is not None else OPEN_HOME_LEVEL)
        self.has_practice_flight = any(profile.practice_flight is not None for profile in profiles)
        flight_rewards = [
            profile.practice_flight.tutorial_reward
            for profile in profiles
            if profile.practice_flight is not None and profile.practice_flight.tutorial_reward is not None
        ]
        if any(
            self.bag is None or reward.item_id not in self.bag.items or reward.mission_id not in self.missions
            for reward in flight_rewards
        ):
            raise ValueError("Flight tutorial rewards require a configured mission and backpack item")
        reserved = {reward.item_id for reward in flight_rewards}
        if self.artifacts:
            reserved.update(self.artifacts.acquisitions)
        if self.meridians:
            reserved.add(self.meridians.page_item_id)
        if self.bag and self.bag.reward_box:
            reserved.add(self.bag.reward_box.item_id)
        if self.chat_frame:
            reserved.add(global_chat_frames.CHAT_FRAME_ITEM)
        if self.pneuma:
            reserved.add(global_pneuma.SNOWFOX_ITEM)
        self.practice_pills = global_practice.pill_rules(self.practice_breakthroughs.values(), bag_items, reserved)
        self.has_flight_tutorial = bool(flight_rewards)
        self.flight_activations = {
            profile.class_id: flight
            for profile in profiles
            if (flight := profile.practice_flight) is not None
            and flight.tutorial_reward is not None
            and flight.tutorial_reward.fashion_base_id is not None
        }
        self.wardrobe_enabled = self.wardrobe_enabled or bool(self.flight_activations)
        self.has_fast_flight = any(
            scene.practice_flight is not None and scene.practice_flight.fast_step_limit is not None
            for scene in profiles
        )
        if len(self.scenes) != len(profiles):
            raise ValueError("Duplicate scene class")
        wedding_sources = [profile for profile in profiles if profile.wedding_scene_class is not None]
        self.wedding_route = None
        if wedding_sources:
            source = wedding_sources[0]
            venue = self.scenes.get(source.wedding_scene_class)
            if (
                len(wedding_sources) != 1
                or venue is None
                or venue.exit_to != source.class_id
                or not self.partnership_snapshots
            ):
                raise ValueError("Wedding admission requires one partnership-enabled route with a matching exit")
            if venue.practice_flight is not None or venue.practice_jump:
                raise ValueError("Wedding venues require a scene that supports reservation instances")
            if source.wedding_booking_guest_id is not None and not scene_players:
                raise ValueError("Free wedding booking requires visible scene players")
            self.wedding_route = source, venue
        if any(profile.exit_to is not None and profile.exit_to not in self.scenes for profile in profiles):
            raise ValueError("Scene exit destination is missing from the game profiles")
        maze = self.scenes.get(MAZE_SCENE_CLASS)
        if any(
            profile.practice_maze
            and (profile.exit_to is not None or profile is maze or maze is None or maze.exit_to != profile.class_id)
            for profile in profiles
        ):
            raise ValueError("Practice maze requires one world entry and a maze scene with the matching exit")
        self.maze_phase_checkpoint = maze.maze_phase_checkpoint if maze is not None else None
        if any(
            admission.scene_class == origin or admission.scene_class not in self.scenes
            for origin, admission in admissions.items()
        ):
            raise ValueError("Practice admission requires a different registered destination scene")
        self.match_lobbies = {}
        self.cuju_lobby = None
        self.party_matches = None
        for origin, admission in admissions.items():
            arena = self.scenes[admission.scene_class]
            if arena.extra_lines:
                raise ValueError("A practice admission destination cannot have public lines")
            if (
                admission.battle is not None
                and admission.battle.spawn_at_home
                and any(
                    not arena.accepts_saved_position(army.home, arena.ground_profile)
                    for army in admission.battle.armies
                )
            ):
                raise ValueError("Practice army homes must be valid entry positions in the arena")
            if admission.use_active_round:
                if (
                    arena.ball_round_id is not None
                    or arena.exit_to != origin
                    or arena is scene
                    or sum(a.scene_class == CUJU_SCENE for a in admissions.values()) != 1
                ):
                    raise ValueError("Active Cuju rounds require a dedicated arena returning to its lobby")
                if admission.match_parties:
                    if not self.scene_players:
                        raise ValueError("Party matches require visible scene players")
                    self.party_matches = global_party_matches.PartyMatches()
                self.cuju_lobby = self.scenes[origin]
                self.has_cuju_round = True
            if (
                admission.use_active_round
                or admission.battle is not None
                or (arena.class_id == CUJU_SCENE and arena.ball_round_id is not None)
            ):
                self.match_lobbies.setdefault(arena.class_id, {})[origin] = self.scenes[origin]
        if not self.has_cuju_round and any(profile.shoot_at_opposing_goal for profile in profiles):
            raise ValueError("Assisted shots require a fixed or active round")
        self.practice_battles = {
            admission.scene_class: admission for admission in admissions.values() if admission.battle is not None
        }
        admission_counts = Counter(admission.scene_class for admission in admissions.values())
        if any(admission_counts[scene_class] != 1 for scene_class in self.practice_battles):
            raise ValueError("A practice battle requires a dedicated destination scene")
        for profile in profiles:
            if profile.start_professions and (
                profile.class_id in self.match_lobbies
                or (self.wedding_route is not None and profile is self.wedding_route[1])
            ):
                raise ValueError(f"Invalid starting scene {profile.class_id}")
        self.start_scenes = starting_routes(scene, self.scenes, self.missions)
        if scene.arrival_only or any(
            profile.arrival_only
            and (
                profile.class_id in self.visit_maps
                or profile.class_id in admission_counts
                or self.scenes.get(profile.exit_to) is None
                or self.scenes[profile.exit_to].arrival_only
            )
            for profile in profiles
        ):
            raise ValueError("A private arrival scene requires an ordinary exit and no competing admission")
        for profile in profiles:
            if issue := global_jump.landing_issue(profile.jump_landing, self.missions, self.scene_players):
                raise ValueError(f"Scene {profile.class_id} jump landing: {issue}")
        self.pickup_quests = {}
        self.arrival_quests = {}
        self.arrival_walk_quests = {}
        self.arrival_defeat_quests = {}
        self.arrival_report_quests = {}
        self.copy_event_quests = {}
        self.copy_battle_missions = {}
        self.copy_leave_positions = {}
        for profile in profiles:
            if profile.exit_position is not None:
                profile.validate_exit(self.scenes[profile.exit_to])
                self.copy_leave_positions[profile.class_id] = profile.exit_position
        for quest in self.missions.values():
            if quest.pickup_prerequisite is not None:
                validate_pickup_scene(quest, self.scenes)
                self.pickup_quests[quest.pickup_prerequisite.pickup_mission_id] = quest
            if quest.transfers_on_accept:
                validate_transfer_scene(quest, self.scenes)
                if (
                    quest.public_transfer
                    and quest.npc.scene_class in admission_counts.keys() | copy_destinations | self.visit_maps
                ):
                    raise ValueError("A public delivery cannot start inside a restricted scene")
                if (
                    quest.scene_class in admission_counts.keys() | copy_destinations | self.visit_maps
                    or home_scene is not None
                    and quest.scene_class == home_scene.class_id
                    or self.wedding_route is not None
                    and self.scenes[quest.scene_class] is self.wedding_route[1]
                ):
                    raise ValueError("A quest transfer destination cannot have separate admission")
            if quest.arrival_scene is not None:
                validate_arrival_scene(quest, self.scenes)
                self.arrival_quests.setdefault(quest.arrival_scene, []).append(quest)
            if quest.turn_in_on_move:
                validate_arrival_walk(quest, self.scenes)
                self.arrival_walk_quests.setdefault(quest.scene_class, []).append(quest)
            if quest.arrival_report:
                validate_arrival_walk(quest, self.scenes)
                self.arrival_report_quests.setdefault(quest.scene_class, []).append(quest)
            if quest.turn_in_on_defeat:
                validate_arrival_defeat(quest, self.scenes)
                self.arrival_defeat_quests.setdefault(quest.scene_class, []).append(quest)
            if quest.enter_scene_on_turn_in is not None:
                destination = self.scenes.get(quest.enter_scene_on_turn_in)
                if destination is None or not destination.accepts_turn_in_from(quest.scene_class):
                    raise ValueError("Interaction destination must return to the mission scene")
            register_copy_route(quest, self.scenes, self.copy_event_quests, self.copy_leave_positions)
        if self.depot is not None and (
            self.bag is None
            or not any(npc.data_id in self.depot.npc_radii for profile in profiles for npc in profile.npcs)
        ):
            raise ValueError("The personal Depot requires a backpack and a scene NPC with a Depot dialogue")
        self.restricted_recovery_maps = admission_counts.keys() | copy_destinations | self.visit_maps
        if home_scene is not None:
            self.restricted_recovery_maps.add(home_scene.class_id)
        self.airbus = parse_airbus(
            airbus, self.scenes, self.missions, admission_scenes=admission_counts.keys() | copy_destinations
        )
        self.tournament_lottery = None
        if tournament_lottery is not None:
            if (
                not isinstance(tournament_lottery, dict)
                or tournament_lottery.keys() != {"scene_class", "radius", "stone_id"}
                or not positive_item_integer(tournament_lottery["scene_class"])
                or type(tournament_lottery["radius"]) not in (int, float)
                or not 0 < tournament_lottery["radius"] < math.inf
                or not positive_item_integer(tournament_lottery["stone_id"])
                or self.bag is None
                or tournament_lottery["stone_id"] not in self.bag.items
            ):
                raise ValueError("Tournament lottery requires a scene, positive radius and configured backpack item")
            lottery_scene = self.scenes.get(tournament_lottery["scene_class"])
            if lottery_scene is None or not any(npc.data_id == CONRAD_NPC for npc in lottery_scene.npcs):
                raise ValueError("Tournament lottery requires Conrad in the configured scene")
            self.tournament_lottery = dict(tournament_lottery)
        if self.market is not None:
            self.market.validate_entrance(self.scenes)
        self.auto_probe_role_id = self.empty_probe_skills_role_id = None
        if isinstance(combat, dict) and "auto_probe" in combat:
            probe = combat["auto_probe"]
            if (
                not isinstance(probe, dict)
                or probe.keys() != {"role_id", "empty_skills"}
                or not positive_item_integer(probe["role_id"])
                or type(probe["empty_skills"]) is not bool
            ):
                raise ValueError("An Auto probe requires an authored role_id and an empty_skills boolean")
            self.auto_probe_role_id = probe["role_id"]
            if probe["empty_skills"]:
                self.empty_probe_skills_role_id = self.auto_probe_role_id
            combat = {key: value for key, value in combat.items() if key != "auto_probe"}
        self.attacks, self.combat_targets, self.skill_bars = parse_combat(
            combat, self.scenes, self.missions, loot=world.settings.loot
        )
        self.relocated_contacts = {}
        for quest in self.missions.values():
            if not quest.move_recipient:
                continue
            city = self.scenes[quest.scene_class]
            recipient = quest.turn_in_npc
            matches = [npc for npc in city.npcs if npc.data_id == recipient.data_id]
            key = (city.class_id, recipient.data_id)
            if (
                len(matches) != 1
                or key in self.relocated_contacts
                or (city.class_id, matches[0].server_id) in self.combat_targets
                or matches[0].recovery_silver is not None
                or matches[0].position[::2] == recipient.area.position[::2]
                or not city.reaches_objective(recipient.area.position, recipient.area)
            ):
                raise ValueError(f"Invalid relocation for mission {quest.mission_id}")
            self.relocated_contacts[key] = (quest, matches[0])
        if any(
            bar.reset_item_id is not None and (self.bag is None or bar.reset_item_id not in self.bag.items)
            for bar in self.skill_bars.values()
        ):
            raise ValueError("Skill reset requires the configured backpack item")
        self.practice_scoring = {
            scene_class: admission
            for scene_class, admission in self.practice_battles.items()
            if admission.battle.score_target is not None
        }
        self.practice_battle_conflicts = set()
        for admission in self.practice_battles.values():
            if rule := admission.auction_reward:
                item = rule["item_id"]
                if (
                    not self.test_guild_auction
                    or not self.bag
                    or not guild_storage_eligible(self.bag, item)
                    or self.bag.items[item].bound
                    or (not rule["exclusive"] and not self.guild_storage_slots)
                ):
                    raise ValueError("Guild reward needs bidding, an unbound item and storage for public lots")
            reward = admission.battle.reward
            if reward is not None and (
                admission.battle.score_target is None or self.bag is None or reward["item_id"] not in self.bag.items
            ):
                raise ValueError("A practice battle reward requires a scoring target and a configured bag item")
        for scene_class, admission in self.practice_scoring.items():
            target = self.combat_targets.get((scene_class, admission.battle.score_target))
            if not scene_players or target is None or target.shared_respawn_ms is not None:
                raise ValueError("Practice scoring requires scene players and a personal combat target")
        if any(
            scene_class in self.copy_event_quests or (scene_class, target_id) in self.combat_targets
            for scene_class, target_id in tame_targets
        ):
            raise ValueError("Practice pet tame targets must be static scene NPCs")
        self.has_practice_counter_buffs = any(target.practice_counter_buff for target in self.combat_targets.values())
        self.has_practice_upgrades = any(bar.practice_upgrades for bar in self.skill_bars.values())
        if self.has_practice_upgrades:
            self.wallet_defaults.setdefault(SILVER_COIN, 0)
        self.shared_targets = {}
        for (scene_class, actor_id), target in self.combat_targets.items():
            if self.scenes[scene_class].arrival_only:
                quest = self.missions.get(target.requires_mission)
                actor = next(npc for npc in self.scenes[scene_class].npcs if npc.server_id == actor_id)
                if (
                    target.shared_respawn_ms is not None
                    or quest is None
                    or not quest.turn_in_on_defeat
                    or quest.scene_class != scene_class
                    or quest.loot.npc_data_id != actor.data_id
                ):
                    raise ValueError("A private arrival combat target requires its exact defeat mission")
            if target.shared_respawn_ms is None:
                continue
            if not self.scene_players or scene_class in self.copy_event_quests:
                raise ValueError("Shared combat targets require an authored scene with scene observers and no script")
            for drop in target.victory_drop_options():
                item = self.bag.items.get(drop.item_id) if self.bag is not None else None
                if item is None or item.pickup_bound is None or drop.quantity > item.max_stack:
                    raise ValueError("A victory drop requires a pickup-enabled bag item and a valid stack size")
            self.shared_targets.setdefault(scene_class, {})[actor_id] = target
        abyssal_tickets = {profile.abyssal_ticket_item for profile in profiles} - {None}
        if len(abyssal_tickets) > 1 or (
            abyssal_tickets and (self.bag is None or not abyssal_tickets.issubset(self.bag.items))
        ):
            raise ValueError("Ticketed Abyssal rooms require the same configured backpack item")
        self.abyssal_ticket_item = next(iter(abyssal_tickets), None)
        self.abyssal_origins = {profile.exit_to for profile in profiles if profile.abyssal_event_id is not None}
        for profile in profiles:
            if profile.abyssal_start_scene is not None:
                room = self.scenes.get(profile.abyssal_start_scene)
                if room is None or not room.abyssal_start or room.exit_to != profile.class_id:
                    raise ValueError("An Abyssal start scene must select an enabled room returning to this scene")
            if profile.abyssal_start and (
                profile.class_id in self.shared_targets or profile.class_id in self.copy_event_quests
            ):
                raise ValueError("Abyssal entry requires private targets and independent progress")
            floor = profile.solo_floor
            if floor is None:
                continue
            if (
                profile.class_id in self.shared_targets
                or profile.class_id in self.copy_event_quests
                or (floor.doors and (profile.class_id, floor.boss_id) not in self.combat_targets)
            ):
                raise ValueError("A solo floor requires private targets and a configured boss for doors")
            for door in floor.doors:
                destination = self.scenes.get(door.scene_class)
                if (
                    destination is None
                    or destination.solo_floor is None
                    or destination.solo_floor.layer != floor.layer + 1
                ):
                    raise ValueError("A solo floor door must lead to the next layer")
        if any(
            profile.copy_deadline is not None
            and profile.class_id not in self.shared_targets
            and profile.solo_floor is None
            and not profile.abyssal_start
            for profile in profiles
        ):
            raise ValueError("A copy deadline requires shared combat targets")
        for profile in profiles:
            for portal in profile.mission_portals:
                if portal.active_defeats is not None and portal.active_defeats >= len(
                    self.shared_targets[profile.class_id]
                ):
                    raise ValueError("An active portal requires at least one remaining target")
        for quest in self.missions.values():
            if quest.turn_in_on_defeat:
                scene = self.scenes[quest.scene_class]
                actors = [
                    actor
                    for actor in scene.npcs
                    if actor.data_id == quest.loot.npc_data_id
                    and (target := self.combat_targets.get((scene.class_id, actor.server_id))) is not None
                    and target.requires_mission == quest.mission_id
                    and target.shared_respawn_ms is None
                ]
                if len(actors) * quest.loot.per_defeat < quest.loot.count:
                    raise ValueError(f"Mission {quest.mission_id} lacks its private defeat targets")
                self.copy_battle_missions.setdefault(scene.class_id, set()).add(quest.mission_id)
            copy = quest.copy_scene
            if copy is None or not copy.defeat_targets:
                continue
            self.copy_battle_missions.setdefault(copy.scene_class, set()).add(quest.mission_id)
            if gaps := copy_victory_gaps(
                quest,
                self.scenes[copy.scene_class],
                self.combat_targets,
                scripted_quest=self.copy_event_quests.get(copy.scene_class),
            ):
                raise ValueError("; ".join(gaps))
        if self.activeness is not None:
            rule = self.activeness.rule
            if rule.mission_id is not None:
                quest = self.missions.get(rule.mission_id)
                if quest is None or quest.copy_scene is None or not quest.copy_scene.defeat_targets:
                    raise ValueError("The Activeness copy completion must name an authored combat copy mission")
            elif rule.scene_class is not None:
                entrance = self.scenes.get(rule.scene_class)
                if entrance is None or not entrance.requires_solo_admission:
                    raise ValueError("The Activeness solo admission must name a configured first floor")
            elif not any(
                npc.data_id == rule.npc_data_id and (profile.class_id, npc.server_id) in self.combat_targets
                for profile in profiles
                for npc in profile.npcs
            ):
                raise ValueError("The Activeness defeat NPC must be an authored combat target")
        if self.shop is not None:
            self.shop.validate_vendor(self.scenes)
        self.world_id = world_id
        self.name_groups = global_character_names.read_name_table(random_names) if random_names else None
        self.registry = registry
        self.send_mask = send_mask
        self.connections = set()
        self.connections_lock = Lock()
        self.world_chat_links_lock = Lock()
        self.world_chat_links = {}
        self.next_world_chat_link_index = 1
        self.voice_indices = count(1)
        self.partnership_divorce_requests = {}
        self.partnership_divorce_lock = Lock()
        self.practice_score_lock = Lock()
        self.duels = global_duels.Duels()
        self.team_lock = self.world.team_lock
        self.team_invites = {}
        self.guild_signups = {}
        self.team_join_requests = {}
        self.team_invite_signs = count(secrets.randbelow(global_party.INT32_MAX) + 1)
        self.next_heartbeat = monotonic() + HEARTBEAT_SECONDS
        self.tickets = {}
        self.tickets_lock = Lock()
        self.cdn_address = ""
        self.chat_relay = None
        super().__init__(("127.0.0.1", port), GameHandler)
        try:
            profile = self.bigworld_chat
            if profile and profile.relay_directory and profile.server_level >= profile.minimum_server_level:
                self.chat_relay = global_bigworld_chat.LocalRelay(profile.relay_directory, world_id, profile.peers)
            startup = self.world.transaction(write=True) if startup_database is None else nullcontext(startup_database)
            with startup as database:
                storage.initialize_game(self, database)
        except BaseException:
            self.server_close()
            raise

    def publish_cuju_score(self, round_id):
        """Refresh authorized scene entries after the local ball action commits."""
        with self.connections_lock:
            peers = tuple(peer for peer in self.connections if peer.scene_acknowledged)
        for peer in peers:
            with suppress(OSError):
                peer.sync_cuju_score(round_id)

    def broadcast_gather_removed(self, scene, source):
        with self.connections_lock:
            peers = tuple(self.connections)
        for peer in peers:
            if (
                not peer.scene_acknowledged
                or peer.scene is not scene
                or peer.account.game_socket is not peer.request
                or not self.session_valid(peer.account, peer.token)
            ):
                continue
            try:
                peer.reply(DELETE_GATHER, source.point_packet())
            except OSError:
                pass

    def broadcast_home_update(self, author, owner_id, message, payload):
        """Send committed home state to active guests with current access.

        Check the confirmed scene entry and guest permission before delivery.

        Args:
            author: Handler that committed the home update.
            owner_id: Owner whose home instance contains the update.
            message: Game message carrying the home snapshot or edit.
            payload: Encoded home update.
        """
        with self.connections_lock:
            peers = tuple(self.connections)
        try:
            with self.world.transaction() as database:
                if personal_home(database, owner_id) is None:
                    return
                now = int(self.world.clock())
                for peer in peers:
                    try:
                        with peer.send_lock:
                            if (
                                peer is author
                                or peer.role_id in (None, owner_id)
                                or peer.role_selection_pending
                                or not peer.scene_acknowledged
                                or peer.scene.class_id != self.home_scene.class_id
                                or peer.scene.instance != owner_id
                                or peer.request is not peer.account.game_socket
                                or not self.session_valid(peer.account, peer.token)
                                or not can_visit_home(database, owner_id, peer.role_id, now)
                            ):
                                continue
                            peer.write_reply(message, payload, expected_player=peer.scene_player)
                    except OSError:
                        pass
        except storage_errors.Error:
            record("game_home_layout_unavailable", role_id=author.role_id)

    def broadcast_market_stall(self, scene, market, *, opened):
        """Publish an opened or closed stall to observers in this scene.

        Args:
            scene: Scene where the action takes place.
            market: Open stall record.
            opened: Announce the stall if true, otherwise remove it.
        """
        with self.connections_lock:
            peers = tuple(self.connections)
        for peer in peers:
            if (
                not peer.scene_acknowledged
                or peer.scene is not scene
                or peer.account.game_socket is not peer.request
                or not self.session_valid(peer.account, peer.token)
            ):
                continue
            try:
                if opened:
                    peer.publish_market_stall(market)
                else:
                    peer.reply(DELETE_OBJECT, command_type(DELETE_OBJECT)(f1=MARKET_OBJECT_GROUP + market.id))
            except OSError:
                pass

    def settle_market_deals(self, now):
        """Retry pending sales after restart, including those with offline sellers."""
        with self.world.transaction() as database:
            pending = due_deals(database, now)
        for deal_id in pending:
            try:
                with self.world.transaction(write=True) as database:
                    mail = approve_market_purchase(database, deal_id, now)
                if mail is not None:
                    self.notify_market_seller(mail)
            except (storage_errors.Error, ValueError) as error:
                record("market_payout_failed", deal_id=deal_id, error=str(error))

    def notify_market_seller(self, mail):
        """Publish a committed payout omitted from the initial inbox snapshot.

        Args:
            mail: Saved payout message.
        """
        with self.world.transaction() as database:
            account_id = role_store.account_for_role(database, mail.role_id)
            if account_id is None:
                return
        account = self.world.account_for_session(account_id)
        if account is not None:
            with account.lock:
                handler = self.active_handler(account, mail.role_id)
                if handler is not None and mail.guid not in handler.entry_mail_guids:
                    try:
                        handler.sync_deliveries([mail], int(self.world.clock()))
                    except OSError:
                        pass

    def initialize_missing_stats(self, database, profession, sex, *, role_id=None):
        """Fill unset character attributes using the matching starting profile.

        Args:
            database: Transaction owned by the calling operation.
            profession: Profession code for the starting profile.
            sex: Character sex used by the profile.
            role_id: Limit initialization to a single role, or None for all matching roles.
        """
        stats = self.starting_stats.get((profession, sex))
        if stats is None:
            return
        role_store.initialize_stats(database, profession, sex, stats, role_id)

    def update_duel(self, handler, message, payload, *, decoded=None):
        """Apply a valid challenge or response for the connected player.

        Args:
            handler: Connection initiating the request.
            message: Incoming command number.
            payload: Unmasked Protobuf payload.
            decoded: Protobuf model already parsed by the dispatcher, when present.
        """
        if (argument := global_duels.duel_argument(message, payload, decoded=decoded)) is None:
            return
        with self.connections_lock:
            now = self.world.clock()
            self.advance_duels_locked(now)
            player = handler.scene_player
            if not handler.owns_scene_player(player):
                return
            timing = player.scene.duel
            role_id = player.role["id"]
            responding = message == global_duels.DUEL_REPLY
            if responding:
                pending = self.duels.take_invitation(player, now)
                if pending is None or argument == global_duels.DECLINE:
                    return
                target = pending.challenger
            else:
                if self.duels.active(player, now) is not None:
                    return
                target = handler.visible_scene_players.get(argument)
            if (
                target is None
                or target.room != player.room
                or self.duels.active(target, now) is not None
                or handler.visible_scene_players.get(target.role["id"]) is not target
            ):
                return
            if not responding and self.duels.awaiting_reply(target, now):
                return
            peer = next((candidate for candidate in self.connections if candidate.owns_scene_player(target)), None)
            if peer is None or peer.visible_scene_players.get(role_id) is not player:
                return
            actor_role = self.role(handler.account.id, role_id)
            target_role = self.role(peer.account.id, target.role["id"])
            if any(
                role is None or role["level"] < global_duels.OPEN_DUEL_LEVEL or not role["hp"]
                for role in (actor_role, target_role)
            ):
                return
            if responding:
                deadline = math.ceil(now + timing.prepare_seconds)
                self.duels.reserve(
                    global_duels.DuelPair(
                        target,
                        player,
                        deadline,
                        phase=global_duels.SHOW_COUNTDOWN,
                        fight_seconds=timing.fight_seconds,
                    )
                )
                for endpoint, current, other in ((handler, player, target), (peer, target, player)):
                    body = global_duels.preparation_packet(other.role["id"], deadline)
                    endpoint.write_reply(global_duels.DUEL_STATE, body, expected_player=current, visible_player=other)
            else:
                self.duels.reserve(global_duels.DuelPair(player, target, now + timing.confirm_seconds))
                body = global_duels.invitation_packet(actor_role, timing.confirm_seconds)
                peer.write_reply(global_duels.DUEL_INVITATION, body, expected_player=target, visible_player=player)

    def apply_spar_hit(self, handler, skill_id, target_id):
        """Publish one authored nonfatal hit from a current Spar participant.

        Accept the configured basic attack only while both exact participants
        remain present and in range. The hit changes the visible HP only.

        Args:
            handler: Connection requesting the attack.
            skill_id: Requested skill ID from the native combat command.
            target_id: Scene object ID selected by the attacker.
        """
        with self.connections_lock:
            now = self.world.clock()
            self.advance_duels_locked(now)
            player = handler.scene_player
            if not handler.owns_scene_player(player) or handler.role_selection_pending:
                return
            timing = player.scene.duel
            if timing is None or timing.hit_damage is None:
                return
            pair = self.duels.active(player, now)
            if (
                pair is None
                or pair.phase != global_duels.START_FIGHT
                or pair.deadline <= now
                or pair.hit_target is not None
            ):
                return
            target = pair.recipient if pair.challenger is player else pair.challenger
            if (
                target.role["id"] != target_id
                or target.room != player.room
                or handler.visible_scene_players.get(target_id) is not target
            ):
                return
            peer = next((candidate for candidate in self.connections if candidate.owns_scene_player(target)), None)
            if (
                peer is None
                or peer.role_selection_pending
                or peer.visible_scene_players.get(player.role["id"]) is not player
            ):
                return
            actor_role = self.role(handler.account.id, player.role["id"])
            target_role = self.role(peer.account.id, target_id)
            if (
                actor_role is None
                or (actor_role["hp"] or 0) <= 0
                or target_role is None
                or (target_role["hp"] or 0) <= 1
            ):
                return
            attack = self.basic_attack_for(actor_role)
            if (
                attack is None
                or skill_id != attack.skill_id
                or math.dist(handler.position, peer.position) > attack.effect.radius
            ):
                return
            now = self.world.clock()
            if pair.deadline <= now:
                self.advance_duels_locked(now)
                return
            before = target_role["hp"]
            hp = max(1, before - timing.hit_damage)
            self.duels.reserve(replace(pair, hit_target=target))
            health = global_duels.DuelHealth(peer.account.id, target_id, before)
            handler.write_reply(
                BROADCAST_ATTRIBUTES,
                command_type(BROADCAST_ATTRIBUTES)(f1=target_id, f38=hp).SerializeToString(),
                expected_player=player,
                visible_player=target,
                duel_health=health,
            )
            peer.write_reply(
                SYNC_ATTRIBUTES,
                command_type(SYNC_ATTRIBUTES)(f1=target_id, f2=hp).SerializeToString(),
                expected_player=target,
                visible_player=player,
                duel_health=health,
            )

    def publish_duel_state_locked(self, pair, state, *, departed=None):
        """Queue a duel phase for current participants under the connection lock.

        Ended fights also restore ordinary health using the saved value at
        delivery so an independent health change remains visible.

        Args:
            pair: Pair whose phase changed.
            state: Native countdown, start or end value.
            departed: Exact scene identity that left the fight, if any.
        """
        target = pair.hit_target if state == global_duels.END_FIGHT else None
        health = None
        if target is not None and target is not departed:
            wounded = next((candidate for candidate in self.connections if candidate.owns_scene_player(target)), None)
            if wounded is not None:
                health = global_duels.DuelHealth(wounded.account.id, target.role["id"])
        for player, opponent in ((pair.challenger, pair.recipient), (pair.recipient, pair.challenger)):
            if player is departed:
                continue
            endpoint = next((candidate for candidate in self.connections if candidate.owns_scene_player(player)), None)
            if endpoint is not None:
                endpoint.write_reply(
                    global_duels.DUEL_STATE,
                    global_duels.state_packet(state, opponent.role["id"]),
                    expected_player=player,
                    visible_player=None if departed is not None else opponent,
                )
                if health is not None:
                    own = player is target
                    endpoint.write_reply(
                        SYNC_ATTRIBUTES if own else BROADCAST_ATTRIBUTES,
                        b"",
                        expected_player=player,
                        visible_player=None if own else target,
                        duel_health=health,
                    )

    def advance_duels_locked(self, now):
        """Advance authored duel deadlines and publish each phase once."""
        for pair, state in self.duels.advance(now):
            self.publish_duel_state_locked(pair, state)

    def team_peers(self):
        with self.connections_lock:
            return {
                player.role["id"]: (peer, player)
                for peer in self.connections
                if (player := peer.scene_player) is not None and peer.owns_scene_player(player)
            }

    def settle_guild_reward(self, database, admission, match, winner, players, now):
        """Freeze only admitted participants of the winning side on first settlement."""
        key = "league:" + ":".join(map(str, match))
        side = admission.battle.armies.index(winner)
        roster = [role for role in admission.sides[side] if role in players]
        if not roster:
            return
        rule = admission.auction_reward
        local_auction_bid.create_event_reward(
            database,
            key,
            admission.guild_ids[side],
            roster,
            rule["item_id"],
            self.bag,
            now,
            now + rule["guild_duration"],
            exclusive=rule["exclusive"],
            world_duration=rule["world_duration"],
            commission_bps=self.world.settings.economy.auction_basis_points,
        )

    def grant_practice_winner_reward(self, database, scene, battle, winner_role):
        """Store the winner's items and receipt together.

        A failed delivery leaves the reward available on the winner's next entry.
        The unique receipt keeps a reconnect or restart from granting it twice.

        Args:
            database: Connection holding the match result's write transaction.
            scene: Scored scene and instance.
            battle: Authored match schedule and reward.
            winner_role: Winning participant's role ID.

        Returns:
            Changed slots and staged letters, or None if no items were granted.

        Raises:
            storage_errors.Error: The backpack changes or their receipt could not be saved.
        """
        match = (scene.class_id, scene.instance, battle.start_at)
        if battle_store.rewarded(database, match):
            return None
        reward = battle.reward
        delivery = ItemDelivery.for_world(self.world, "reward", "Practice Battle")
        grant = add_items if delivery.policy == "bag" else delivery
        slots = grant(database, winner_role, self.bag, reward["item_id"], reward["quantity"])
        if slots is None:
            return None
        battle_store.save_receipt(database, match, winner_role, reward["item_id"], reward["quantity"])
        return slots, delivery.letters

    def publish_practice_score(self, scene, *, listener=None):
        """Publish committed points and the final result to ready participants.

        Derive points from saved target HP. Serialize reads and enqueueing so
        simultaneous defeats cannot deliver an older score after a newer one.
        At the deadline wait for combat transactions and persist any winner
        reward with its receipt before publishing the result. Use the client's
        unset winner ID for a tie. A late entry needs side IDs before the result.

        Args:
            scene: The scene and instance whose target defeats count.
            listener: A confirmed session requesting its snapshot, or None to
                publish the live score update to all participants.
        """
        admission = self.practice_scoring.get(scene.class_id)
        if (
            admission is None
            or scene.class_id in self.practice_battle_conflicts
            or (listener is not None and listener.role_id not in admission.role_ids)
        ):
            return
        match = (scene.class_id, scene.instance, admission.battle.start_at)
        with self.practice_score_lock:
            peers = self.team_peers()
            now = int(self.world.clock())
            target_result = None
            if admission.battle.finish_on_target:
                with self.world.transaction() as database:
                    target_result = battle_store.winner(database, match)
            early_finished = target_result is not None
            finished = now >= admission.battle.deadline or early_finished
            if (
                now < 0
                or (listener is None and finished and not early_finished)
                or (listener is not None and finished and not listener.practice_result_due(now))
            ):
                return
            prize = None
            winner_role = None
            try:
                with self.world.transaction(write=finished) as database:
                    if finished and admission.battle.finish_on_target:
                        target_result = battle_store.winner(database, match)
                    players = {
                        role_id
                        for role_id in admission.role_ids
                        if self.practice_player(database, scene, admission, role_id)
                    }
                    if listener is not None and listener.role_id not in players:
                        return
                    scorers = battle_store.scorers(database, match, admission.battle.score_target)
                    army_a, army_b = admission.battle.armies
                    points_a, points_b = (len(scorers.intersection(side)) for side in admission.sides)
                    winner = None
                    if target_result is not None:
                        winner_role = target_result
                        winner = admission.battle.armies[admission.side_index(winner_role)]
                    elif points_a != points_b:
                        winner = army_a if points_a > points_b else army_b
                        if admission.guild_rosters is None:
                            winner_role = admission.role_ids[0 if points_a > points_b else 1]
                    if finished:
                        global_practice_battle.remember(database, match, admission.battle_entry_key(scene))
                        first_result = global_battle_standings.record(
                            database, scene, admission.battle, winner, guild_ids=admission.guild_ids
                        )
                        if first_result and winner is not None and admission.auction_reward:
                            self.settle_guild_reward(database, admission, match, winner, players, now)
                    member_rows = ()
                    if finished and scene.class_id == GUILD_LEAGUE_SCENE:
                        member_rows = global_practice_battle.member_results(database, admission, players, scorers)
                    if finished and winner_role is not None and admission.battle.reward is not None:
                        if listener is None or listener.role_id == winner_role:
                            prize = self.grant_practice_winner_reward(database, scene, admission.battle, winner_role)
            except storage_errors.Error:
                return
            sides = (army_a, points_a), (army_b, points_b)
            for role_id in peers.keys() & players:
                peer, player = peers[role_id]
                if player.scene is not scene or (listener is not None and peer is not listener):
                    continue
                previous = peer.practice_score_snapshot
                new_entry = previous is None or previous[0] is not player
                reverse = admission.second_side_first(role_id)
                (first, own_points), (second, rival_points) = reversed(sides) if reverse else sides
                body = command_type(PRACTICE_BATTLE_SCORE)(
                    f1=first.id, f2=own_points, f3=second.id, f4=rival_points
                ).SerializeToString()
                if new_entry:
                    start = admission.battle.packet(now, second_side_first=reverse)
                    peer.write_reply(PRACTICE_BATTLE_START, start, expected_player=player)
                if previous != (player, body):
                    peer.practice_score_snapshot = player, body
                    peer.write_reply(PRACTICE_BATTLE_SCORE, body, expected_player=player)
                if finished and peer.practice_result_player is not player:
                    result = PRACTICE_BATTLE_NO_WINNER if winner is None else winner.id
                    for row in member_rows:
                        peer.write_reply(GUILD_LEAGUE_MEMBER, row, expected_player=player)
                    peer.write_reply(
                        PRACTICE_BATTLE_RESULT,
                        command_type(PRACTICE_BATTLE_RESULT)(f1=result).SerializeToString(),
                        expected_player=player,
                    )
                    peer.practice_result_player = player
                if prize is not None and role_id == winner_role:
                    slots, letters = prize
                    if slots:
                        peer.publish_bag_slots(slots)
                    if letters:
                        peer.sync_deliveries(letters, now)

    def nearby_chat_audience(self, account):
        """Find the role and peers within reach in the confirmed TCP scene.

        Use the scene player object to identify this particular scene entry.
        The caller holds the requesting account's lock.

        Args:
            account: Authenticated author or reader of Nearby chat.

        Returns:
            The current scene player and its eligible peers, or None before entry.
        """
        with self.connections_lock:
            handler = next(
                (peer for peer in self.connections if peer.account is account and peer.request is account.game_socket),
                None,
            )
            if (
                handler is None
                or handler.role_selection_pending
                or not handler.owns_scene_player(player := handler.scene_player)
            ):
                return None
            origin = handler.position
            audience = {player}
            for peer in self.connections:
                target = peer.scene_player
                if (
                    target is not None
                    and target.room == player.room
                    and not peer.role_selection_pending
                    and math.dist(origin, peer.position) <= self.nearby_chat_radius
                    and peer.owns_scene_player(target)
                ):
                    audience.add(target)
            return player, audience

    def send_nearby_chat(self, handler, content):
        """Send plain Nearby text to the current audience of the local author.

        Use the HTTP Nearby audience definition for the same room and radius.
        Bind each delivery to the recipient's confirmed scene entry.

        Args:
            handler: Game connection carrying the author's request.
            content: Validated text from the chat request.
        """
        reachable = self.nearby_chat_audience(handler.account)
        if reachable is None:
            return
        player, audience = reachable
        if player is not handler.scene_player:
            return
        sender_id = player.role["id"]
        with self.world.transaction() as database:
            author = owned_role(database, handler.account.id, sender_id)
            blocked = local_friends.blocked_chat_recipient_ids(database, sender_id)
        if author is None:
            return
        body = chat_delivery(content, NEARBY_CHAT_CHANNEL, author)
        for role_id, (peer, recipient) in self.team_peers().items():
            if recipient in audience and role_id not in blocked:
                peer.write_reply(RECEIVE_WORLD_CHAT, body, expected_player=recipient)

    def team_updates(self, database, team_id, peers, *, include_attributes=True):
        """Build queued roster and actor updates for a team's active roles.

        Presence and partnership refreshes keep the actor state established
        by the last membership change or scene entry.

        Args:
            database: Connection containing the team's current state.
            team_id: ID of the team whose roster changed.
            peers: Live role connections and their scene players.
            include_attributes: Whether to also report each actor's team and leader flag.

        Returns:
            Role IDs paired with packet IDs and serialized payloads.
        """
        members = global_party.team_members(database, team_id)
        if not members or len(members) > global_party.capacity(members[0]):
            return []
        rooms = {role_id: player.assignment for role_id, (_, player) in peers.items()}
        partner_guids = ()
        if self.partnership_snapshots:
            partner_guids = (NO_PARTNER,) * len(members)
            if len(members) == 2:
                first, second = (member["id"] for member in members)
                partner = local_partners.snapshot(database, first, self.world.clock())["partner"]
                if partner is not None and partner["role"]["id"] == second:
                    partner_guids = (second, first)
        body = global_party.roster_message(
            team_id, members, rooms, self.scenes, self.scene, partner_guids=partner_guids
        )
        updates = []
        leader_id = members[0]["id"]
        for member in members:
            role_id = member["id"]
            updates.append((role_id, global_party.SYNC_TEAM, body))
            if include_attributes or member["is_group"]:
                attributes = global_party.membership_attributes(
                    role_id, team_id, leader=role_id == leader_id, group=member["is_group"]
                )
                updates.append((role_id, BROADCAST_ATTRIBUTES, attributes))
        return updates

    @staticmethod
    def send_team_updates(peers, updates):
        for role_id, message, body in updates:
            if role_id in peers:
                peer, player = peers[role_id]
                peer.write_reply(message, body, expected_player=player)
                if message == global_party.SYNC_TEAM and player.scene.party_ground_loot:
                    peer.queue_scene_update(refresh=True)

    def refresh_team(self, role_id):
        """Refresh online party members after a change affecting this character.

        Args:
            role_id: ID of the affected character.
        """
        with self.team_lock:
            peers = self.team_peers()
            with self.world.transaction() as database:
                membership = local_party.party_for(database, role_id)
                if membership is None:
                    return
                updates = self.team_updates(database, membership["id"], peers, include_attributes=False)
            self.send_team_updates(peers, updates)

    def send_team_chat(self, handler, content, *, recording=None):
        """Deliver text and optional voice data to the sender's current team.

        Args:
            handler: Connection initiating the request.
            content: Chat text for the selected channel.
            recording: Optional recording attached to the message.
        """
        role_id = handler.role_id
        with self.team_lock:
            peers = self.team_peers()
            if role_id not in peers or peers[role_id][0] is not handler:
                return
            with self.world.transaction() as database:
                membership = local_party.party_for(database, role_id)
                if membership is None:
                    return
                members = global_party.team_members(database, membership["id"])
                blocked = local_friends.blocked_chat_recipient_ids(database, role_id)
            author = next((member for member in members if member["id"] == role_id), None)
            if author is None:
                return
            body = chat_delivery(content, TEAM_CHAT_CHANNEL, author)
            audience = {m["id"]: m["membership_id"] for m in members if m["id"] not in blocked}
            self.deliver_group_chat(peers, audience, role_id, TEAM_CHAT_CHANNEL, body, recording)

    def deliver_group_chat(self, peers, audience, author, channel, body, recording, *, guild_id=None):
        """Grant access to a clip only after writing it to a member's current connection."""
        if recording is not None:
            file_id, duration = recording
            index = next(self.voice_indices)
            body += command_type(RECEIVE_WORLD_CHAT)(f3=index, f4=duration).SerializeToString()
            expiry = monotonic() + WORLD_CHAT_LINK_TTL
        for recipient, membership_id in audience.items():
            if recipient not in peers:
                continue
            peer, player = peers[recipient]
            on_sent = None
            if recording is not None:
                if not membership_id:
                    continue
                receipt = VoiceReceipt(index, author, channel, file_id, expiry, membership_id)
                on_sent = partial(peer.voice_receipts.append, receipt)
            peer.write_reply(RECEIVE_WORLD_CHAT, body, expected_player=player, guild_id=guild_id, on_sent=on_sent)

    def next_team_invitation(self, role_id, peers):
        """Reserve the oldest eligible offer for this entry's writer.

        Args:
            role_id: Role whose invitation queue is being advanced.
            peers: Snapshot of ready game handlers and scene players.
        Returns:
            The next prompt to send, or an empty list.
        """
        queue = self.team_invites.get(role_id)
        if not queue:
            return []
        _, recipient = peers[role_id]
        now = self.world.clock()
        with self.world.transaction() as database:
            if local_party.party_for(database, role_id) is None:
                while queue:
                    offer = queue[0]
                    if (
                        (offer.shown_until is not None and offer.recipient is not recipient)
                        or (offer.shown_until or offer.wait_until) <= now
                        or not global_party.can_honor_invite(
                            database, offer.inviter_id, offer.team_id, offer.membership_id, offer.leadership_revision
                        )
                    ):
                        queue.popleft()
                        continue
                    if offer.recipient is recipient:
                        return []
                    offer.recipient = recipient
                    return [(role_id, global_party.RECEIVE_INVITE, offer.body)]
        self.team_invites.pop(role_id, None)
        return []

    def refresh_team_invite(self, handler):
        """Advance the invitation queue after a scene entry or heartbeat."""
        with self.team_lock:
            if handler.role_id not in self.team_invites:
                return
            peers = self.team_peers()
            if handler.role_id in peers and peers[handler.role_id][0] is handler:
                self.send_team_updates(peers, self.next_team_invitation(handler.role_id, peers))

    def present_team_invite(self, recipient, sign):
        """Start the reply window when the writer is ready to send the prompt.

        Args:
            recipient: Scene entry receiving the invitation.
            sign: Wire value identifying the queued invitation.
        Returns:
            Whether the invitation is still eligible and should be sent.
        """
        with self.team_lock:
            if not (queue := self.team_invites.get(recipient.role["id"])):
                return False
            offer = queue[0]
            now = self.world.clock()
            if (
                offer.sign != sign
                or offer.recipient is not recipient
                or offer.shown_until is not None
                or offer.wait_until <= now
            ):
                return False
            with self.world.transaction() as database:
                if local_party.party_for(database, recipient.role["id"]) is not None:
                    del self.team_invites[recipient.role["id"]]
                    return False
                if not global_party.can_honor_invite(
                    database,
                    offer.inviter_id,
                    offer.team_id,
                    offer.membership_id,
                    offer.leadership_revision,
                ):
                    queue.popleft()
                    if not queue:
                        del self.team_invites[recipient.role["id"]]
                    return False
            now = self.world.clock()
            if offer.wait_until <= now:
                return False
            offer.shown_until = now + (self.world.settings.game.invite_seconds or global_party.INVITE_SECONDS)
            return True

    def invite_to_team(self, inviter_id, invitee_id, peers):
        """Queue a native offer under the inviter's current leadership.

        The caller holds the team lock. If the leader needs a new group,
        commit its membership before closing their matchmaking entry.

        Args:
            inviter_id: Role issuing the invitation.
            invitee_id: Role receiving the invitation.
            peers: Snapshot of ready game handlers and scene players.

        Returns:
            The next prompt to send if the offer is first in line, or an empty list.
        """
        now = self.world.clock()
        if invitee_id in self.team_invites:
            self.send_team_updates(peers, self.next_team_invitation(invitee_id, peers))
        queue = self.team_invites.get(invitee_id)
        if queue:
            queue = deque(offer for offer in queue if (offer.shown_until or offer.wait_until) > now)
            self.team_invites[invitee_id] = queue
        if queue and (
            len(queue) >= global_party.INVITE_QUEUE_SIZE or any(offer.inviter_id == inviter_id for offer in queue)
        ):
            return []
        with self.world.transaction(write=True) as database:
            team = global_party.inviting_team(database, inviter_id, invitee_id)
        if team is None:
            return []
        local_party.cancel_matchmaking(self.world.matchmaking_queue, inviter_id)
        team_id, membership_id, leadership_revision = team
        sign = (next(self.team_invite_signs) - 1) % global_party.INT32_MAX + 1
        sender = peers[inviter_id][1]
        offer = TeamInvitation(
            sign,
            inviter_id,
            team_id,
            membership_id,
            leadership_revision,
            now + local_party.INVITE_SECONDS,
            global_party.invite_message(sender.role, sign, sender.assignment),
        )
        self.team_invites.setdefault(invitee_id, deque()).append(offer)
        return self.next_team_invitation(invitee_id, peers)

    def respond_to_team_invite(self, role_id, response, peers):
        """Resolve the recipient's active offer and advance its queue if needed.

        Args:
            role_id: Role answering the invitation.
            response: Parsed inviter, sign, and consent, or None for an invalid reply.
            peers: Snapshot of ready game handlers and scene players.

        Returns:
            Roster and acceptance packets after a join, the next prompt, or an empty list.
        """
        if response is None or not (queue := self.team_invites.get(role_id)):
            return []
        inviter_id, sign, accept = response
        offer = queue[0]
        if (
            offer.inviter_id != inviter_id
            or offer.sign != sign
            or offer.recipient is not peers[role_id][1]
            or offer.shown_until is None
            or offer.shown_until <= self.world.clock()
        ):
            return []
        if accept:
            with self.world.transaction(write=True) as database:
                joined = offer.shown_until > self.world.clock() and global_party.accept_invite(
                    database,
                    role_id,
                    inviter_id,
                    offer.team_id,
                    offer.membership_id,
                    offer.leadership_revision,
                )
                if joined:
                    updates = self.team_updates(database, offer.team_id, peers)
            if joined:
                local_party.cancel_matchmaking(self.world.matchmaking_queue, role_id)
                del self.team_invites[role_id]
                body = command_type(global_party.ACCEPTED)(f1=role_id, f2=offer.team_id).SerializeToString()
                return updates + [(role_id, global_party.ACCEPTED, body)]
        queue.popleft()
        if not queue:
            del self.team_invites[role_id]
        return self.next_team_invitation(role_id, peers)

    def reconcile_team_join_requests(self, database, leader_id, peers, now, *, addition=None):
        """Retire invalid applications and schedule the oldest eligible prompt.

        The caller holds the team lock. Only the displayed applicant gets an
        active state and its matching clear. Both recipients are bound to their
        acknowledged scene entries.

        Args:
            database: SQLite connection reading current membership.
            leader_id: Role owning the decision queue.
            peers: Snapshot of ready game handlers and scene players.
            now: Current server timestamp in seconds.
            addition: An eligible application to append after retiring stale entries.

        Returns:
            Applicant state updates and, if needed, one new leader prompt.
        """
        remaining = deque()
        updates = []
        leader = peers.get(leader_id, (None, None))[1]
        for request in self.team_join_requests.get(leader_id, ()):
            applicant_id = request.applicant.role["id"]
            applicant = peers.get(applicant_id, (None, None))[1]
            if (
                request.applicant is not applicant
                or request.leader is not leader
                or (request.shown_until or request.wait_until) <= now
                or local_party.party_for(database, applicant_id) is not None
                or not global_party.can_honor_invite(
                    database,
                    leader_id,
                    request.team_id,
                    request.membership_id,
                    request.leadership_revision,
                )
            ):
                if request.shown_until is not None and request.applicant is applicant:
                    updates.append(global_party.join_applicant_state(applicant_id, request.team_id, False))
                continue
            remaining.append(request)
        if (
            addition is not None
            and len(remaining) < global_party.JOIN_REQUEST_QUEUE_SIZE
            and all(request.applicant is not addition.applicant for request in remaining)
        ):
            remaining.append(addition)
        while remaining and remaining[0].shown_until is None:
            request = remaining[0]
            applicant_id = request.applicant.role["id"]
            body = global_party.join_request_prompt(database, applicant_id, request.applicant.assignment)
            if body is None:
                remaining.popleft()
                continue
            request.shown_until = now + global_party.JOIN_REQUEST_SECONDS
            updates.extend(
                (
                    (leader_id, global_party.JOIN_REQUEST_PROMPT, body),
                    global_party.join_applicant_state(applicant_id, request.team_id, True),
                )
            )
            break
        if remaining:
            self.team_join_requests[leader_id] = remaining
        else:
            self.team_join_requests.pop(leader_id, None)
        return updates

    def advance_team_join_requests(self, now):
        """Refresh pending application queues while holding the team lock.

        Args:
            now: Current server timestamp in seconds.
        """
        if not self.team_join_requests:
            return
        peers = self.team_peers()
        try:
            with self.world.transaction() as database:
                for leader_id in tuple(self.team_join_requests):
                    updates = self.reconcile_team_join_requests(database, leader_id, peers, now)
                    self.send_team_updates(peers, updates)
        except storage_errors.Error as error:
            record("game_team_join_queue_read_delayed", reason=type(error).__name__)

    def request_team_join(self, applicant_id, target_id, peers):
        """Queue a request for the selected member's current leader.

        Args:
            applicant_id: Role applying to join a team.
            target_id: Ready selected member of that team, or None.
            peers: Snapshot of ready game handlers and scene players.

        Returns:
            Applicant state updates and the next prompt, if one is needed.
        """
        if target_id not in peers or target_id == applicant_id:
            return []
        applicant = peers[applicant_id][1]
        now = self.world.clock()
        with self.world.transaction() as database:
            membership = local_party.party_for(database, target_id)
            if membership is None:
                return []
            leader_id = membership["leader_id"]
            addition = None
            if (
                leader_id in peers
                and local_party.party_for(database, applicant_id) is None
                and (leader := local_party.party_for(database, leader_id)) is not None
                and global_party.can_honor_invite(
                    database,
                    leader_id,
                    membership["id"],
                    leader["membership_id"],
                    leader["leadership_revision"],
                )
            ):
                wait_until = now + global_party.JOIN_REQUEST_SECONDS * global_party.JOIN_REQUEST_QUEUE_SIZE
                addition = TeamJoinRequest(
                    applicant,
                    peers[leader_id][1],
                    leader["id"],
                    leader["membership_id"],
                    leader["leadership_revision"],
                    wait_until,
                )
            return self.reconcile_team_join_requests(database, leader_id, peers, now, addition=addition)

    def accept_team_join_request(self, leader_id, applicant_id, peers):
        """Commit the shown approval before consuming the application.

        Args:
            leader_id: Role answering the oldest request.
            applicant_id: Applicant in an affirmative reply, or None.
            peers: Snapshot of ready game handlers and scene players.

        Returns:
            Committed roster and applicant updates, or an empty list.
        """
        queue = self.team_join_requests.get(leader_id)
        if applicant_id is None or not queue or queue[0].applicant.role["id"] != applicant_id:
            return []
        request = queue[0]
        leader, leader_player = peers[leader_id]
        applicant, applicant_player = peers.get(applicant_id, (None, None))
        updates = []
        joined = False
        try:
            with self.world.transaction(write=True) as database:
                if (
                    request.shown_until is not None
                    and request.shown_until > self.world.clock()
                    and request.leader is leader_player
                    and leader.owns_scene_player(request.leader)
                    and request.applicant is applicant_player
                    and applicant.owns_scene_player(request.applicant)
                ):
                    joined = global_party.accept_invite(
                        database,
                        applicant_id,
                        leader_id,
                        request.team_id,
                        request.membership_id,
                        request.leadership_revision,
                    )
                    if joined:
                        updates = self.team_updates(database, request.team_id, peers)
        except storage_errors.Error as error:
            record(
                "game_team_join_write_rejected",
                leader_id=leader_id,
                applicant_id=applicant_id,
                reason=type(error).__name__,
            )
            return []
        if joined:
            queue.popleft()
            local_party.cancel_matchmaking(self.world.matchmaking_queue, applicant_id)
            self.team_invites.pop(applicant_id, None)
            updates.append(global_party.join_applicant_state(applicant_id, request.team_id, False))
        return updates

    def update_team(self, handler, message, payload, *, decoded=None):
        """Apply a native team request and publish the resulting updates.

        The auto-team stop request withdraws only an unmatched waiting entry
        and clears the requesting client's visible wait state.

        Args:
            handler: Connection sending the request for its current role.
            message: Native team request message ID.
            payload: Unmasked request body.
            decoded: Optional Protobuf model supplied by the dispatcher.
        """
        role_id = handler.role_id
        with self.team_lock:
            peers = self.team_peers()
            if role_id not in peers or peers[role_id][0] is not handler:
                return
            if message == global_party.AUTO_TEAM_REQUEST:
                if handler.role_selection_pending:
                    return
                if payload not in global_party.CANCEL_AUTO_TEAM_REQUESTS:
                    try:
                        updates = global_phoenix.match_solo(self, peers, role_id, payload, decoded=decoded)
                    except (RuleError, storage_errors.Error):
                        return
                    self.send_team_updates(peers, updates)
                    return
                queue = self.world.matchmaking_queue
                if (entry := queue.get(role_id)) is not None and entry.proposal_id is None:
                    local_party.cancel_matchmaking(queue, role_id)
                    handler.write_reply(
                        global_party.AUTO_TEAM_RESULT,
                        global_phoenix.STOP_MATCHING,
                        expected_player=peers[role_id][1],
                    )
                return
            try:
                target = (
                    global_party.invite_target(payload, decoded=decoded) if message == global_party.INVITE else None
                )
                if message == global_party.INVITE and target is None:
                    return
                if message == global_party.RESPOND:
                    updates = self.respond_to_team_invite(
                        role_id, global_party.invite_response(payload, decoded=decoded), peers
                    )
                elif message == global_party.REQUEST_JOIN:
                    updates = self.request_team_join(
                        role_id, global_party.join_request_target(payload, decoded=decoded), peers
                    )
                elif message == global_party.ACCEPT_JOIN_REQUEST:
                    updates = self.accept_team_join_request(
                        role_id, global_party.accepted_applicant(payload, decoded=decoded), peers
                    )
                elif target is not None and target != global_party.NO_TARGET:
                    if target not in peers or target == role_id:
                        return
                    updates = self.invite_to_team(role_id, target, peers)
                else:
                    with self.world.transaction(write=True) as database:
                        updates = self.apply_team_request(database, role_id, message, payload, peers, decoded=decoded)
                    if message == global_party.INVITE:
                        local_party.cancel_matchmaking(self.world.matchmaking_queue, role_id)
            except RuleError:
                return
            self.send_team_updates(peers, updates)
            if message == global_party.ACCEPT_JOIN_REQUEST or (
                updates
                and message
                in (
                    global_party.INVITE,
                    global_party.RESPOND,
                    global_party.CHANGE_LEADER,
                    global_party.LEAVE,
                    global_party.KICK_MEMBER,
                )
            ):
                self.advance_team_join_requests(self.world.clock())
            if updates:
                record(
                    "game_team_updated",
                    role_id=role_id,
                    request=message,
                    recipients=sorted({recipient for recipient, _, _ in updates}),
                )

    def apply_team_request(self, database, role_id, message, payload, peers, *, decoded=None):
        """Apply a team change to the caller's transaction.

        Args:
            database: Transaction owned by the calling operation.
            role_id: ID of the affected character.
            message: Incoming command number.
            payload: Unmasked Protobuf payload.
            peers: Currently connected team members indexed by role.
            decoded: Protobuf model already parsed by the dispatcher, when present.

        Returns:
            Updates to deliver to connected participants after the change.
        """
        if message == global_party.CHANGE_TARGET:
            return global_party.change_target(database, role_id, payload, decoded=decoded)
        if message == global_party.CONVERT_TO_GROUP:
            membership = local_party.party_for(database, role_id)
            if (
                membership is None
                or membership["leader_id"] != role_id
                or not global_party.requests_group_conversion(payload, decoded=decoded)
            ):
                return []
            team_id = membership["id"]
            party_store.group(database, team_id)
            return self.team_updates(database, team_id, peers)
        if message == global_party.INVITE:
            membership = local_party.party_for(database, role_id)
            team_id = membership["id"] if membership is not None else local_party.create(database, role_id)
            return self.team_updates(database, team_id, peers)
        if message == global_party.KICK_MEMBER:
            target_id = global_party.member_target(payload, message=message, decoded=decoded)
            if target_id is None:
                return []
            membership = local_party.party_for(database, role_id)
            if membership is None:
                return []
            team_members = local_party.members(database, membership["id"])
            team_id = local_party.kick_member(database, role_id, target_id)
            local_campaign.clear_party_follow(database, (member["id"] for member in team_members), target_id)
            return [
                (target_id, global_party.SYNC_TEAM, global_party.CLEAR_ROSTER),
                (
                    target_id,
                    BROADCAST_ATTRIBUTES,
                    global_party.membership_attributes(target_id, group=membership["is_group"]),
                ),
                *self.team_updates(database, team_id, peers),
            ]
        if message == global_party.CHANGE_LEADER:
            target_id = global_party.member_target(payload, message=message, decoded=decoded)
            membership = local_party.party_for(database, role_id)
            if target_id is None or membership is None:
                return []
            local_party.transfer_leadership(database, role_id, target_id, membership["membership_id"])
            return self.team_updates(database, membership["id"], peers)
        if not payload and (membership := local_party.party_for(database, role_id)) is not None:
            team_id = membership["id"]
            local_party.leave(database, role_id, team_id, membership["membership_id"])
            return [
                (role_id, global_party.SYNC_TEAM, global_party.CLEAR_ROSTER),
                (
                    role_id,
                    BROADCAST_ATTRIBUTES,
                    global_party.membership_attributes(role_id, group=membership["is_group"]),
                ),
                *self.team_updates(database, team_id, peers),
            ]
        return []

    def sync_guild_chat_membership(self, account, role_id, guild_id):
        """Publish a committed local membership change to an active game role.

        The HTTP caller holds the role's account lock until after this update
        is queued, so it remains ordered with that account's game requests.

        Args:
            account: Authenticated account whose session the HTTP caller holds.
            role_id: Character whose membership changed.
            guild_id: Confirmed local guild ID, or None after departure.
        """
        if self.scene_players or self.guild_training is not None:
            handler = self.active_handler(account, role_id)
            if handler is not None and not handler.role_selection_pending:
                with suppress(OSError):
                    handler.publish_guild_chat_membership(guild_id)

    def propose_guild_alliance(self, account_id, role_id, payload, *, decoded=None):
        """Submit an alliance to the selected guild through the existing guild rules.

        The authored profile accepts the one-day request shape and uses the
        ordinary persistent local relation, whose lifecycle is explicit.

        Args:
            account_id: Account expected to own the selected role.
            role_id: Current role sending the proposal.
            payload: Protobuf body carrying the target, day value and operation.
            decoded: Optional request model from the dispatcher.
        """
        values = catalog.single_values(GUILD_ALLIANCE_APPLY, payload, decoded=decoded, nested=True)
        if not values or 1 not in values or values.get(2) != PROPOSE_GUILD_ALLIANCE:
            return
        proposal = {field.number: value for field, value in values[1].ListFields()}
        target = proposal.get(1, 0)
        if not 0 < target < 2**63 or proposal.get(2) != AUTHORED_GUILD_PROPOSAL_DAYS:
            return
        try:
            with self.world.transaction(write=True) as database:
                if owned_role(database, account_id, role_id) is None:
                    return
                local_guild.apply(database, role_id, account_id, {"action": "propose_pact", "target": target})
        except RuleError:
            return
        if self.guild_alliance_accept:
            self.notify_pending_alliances(role_id, target)

    def respond_to_guild_alliance(self, account_id, role_id, payload, *, decoded=None):
        """Accept, decline, or dissolve an alliance through the existing guild rules.

        Resolve the named guild's matching relation in the write transaction.
        Only a pending proposal from that guild can be accepted or declined.
        Dissolution requires an active alliance and both authored options.

        Args:
            account_id: Account expected to own the selected role.
            role_id: Current role performing the operation.
            payload: Protobuf body with the other guild's GUID and operation.
            decoded: Optional request model from the dispatcher.
        """
        args = catalog.unsigned_arguments(GUILD_ALLIANCE_RESPONSE, payload, 2, decoded=decoded)
        if not args:
            return
        other_guild, operation = args
        if not 0 < other_guild < 2**63 or operation not in (
            ACCEPT_GUILD_ALLIANCE,
            DECLINE_GUILD_ALLIANCE,
            DISSOLVE_GUILD_ALLIANCE,
        ):
            return
        dissolve = operation == DISSOLVE_GUILD_ALLIANCE
        if dissolve and not self.guild_alliance_propose:
            return
        action = "accept_pact" if operation == ACCEPT_GUILD_ALLIANCE else "end_pact"
        with self.world.transaction(write=True) as database:
            if owned_role(database, account_id, role_id) is None:
                return
            current = local_guild.membership(database, role_id)
            if current is None or current["id"] == other_guild:
                return
            pair = sorted((current["id"], other_guild))
            relation = guild_store.relation(database, pair)
            status = "active" if dissolve else "pending"
            if relation is None or relation["kind"] != "pact" or relation["status"] != status:
                return
            if not dissolve and relation["proposed_by"] != other_guild:
                return
            try:
                local_guild.apply(database, role_id, account_id, {"action": action, "target": relation["id"]})
            except RuleError:
                return
        if not dissolve and self.guild_alliance_propose:
            self.notify_pending_alliances(role_id, other_guild)

    def notify_pending_alliances(self, leader_id, other_guild_id):
        """Refresh both leaders after a TCP alliance change has been committed.

        An offline leader receives the same saved list on the next entry.

        Args:
            leader_id: Acting leader whose request changed the pending list.
            other_guild_id: Guild on the other side of the change.
        """
        with self.world.transaction() as database:
            other = guild_store.leader(database, other_guild_id)
        leaders = {leader_id}
        if other is not None:
            leaders.add(other)
        with self.connections_lock:
            peers = [(peer, peer.role_id) for peer in self.connections if peer.role_id in leaders]
        for peer, role_id in peers:
            with suppress(OSError):
                peer.publish_pending_alliances(role_id)

    def has_guild_membership(self, role_id, guild_id):
        """Check the recipient's current membership before sending queued chat.

        Args:
            role_id: The destination character ID.
            guild_id: The guild that the sender addressed.

        Returns:
            Whether the destination is still an accepted member.
        """
        with suppress(storage_errors.Error), self.world.transaction() as database:
            membership = local_guild.membership(database, role_id)
            return membership is not None and membership["id"] == guild_id
        return False

    def guild_chat_audience(self, database, role_id):
        """Read the sender's accepted guild and its unblocked members."""
        membership = local_guild.membership(database, role_id)
        if membership is None:
            return None
        guild_id = membership["id"]
        blocked = local_friends.blocked_chat_recipient_ids(database, role_id)
        return guild_id, {
            m["id"]: m["membership_id"] for m in local_guild.members(database, guild_id) if m["id"] not in blocked
        }

    def send_guild_chat(self, handler, content, *, channel=GUILD_CHAT_CHANNEL, material_item_id=None, recording=None):
        """Queue Guild text or a voice reference for ready roles in the sender's accepted guild.

        Resolve the author, roster and recipient block list together. A client
        cannot choose another guild or override a recipient's block.

        Args:
            handler: The ready game connection of the sender.
            content: The validated text from the chat request.
            channel: The Guild or authored Guild Horn packet channel.
            material_item_id: Optional backpack item charged for this message.
            recording: Optional file identifier and duration for ordinary Guild chat.

        Returns:
            A deferred paid delivery, or None for a free message or rejection.
        """
        role_id = handler.role_id
        peers = self.team_peers()
        if role_id not in peers or peers[role_id][0] is not handler:
            return
        try:
            with self.world.transaction(write=material_item_id is not None) as database:
                audience = self.guild_chat_audience(database, role_id)
                if audience is None:
                    return
                guild_id, members = audience
                author = owned_role(database, handler.account.id, role_id)
                if author is None:
                    return
                slots = spend_material(database, role_id, material_item_id, 1) if material_item_id is not None else None
                if material_item_id is not None and slots is None:
                    return
        except storage_errors.Error:
            return
        body = chat_delivery(content, channel, author)
        if material_item_id is not None:
            return PreparedGuildHornChat(body, slots, guild_id, frozenset(members))
        self.deliver_group_chat(peers, members, role_id, channel, body, recording, guild_id=guild_id)

    def broadcast_public_chat(self, payload, *, local_author_id=None):
        """Send a public message to the roles currently receiving chat in this world.

        Bind queued messages to each recipient's confirmed scene so changing
        roles before the writer sends the message invalidates that delivery.

        Args:
            payload: Public chat bytes or a World message with a recording reference.
            local_author_id: Local sender, omitted when a peer world owns the ID.
        """
        blocked = set()
        if local_author_id is not None:
            with self.world.transaction() as database:
                blocked = local_friends.blocked_chat_recipient_ids(database, local_author_id)
        if self.scene_players:
            recipients = self.team_peers().values()
        else:
            with self.connections_lock:
                recipients = tuple((handler, None) for handler in self.connections)
        receipt = None
        if isinstance(payload, PreparedWorldVoice):
            receipt = VoiceReceipt(
                payload.index, local_author_id, WORLD_CHAT_CHANNEL, payload.file_id, monotonic() + WORLD_CHAT_LINK_TTL
            )
            payload = payload.payload
        for handler, player in recipients:
            recipient_id = player.role["id"] if player is not None else handler.role_id
            if recipient_id in blocked:
                continue
            try:
                on_sent = None
                if receipt is not None:
                    on_sent = partial(handler.voice_receipts.append, receipt)
                handler.reply(RECEIVE_WORLD_CHAT, payload, expected_player=player, on_sent=on_sent)
            except OSError:
                pass

    def allocate_world_chat_link_indices(self):
        with self.world_chat_links_lock:
            if self.next_world_chat_link_index + 1 > MAX_STAT:
                return None
            pair = (self.next_world_chat_link_index, self.next_world_chat_link_index + 1)
            self.next_world_chat_link_index += 2
            return pair

    def remember_world_chat_link(self, pair, sender, item_id, item_guid, recipient, *, guild_id=None):
        now = monotonic()
        with self.world_chat_links_lock:
            self.world_chat_links = {key: value for key, value in self.world_chat_links.items() if value[6] > now}
            if len(self.world_chat_links) >= MAX_WORLD_CHAT_LINKS:
                oldest = min(self.world_chat_links, key=lambda key: self.world_chat_links[key][6])
                del self.world_chat_links[oldest]
            self.world_chat_links[pair] = (
                sender,
                sender.role_id,
                item_id,
                item_guid,
                recipient,
                recipient.role_id,
                now + WORLD_CHAT_LINK_TTL,
                guild_id,
            )

    def clear_world_chat_links_for_handler(self, handler):
        with self.world_chat_links_lock:
            self.world_chat_links = {
                key: value for key, value in self.world_chat_links.items() if handler not in (value[0], value[4])
            }

    def resolve_world_chat_link(self, recipient, pair):
        """Recheck the audience, sender and item ownership before resolving a chat link.

        Args:
            recipient: Connection requesting the shared item.
            pair: Both link identifiers in the download request.

        Returns:
            The sender's current stack, or None if the link is stale or no longer visible.
        """
        with self.world_chat_links_lock:
            entry = self.world_chat_links.get(pair)
            if entry is None or entry[4] is not recipient or entry[6] <= monotonic():
                return None
            sender, sender_role_id, item_id, item_guid, _, recipient_role_id, _, guild_id = entry
        if (
            sender.role_id != sender_role_id
            or sender.account.game_socket is not sender.request
            or self.active_handler(sender.account, sender_role_id) is not sender
        ):
            with self.world_chat_links_lock:
                self.world_chat_links.pop(pair, None)
            return None
        with self.world.transaction() as database:
            if guild_id is not None:
                audience = self.guild_chat_audience(database, sender_role_id)
                if audience is None or audience[0] != guild_id or recipient_role_id not in audience[1]:
                    return None
            stack = owned_bag_stack(database, sender_role_id, item_guid)
        if stack is None or stack[1].item_id != item_id:
            with self.world_chat_links_lock:
                self.world_chat_links.pop(pair, None)
            return None
        return stack[1]

    def broadcast_item_link_chat(self, chat):
        """Send an owned item link to its eligible public chat audience.

        Args:
            chat: Prepared Nearby, Guild or World item link.

        Keep the sender lock only while taking the narrow audience snapshot.
        Release it before fanout to avoid nesting it with recipient session locks.
        """
        guild_id = None
        if chat.channel == GUILD_CHAT_CHANNEL:
            sender = chat.sender
            with sender.account.lock:
                if (
                    sender.role_id != chat.sender_role_id
                    or sender.role_selection_pending
                    or not sender.scene_acknowledged
                    or self.active_handler(sender.account, chat.sender_role_id) is not sender
                ):
                    return
                peers = self.team_peers()
                with self.world.transaction() as database:
                    audience = self.guild_chat_audience(database, chat.sender_role_id)
                if audience is None:
                    return
                guild_id, members = audience
            recipients = [(role_id, *peers[role_id]) for role_id in peers.keys() & members]
        elif chat.channel == NEARBY_CHAT_CHANNEL:
            sender = chat.sender
            with sender.account.lock:
                if (
                    sender.role_id != chat.sender_role_id
                    or sender.role_selection_pending
                    or not sender.scene_acknowledged
                    or self.active_handler(sender.account, chat.sender_role_id) is not sender
                ):
                    return
                reachable = self.nearby_chat_audience(sender.account)
                if reachable is None:
                    return
                player, audience = reachable
                if player is not sender.scene_player or player.role["id"] != chat.sender_role_id:
                    return
                with self.world.transaction() as database:
                    blocked = local_friends.blocked_chat_recipient_ids(database, chat.sender_role_id)
            recipients = [
                (role_id, peer, player)
                for role_id, (peer, player) in self.team_peers().items()
                if player in audience and role_id not in blocked
            ]
        else:
            with self.connections_lock:
                connections = tuple(self.connections)
            with self.world.transaction() as database:
                blocked = local_friends.blocked_chat_recipient_ids(database, chat.sender_role_id)
            recipients = []
            for handler in connections:
                role_id = handler.role_id
                player = handler.scene_player
                if (
                    role_id is None
                    or role_id in blocked
                    or player is None
                    or handler.role_selection_pending
                    or not handler.scene_acknowledged
                    or handler.account.game_socket is not handler.request
                ):
                    continue
                recipients.append((role_id, handler, player))

        for role_id, handler, player in recipients:
            pair = self.allocate_world_chat_link_indices()
            if pair is None:
                return
            info = {"f1": CHATLINK_ITEM, "f3": [chat.item_guid], "f4": chat.item_id, "f5": list(pair)}
            body = command_type(RECEIVE_WORLD_CHAT)(
                f1=chat.content, f2=chat.channel, f5=chat.author, f10=[info]
            ).SerializeToString()
            if chat.style is not None:
                body += command_type(RECEIVE_WORLD_CHAT)(f9=chat.style).SerializeToString()
            handler.reply(
                RECEIVE_WORLD_CHAT,
                body,
                expected_player=player,
                guild_id=guild_id,
                on_sent=lambda h=handler, r=role_id, p=pair: (
                    self.remember_world_chat_link(p, chat.sender, chat.item_id, chat.item_guid, h, guild_id=guild_id)
                    if h.role_id == r
                    and h.scene_acknowledged
                    and not h.role_selection_pending
                    and self.active_handler(h.account, r) is h
                    and self.active_handler(chat.sender.account, chat.sender_role_id) is chat.sender
                    else None
                ),
            )

    def finish_request(self, request, client_address):
        """Run this TCP connection with its own world calendar.

        Args:
            request: Accepted socket.
            client_address: Remote address.
        """
        with global_world_time.calendar(self.world.settings.game):
            super().finish_request(request, client_address)

    def serve_forever(self, poll_interval=0.5):
        """Use the active world calendar for timer and heartbeat processing.

        Args:
            poll_interval: Maximum seconds between listener polls.
        """
        with global_world_time.calendar(self.world.settings.game):
            super().serve_forever(poll_interval)

    def service_actions(self):
        """Advance each live session's timers and heartbeat independently.

        Check readiness, mission, combat and scored match deadlines between heartbeats.
        """
        if self.request_diagnostics is not None:
            self.request_diagnostics.flush_due()
        if self.chat_relay:
            for message in self.chat_relay.receive():
                self.broadcast_public_chat(message)
        with self.connections_lock:
            if self.duels.pairs:
                self.advance_duels_locked(self.world.clock())
        if self.market is not None:
            current_second = int(self.world.clock())
            if current_second != self.last_market_review:
                self.last_market_review = current_second
                try:
                    self.settle_market_deals(current_second)
                except storage_errors.Error as error:
                    record("market_review_failed", error=str(error))
        if self.timed_ground_items:
            ground_now = self.world.clock()
            if self.last_ground_review is None or int(ground_now) != int(self.last_ground_review):
                try:
                    self.advance_ground_drops(ground_now)
                    self.last_ground_review = ground_now
                except storage_errors.Error as error:
                    record("ground_review_failed", error=str(error))
        global_guild_signup.expire(self)
        if self.phoenix_readiness is not None:
            self.phoenix_readiness.advance(self)
        if self.shared_targets:
            self.advance_shared_respawns()
        now = monotonic()
        heartbeat_due = now >= self.next_heartbeat
        has_timers = (
            self.has_mission_timers
            or self.has_story_timers
            or self.has_practice_counter_buffs
            or self.has_copy_victories
            or bool(self.practice_scoring)
            or self.has_group_copy_results
            or self.has_cuju_round
        )
        if not heartbeat_due and not has_timers:
            return
        if heartbeat_due:
            self.next_heartbeat = now + HEARTBEAT_SECONDS
            with self.team_lock:
                wall_time = self.world.clock()
                for role_id, queue in tuple(self.team_invites.items()):
                    if all((offer.shown_until or offer.wait_until) <= wall_time for offer in queue):
                        del self.team_invites[role_id]
                self.advance_team_join_requests(wall_time)
                queue = self.world.matchmaking_queue
                expired = [
                    role
                    for role, entry in queue.items()
                    if entry.destination == global_phoenix.VALE_QUEUE and entry.expires_at <= wall_time
                ]
                if expired:
                    for role in expired:
                        del queue[role]
                    self.send_team_updates(
                        self.team_peers(),
                        [(role, global_party.AUTO_TEAM_RESULT, global_phoenix.STOP_MATCHING) for role in expired],
                    )
        wall_time = self.world.clock() if has_timers else None
        with self.connections_lock:
            connections = tuple(self.connections)
        for handler in connections:
            try:
                if self.has_group_copy_results and handler.group_copy_timeout_due(wall_time):
                    handler.queue_scene_update(refresh=True)
                if not heartbeat_due and not (
                    handler.mission_timer_due(wall_time)
                    or handler.story_timeout_due(wall_time)
                    or handler.practice_counter_buff_due(wall_time)
                    or handler.practice_result_due(wall_time)
                    or handler.copy_victory_due(wall_time)
                    or (self.has_cuju_round and handler.cuju_deadline_due(wall_time))
                ):
                    continue
            except storage_errors.OperationalError as error:
                if not write_contention(error):
                    raise
                continue
            if self.scene_players:
                handler.queue_scene_update(tick=True)
            else:
                try:
                    handler.periodic_update()
                except storage_errors.Error as error:
                    record(
                        "game_session_closed",
                        role_id=handler.role_id,
                        **session_error_details(error, "periodic_update"),
                    )
                    handler.stop_scene_updates()
                except OSError:
                    pass

    def ground_release(self, item_id):
        """Set a protection deadline only for explicitly tradable items in shared worlds."""
        if self.public_ground_items and transferable(self.bag, item_id):
            return self.world.clock() + self.world.settings.game.pickup_protection_seconds
        return None

    def ground_deadline(self):
        """Determine the lifetime of a newly created ground object.

        Returns:
            Absolute world time or None for persistent drops.
        """
        lifetime = self.world.settings.game.ground_seconds
        return None if lifetime is None else self.world.clock() + lifetime

    def advance_ground_drops(self, now):
        """Remove expired drops and notify current observers after commit.

        Args:
            now: World clock in seconds.
        """
        with self.world.transaction(write=True) as database:
            expired = expire_ground_drops(database, now)
            if self.public_ground_items:
                rooms = ground_store.newly_public_rooms(database, self.last_ground_review, now)
                rooms.update((scene, instance) for _, _, _, scene, instance in expired)
        if self.public_ground_items:
            self.refresh_shared_rooms(rooms)
            return
        if not expired:
            return
        rooms = set()
        with self.connections_lock:
            peers = {peer.role_id: peer for peer in self.connections if peer.scene_acknowledged}
        for obj_id, owner, party_id, scene_class, instance in expired:
            if party_id is not None:
                rooms.add((scene_class, instance))
            elif (peer := peers.get(owner)) is not None:
                try:
                    with peer.send_lock:
                        if (
                            peer.role_id == owner
                            and peer.scene_acknowledged
                            and (peer.scene.class_id, peer.scene.instance) == (scene_class, instance)
                        ):
                            peer.write_reply(
                                DELETE_OBJECT, command_type(DELETE_OBJECT)(f1=obj_id), expected_player=peer.scene_player
                            )
                except OSError:
                    pass
        self.refresh_shared_rooms(rooms)

    def advance_shared_respawns(self):
        """Advance shared corpse removals and respawns before notifying observers."""
        now = int(self.world.clock() * 1000)
        try:
            with self.world.transaction() as database:
                rooms = [room for room in shared_spawn_rooms_due(database, now) if room[0] in self.shared_targets]
                if not rooms:
                    return
            with self.world.transaction(write=True) as database:
                changed = set()
                for room in rooms:
                    removed = remove_due_shared_corpses(database, *room, now)
                    restored = restore_due_shared_spawns(database, *room, now)
                    if removed or restored:
                        changed.add(room)
        except storage_errors.Error as error:
            record("game_shared_respawn_delayed", reason=type(error).__name__)
            return
        self.refresh_shared_rooms(changed)

    def refresh_shared_rooms(self, rooms):
        """Queue reconciliation for ready observers in the changed rooms.

        Args:
            rooms: Scene class and instance pairs with committed changes.
        """
        if not rooms:
            return
        with self.connections_lock:
            listeners = []
            for peer in self.connections:
                player = peer.scene_player
                if player is None:
                    continue
                parent = player.parent_copy
                if player.room in rooms or (parent is not None and (parent.class_id, parent.instance) in rooms):
                    listeners.append(peer)
        for peer in listeners:
            peer.queue_scene_update(refresh=True)

    def shared_target_snapshot(self, scene, *, settle=False):
        """Read the committed state used to reconcile one room's shared actors.

        Args:
            scene: Current scene and instance for the recipient.
            settle: Wait for an in-flight final attack before reading the deadline outcome.

        Returns:
            Scene actors, their outward IDs, and their saved or initial shared state.
        """
        entries = self.shared_targets[scene.class_id]
        with self.world.transaction(write=settle) as database:
            saved = load_shared_spawns(database, scene.class_id, scene.instance)
        targets = []
        for npc in scene.npcs:
            if (entry := entries.get(npc.server_id)) is not None:
                state = saved.get(npc.server_id, SharedSpawn(entry.hp, 1, None, entry.hp))
                targets.append((npc, entry.wire_id(npc.server_id, state.generation), state))
        return targets

    def copy_signal_members(self, database, peers, character_id, party_id):
        """Match a live room to committed party membership and copy progress.

        An acknowledged scene player identifies a single visit. Returning to
        the same room requires fresh consent even if party membership survived.

        Args:
            database: Current signal transaction.
            peers: Acknowledged players sampled before the transaction.
            character_id: Party member requesting the signal.
            party_id: Current party of the requester.

        Returns:
            Membership and visit identities for live participants in the copy.
        """
        visitor = peers[character_id][1]
        if self._group_copy_progress(database, visitor.scene)["status"] != "active":
            return {}
        roster = self.copy_rosters.get(visitor.scene.class_id)
        admitted = {}
        for role_id, membership_id in party_store.present(database, party_id, *visitor.room):
            if role_id in peers and (roster is None or role_id in roster):
                handler, player = peers[role_id]
                if (
                    player.room == visitor.room
                    and handler.owns_scene_player(player)
                    and self.permits_room_action(database, player.role, player.scene)
                ):
                    admitted[role_id] = (membership_id, player)
        return admitted

    def visit_room(self, number, deadline=None, *, scene_class=global_phoenix.DESTINATION):
        """Share a single scene object among all connections to the same live room."""
        template = self.scenes[scene_class]
        if template.copy_deadline is not None:
            deadline = min(deadline, template.copy_deadline) if deadline is not None else template.copy_deadline
        if template.instance == number and deadline == template.copy_deadline:
            return template
        key = (scene_class, number)
        with self.visit_rooms_lock:
            scene = self.visit_rooms.get(key)
            if scene is None:
                scene = replace(template, instance=number, copy_deadline=deadline)
                self.visit_rooms[key] = scene
            return scene

    def visit_map(self, root, scene_class):
        """Keep the original admission number on a configured secondary map."""
        if scene_class == root.class_id:
            return root
        return self.visit_room(root.instance, scene_class=scene_class)

    def assigned_copy(self, database, role):
        """Resolve the room assigned to this participant for progress and rewards."""
        if role is None:
            return None
        scene = self.scenes.get(role["scene_class"])
        if scene is None or scene.class_id not in self.visit_maps or not self.has_group_visits:
            return scene
        visit = visits.current(database, role["id"])
        if visit is None:
            return None if self.group_admission else scene
        return self._visit_scene(database, role, visit)

    def permits_room_action(self, database, role, scene):
        """Check participation before changing state on any floor of a group visit.

        Victory can open a portal or leave loot available until the deadline.
        Rejoining the same party does not renew the original admission.

        Args:
            database: Transaction containing the requested action.
            role: Character assigned to the room.
            scene: Live room or secondary floor.

        Returns:
            Whether the action belongs to a current admission or an ordinary map.
        """
        if scene.arrival_only:
            return scene.instance == role["id"] and self.can_restore_arrival(database, role, scene)
        if not self.group_admission or scene.class_id not in self.visit_maps:
            return True
        root = self.assigned_copy(database, role)
        return (
            root is not None
            and role["scene_class"] == scene.class_id
            and root.instance == scene.instance
            and (root.copy_deadline is None or self.world.clock() < root.copy_deadline)
        )

    def _visit_scene(self, database, role, visit):
        """Check that the admission still belongs to this member and room."""
        scene = self.scenes.get(visit["destination"])
        membership = party_store.party_for(database, role["id"])
        if (
            not self.group_admission
            or scene is None
            or membership is None
            or membership["membership_id"] != visit["membership_id"]
            or membership["id"] != visit["party_id"]
            or visit["destination"] != global_phoenix.DESTINATION
            or role["scene_class"] not in self.visit_maps
            or visit["instance"] != role["scene_instance"]
            or not self.phoenix_readiness.permits(role["id"])
        ):
            return None
        room = visits.owner(database, visit)
        return self.visit_room(visit["instance"], room["deadline"]) if room is not None else None

    def group_copy_result(self, account_id, role_id):
        """Read the outcome of the role's assigned authored group copy.

        An authored progress profile succeeds when every configured target has
        been defeated before attacks close at the deadline. Committed target
        generations preserve the outcome across respawn and server restart.
        Serialize the read with attacks so a final hit can settle first.

        Args:
            account_id: Authenticated owner of the selected role.
            role_id: Role whose current saved instance is requested.

        Returns:
            The shared outcome, or None when this role has no matching copy.

        Raises:
            storage_errors.Error: The saved assignment or progress could not be read.
        """
        with self.world.transaction(write=True) as database:
            role = owned_role(database, account_id, role_id)
            scene = self.assigned_copy(database, role)
            if scene is None or not scene.copy_progress or role["scene_instance"] != scene.instance:
                return None
            return self._group_copy_progress(database, scene)

    def _group_copy_progress(self, database, scene):
        """Calculate the shared outcome used by result views and reward claims.

        Args:
            database: Connection holding the caller's transaction.
            scene: Authored instance that defines the targets and deadline.

        Returns:
            The instance's target counts, deadline and status.
        """
        targets = self.shared_targets[scene.class_id]
        saved = load_shared_spawns(database, scene.class_id, scene.instance)
        cleared = shared_defeat_count(saved[actor_id] for actor_id in targets.keys() & saved.keys())
        status = "active"
        if targets and cleared == len(targets):
            status = "cleared"
        elif self.world.clock() >= scene.copy_deadline:
            status = "timeout"
        return {
            "scene_class": scene.class_id,
            "instance": scene.instance,
            "deadline": scene.copy_deadline,
            "total": len(targets),
            "cleared": cleared,
            "status": status,
        }

    def claim_group_copy_reward(self, account, role_id):
        """Grant the saved result reward to one of its authored participants.

        The result check, item delivery and unique receipt share one SQLite
        transaction so a failed grant cannot consume the participant's claim.

        Args:
            account: Authenticated owner locked by the requesting session.
            role_id: Role requesting its reward.

        Returns:
            An HTTP status and JSON-ready claim result.

        Raises:
            storage_errors.Error: The result or reward transaction could not be saved.
        """
        status, response, delivery = self.store_group_copy_reward(account, role_id)
        if delivery is not None and (handler := self.active_handler(account, role_id)) is not None:
            with suppress(OSError):
                handler.publish_copy_delivery(*delivery)
        return status, response

    def store_group_copy_reward(self, account, role_id):
        """Commit a receipt before publishing the win or any inventory changes.

        Args:
            account: Owner holding the account lock.
            role_id: Participating character.

        Returns:
            Status, response and the committed delivery, if any.

        Raises:
            storage_errors.Error: The transaction failed and was rolled back.
        """
        with self.world.transaction(write=True) as database:
            role = owned_role(database, account.id, role_id)
            scene = self.assigned_copy(database, role)
            reward = scene.copy_reward if scene is not None else None
            if (
                reward is None
                or role["scene_instance"] != scene.instance
                or (reward["role_ids"] != "participants" and role_id not in reward["role_ids"])
            ):
                return 404, {"error": "group_copy_reward_unavailable"}, None

            if self._group_copy_progress(database, scene)["status"] != "cleared":
                return 409, {"error": "group_copy_reward_not_ready"}, None

            if copy_rewards.claimed(database, scene, role_id):
                return 409, {"error": "group_copy_reward_claimed"}, None

            grant = ItemDelivery.for_world(self.world, "reward", "Group Copy")
            slots = grant(database, role_id, self.bag, reward["item_id"], reward["quantity"])
            if slots is None:
                return 409, {"error": "group_copy_reward_bag_full"}, None
            receipt_id = copy_rewards.record(database, scene, role_id, reward)
        response = {
            "receipt_id": receipt_id,
            "scene_class": scene.class_id,
            "instance": scene.instance,
            "item_id": reward["item_id"],
            "quantity": reward["quantity"],
        }
        return 201, response, (grant, slots)

    def server_close(self):
        """Close active game sessions before releasing the listening socket."""
        with self.connections_lock:
            self.scene_connections_closed = True
            connections = tuple(self.connections)
        for handler in connections:
            handler.stop_scene_updates()
        super().server_close()
        if self.request_diagnostics is not None:
            self.request_diagnostics.flush_due(closing=True)
        if self.chat_relay:
            self.chat_relay.close()

    @staticmethod
    def session_valid(account, token):
        active_token = account.token
        return bool(active_token and monotonic() < account.deadline and secrets.compare_digest(active_token, token))

    def issue_ticket(self, account, *, identity=None):
        """Reserve one short-lived game admission per device or diagnostic login.

        Args:
            account: Verified owner of the requested admission.
            identity: Optional client identity carrying the grant expiry in Unix seconds.

        Returns:
            An opaque one-use ticket and its remaining lifetime.
        """
        now = monotonic()
        ticket = secrets.token_hex(16)
        token = account.token if identity is None else identity.device
        expires = account.deadline if identity is None else now + (identity.expires - int(self.world.clock()))
        deadline = min(expires, now + TICKET_SECONDS)
        with self.tickets_lock:
            self.tickets = {
                key: value
                for key, value in self.tickets.items()
                if value[2] > now and (value[0] is not account or (identity is not None and value[1] != token))
            }
            self.tickets[ticket.encode("ascii")] = (account, token, deadline)
        reply = {"ticket": ticket, "expires_in": max(0, int(deadline - now))}
        if self.cdn_address:
            reply["cdn"] = self.cdn_address
        return reply

    def redeem_ticket(self, ticket, connection):
        """Replace an existing game connection only after a valid ticket is consumed.

        Args:
            ticket: Opaque local ticket decoded from the login message.
            connection: Incoming game socket.

        Returns:
            The account and its in-process identity, or None after rejection.
        """
        if not isinstance(ticket, bytes) or len(ticket) != 32:
            return None
        with self.tickets_lock:
            entry = self.tickets.pop(ticket, None)
        if entry is None:
            record("game_reject_reason", reason="no_entry", known=len(self.tickets))
            return None
        account, token, deadline = entry
        with account.lock:
            # Lab policy: the ticket is one-use and lives with the session;
            # its age is not checked because menu navigation time is
            # unbounded (Unity may send CG_LOGIN minutes after onLogin).
            if self.world.sign_ins is not None:
                if not self.world.sign_ins.admit(account, token):
                    record("game_reject_reason", reason="admit")
                    return None
            elif not self.session_valid(account, token):
                return None
            previous = account.game_socket
            account.game_socket = connection
        if previous is not None:
            close_game_socket(previous)
        return account, token

    def roles(self, account_id):
        """List the account's playable characters."""
        return list_roles(self.world.account_store, account_id)

    def role(self, account_id, role_id):
        """Read one playable character owned by this account."""
        return get_role(self.world.account_store, account_id, role_id)

    def practice_pet_roster(self, account_id, role_id, *, database=None):
        """Read the owner's companions in stable GUID order from one snapshot.

        Args:
            account_id: Account expected to own the role.
            role_id: Character whose pet roster is requested.
            database: Optional connection in the caller's transaction.

        Returns:
            Rows with stable identity, satiety and battle selection.
        """
        with self.world.transaction() if database is None else nullcontext(database) as reader:
            return tame_store.roster(reader, account_id, role_id)

    def select_owned_practice_pet(self, account_id, role_id, requested):
        """Switch selection in one write after checking the exact owned GUID.

        Args:
            account_id: Account expected to own the role.
            role_id: Character whose pet selection is changing.
            requested: Requested GUID or the clear sentinel.

        Returns:
            Selected species, zero for recall, or None on invalid input.
        """
        with self.world.transaction(write=True) as database:
            pets = self.practice_pet_roster(account_id, role_id, database=database)
            if not pets:
                return None
            if requested == NO_PET_SELECTED:
                guid, species = 0, 0
            else:
                chosen = next((p for p in pets if requested == p["pet_guid"]), None)
                if chosen is None:
                    return None
                guid, species = chosen["pet_guid"], chosen["data_id"]
            tame_store.select_pet(database, role_id, guid, len(pets))
            return species

    def feed_practice_pet(self, account_id, role_id, payload, *, decoded=None):
        """Feed one owned companion using its configured meal in the bag transaction.

        Args:
            account_id: Account expected to own the current role.
            role_id: Character attempting to feed the pet.
            payload: Protobuf body with the requested meal.
            decoded: Optional request model from the dispatcher.

        Returns:
            Bag changes, hunger, pet GUID and food ID, or None for a refused meal.
        """
        with self.world.transaction(write=True) as database:
            for owned in self.practice_pet_roster(account_id, role_id, database=database):
                pet = self.tame_profiles.get((role_id, owned["data_id"]))
                guid = owned["pet_guid"]
                if pet and pet.food and global_pet_feeding.matches_meal(payload, guid, pet.food, decoded=decoded):
                    meal = global_pet_feeding.feed_owned_pet(
                        database,
                        role_id,
                        owned["hunger"],
                        pet.food,
                        pet_guid=guid,
                    )
                    if meal is not None:
                        return (*meal, guid, pet.food.item_id)
            return None

    def grant_practice_tame(self, account_id, pet):
        """Capture a species once, preserving the original first companion GUID.

        Args:
            account_id: Account expected to own the configured role.
            pet: The scene's authored capture profile.

        Returns:
            Whether this request inserted a new row.
        """
        with self.world.transaction(write=True) as database:
            return tame_store.grant(database, account_id, pet.role_id, pet.data_id, pet.name)

    def basic_attack_for(self, role):
        if role["id"] == self.empty_probe_skills_role_id:
            return None
        attack = self.attacks.get(role["profession"])
        return attack if attack is not None and role["level"] >= attack.min_level else None

    def target_health(self, database, role_id, scene):
        """Read ordinary targets and replace the score target with its match HP."""
        health = load_target_health(database, role_id, scene)
        if admission := self.practice_scoring.get(scene.class_id):
            target = admission.battle.score_target
            health.pop(target, None)
            if scene.class_id in self.practice_battle_conflicts:
                health[target] = 0
            else:
                match = (scene.class_id, scene.instance, admission.battle.start_at)
                saved = global_practice_battle.health(database, match, role_id, target)
                if saved is not None:
                    health[target] = saved
        return health

    def combat_target_hp(self, database, role_id, scene, actor, health):
        target = self.combat_targets.get((scene.class_id, actor.server_id))
        if (
            target is None
            or actor.server_id == role_id
            or not target.available(health)
            or (
                target.requires_mission is not None
                and mission_stage(database, role_id, target.requires_mission) != ACCEPTED
            )
        ):
            return 0
        return min(target.hp, health.get(actor.server_id, target.hp))

    def attack(self, account_id, role_id, scene, skill_id, target_id, *, visible_shared=None, completing=None):
        """Validate an opted-in preparation or apply an attack and its rewards.

        Save both resource changes with the cooldown, target HP and rewards.
        An authored practice target can counter once if it survives the full
        attack. Report its optional effect only when the counter reduces the
        role's health without defeating the role.
        Scripted copies limit combat to actors in the role's saved event.
        Resolve outward skill IDs using the saved rank in the same transaction.
        Read the personal guild training rank there for opted-in basic damage.

        Args:
            account_id: Account expected to own the attacker.
            role_id: Attacking character.
            scene: Character's active scene.
            skill_id: Requested attack skill.
            target_id: Wire ID of the primary target in the scene.
            visible_shared: Shared generations keyed by wire IDs published to the attacker.
            completing: Previously validated preparation to recheck and commit.

        Returns:
            A preparation with its animation, or committed combat impacts and
            progress with optional return, experience, role changes, counter buff
            and personal ground drops. Each impact includes its stable actor and
            outward object ID. Return None if the attack was rejected.

        Raises:
            storage_errors.IntegrityError: A combat state or reward could not be saved.
        """
        seen = visible_shared or {}
        group_room = self.group_admission and scene.class_id in self.visit_maps
        if (
            target_id == role_id
            or (not group_room and not scene.arrival_only and self.scenes.get(scene.class_id) is not scene)
            or (target_id not in seen and (scene.class_id, target_id) not in self.combat_targets)
        ):
            return None
        shared = self.shared_targets.get(scene.class_id, {})
        with self.world.transaction(write=True) as database:
            role = owned_role(database, account_id, role_id)
            if role is None or not role["hp"] or (role["scene_class"] or self.scene.class_id) != scene.class_id:
                return None
            if scene.arrival_only and not self.permits_room_action(database, role, scene):
                return None
            if group_room:
                root = self.assigned_copy(database, role)
                if root is None or self.visit_map(root, scene.class_id) is not scene:
                    return None
                if root is not scene and not self.visit_active(database, root):
                    return None
            scene_npcs = scene.npcs
            if (quest := self.copy_event_quests.get(scene.class_id)) is not None:
                phase = current_copy_event(database, role_id, quest.mission_id)
                visible_ids = quest.copy_scene.visible_npc_ids(phase) if phase is not None else ()
                if target_id not in visible_ids:
                    return None
                if quest.copy_scene.time_limit_seconds is not None:
                    deadline = mission_store.copy_deadline(database, role_id, quest.mission_id)
                    if deadline is None or self.world.clock() >= deadline:
                        return None
                scene_npcs = tuple(actor for actor in scene_npcs if actor.server_id in visible_ids)
            attack = self.basic_attack_for(role)
            if attack is None:
                return None
            if skill_id in (attack.skill_id, *attack.followup_skill_ids):
                effect = attack.effect
                training = self.guild_training
                if training is not None and training.basic_damage_per_rank:
                    rank = global_guild_training.personal_rank(database, role_id, training.attribute_index)
                    damage = min(MAX_ITEM_INTEGER, effect.damage + rank * training.basic_damage_per_rank)
                    effect = replace(effect, damage=damage)
            else:
                bar = self.skill_bars.get(role["profession"])
                if bar is None or not bar.unlocked(database, role_id):
                    return None
                ranks = load_practice_skill_ranks(database, role_id, bar)
                canonical_id = bar.active_skill_ids(ranks).get(skill_id)
                if (effect := bar.attack_skills.get(canonical_id)) is None:
                    return None
                if ranks.get(canonical_id) == 2:
                    effect = bar.practice_upgrades[canonical_id].effect
            if completing is not None and effect != completing.effect:
                return None
            cost = effect.mana_cost
            if cost and (role["mp"] is None or role["mp"] < cost):
                return None
            position = tuple(role[axis] for axis in "xyz")
            health = self.target_health(database, role_id, scene)
            if (match := self.practice_battles.get(scene.class_id)) is not None:
                radius = match.battle.home_safe_radius
                if radius is not None and any(math.dist(position, army.home) <= radius for army in match.battle.armies):
                    return None
            blocked_score_target = None
            if (admission := self.practice_scoring.get(scene.class_id)) is not None:
                battle = admission.battle
                if not battle.start_at <= self.world.clock() < battle.deadline or not self.practice_player(
                    database, scene, admission, role_id
                ):
                    blocked_score_target = battle.score_target
                elif (
                    battle.finish_on_target
                    and battle_store.winner(database, (scene.class_id, scene.instance, battle.start_at)) is not None
                ):
                    blocked_score_target = battle.score_target
            shared_health = {}
            shared_wire_ids = {}
            primary_actor_id = target_id
            shared_now = None
            if scene.copy_deadline is not None or shared:
                now = self.world.clock()
                if scene.copy_deadline is not None and now >= scene.copy_deadline:
                    return None
            if shared:
                shared_now = int(now * 1000)
                room = (scene.class_id, scene.instance)
                with self.connections_lock:
                    occupied = {
                        player.role["id"]
                        for peer in self.connections
                        if (player := peer.scene_player) is not None
                        and player.room == room
                        and peer.owns_scene_player(player)
                    } | {role_id}
                current = load_shared_spawns(database, scene.class_id, scene.instance)
                for actor_id, entry in shared.items():
                    state = current.get(actor_id, SharedSpawn(entry.hp, 1, None, entry.hp))
                    wire_id = entry.wire_id(actor_id, state.generation)
                    if wire_id is not None and wire_id not in occupied and seen.get(wire_id) == state.generation:
                        shared_health[actor_id] = state
                        shared_wire_ids[actor_id] = wire_id
                        if wire_id == target_id:
                            primary_actor_id = actor_id
                if primary_actor_id in shared and shared_wire_ids.get(primary_actor_id) != target_id:
                    return None

            npc = next((actor for actor in scene_npcs if actor.server_id == primary_actor_id), None)
            if npc is None or (distance := math.dist(position, npc.position)) > effect.radius:
                return None

            def available_health(actor):
                """Return the combat HP of an actor visible to this attacker.

                Args:
                    actor: Configured scene actor under consideration.

                Returns:
                    Positive remaining health if attackable, otherwise zero.
                """
                if actor.server_id == blocked_score_target:
                    return 0
                if actor.server_id in shared:
                    roster = self.copy_rosters.get(scene.class_id)
                    if roster is not None and role_id not in roster:
                        return 0
                    state = shared_health.get(actor.server_id)
                    return state.hp if state is not None else 0
                return self.combat_target_hp(database, role_id, scene, actor, health)

            hp = available_health(npc)
            if not hp:
                return None
            direction = tuple(
                (end - start) / distance if distance else 0.0 for start, end in zip(position, npc.position)
            )
            if effect.cast_ms and completing is None:
                if attack_is_ready(database, role_id, effect, time_ns() // 1_000_000):
                    return PreparedAttack(skill_id, target_id, effect, direction, npc.position, visible_shared)
                return None
            targets = [(npc, hp)]
            if effect.area_radius:
                for actor in scene_npcs:
                    if (
                        actor.server_id == primary_actor_id
                        or math.dist(actor.position, npc.position) > effect.area_radius
                    ):
                        continue
                    if nearby_hp := available_health(actor):
                        targets.append((actor, nearby_hp))
            shared_hits = {
                actor_id: (
                    state.max_hp,
                    state.generation,
                    shared[actor_id].shared_corpse_ms,
                    shared[actor_id].shared_respawn_ms,
                )
                for actor_id, state in shared_health.items()
            }
            practice_target = admission.battle.score_target if admission is not None else None
            impacts = apply_attack(
                database,
                role_id,
                scene,
                targets,
                effect,
                time_ns() // 1_000_000,
                shared=shared_hits,
                shared_now=shared_now,
                practice_target=practice_target,
            )
            if not impacts:
                return None
            if practice_target is not None:
                remaining = next((hp for actor, hp, _ in reversed(impacts) if actor.server_id == practice_target), None)
                if remaining is not None:
                    battle_match = (scene.class_id, scene.instance, admission.battle.start_at)
                    global_practice_battle.remember(database, battle_match, admission.battle_entry_key(scene))
                    global_practice_battle.save_health(database, battle_match, role_id, practice_target, remaining)
                    if remaining == 0 and admission.battle.finish_on_target:
                        battle_store.finish(database, battle_match, role_id)
            owners = {}
            pools = {}
            for actor, hp, damage in impacts:
                target = shared.get(actor.server_id)
                if target is None:
                    continue
                track_drop = scene.party_ground_loot and (
                    target.loot is not None or target.victory_drop is not None or target.victory_drop_pool is not None
                )
                track_exp = scene.share_experience and target.experience > 0
                if track_exp or track_drop:
                    ledger = [] if track_exp and not hp else None
                    owner = record_contribution(
                        database,
                        role_id,
                        scene,
                        actor.server_id,
                        shared_health[actor.server_id].generation,
                        damage,
                        final=not hp,
                        contributions=ledger,
                        opening_hp=target.hp if track_drop and hp + damage == target.hp else 0,
                    )
                    if track_drop and not hp:
                        owners[actor.server_id] = owner
                    if ledger is not None:
                        pools[actor.server_id] = (target.experience, target.hp, actor.position, ledger)
            defeated = [actor for actor, hp, _ in impacts if not hp]
            remaining_hp = role["hp"]
            buff = None
            if npc not in defeated:
                target = self.combat_targets[scene.class_id, primary_actor_id]
                remaining_hp = max(0 if scene.practice_recovery else 1, remaining_hp - target.practice_counter_damage)
                if 0 < remaining_hp < role["hp"]:
                    buff = target.practice_counter_buff
            changed_role = None
            if cost or remaining_hp != role["hp"]:
                role = changed_role = dict(role, hp=remaining_hp, mp=role["mp"] - cost)
                role_store.save_stats(database, role_id, hp=role["hp"], mp=role["mp"])
            peer_awards = []
            amount = sum(
                self.combat_targets[scene.class_id, actor.server_id].experience
                for actor in defeated
                if actor.server_id not in pools
            )
            if pools:
                shares, recipients = self.defeat_experience(database, scene, pools.values())
                amount += shares.pop(role_id, 0)
                for recipient, gained in shares.items():
                    peer, player, member = recipients[recipient]
                    if member["experience"] > MAX_EXPERIENCE - gained:
                        database.rollback()
                        return None
                    updated = self.credit_experience(database, member, gained)
                    peer_awards.append((peer, player, updated, gained, updated["level"] != member["level"]))
            award = None
            if amount:
                if role["experience"] is None or role["experience"] > MAX_EXPERIENCE - amount:
                    database.rollback()
                    return None
                updated = self.credit_experience(database, role, amount)
                award = updated, amount, updated["level"] != role["level"]
            progress = []
            turn_ins = []
            activeness = None
            activity = self.activeness
            activity_day = activity.day(self.world.clock()) if activity is not None and defeated else None
            unlocked = []
            return_route = None
            drops = []
            for actor in defeated:
                if (shared_target := shared.get(actor.server_id)) is not None:
                    owner, party_id = owners.get(actor.server_id, (role_id, None))
                    if shared_target.min_solo_drop_level and role["level"] < shared_target.min_solo_drop_level:
                        continue
                    for reward in shared_target.draw_victory_drops():
                        item = self.bag.items[reward.item_id]
                        drop = place_ground_drop(
                            database,
                            owner,
                            scene,
                            reward.item_id,
                            item.pickup_bound,
                            reward.quantity,
                            actor.position,
                            party_id=party_id,
                            expires_at=self.ground_deadline(),
                            public_at=self.ground_release(reward.item_id),
                        )
                        if drop is None:
                            raise storage_errors.IntegrityError("Could not allocate a victory drop object ID")
                        if drop.party_id is None:
                            drops.append(drop)
                    continue
                if activity is not None:
                    activeness = activity.award_defeat(database, role, activity_day, actor.data_id) or activeness
                for mission in self.missions.values():
                    if (
                        mission.loot is not None
                        and mission.scene_class == scene.class_id
                        and mission.loot.npc_data_id == actor.data_id
                        and (
                            not mission.turn_in_on_defeat
                            or self.combat_targets[scene.class_id, actor.server_id].requires_mission
                            == mission.mission_id
                        )
                        and (result := mission.credit_defeat(database, role_id)) is not None
                    ):
                        progress.append((mission.mission_id, *result))
                        if mission.turn_in_on_defeat and result[1] == COMPLETED:
                            reward = self.change_mission(
                                account_id, role_id, mission, commit=True, from_defeat=True, database=database
                            )
                            if reward is None:
                                database.rollback()
                                return None
                            turn_ins.append((mission, reward))
                health[actor.server_id] = 0
            if defeated:
                defeated_ids = {actor.server_id for actor in defeated}
                for actor in scene_npcs:
                    next_target = self.combat_targets.get((scene.class_id, actor.server_id))
                    if (
                        next_target is not None
                        and defeated_ids.intersection(next_target.requires_defeated)
                        and next_target.available(health)
                        and health.get(actor.server_id, next_target.hp) > 0
                    ):
                        unlocked.append((actor, next_target.hp))
                for quest in self.missions.values():
                    copy = quest.copy_scene
                    if (
                        copy is not None
                        and copy.scene_class == scene.class_id
                        and defeated_ids.intersection(copy.defeat_targets)
                        and all(health.get(actor) == 0 for actor in copy.defeat_targets)
                        and mission_stage(database, role_id, quest.mission_id) == ACCEPTED
                    ):
                        if activity is not None:
                            activeness = (
                                activity.award_copy_completion(
                                    database,
                                    role,
                                    activity_day,
                                    quest.mission_id,
                                )
                                or activeness
                            )
                        if copy.victory_exit_seconds is not None:
                            deadline = int(self.world.clock() * 1000) + copy.victory_exit_seconds * 1000
                            if not mission_store.begin_result(database, role_id, quest.mission_id, deadline):
                                database.rollback()
                                return None
                            return_route = CopyVictory(quest, deadline)
                            continue
                        if not quest.advance(database, role_id, ACCEPTED, COMPLETED):
                            database.rollback()
                            return None
                        progress.append((quest.mission_id, None, COMPLETED))
                        if scene.requires_solo_admission or group_room:
                            continue
                        return_scene = self.scenes[scene.exit_to]
                        return_position = copy.return_position or self.copy_leave_positions.get(scene.class_id)
                        return_route = return_scene, return_position
                        arriving_role = award[0] if award is not None else role
                        self.save_copy_position(
                            database, account_id, arriving_role, return_scene, position=return_position
                        )
            published_impacts = [
                (actor, hp, damage, shared_wire_ids.get(actor.server_id, actor.server_id))
                for actor, hp, damage in impacts
            ]
            return (
                published_impacts,
                direction,
                npc.position,
                progress,
                activeness,
                unlocked,
                return_route,
                award,
                changed_role,
                effect,
                buff,
                drops,
                peer_awards,
                turn_ins,
            )

    def defeat_experience(self, database, scene, pools):
        """Allocate shared rewards from one snapshot of party and room membership.

        Args:
            database: Open combat transaction containing the target defeat.
            scene: Current instance containing the targets.
            pools: Experience, health, position and contribution rows per target.

        Returns:
            Total per role and the scene entries eligible for notifications.
        """
        recipients = {}
        positions = {}
        parties = {}
        for role_id, (peer, player) in self.team_peers().items():
            if player.scene is not scene:
                continue
            member = owned_role(database, peer.account.id, role_id)
            if member is None or member["experience"] is None:
                continue
            party = local_party.party_for(database, role_id)
            parties[role_id] = (party["id"] if party else None, member["level"])
            recipients[role_id] = (peer, player, member)
            positions[role_id] = peer.position
        amounts = Counter()
        for pool, hp, position, ledger in pools:
            nearby = {
                role_id: parties[role_id] for role_id, point in positions.items() if math.dist(position, point) <= 100
            }
            amounts.update(global_experience.shares(pool, hp, ledger, nearby))
        return amounts, recipients

    def scene_entry_flight(self, role, scene, *, transfer):
        """Return the aircraft to restore and whether to discard an invalid flight."""
        if not self.has_flight_table:
            return None, False
        with self.world.transaction() as database:
            state = flight_state(database, role["id"])
        if state is None:
            return None, False
        profile = scene.practice_flight
        if (
            transfer
            or profile is None
            or not role["hp"]
            or role["profession"] != profile.profession
            or role["scene_class"] != scene.class_id
            or tuple(state) != (scene.class_id, profile.aircraft_id)
            or role["ground_profile"] != scene.ground_profile
            or not practice_air_position(scene.ground, tuple(role[axis] for axis in "xyz"))
        ):
            return None, True
        return profile.aircraft_id, False

    def change_practice_flight(self, account_id, role_id, scene, aircraft, requested_position, *, takeoff):
        """Store an eligible takeoff or surface landing together with its position.

        Use the server's surface at the saved horizontal coordinates. The
        request confirms that surface but cannot move the role on its own.
        Opted-in training aircraft require a registered appearance for takeoff.

        Args:
            account_id: Account expected to own the current role.
            role_id: Selected character requesting the transition.
            scene: Author-configured scene that defines the aircraft.
            aircraft: Aircraft ID supplied by the diagnostic client.
            requested_position: Surface coordinates from the request.
            takeoff: Whether the request starts flight instead of landing.

        Returns:
            The saved position, or None if the transition is ineligible.

        Raises:
            storage_errors.Error: The position or flight state could not be saved.
        """
        profile = scene.practice_flight
        if (
            not self.has_practice_flight
            or profile is None
            or aircraft != profile.aircraft_id
            or self.scenes.get(scene.class_id) is not scene
        ):
            return None
        with self.world.transaction(write=True) as database:
            role = owned_role(database, account_id, role_id)
            if (
                role is None
                or not role["hp"]
                or role["profession"] != profile.profession
                or role["scene_class"] != scene.class_id
                or role["ground_profile"] != scene.ground_profile
            ):
                return None
            if (
                takeoff
                and profile.tutorial_reward is not None
                and not flight_reward_allows_aircraft(database, role_id, profile.tutorial_reward)
            ):
                return None
            current_flight = flight_state(database, role_id)
            if (
                takeoff
                and current_flight is not None
                or not takeoff
                and (current_flight is None or tuple(current_flight) != (scene.class_id, aircraft))
            ):
                return None
            position = tuple(role[axis] for axis in "xyz")
            surface = practice_surface(scene.ground, position)
            if surface is None or math.dist(requested_position, surface) > 0.05:
                return None
            if takeoff:
                if math.dist(position, surface) > 0.05:
                    return None
                x, y, z = surface
                destination = (x, y + 2, z)
                flight_store.takeoff(database, role_id, scene.class_id, aircraft)
            else:
                if not practice_air_position(scene.ground, position):
                    return None
                destination = surface
                flight_store.land(database, role_id)
            if (
                role_store.update_role_position(
                    database,
                    account_id,
                    role_id,
                    destination,
                    scene,
                    scene.ground_profile,
                )
                != 1
            ):
                raise storage_errors.IntegrityError("Could not save practice flight")
            return destination

    def recover_practice_role(self, account_id, role_id, scene, *, onsite=False):
        """Restore a defeated practice role at its checkpoint or saved position.

        The live role and wallet are checked in the same transaction. Onsite
        recovery charges its SilverCoin cost only when the restoration commits.

        Args:
            account_id: Account expected to own the selected role.
            role_id: Selected character requesting recovery.
            scene: Active practice scene whose spawn is the free checkpoint.
            onsite: Whether to spend silver and retain the saved position.

        Returns:
            The restored role with the remaining silver for onsite recovery,
            or None when the request is ineligible.

        Raises:
            storage_errors.Error: A required read or write could not be completed.
        """
        if not scene.practice_recovery or self.scenes.get(scene.class_id) is not scene:
            return None
        starting_silver = self.wallet_defaults.get(SILVER_COIN)
        if onsite and starting_silver is None:
            return None
        with self.world.transaction(write=True) as database:
            role = owned_role(database, account_id, role_id)
            if role is None or role["hp"] != 0 or role["scene_class"] != scene.class_id:
                return None
            if onsite:
                balance = wallet_balance(database, role_id, SILVER_COIN, starting_silver) - PRACTICE_RECOVERY_SILVER
                if balance < 0:
                    return None
                save_wallet_balance(database, role_id, SILVER_COIN, balance)
            role_store.revive(database, role_id)
            restored = dict(role, hp=role["max_hp"], mp=role["max_mp"])
            if onsite:
                return restored | {"revival_silver": balance}
            return self.save_copy_position(database, account_id, restored, scene)

    def practice_player(self, database, arena, admission, role_id):
        """Check that the role can play the current authored battle.

        The admission decision survives changes to guild membership until
        the role explicitly leaves the match.

        Args:
            database: Connection holding the combat or scoreboard snapshot.
            arena: Configured arena for the current battle.
            admission: Authored battle admission profile.
            role_id: Character whose participation is being checked.

        Returns:
            Whether the role can score or receive participant updates.
        """
        if role_id not in admission.role_ids or arena.class_id in self.practice_battle_conflicts:
            return False
        entry = battle_store.entry(database, role_id, arena.class_id)
        if entry is None:
            return admission.guild_ids is None
        match_key, _, observer = entry
        return match_key == admission.battle_entry_key(arena) and observer == 0

    def restore_match_scene(self, role_id, arena):
        """Restore the recorded match or return to its configured lobby.

        Args:
            role_id: Character whose scene is being restored.
            arena: Arena profile for the currently configured match.

        Returns:
            The arena for the same saved match, or a lobby for a new admission.
        """
        lobbies = self.match_lobbies[arena.class_id]
        with self.world.transaction() as database:
            if arena.class_id == CUJU_SCENE and self.cuju_lobby is not None:
                saved = round_store.restore_cuju(database, role_id, self.cuju_lobby.class_id)
                if saved is None:
                    return self.cuju_lobby
                return replace(arena, instance=saved, ball_round_id=saved)
            if arena.class_id == CUJU_SCENE and arena.ball_round_id is not None:
                key = arena.ball_round_id
                entry = round_store.cuju_entry(database, role_id)
            else:
                key = self.practice_battles[arena.class_id].battle_entry_key(arena)
                entry = battle_store.entry(database, role_id, arena.class_id)
        if entry is not None:
            saved_key, origin = entry[:2]
            if saved_key == key and arena.class_id not in self.practice_battle_conflicts:
                return arena
            if origin in lobbies:
                return lobbies[origin]
        return lobbies.get(arena.exit_to) or next(iter(lobbies.values()))

    def removed_arrival_return(self, database, role):
        """Recover only a removed private arrival with a retained public origin.

        Args:
            database: Transaction reading the role's saved arrival receipt.
            role: Stored character position and instance.

        Returns:
            Registered public source and its checked origin or recovery point, or None.
        """
        if role["scene_class"] in self.scenes or role["scene_instance"] != role["id"]:
            return None
        receipt = mission_store.arrival_origin(database, role["id"], role["scene_class"])
        if receipt is None:
            return None
        source_id, instance, *point = receipt
        if type(source_id) is not int or type(instance) is not int or not valid_position(point):
            return None
        source = self.scenes.get(source_id)
        if (
            source is None
            or source.arrival_only
            or not source.require_ground_contact
            or not source.supports_public_return
            or source_id in self.restricted_recovery_maps
        ):
            return None
        original = source if source.instance == instance else self.public_line_scene(source, instance)
        if original is not None and original.accepts_entry_position(point, original.ground_profile):
            return original, tuple(point)
        if source.recovery_point is not None and source.accepts_entry_position(
            source.recovery_point, source.ground_profile
        ):
            return source, tuple(source.recovery_point)
        return None

    def can_restore_arrival(self, database, role, scene):
        """Check ownership and the retained entry mission before restoring an arrival instance.

        Args:
            database: Transaction containing the saved mission stages.
            role: Stored character position and instance.
            scene: Registered template of the arrival map.

        Returns:
            Whether the role can restore its own saved private instance.
        """
        return (
            role["scene_class"] == scene.class_id
            and role["scene_instance"] == role["id"]
            and any(
                mission_stage(database, role["id"], quest.mission_id)
                in ((ACCEPTED, COMPLETED, TURNED_IN) if quest.arrival_report else (ACCEPTED, TURNED_IN))
                and mission_store.mission_arrival(database, role["id"], quest.mission_id) == scene.class_id
                for quest in (
                    *self.arrival_quests.get(scene.class_id, ()),
                    *self.arrival_walk_quests.get(scene.class_id, ()),
                    *self.arrival_defeat_quests.get(scene.class_id, ()),
                    *self.arrival_report_quests.get(scene.class_id, ()),
                )
            )
        )

    def arrival_entry_allowed(self, database, role, scene, mission_id):
        """Validate a private arrival entry in the same transaction that saves the position.

        Args:
            database: Transaction containing the current role and mission state.
            role: Current owned role or None.
            scene: Private destination instance.
            mission_id: Mission explicitly requested for a new arrival, or None on restore.

        Returns:
            Whether admission is valid for this exact role and instance.
        """
        if role is None or scene.instance != role["id"]:
            return False
        if mission_id is None:
            return self.can_restore_arrival(database, role, scene)
        quest = self.missions.get(mission_id)
        if quest is not None and quest.arrival_continuation:
            return (
                quest.scene_class == scene.class_id
                and role["scene_class"] == scene.exit_to
                and role["hp"] != 0
                and quest.prerequisite_met(database, role["id"])
                and mission_stage(database, role["id"], mission_id)
                in ((ACCEPTED, COMPLETED) if quest.arrival_report else (ACCEPTED,))
            )
        return (
            quest is not None
            and quest.arrival_scene == scene.class_id
            and role["scene_class"] == quest.scene_class
            and role["hp"] != 0
            and quest.prerequisite_met(database, role["id"])
            and mission_stage(database, role["id"], mission_id) == ACCEPTED
            and self.scenes[quest.scene_class].reaches_objective(tuple(role[axis] for axis in "xyz"), quest.npc.area)
        )

    def persist_scene_entry(
        self,
        account_id,
        role,
        scene,
        *,
        position=None,
        clear_flight=False,
        clear_maze_phase=False,
        reset_story=None,
        practice_lobby=None,
        observe_match=False,
        explicit_leave=False,
        arrival_mission_id=None,
        restoring_removed_arrival=False,
    ):
        """Save the destination and reconcile travel state before sending scene packets.

        Args:
            account_id: Account expected to own the character.
            role: Character and current role stats.
            scene: Destination profile.
            position: Position to write, or None to keep the saved position.
            clear_flight: Whether the saved flight is invalid at this entry.
            clear_maze_phase: Whether this verified exit clears the maze phase.
            reset_story: Accepted story to reset when leaving a timed attempt.
            practice_lobby: Source profile whose admission applies to a new match entry.
            observe_match: Whether a server transfer records entry to the current timed match.
            explicit_leave: Whether to apply the existing round leave action during native Leave.
            arrival_mission_id: Accepted arrival mission granting a new entry.
            restoring_removed_arrival: Whether to verify the retained receipt before returning.

        Returns:
            The selected mount appearance and Cuju round to publish after explicit Leave, or
            PRACTICE_ADMISSION_DENIED for a refused match entry.

        Raises:
            storage_errors.Error: The scene or mount update could not be committed.
        """
        leaving_cuju = role["scene_class"] == CUJU_SCENE and scene.class_id != CUJU_SCENE
        if (
            position is None
            and not scene.arrival_only
            and not clear_flight
            and not clear_maze_phase
            and reset_story is None
            and practice_lobby is None
            and not observe_match
            and not leaving_cuju
            and (self.bag is None or not self.bag.mount_skins_enabled)
        ):
            return None, None
        leaving_cuju_round_id = None
        with self.world.transaction(write=True) as database:
            if restoring_removed_arrival:
                current = owned_role(database, account_id, role["id"])
                expected = None if current is None else self.removed_arrival_return(database, current)
                if expected is None or (scene, tuple(position)) != expected:
                    raise storage_errors.IntegrityError("Removed arrival return changed before scene entry")
            if scene.arrival_only:
                current = owned_role(database, account_id, role["id"])
                if not self.arrival_entry_allowed(database, current, scene, arrival_mission_id):
                    return PRACTICE_ADMISSION_DENIED
                if arrival_mission_id is not None:
                    origin = current
                    if origin["scene_instance"] is None:
                        origin = dict(origin, scene_instance=self.scenes[origin["scene_class"]].instance)
                    mission_store.record_arrival(
                        database,
                        role["id"],
                        arrival_mission_id,
                        scene.class_id,
                        origin,
                        stage=mission_stage(database, role["id"], arrival_mission_id),
                    )
            if practice_lobby is not None:
                admission = practice_lobby.practice_admission
                if (
                    admission is None
                    or admission.scene_class != scene.class_id
                    or scene.class_id in self.practice_battle_conflicts
                    or not role_store.in_scene(database, role["id"], practice_lobby.class_id)
                    or not admission.allows_new_entry(
                        database, role["id"], scene, self.world.clock(), seasons=self.world.round_seasons
                    )
                    or not admission.rosters_ready(database, practice_lobby, scene, role["id"])
                ):
                    return PRACTICE_ADMISSION_DENIED
            if observe_match:
                admission = self.practice_battles[scene.class_id]
                practice_lobby = next(iter(self.match_lobbies[scene.class_id].values()))
            if practice_lobby is not None:
                if scene.class_id == CUJU_SCENE and scene.ball_round_id is not None:
                    round_store.save_cuju_entry(database, role["id"], scene.ball_round_id, practice_lobby.class_id)
                elif admission.battle is not None:
                    battle_store.save_entry(
                        database,
                        role["id"],
                        scene.class_id,
                        admission.battle_entry_key(scene),
                        practice_lobby.class_id,
                        observe_match,
                    )
            if leaving_cuju:
                entry = round_store.cuju_entry(database, role["id"])
                if entry is not None:
                    if explicit_leave and not round_store.departed(database, entry[0], role["id"]):
                        leaving_cuju_round_id = entry[0]
                        local_round.apply(
                            database,
                            role["id"],
                            account_id,
                            int(self.world.clock()),
                            {"action": "leave", "round_id": leaving_cuju_round_id},
                        )
                    round_store.clear_cuju(database, role["id"])
            entering_group = self.group_admission and scene.class_id in self.visit_maps
            if entering_group:
                current = owned_role(database, account_id, role["id"])
                if current is None or any(current[key] != role[key] for key in ("scene_class", "scene_instance")):
                    raise storage_errors.IntegrityError("Group visit changed before scene entry")
                root = self.assigned_copy(database, current)
                if (
                    current["scene_class"] not in self.visit_maps
                    or root is None
                    or root.class_id != global_phoenix.DESTINATION
                    or root.instance != scene.instance
                    or not self.visit_active(database, root)
                ):
                    raise storage_errors.IntegrityError("Group admission changed before scene entry")
            if role["scene_class"] != scene.class_id:
                previous = self.scenes.get(role["scene_class"])
                if previous is None or previous.arrival_only:
                    mission_store.clear_arrivals(database, role["id"], role["scene_class"])
                battle_store.clear_entry(database, role["id"], role["scene_class"])
                if (
                    not entering_group
                    and self.has_group_visits
                    and role["scene_class"] in self.visit_maps
                    and position is not None
                ):
                    current = owned_role(database, account_id, role["id"])
                    if current is None or any(current[key] != role[key] for key in ("scene_class", "scene_instance")):
                        raise storage_errors.IntegrityError("Group visit changed before return")
                    visit = visits.current(database, role["id"])
                    if (visit is None and self.group_admission) or (
                        visit is not None and visits.return_point(visit, scene) != tuple(position)
                    ):
                        raise storage_errors.IntegrityError("Group origin changed before return")
                    visits.finish(database, role["id"], expected=visit)
            if position is not None:
                updated = role_store.update_role_position(
                    database, account_id, role["id"], position, scene, scene.ground_profile
                )
                if updated != 1:
                    raise storage_errors.IntegrityError("Could not save scene position")
            if clear_flight:
                flight_store.land(database, role["id"])
            if reset_story is not None and reset_story.copy_scene.time_limit_seconds is not None:
                mission_store.reset_attempt(database, role["id"], reset_story.mission_id)
            if clear_maze_phase:
                floors.clear_maze(database, role["id"])
            selected_mount_skin = self.restore_mount(database, role, scene)
        return selected_mount_skin, leaving_cuju_round_id

    def restore_mount(self, database, role, scene):
        """Restore the selected mount and clear riding if the scene disallows it.

        Args:
            database: Connection in the transaction storing the destination.
            role: Character and current role stats.
            scene: Destination profile.

        Returns:
            The selected mount appearance for the destination, if available.

        Raises:
            storage_errors.Error: The mount could not be read or updated.
        """
        if self.bag is None or not self.bag.mount_skins_enabled:
            return None
        now = int(self.world.clock())
        skins = load_mount_skins(database, role["id"], now=now)
        skin = next((skin for skin in skins if skin.auto_mount_id), None)
        if skin is not None and skin.riding and not scene.allows_mount(role):
            skin = update_mount_riding(database, role["id"], skin.auto_mount_id, False, now=now)
            if skin is None:
                raise storage_errors.IntegrityError("Could not clear riding on scene entry")
        return skin if scene.mount_min_level is not None else None

    def mark_mount(self, account_id, role_id, mount_id):
        """Save the role's selection for its next mount action.

        Args:
            account_id: The owner of the selected character.
            role_id: The selected character.
            mount_id: The requested mount identifier.

        Returns:
            The selected appearance, or None when it cannot be selected.
        """
        if self.bag is None or not self.bag.mount_skins_enabled:
            return None
        with self.world.transaction(write=True) as database:
            role = owned_role(database, account_id, role_id)
            if role is None:
                return None
            return mark_owned_mount(
                database, role_id, mount_id, self.bag.mount_ids_by_fashion, now=int(self.world.clock())
            )

    def change_mount(self, account_id, role_id, scene, mount_id, *, riding, mission_rewards=None):
        """Validate ownership and scene rules before changing riding state.

        Args:
            account_id: ID of the local account.
            role_id: ID of the affected character.
            scene: Scene where the action takes place.
            mount_id: Requested mount identifier.
            riding: True to mount, False to dismount.
            mission_rewards: Optional list for committed mission turn-in updates.

        Returns:
            The updated mount appearance, or None when this action is unavailable.
        """
        if self.bag is None or not self.bag.mount_skins_enabled:
            return None
        with self.world.transaction(write=True) as database:
            role = owned_role(database, account_id, role_id)
            if (
                role is None
                or (role["scene_class"] or self.scene.class_id) != scene.class_id
                or (riding and not scene.allows_mount(role))
            ):
                return None
            skin = update_mount_riding(database, role_id, mount_id, riding, now=int(self.world.clock()))
            rewards = []
            if skin is not None and riding:
                eligible = [
                    quest
                    for quest in self.missions.values()
                    if quest.mount_ride is not None
                    and quest.mount_ride.mount_id == mount_id
                    and self.bag.items[quest.mount_ride.item_id].mount_skin.fashion_id == skin.fashion_id
                    and quest.scene_class == scene.class_id
                    and mission_stage(database, role_id, quest.mission_id) == ACCEPTED
                ]
                for quest in eligible:
                    result = self.change_mission(
                        account_id, role_id, quest, commit=True, from_mount=skin, database=database
                    )
                    if result is None:
                        database.rollback()
                        return None
                    rewards.append((quest, result))
        if mission_rewards is not None:
            mission_rewards.extend(rewards)
        return skin

    def weapon_visual(self, role_id):
        """Resolve the equipped weapon appearance for the role list.

        Args:
            role_id: ID of the affected character.

        Returns:
            Visual identifier, or the default unarmed value.
        """
        if self.bag is not None and self.bag.equipment:
            with self.world.transaction() as database:
                weapon = load_equipment(database, role_id).get(WEAPON_SLOT)
            if weapon is not None:
                return weapon_visual_id(self.bag, weapon.item_id) or NO_WEAPON_VISUAL
        return NO_WEAPON_VISUAL

    def client_properties(self, account_id, role_id):
        """Report the saved and effective client stats for an owned role.

        Args:
            account_id: Account expected to own the role.
            role_id: Role whose stats are requested.

        Returns:
            The role's property report and any authored physical attack range,
            or None if the role is unavailable.
        """
        role = self.role(account_id, role_id)
        if role is None:
            return None
        attack = self.physical_attack_report(role_id)
        report = role_property_report(
            role, self.role_view_attributes(role, attack=attack), self.role_live_attributes(role, attack=attack)
        )
        if attack is not None:
            report["physical_attack"] = attack
        return report

    def physical_attack_report(self, role_id):
        """Compute the authored attack range from the committed weapon slot.

        Include the configured refinement, installed gem and learned Practice ranks.
        Use the same calculation for Stats, HTTP diagnostics, and the live scalar.

        Args:
            role_id: Identifier of the already selected role.

        Returns:
            The base range, effective range and equipped weapon GUID, or None
            when no authored attack is configured.

        Raises:
            storage_errors.Error: The equipped item could not be read.
        """
        if self.bag is None or (base := self.bag.physical_attack_base) is None:
            return None
        effective, weapon_guid = base, None
        with self.world.transaction() as database:
            weapon = load_equipment(database, role_id).get(WEAPON_SLOT)
            rule = self.bag.equipment.get(weapon.item_id) if weapon is not None else None
            if rule is not None and rule.slot == WEAPON_SLOT:
                flat_bonus = 0
                refinement = self.bag.refinement
                if (
                    refinement is not None
                    and weapon.item_id in refinement.eligible_item_ids
                    and (bonuses := refinement.physical_attack_bonus_by_rank)
                ):
                    ranks = lab_refinement.refinement_levels(database, role_id, weapon.item_id)
                    rank = ranks.get(weapon.guid, 0)
                    if 0 < rank <= len(bonuses):
                        flat_bonus = bonuses[rank - 1]
                socket = self.gem_socket
                if (
                    socket is not None
                    and socket.item_id == weapon.item_id
                    and socket.physical_attack_bonus
                    and lab_gem_socket.has_worn_gem(database, role_id, socket, equipment_slot=WEAPON_SLOT)
                ):
                    flat_bonus += socket.physical_attack_bonus
                bonus = rule.physical_attack_bonus
                effective = base[0] + bonus[0] + flat_bonus, base[1] + bonus[1] + flat_bonus
                weapon_guid = weapon.guid
            if self.practice:
                ranks = global_practice.learned_nodes(database, role_id)
                bonuses = [
                    node.bonus_for_rank(ranks[node.node_id]) for node in self.practice.values() if node.node_id in ranks
                ]
                effective = (
                    effective[0] + sum(bonus.get("physical_attack_min", 0) for bonus in bonuses),
                    effective[1] + sum(bonus.get("physical_attack_max", 0) for bonus in bonuses),
                )
            if self.resolve_equip_bonus:
                _, attack_bonus = global_sacred_books.resolve_equip_bonuses(database, role_id)
                if attack_bonus:
                    effective = tuple(min(MAX_STAT, value + attack_bonus) for value in effective)
            if self.artifacts is not None and any(a.sync_physical_attack for a in self.artifacts.artifacts.values()):
                bonus = self.artifacts.archive_bonus(database, role_id, "sync_physical_attack")
                effective = tuple(min(MAX_STAT, value + bonus) for value in effective)
        return {"base": base, "effective": effective, "weapon_guid": weapon_guid}

    def cultivation_level(self, role_id, *, database=None):
        """Read the highest configured or earned stage for a character.

        Completing the trial promotes the character before the reward is
        claimed. Both mission states retain the same stage after reconnect.

        Args:
            role_id: Character whose stage is requested.
            database: Existing connection for checks inside a transaction.

        Returns:
            The stage number, or zero when no stage applies.
        """
        level = 0
        if self.practice_xiu_zhen is not None and self.practice_xiu_zhen[0] == role_id:
            level = self.practice_xiu_zhen[1]
        if self.cultivation_mission is None or level >= self.cultivation_target:
            return level
        with self.world.transaction() if database is None else nullcontext(database) as reader:
            if mission_stage(reader, role_id, self.cultivation_mission) in (COMPLETED, TURNED_IN):
                return self.cultivation_target
        return level

    def artifact_rating(self, role_id):
        """Read the active and archived contributions in a single snapshot."""
        if self.artifacts is None or not self.artifacts.has_rating:
            return None
        with self.world.transaction() as database:
            return min(MAX_STAT, self.artifacts.rating(database, role_id))

    def role_live_attributes(self, role, *, attack=None):
        """Project effective role attributes by live wire tag.

        Args:
            role: The saved attributes of the selected role.
            attack: The shared attack snapshot for a combined property report.

        Returns:
            The live attributes, or None if the role has none to send.
        """
        attributes = live_attributes(self.role_with_effective_luck(role), self.level_limits)
        if (rating := self.artifact_rating(role["id"])) is not None:
            attributes = (attributes or {1: role["id"]}) | {LIVE_RATING_FIELD: rating}
        if self.bigworld_chat is not None and self.level_limits is None:
            attributes = (attributes or {1: role["id"]}) | {
                global_bigworld_chat.SERVER_LEVEL: self.bigworld_chat.server_level,
            }
        if level := self.cultivation_level(role["id"]):
            attributes = (attributes or {1: role["id"]}) | {global_practice.XIU_ZHEN_LEVEL_FIELD: level}
        if self.has_fixed_weapon_attack:
            attack = attack or self.physical_attack_report(role["id"])
            return (attributes or {1: role["id"]}) | {PHYSICAL_ATTACK_FIELD: attack["effective"][0]}
        return attributes

    def role_view_attributes(self, role, *, attack=None):
        """Project the Stats fields for both TCP replies and HTTP diagnostics.

        The progression gate supplies live eligibility when the profile
        defines one. A profile with level limits alone exposes its bounds.

        Args:
            role: The saved attributes of the selected role.
            attack: The shared attack snapshot for a combined property report.

        Returns:
            The available Stats attributes indexed by wire tag.
        """
        display = self.role_with_display_stats(self.role_with_effective_luck(role))
        attributes = attribute_values(display, ROLE_VIEW_ATTRIBUTES)
        if (rating := self.artifact_rating(role["id"])) is not None:
            attributes[VIEW_RATING_FIELD] = rating
        attributes.update(self.starplate_element_attack(role))
        crit_field, crit_property = ROLE_VIEW_CRIT_RATE
        if crit_property in display:
            attributes[crit_field] = display[crit_property]
        formation = self.card_formation
        has_set = formation is not None and formation.role_id == role["id"] and formation.resonance is not None
        has_nodes = self.meridians is not None and self.meridians.node_critical_bonuses
        field = ROLE_VIEW_CRITICAL_FIELDS.get(role["profession"])
        if field is not None and (has_nodes or has_set):
            with self.world.transaction() as database:
                bonus = formation.critical_bonus(database) if has_set else 0
                if has_nodes:
                    slots = global_meridians.active_slots(database, role["id"], self.meridians)
                    bonus += sum(self.meridians.node_critical_bonuses.get(slot, 0) for slot in slots)
            if bonus:
                attributes[field] = min(MAX_STAT, attributes.get(field, 0) + bonus)
        if (attack := attack or self.physical_attack_report(role["id"])) is not None:
            attributes.update(zip(dict(ROLE_VIEW_ATTACK_ATTRIBUTES), attack["effective"]))
        if (gate := self.level_gate) is not None:
            with self.world.transaction() as database:
                attributes.update(gate.view_fields(database, role["id"]))
        elif (limits := self.level_limits) is not None:
            attributes.update({35: limits.server_level, 37: limits.server_level, 112: limits.max_auto_level})
        return attributes

    def starplate_element_attack(self, role):
        """Project the owned Constellation's Earth or Metal ATK and its exact conversion at level 20."""
        plate = self.starplate
        planet = self.constellation
        if (
            plate is None
            or plate.item_id != global_starplate.MOON_STARPLATE
            or planet is None
            or planet.star_shift is None
            or role["level"] < planet.minimum_level
        ):
            return {}
        role_id = role["id"]
        shift = planet.star_shift
        with self.world.transaction() as database:
            if not planet.slot_ranks(database, role_id).get(shift.slot_id):
                return {}
            source = shift.current(database, role_id, planet.planet_id)
            if source.element_id == global_starplate.METAL_ATTACK_PROPERTY:
                return {ROLE_VIEW_METAL_ATTACK: source.element_value, ROLE_VIEW_EARTH_ATTACK: 0}
            if source.element_id != global_starplate.EARTH_ATTACK_PROPERTY:
                return {}
            converted, remainder = divmod(source.element_value, global_starplate.EARTH_TO_METAL_DIVISOR)
            metal_star = global_starplate.METAL_STAR
            if (
                remainder
                or not plate.equipped(database, role_id)
                or plate.selected(database, role_id) != metal_star
                or plate.star_level(database, role_id, metal_star) != global_starplate.EARTH_TO_METAL_LEVEL
            ):
                converted = 0
        return {ROLE_VIEW_METAL_ATTACK: converted, ROLE_VIEW_EARTH_ATTACK: source.element_value - converted}

    def role_with_effective_luck(self, role):
        """Apply configured title, Practice and Sacred Book luck.

        The authored profile treats unset base luck as zero. Sending that
        base value when a title is hidden clears the previous live bonus.
        Sacred Book activation can grant luck even to roles without base stats.

        Args:
            role: Stored role with its base attributes.

        Returns:
            The effective role attributes with any configured luck bonuses.
        """
        has_stats = role["hp"] is not None
        title_enabled = has_stats and bool(self.title_luck_bonuses)
        practice = self.practice if has_stats else {}
        meridian_enabled = has_stats and bool(self.meridians and self.meridians.node_luck_bonuses)
        if not title_enabled and not practice and not self.sacred_books and not meridian_enabled:
            return role
        bonus = 0
        with self.world.transaction() as database:
            if title_enabled:
                titles = load_titles(database, role["id"])
                title_id = selected_title(database, role["id"], titles)
                bonus = self.title_luck_bonuses.get(title_id, 0)
            if practice:
                for node_id in global_practice.learned_nodes(database, role["id"]).keys() & practice.keys():
                    node = practice[node_id]
                    bonus += node.luck_bonus
                    bonus += sum(
                        rule.luck_bonus
                        for rule in node.breakthroughs
                        if rule.luck_bonus and rule.completed(database, role["id"])
                    )
            if self.sacred_books:
                books = global_sacred_books.active_books(database, role["id"], self.sacred_books)
                bonus += sum(self.sacred_books[book_id].luck_at(rank) for book_id, rank in books)
            if meridian_enabled:
                slots = global_meridians.active_slots(database, role["id"], self.meridians)
                bonus += sum(self.meridians.node_luck_bonuses.get(slot, 0) for slot in slots)
        if not bonus and not title_enabled:
            return role
        return dict(role, luck=min(MAX_STAT, (role["luck"] or 0) + bonus))

    def role_with_display_stats(self, role):
        """Apply authored equipment bonuses to the private stat projection.

        Args:
            role: Stored role with its base attributes.

        Returns:
            The private display values derived from the committed equipment.
        """
        display = self.role_with_wardrobe_charm(role)
        if role["strength"] is None or self.bag is None:
            return display
        set_rule = self.bag.equipment_set
        resolve_enabled = self.resolve_equip_bonus and role["profession"] == global_sacred_books.BLADEMASTER
        charms_enabled = self.fate_charms is not None and role["level"] >= (self.fate_min_level or 1)
        if (
            not resolve_enabled
            and not charms_enabled
            and set_rule is None
            and self.gem_socket is None
            and not any(rule.strength_bonus for rule in self.bag.equipment.values())
        ):
            return display
        with self.world.transaction() as database:
            equipment = load_equipment(database, role["id"])
            strength_bonus = 0
            if resolve_enabled:
                strength_bonus, _ = global_sacred_books.resolve_equip_bonuses(database, role["id"])
            if charms_enabled:
                strength_bonus += self.fate_charms.state(database, role["id"], level=role["level"])["strength_bonus"]
            if self.gem_socket is not None and lab_gem_socket.has_worn_gem(
                database,
                role["id"],
                self.gem_socket,
                equipment_slot=self.bag.equipment[self.gem_socket.item_id].slot,
            ):
                strength_bonus += self.gem_socket.strength_bonus
        weapon = equipment.get(WEAPON_SLOT)
        if weapon is not None and (rule := self.bag.equipment.get(weapon.item_id)) is not None:
            strength_bonus += rule.strength_bonus
        if set_rule is not None:
            pieces = sum(
                stack.item_id in set_rule.item_ids and self.bag.equipment[stack.item_id].slot == slot
                for slot, stack in equipment.items()
            )
            active = pieces >= set_rule.pieces
            if active:
                strength_bonus += set_rule.strength_bonus
            if set_rule.physical_critical_rate_bonus_bp:
                display[ROLE_VIEW_CRIT_RATE[1]] = set_rule.physical_critical_rate_bonus_bp / 10_000 if active else 0.0
        display["strength"] = min(MAX_STAT, role["strength"] + strength_bonus)
        return display

    def role_with_wardrobe_charm(self, role):
        """Return the role's attributes with permanent wardrobe charm.

        Args:
            role: Stored character attributes.

        Returns:
            Character attributes enriched with the wardrobe charm value.
        """
        return dict(role, mount_charm_value=self.wardrobe_charm(role["id"]))

    def wardrobe_charm(self, role_id, *, mount_charm=None):
        """Add the supported costume charm to the current permanent mount value.

        Args:
            role_id: Owner of the wardrobe.
            mount_charm: Optional value from the caller's existing mount snapshot.

        Returns:
            Total charm, or None when no wardrobe value is present.
        """
        load_mount_charm = mount_charm is None and self.bag is not None and self.bag.mount_skins_enabled
        if not load_mount_charm and not self.has_charming_youth:
            return mount_charm
        with self.world.transaction() as database:
            if load_mount_charm:
                skins = [skin for skin in load_mount_skins(database, role_id) if not skin.expires_at]
                if skins:
                    mount_charm = sum(skin.charm_value for skin in skins)
            if self.has_charming_youth and (costume := global_costumes.charming_youth_charm(database, role_id)):
                return min(MAX_STAT, (mount_charm or 0) + costume)
        return mount_charm

    def active_handler(self, account, role_id=None):
        """Find the account's confirmed game connection, optionally for an exact role.

        Args:
            account: Authenticated owner of the current game connection.
            role_id: Exact role required for a role-specific update, if any.

        Returns:
            The acknowledged session, or None when no eligible role is online.
        """
        with self.connections_lock:
            return next(
                (
                    handler
                    for handler in self.connections
                    if handler.account is account
                    and handler.request is account.game_socket
                    and handler.role_id is not None
                    and (role_id is None or handler.role_id == role_id)
                    and handler.scene_acknowledged
                    and self.session_valid(account, handler.token)
                ),
                None,
            )

    def active_friend_handler(self, account_id, role_id):
        """Find the confirmed session used to report a friend's online state.

        Args:
            account_id: Account that owns the requested role.
            role_id: Exact role shown in the relationship list.

        Returns:
            The active handler, or None while the role is selecting or offline.
        """
        account = self.world.account_for_session(account_id)
        handler = self.active_handler(account, role_id) if account is not None else None
        return handler if handler is not None and not handler.role_selection_pending else None

    def begin_partnership_divorce(self, partnership_id, requester, recipient, lifetime):
        """Keep one short-lived request for the exact pair of live handlers."""
        requester_id, recipient_id = requester.role_id, recipient.role_id
        if (
            requester_id == recipient_id
            or self.active_friend_handler(requester.account.id, requester_id) is not requester
            or self.active_friend_handler(recipient.account.id, recipient_id) is not recipient
        ):
            return None
        now = self.world.clock()
        key = tuple(sorted((requester_id, recipient_id)))
        with self.partnership_divorce_lock:
            for expired in [pair for pair, request in self.partnership_divorce_requests.items() if request[3] <= now]:
                del self.partnership_divorce_requests[expired]
            if key in self.partnership_divorce_requests:
                return None
            if (
                self.active_friend_handler(requester.account.id, requester_id) is not requester
                or self.active_friend_handler(recipient.account.id, recipient_id) is not recipient
            ):
                return None
            pending = (partnership_id, requester, recipient, now + lifetime)
            self.partnership_divorce_requests[key] = pending
            return pending

    def cancel_partnership_divorce(self, pending):
        """Remove a request only when it is still the exact pending attempt."""
        key = tuple(sorted((pending[1].role_id, pending[2].role_id)))
        with self.partnership_divorce_lock:
            if self.partnership_divorce_requests.get(key) is pending:
                del self.partnership_divorce_requests[key]

    def cancel_partnership_divorces_for_handler(self, handler):
        """Drop pending divorce requests interrupted by a handler disconnect."""
        with self.partnership_divorce_lock:
            for key, pending in list(self.partnership_divorce_requests.items()):
                if pending[1] is handler or pending[2] is handler:
                    del self.partnership_divorce_requests[key]

    def settle_partnership_divorce(self, account_id, role_id, target_id, *, handler, accept):
        """Accept or refuse a live request from the exact recipient session."""
        key = tuple(sorted((role_id, target_id)))
        with self.partnership_divorce_lock:
            pending = self.partnership_divorce_requests.get(key)
            if pending is None:
                return None
            partnership_id, requester, recipient, expires_at = pending
            requester_id, recipient_id = requester.role_id, recipient.role_id
            if expires_at <= self.world.clock():
                del self.partnership_divorce_requests[key]
                return None
            if (
                requester.role_id != target_id
                or recipient.role_id != role_id
                or recipient is not handler
                or self.active_friend_handler(handler.account.id, role_id) is not handler
                or self.active_friend_handler(requester.account.id, target_id) is not requester
            ):
                del self.partnership_divorce_requests[key]
                return None
            with self.world.transaction(write=True) as database:
                author = owned_role(database, account_id, role_id)
                pair = partner_store.confirmed_pair(database, requester_id, recipient_id, partnership_id)
                if author is None or pair is None:
                    del self.partnership_divorce_requests[key]
                    return None
                partner_account = role_store.account_for_role(database, target_id)
                if accept:
                    local_partners.apply(
                        database,
                        role_id,
                        account_id,
                        {"action": "end", "target": partnership_id},
                        self.world.clock(),
                        self.world.partnership_proposal_seconds,
                    )
            del self.partnership_divorce_requests[key]
            return accept, partner_account

    def friend_presence_handler(self, role_id):
        """Find the role's valid game session across scene changes.

        Args:
            role_id: ID present in a confirmed friendship.

        Returns:
            The session with a completed role entry, or None if offline.
        """
        with self.connections_lock:
            return next(
                (
                    handler
                    for handler in self.connections
                    if handler.friend_presence_role == role_id
                    and handler.request is handler.account.game_socket
                    and self.session_valid(handler.account, handler.token)
                ),
                None,
            )

    def redeem_voucher(self, account, role_id, code):
        """Save a voucher receipt and publish a new credit after commit.

        Args:
            account: Authenticated account with its session lock held by the caller.
            role_id: Role owned by that account.
            code: Submitted voucher code.

        Returns:
            The saved redemption receipt.

        Raises:
            RuleError: The redemption is ineligible.
            storage_errors.Error: The balance or receipt could not be saved.
        """
        with self.world.transaction(write=True) as database:
            receipt, changed = lab_vouchers.redeem(
                database,
                account.id,
                role_id,
                code,
                self.vouchers,
                self.wallet_defaults[BOUND_INGOTS],
            )
        if changed:
            self.publish_test_wallet_credit(account, role_id, receipt["balance_after"])
        return receipt

    def apply_test_recharge(self, account, role_id, body):
        """Apply one local checkout action and publish any committed wallet change.

        Args:
            account: Authenticated account with its session lock held by the caller.
            role_id: Game role that owns the test order.
            body: Validated JSON object containing the requested order action.

        Returns:
            The saved order state and any final wallet receipt.

        Raises:
            RuleError: The role, order action, or resulting balance is ineligible.
            storage_errors.Error: The order or wallet could not be saved.
        """
        with self.world.transaction(write=True) as database:
            receipt, changed = lab_test_recharges.apply_test_recharge(
                database,
                account.id,
                role_id,
                body,
                self.test_recharges,
                self.wallet_defaults[BOUND_INGOTS],
                self.world.clock(),
            )
        if changed:
            balance = receipt.get("balance_after_refund", receipt["balance_after"])
            self.publish_test_wallet_credit(account, role_id, balance)
            if self.weekly_recharge is not None and (handler := self.active_handler(account)) is not None:
                if not handler.role_selection_pending:
                    with suppress(OSError):
                        handler.sync_weekly_recharge(self.world.clock(), force=True)
        return receipt

    def publish_test_wallet_credit(self, account, role_id, balance):
        """Notify the current role about a committed test wallet change.

        The committed balance is available on the next login if delivery fails.

        Args:
            account: Authenticated owner of the updated wallet.
            role_id: Character whose wallet changed.
            balance: Committed balance of bound credits.
        """
        if (handler := self.active_handler(account, role_id)) is not None:
            with suppress(OSError):
                handler.publish_wallet({BOUND_INGOTS: balance})

    def settle_viewed_bid(self, account, role_id, lot_id, *, guild_id=None, receipt_only=False):
        """Apply the same deadline and delivery rules for list, receipt and history reads.

        Args:
            account: Authenticated viewer.
            role_id: Character viewing the lot.
            lot_id: Candidate lot, checked again during settlement.
            guild_id: Required current guild for a guild listing refresh.
            receipt_only: Limit history recovery to this role's personal deliveries.

        Raises:
            RuleError: A delivery rule prevented settlement.
            storage_errors.Error: The settlement could not be saved.
        """
        local_auction_bid.close_bid_lot(
            self.world.account_store,
            lot_id,
            self.world.clock,
            initial=self.test_bid_credits,
            viewer_id=role_id,
            bag=self.bag,
            required_guild_id=guild_id,
            receipt_only=receipt_only,
            role_selected=account.character_id == role_id,
            guild_storage_slots=self.guild_storage_slots,
            publish_delivery=self.publish_bid_delivery,
            sale_delivery=self.world.settings.economy.delivery.get("auction", "bag"),
        )

    def retry_auction_deliveries(self, account, role_id):
        """Settle purchases and personal returns after their listings have vanished.

        Each settlement rechecks eligibility and commits separately so a full
        bag cannot undo a different delivery or hide the existing records.

        Args:
            account: Authenticated account requesting records.
            role_id: Owned character whose deliveries should be retried.
        """
        clock = self.world.clock
        with self.world.transaction() as database:
            if owned_role(database, account.id, role_id) is None:
                return
            lots = local_auction_bid.pending_deliveries(database, role_id, int(clock()))
        for lot in lots:
            try:
                self.settle_viewed_bid(account, role_id, lot, receipt_only=True)
            except storage_errors.Error as error:
                record("game_auction_delivery_storage_error", role_id=role_id, lot_id=lot, error=type(error).__name__)
            except RuleError as error:
                record("game_auction_delivery_pending", role_id=role_id, lot_id=lot, reason=str(error))

    def test_bid_action(self, account, role_id, body):
        """Apply an isolated test bid action for an owned role.

        Use the profile clock for deadlines and the optional Guild League
        membership rule. Keep synthetic credits in their own wallet currency
        and expose each role's balance and sales to its account only.

        Args:
            account: Authenticated acting account.
            role_id: Game role to create, bid on, or close a synthetic lot.
            body: JSON object specifying the action and its parameters.

        Returns:
            The requested lot state or the result of the action.

        Raises:
            RuleError: The role, request, or available balance is ineligible.
            storage_errors.Error: A lot or wallet update could not be saved.
        """
        action, lot_id = body.get("action"), body.get("lot_id")
        fields = {
            "balance": (),
            "history": (),
            "create": ("expires_at",),
            "read": ("lot_id",),
            "bid": ("lot_id", "amount"),
            "close": ("lot_id",),
        }
        expected = {"action", *fields[action]} if isinstance(action, str) and action in fields else set()
        if action == "create" and "item_guid" in body:
            expected.add("item_guid")
            require(body["item_guid"] is not None, "invalid_auction_item_guid", 400)
        if action == "create" and "guild_only" in body:
            expected.add("guild_only")
            require(type(body["guild_only"]) is bool, "invalid_auction_guild_scope", 400)
        require(expected and body.keys() == expected, "invalid_test_auction_action", 400)
        require(lot_id is None or (type(lot_id) is int and 0 < lot_id < 2**63), "invalid_auction_lot", 400)
        if "lot_id" in fields[action]:
            require(lot_id is not None, "invalid_auction_lot", 400)
        require(self.role(account.id, role_id) is not None, "character_not_found", 404)
        role_selected = account.character_id == role_id
        clock = self.world.clock
        initial = self.test_bid_credits
        if action == "history":
            self.retry_auction_deliveries(account, role_id)
        if action in ("balance", "history"):
            with self.world.transaction() as database:
                if action == "balance":
                    available = wallet_balance(database, role_id, local_auction_bid.BID_CREDIT_CURRENCY, initial)
                    return {"available": available}
                return {"sales": local_auction_bid.sale_history(database, role_id)}
        store = self.world.account_store
        if action == "create":
            guild_only = body.get("guild_only", False)
            require(not guild_only or role_selected, "enter_world_first")
            lot = local_auction_bid.create_bid_lot(
                store,
                role_id,
                body["expires_at"],
                clock,
                bag=self.bag,
                item_guid=body.get("item_guid"),
                guild_only=guild_only,
                publish_reservation=self.publish_bid_delivery,
            )
            return {"lot_id": lot}
        if action == "read":
            lot = local_auction_bid.read_bid_lot_for(store, lot_id, role_id, role_selected=role_selected)
            if lot["closed_at"] is None and lot["expires_at"] <= int(clock()):
                self.settle_viewed_bid(account, role_id, lot_id)
                lot = local_auction_bid.read_bid_lot_for(store, lot_id, role_id, role_selected=role_selected)
            return lot
        if action == "bid":
            amount = body["amount"]
            balance = local_auction_bid.place_bid(
                store,
                lot_id,
                role_id,
                amount,
                clock,
                initial=initial,
                bag=self.bag,
                role_selected=role_selected,
                guild_membership_24h=self.test_guild_auction_membership_24h,
            )
            return {"lot_id": lot_id, "amount": amount, "balance_after": balance}
        closed = local_auction_bid.close_bid_lot(
            store,
            lot_id,
            clock,
            initial=initial,
            owner_id=role_id,
            bag=self.bag,
            role_selected=role_selected,
            guild_storage_slots=self.guild_storage_slots,
            publish_delivery=self.publish_bid_delivery,
            sale_delivery=self.world.settings.economy.delivery.get("auction", "bag"),
        )
        return {"lot_id": lot_id, "closed": closed}

    def publish_bid_delivery(self, account_id, role_id, delivered):
        """Notify the affected role after an auction item changes ownership.

        The player who refreshed the lot can differ from the recipient.
        Offline recipients receive the saved inventory or mail on their next login.

        Args:
            account_id: Account owning the recipient's character.
            role_id: Exact role whose inventory changed.
            delivered: Changed backpack slots or a committed letter.
        """
        account = self.world.account_for_session(account_id)
        if account is not None and (handler := self.active_handler(account, role_id)) is not None:
            with suppress(OSError):
                if isinstance(delivered, Mail):
                    handler.sync_deliveries([delivered], int(self.world.clock()))
                else:
                    handler.publish_bag_slots(delivered, recipient_id=role_id, defer_entry=True)

    def buy_out_auction(self, account, role_id, lot_id, price, *, item_id=None):
        """Commit a local auction buyout and publish both roles' updates.

        Args:
            account: Authenticated buyer whose session lock is held by the caller.
            role_id: Buyer role in that account.
            lot_id: Public identifier of the auction lot.
            price: Price that the buyer confirmed.
            item_id: Item named in the native client quote, if supplied.

        Returns:
            A saved receipt for the settled purchase.

        Raises:
            RuleError: The lot or account is ineligible.
            storage_errors.Error: The purchase could not be saved.
        """
        with self.world.transaction(write=True) as database:
            receipt, delivery, payout = global_auction.buy_out(
                database,
                account.id,
                role_id,
                lot_id,
                price,
                int(self.world.clock()),
                self.wallet_defaults[YUANBAO],
                item_id=item_id,
                bag=self.bag,
                delivery=self.world.settings.economy.delivery.get("auction", "mail"),
            )
        if delivery is not None and (handler := self.active_handler(account, role_id)) is not None:
            try:
                handler.publish_auction_balance(role_id)
                if isinstance(delivery, Mail):
                    handler.publish_mail(delivery)
                else:
                    handler.publish_bag_slots(delivery)
            except OSError:
                pass
        if payout is not None:
            seller_account_id, seller_id, _ = payout
            seller_account = self.world.account_for_session(seller_account_id)
            if seller_account is not None and (seller := self.active_handler(seller_account, seller_id)) is not None:
                with suppress(OSError):
                    seller.publish_auction_balance(seller_id)
        return receipt

    def send_mail_attachment(self, account, role_id, body):
        """Store a local player delivery before updating connected roles.

        Persist the attachment before attempting any socket writes so
        recipients can recover their letters after reconnecting.

        Args:
            account: Authenticated sender's account with its session lock held.
            role_id: Sender's role in this account.
            body: Recipient, attachment, message and request identifier.

        Returns:
            The saved delivery receipt.

        Raises:
            RuleError: The role or mail request cannot be used.
            storage_errors.Error: A required write failed.
        """
        with self.world.transaction(write=True) as database:
            receipt, slots, balances, mail, recipient_id = send_player_attachment(
                database,
                account.id,
                role_id,
                self.bag,
                body,
                int(self.world.clock()),
                starting_silver=self.wallet_defaults[SILVER_COIN],
            )
        if (slots or balances) and (sender := self.active_handler(account, role_id)) is not None:
            with suppress(OSError):
                if slots:
                    sender.publish_bag_slots(slots)
                if balances:
                    sender.publish_wallet(balances)
        if mail is not None and (recipient := self.world.account_for_session(recipient_id)) is not None:
            if (handler := self.active_handler(recipient, mail.role_id)) is not None:
                with suppress(OSError):
                    handler.publish_mail(mail)
        return receipt

    def role_title_state(self, account, role_id, body):
        """Return earned titles and publish a committed display change.

        Args:
            account: Authenticated account with its session lock held.
            role_id: Selected title owner in that account.
            body: Optional choice in a JSON object.

        Returns:
            The role's earned and displayed titles.

        Raises:
            RuleError: The role or title is unavailable.
            storage_errors.Error: The title state could not be read or saved.
        """
        with self.world.transaction(write=body is not None) as database:
            state, changed = title_state(database, account.id, role_id, body)
        if changed and (handler := self.active_handler(account, role_id)) is not None:
            with suppress(OSError):
                handler.reply(BROADCAST_CURRENT_TITLE, current_title(role_id, state["active_title"] or 0))
                if self.title_luck_bonuses:
                    handler.sync_attributes(self.role(account.id, role_id))
        return state

    def public_line_scene(self, scene, instance):
        """Resolve one of an open template's configured public instances.

        Args:
            scene: Registered primary scene profile.
            instance: Requested configured instance number.
        Returns:
            The shared scene object, or None for an unavailable line.
        """
        if (
            not scene.supports_public_lines
            or type(instance) is not int
            or not scene.instance <= instance <= scene.instance + scene.extra_lines
        ):
            return None
        if instance == scene.instance:
            return scene
        key = (scene.class_id, instance)
        with self.public_lines_lock:
            current = self.public_lines.get(key)
            if current is None:
                current = replace(scene, instance=instance)
                self.public_lines[key] = current
            return current

    def switch_public_line(self, account_id, role_id, instance):
        """Move a ready role to an enabled line without changing its map or position.

        Args:
            account_id: Account expected to own the current role.
            role_id: Selected online character.
            instance: Destination instance of the same public scene.
        Returns:
            True when the destination is committed and assigned, otherwise False.
        """
        account = self.world.account_for_session(account_id)
        if account is None:
            return False
        with account.lock:
            handler = self.active_handler(account, role_id)
            if handler is None or handler.practice_aircraft is not None or handler.airbus_ride is not None:
                return False
            scene = self.scenes.get(handler.scene.class_id)
            if scene is None or not scene.extra_lines or handler.scene.instance == instance:
                return False
            destination = self.public_line_scene(scene, instance)
            role = self.role(account_id, role_id)
            if (
                destination is None
                or role is None
                or (role["scene_class"], role["scene_instance"]) != (scene.class_id, handler.scene.instance)
            ):
                return False
            point = tuple(role[axis] for axis in "xyz")
            if not handler.scene.accepts_saved_position(
                point, role["ground_profile"]
            ) or not destination.accepts_saved_position(point, destination.ground_profile):
                return False
            limited = scene.line_limit is not None and destination is not scene
            if limited:
                with self.connections_lock:
                    occupied = sum(
                        (peer.role_id is not None and getattr(peer, "scene", None) is destination)
                        or self.pending_line_switches.get(peer) is destination
                        for peer in self.connections
                    )
                    if occupied >= scene.line_limit:
                        return False
                    self.pending_line_switches[handler] = destination
            try:
                handler.enter_scene(role, destination=destination, entry_position=point)
            except storage_errors.Error:
                committed = self.role(account_id, role_id)
                return committed is not None and (committed["scene_class"], committed["scene_instance"]) == (
                    destination.class_id,
                    destination.instance,
                )
            finally:
                if limited:
                    with self.connections_lock:
                        self.pending_line_switches.pop(handler, None)
            return handler.scene is destination

    def transfer_role(self, account_id, role_id, scene_class):
        """Move a confirmed online role to a registered map from server code."""
        scene = self.scenes.get(scene_class)
        account = self.world.account_for_session(account_id)
        if (
            scene is None
            or account is None
            or scene.arrival_only
            or scene_class in self.practice_battle_conflicts
            or (scene_class == CUJU_SCENE and self.cuju_lobby is not None)
        ):
            return False
        with account.lock:
            handler = self.active_handler(account, role_id)
            if handler is None or handler.scene.class_id == scene.class_id or handler.practice_aircraft is not None:
                return False
            role = self.role(account_id, role_id)
            if role is None or (handler.scene.practice_recovery and role["hp"] == 0):
                return False
            entry_position = None
            if self.group_admission and scene_class in self.visit_maps:
                if role["scene_class"] not in self.visit_maps:
                    return False
                with self.world.transaction() as database:
                    root = self.assigned_copy(database, role)
                    if root is None or not self.visit_active(database, root):
                        return False
                    scene = self.visit_map(root, scene_class)
            elif self.has_group_visits and role["scene_class"] in self.visit_maps:
                with self.world.transaction() as database:
                    visit = visits.current(database, role_id)
                if visit is not None:
                    entry_position = visits.return_point(visit, scene)
                    if entry_position is None:
                        return False
                elif self.group_admission:
                    return False
            observe_match = scene_class in self.practice_battles and (
                scene_class != CUJU_SCENE or scene.ball_round_id is None
            )
            handler.enter_scene(role, destination=scene, entry_position=entry_position, observe_match=observe_match)
        return True

    def pickup_contact(self, database, role, quest, scene, position, target_index):
        """Find the single available pickup object at the character's saved position.

        Args:
            database: Transaction containing current role and pickup evidence.
            role: Stored character snapshot, or None.
            quest: Visible mission owning the collection step.
            scene: Character's acknowledged live scene.
            position: Live character coordinates.
            target_index: Requested collection target.

        Returns:
            Available object and no refusal reason, or None and the refusal reason.
        """
        pickup = quest.pickup_prerequisite
        if (
            role is None
            or role["hp"] == 0
            or role["scene_class"] != scene.class_id
            or scene.class_id != pickup.scene_class
            or not 0 <= target_index < len(pickup.targets)
            or (
                role["scene_instance"] != scene.instance
                and not (
                    role["scene_instance"] is None
                    and not scene.arrival_only
                    and self.scenes.get(scene.class_id) is scene
                )
            )
            or tuple(role[axis] for axis in "xyz") != position
            or not self.permits_room_action(database, role, scene)
            or not quest.prerequisite_met(database, role["id"])
            or (quest.transfer_profession is not None and role["profession"] != quest.transfer_profession)
        ):
            return None, "mission_not_available"
        stage = mission_stage(database, role["id"], quest.mission_id)
        if stage == TURNED_IN or (stage is None and quest.npc is None):
            return None, "mission_not_available"
        collected = pickup.collected(database, role["id"])
        target = pickup.targets[target_index]
        if sum(obj.object_id in collected for obj in target.objects) >= target.count:
            return None, "mission_not_available"
        nearby = [
            obj
            for obj in target.objects
            if obj.object_id not in collected and scene.reaches_objective(position, obj.area)
        ]
        if len(nearby) != 1:
            return None, "out_of_range" if not nearby else "ambiguous_pickup"
        return nearby[0], None

    def transfer_contact_reached(self, database, role, quest, scene, *, commit):
        """Check the persisted role and its instance before an inter-scene delivery action.

        The live handler independently checks the acknowledged scene and contact
        radius. Revalidate the saved position while recording mission progress to
        ensure that a stale session cannot transfer or complete a branch.

        Args:
            database: Transaction containing the saved role and mission state.
            role: Stored character snapshot, or None.
            quest: Public or profession-specific delivery.
            scene: Acknowledged live scene, or None for a non-contact operation.
            commit: Use the delivery contact instead of the source NPC.

        Returns:
            Whether the character currently qualifies for this mission contact.
        """
        contact = quest.turn_in_npc if commit else quest.npc
        return (
            role is not None
            and scene is not None
            and role["hp"] != 0
            and (quest.public_transfer or role["profession"] == quest.transfer_profession)
            and role["scene_class"] == contact.scene_class == scene.class_id
            and (
                role["scene_instance"] == scene.instance
                or (
                    quest.public_transfer
                    and not commit
                    and role["scene_instance"] is None
                    and scene is self.scenes[scene.class_id]
                    and not role_store.has_public_line(database, role["id"])
                )
            )
            and quest.prerequisite_met(database, role["id"])
            and scene.reaches_objective(tuple(role[axis] for axis in "xyz"), contact.area)
            and (
                commit
                or (quest.public_transfer and scene.supports_public_return)
                or (
                    not quest.public_transfer and scene.arrival_only and self.can_restore_arrival(database, role, scene)
                )
            )
        )

    def change_mission(
        self,
        account_id,
        role_id,
        quest,
        *,
        commit,
        from_interaction=False,
        from_arrival=False,
        from_mount=None,
        from_move=False,
        from_defeat=False,
        database=None,
        contact_scene=None,
    ):
        """Accept a mission or commit one turn-in and its rewards.

        Advance the mission and record its fixed rewards and optional
        profession-specific item in the same write transaction. An unavailable
        or failed reward leaves the mission ready to claim.
        Include previously held Fate items when their saved positions become
        available through the mission or its experience award.

        Args:
            account_id: Account expected to own the role.
            role_id: Character accepting or turning in the mission.
            quest: Validated profile for the requested mission.
            commit: Whether to turn in a completed mission instead of accepting it.
            from_interaction: Whether the interaction completes and turns in the mission together.
            from_arrival: Whether a confirmed private scene entry completes the arrival objective.
            from_mount: Newly mounted skin when completing an automatic training ride.
            from_move: Whether a validated saved walk completes the private objective.
            from_defeat: Whether a verified final defeat completes the private objective.
            database: Optional existing write transaction for a checked movement, mount transition or defeat.
            contact_scene: Acknowledged live scene for transfer acceptance or delivery.

        Returns:
            True for acceptance, a role dictionary for immediate scene entry,
            a tuple of rewards and follow-up data for hand-in, or None on refusal.

        Raises:
            storage_errors.Error: A database operation in the transaction failed.
        """
        if (from_move or from_defeat) and database is None:
            raise ValueError("A private mission requires the action transaction")
        with self.world.transaction(write=True) if database is None else nullcontext(database) as database:
            role = owned_role(database, account_id, role_id)
            if role is None:
                return None
            if not quest.pickup_met(database, role_id):
                return None
            if quest.transfers_on_accept and not self.transfer_contact_reached(
                database, role, quest, contact_scene, commit=commit
            ):
                return None
            if (
                commit
                and quest.arrival_report
                and (
                    role["scene_class"] != quest.scene_class
                    or role["scene_instance"] != role_id
                    or role["hp"] == 0
                    or not quest.prerequisite_met(database, role_id)
                    or not self.can_restore_arrival(database, role, self.scenes[quest.scene_class])
                    or not self.scenes[quest.scene_class].reaches_objective(
                        tuple(role[axis] for axis in "xyz"), quest.turn_in_npc.area
                    )
                )
            ):
                return None
            if from_defeat:
                if (
                    not commit
                    or not quest.turn_in_on_defeat
                    or from_move
                    or from_arrival
                    or from_interaction
                    or role["scene_class"] != quest.scene_class
                    or role["scene_instance"] != role_id
                    or role["hp"] == 0
                    or not quest.prerequisite_met(database, role_id)
                    or not (
                        self.can_restore_arrival(database, role, self.scenes[quest.scene_class])
                        or mission_store.mission_arrival(database, role_id, quest.mission_id) == quest.scene_class
                    )
                ):
                    return None
            elif commit and quest.turn_in_on_defeat:
                return None
            if from_move:
                if (
                    not commit
                    or not quest.turn_in_on_move
                    or from_arrival
                    or from_interaction
                    or role["scene_class"] != quest.scene_class
                    or role["scene_instance"] != role_id
                    or role["hp"] == 0
                    or not quest.prerequisite_met(database, role_id)
                    or not self.can_restore_arrival(database, role, self.scenes[quest.scene_class])
                    or not self.scenes[quest.scene_class].reaches_objective(
                        tuple(role[axis] for axis in "xyz"), quest.action, inclusive=False
                    )
                ):
                    return None
            elif commit and quest.turn_in_on_move:
                return None
            if from_arrival:
                if not commit or quest.arrival_scene is None or from_interaction:
                    return None
                if (
                    role["scene_class"] != quest.arrival_scene
                    or role["scene_instance"] != role_id
                    or role["hp"] == 0
                    or not quest.prerequisite_met(database, role_id)
                    or mission_store.mission_arrival(database, role_id, quest.mission_id) != quest.arrival_scene
                    or mission_stage(database, role_id, quest.mission_id) != ACCEPTED
                ):
                    return None
                destination = replace(self.scenes[quest.arrival_scene], instance=role_id)
                if not destination.accepts_saved_position(tuple(role[axis] for axis in "xyz"), role["ground_profile"]):
                    return None
            elif commit and quest.arrival_scene is not None:
                return None
            if from_mount is not None and (
                not commit
                or quest.mount_ride is None
                or from_mount.auto_mount_id != quest.mount_ride.mount_id
                or from_mount.fashion_id != self.bag.items[quest.mount_ride.item_id].mount_skin.fashion_id
                or not from_mount.riding
                or role["scene_class"] != quest.scene_class
            ):
                return None
            if commit and quest.mount_ride is not None and from_mount is None:
                return None
            if commit and quest.enter_scene_on_turn_in is not None and not from_interaction:
                return None
            if from_interaction and (
                not commit
                or not quest.turn_in_on_interaction
                or role["scene_class"] != quest.scene_class
                or not self.scenes[quest.scene_class].reaches_objective(
                    tuple(role[axis] for axis in "xyz"), quest.action, inclusive=False
                )
            ):
                return None
            if quest.mission_id == self.mount_spirit_mission and role["level"] < spirit.MIN_LEVEL:
                return None
            if not commit:
                if quest.start_professions and (
                    role["profession"] not in quest.start_professions
                    or role["scene_class"] != quest.scene_class
                    or mission_store.snapshot(database, role_id).fetchone() is not None
                ):
                    return None
                if quest.client_accept is not None and (
                    role["scene_class"] != quest.scene_class or not quest.client_accept.admits(role)
                ):
                    return None
                copy = quest.copy_scene
                if copy is not None:
                    scene = self.scenes.get(role["scene_class"], self.scene)
                    if not copy.admits(database, role) or (copy.events and scene.practice_recovery and role["hp"] == 0):
                        return None
                if not quest.accept(database, role_id, now=self.world.clock()):
                    return None
                if copy is not None and copy.enter_on_accept and quest.mission_id != self.cultivation_mission:
                    return self.save_copy_position(database, account_id, role, self.scenes[copy.scene_class])
                if quest.transfers_on_accept:
                    return self.save_copy_position(database, account_id, role, self.scenes[quest.scene_class])
                return True
            items = quest.items
            if quest.profession_items:
                item_id = quest.profession_items.get(str(role["profession"]))
                if item_id is None:
                    return None
                items += ((item_id, 1),)
            if quest.visit_before_speech is not None and not mission_store.dialogue_visit_met(
                database, role_id, quest.mission_id, quest.speech_visit_key
            ):
                return None
            if quest.reach_level is not None:
                if role["level"] < quest.reach_level or not quest.prerequisite_met(database, role_id):
                    return None
                quest.complete_level_objective(database, role)
            if quest.experience and (
                role["experience"] is None or role["experience"] > MAX_EXPERIENCE - quest.experience
            ):
                return None
            skill_soul = (role["skill_soul"] or 0) + quest.skill_soul
            if skill_soul > MAX_STAT:
                return None
            balances = {}
            if quest.pay_silver is not None:
                contact = quest.turn_in_npc
                if (
                    from_interaction
                    or role["scene_class"] != contact.scene_class
                    or not self.scenes[contact.scene_class].reaches_objective(
                        tuple(role[axis] for axis in "xyz"), contact.area
                    )
                    or not quest.prerequisite_met(database, role_id)
                ):
                    return None
                balance = wallet_balance(database, role_id, SILVER_COIN, self.wallet_defaults[SILVER_COIN])
                if balance < quest.pay_silver:
                    return None
                balances[SILVER_COIN] = balance - quest.pay_silver
            elif quest.silver:
                balance = wallet_balance(database, role_id, SILVER_COIN, self.wallet_defaults[SILVER_COIN])
                if balance > MAX_BALANCE - quest.silver:
                    return None
                balances[SILVER_COIN] = balance + quest.silver
            charms = self.fate_charms
            fate_before = None
            if charms is not None and charms.native_wire:
                fate_before = charms.wire_items(
                    database, role_id, load_bag(database, role_id).values(), level=role["level"]
                )
            previous_stage = (
                ACCEPTED
                if quest.pay_silver is not None
                or from_interaction
                or from_arrival
                or from_move
                or from_mount is not None
                else COMPLETED
            )
            if not quest.advance(database, role_id, previous_stage, TURNED_IN):
                return None
            previous_level = role["level"]
            slots = {}
            grant = ItemDelivery.for_world(self.world, "reward", "Mission")
            for item_id, quantity in items:
                updated = grant(database, role_id, self.bag, item_id, quantity)
                if updated is None:
                    database.rollback()
                    return None
                slots.update(updated)
            if quest.experience:
                role = self.credit_experience(database, role, quest.experience)
            if quest.skill_soul:
                try:
                    role_store.save_pill_balance(database, role_id, "skill_soul", skill_soul)
                except storage_errors.IntegrityError:
                    database.rollback()
                    return None
                role = dict(role, skill_soul=skill_soul)
            if balances:
                save_wallet_balance(database, role_id, SILVER_COIN, balances[SILVER_COIN])
            title_acquired_at = None
            if quest.title_id is not None:
                now = int(self.world.clock())
                if award_title(database, role_id, quest.title_id, now):
                    title_acquired_at = now
            follow_up = self.missions.get(quest.auto_accept_next)
            if follow_up is not None and not follow_up.exclusions_clear(database, role_id):
                follow_up = None
            if follow_up is not None and not follow_up.accept(database, role_id, now=self.world.clock()):
                if mission_stage(database, role_id, follow_up.mission_id) is None:
                    database.rollback()
                    return None
                follow_up = None
            if follow_up is not None and follow_up.mount_ride is not None:
                item_id = follow_up.mount_ride.item_id
                skin = self.bag.items[item_id].mount_skin
                if not any(
                    owned.fashion_id == skin.fashion_id
                    for owned in load_mount_skins(database, role_id, now=int(self.world.clock()))
                ) and not any(stack.item_id == item_id for stack in load_bag(database, role_id).values()):
                    updated = grant(database, role_id, self.bag, item_id, 1)
                    if updated is None:
                        database.rollback()
                        return None
                    slots.update(updated)
            if quest.enter_scene_on_turn_in is not None:
                role = self.save_copy_position(database, account_id, role, self.scenes[quest.enter_scene_on_turn_in])
            if fate_before:
                bag = load_bag(database, role_id)
                fate_after = charms.wire_items(database, role_id, bag.values(), level=role["level"])
                slots.update(
                    {
                        slot: stack
                        for slot, stack in bag.items()
                        if stack.guid in fate_before and fate_before[stack.guid] != fate_after.get(stack.guid)
                    }
                )
            return role, slots, balances, follow_up, role["level"] != previous_level, title_acquired_at, grant

    def automatic_level_rule(self, role):
        automatic = self.automatic_progression
        if automatic is None or role["level"] >= self.level_limits.max_auto_level:
            return None
        return automatic.rules.get(role["profession"], {}).get(role["level"])

    def credit_experience(self, database, role, amount):
        """Credit experience and apply any automatic level increases.

        Args:
            database: SQLite connection in the caller's write transaction.
            role: Stored role with initialized progression attributes.
            amount: The experience granted by the current action.

        Returns:
            The role fields after the award and any resulting increases.

        Raises:
            storage_errors.IntegrityError: The role's progression row was not updated.
            ValueError: The award exceeds the experience limit.
        """
        experience = role["experience"] + amount
        if experience > MAX_EXPERIENCE:
            raise ValueError("Experience would exceed the storage limit")
        updated = dict(role, experience=experience)
        while (rule := self.automatic_level_rule(updated)) is not None:
            advanced = grow_role(updated, rule, restore=True)
            if advanced is None:
                break
            updated = advanced
        if updated["level"] != role["level"]:
            role_store.save_role_progression(database, updated)
        else:
            role_store.save_stats(database, role["id"], experience=experience)
        return updated

    def save_copy_position(self, database, account_id, role, scene, *, position=None):
        """Save a quest scene position and reconcile riding in the caller's transaction.

        Args:
            database: Connection in the transaction recording copy progress.
            account_id: Account expected to own the character.
            role: Character and current role stats.
            scene: Destination profile.
            position: Explicit arrival position, or None to use the scene spawn.

        Returns:
            Role data with the saved destination and ground profile.

        Raises:
            storage_errors.Error: The scene or mount update could not be committed.
        """
        position = position or scene.spawn
        updated = role_store.update_role_position(
            database, account_id, role["id"], position, scene, scene.ground_profile
        )
        if updated != 1:
            raise storage_errors.IntegrityError("Could not save scene position")
        self.restore_mount(database, role, scene)
        return dict(
            role,
            scene_class=scene.class_id,
            scene_instance=scene.instance,
            ground_profile=scene.ground_profile,
            **dict(zip("xyz", position)),
        )

    def save_league_entry(self, database, handlers, destination):
        """Save every confirmed Guild League participant in the same transaction.

        Args:
            database: Connection holding the membership write transaction.
            handlers: Current participants locked in account order.
            destination: Configured lounge with a route back to Patriot.

        Returns:
            Updated role records in roster order.

        Raises:
            storage_errors.IntegrityError: A role lost eligibility before admission.
        """
        roles = []
        for handler in handlers:
            account = handler.account.id
            role = owned_role(database, account, handler.role_id)
            if role is None or role["scene_class"] != destination.exit_to or not role["hp"]:
                raise storage_errors.IntegrityError("Guild League participant unavailable")
            roles.append(self.save_copy_position(database, account, role, destination))
        return roles

    def save_party_match(self, database, handlers, destination):
        """Save every participant in the transaction that creates the team round.

        Args:
            database: Connection holding the match write transaction.
            handlers: Locked connections in roster order.
            destination: Arena instance shared by both parties.

        Returns:
            Updated role records for publication after commit.

        Raises:
            storage_errors.IntegrityError: A participant is no longer eligible or cannot be saved.
        """
        roles = []
        for handler in handlers:
            account_id = handler.account.id
            role = owned_role(database, account_id, handler.role_id)
            if role is None or role["scene_class"] != self.cuju_lobby.class_id or role["hp"] == 0:
                raise storage_errors.IntegrityError("Party member unavailable for admission")
            round_store.save_cuju_entry(database, role["id"], destination.ball_round_id, self.cuju_lobby.class_id)
            roles.append(self.save_copy_position(database, account_id, role, destination))
        return roles

    def persist_phoenix_admission(self, entries, destination, *, ready_deadline):
        """Write every consenting member's copy destination in one transaction.

        The live roster was checked while holding the participating account
        locks and the team lock. Recheck both deadlines after acquiring the
        write transaction, so waiting for SQLite cannot extend the ready window.

        Args:
            entries: Account ID and character ID pairs in live roster order.
            destination: Registered authored Phoenix Vale scene.
            ready_deadline: Expiration of the unanimous readiness window.

        Returns:
            Saved role records in roster order, or None if entry is unavailable.

        Raises:
            storage_errors.Error: A roster query or scene write failed.
        """
        with self.world.transaction(write=True) as database:
            roles = tuple(owned_role(database, *entry) for entry in entries)
            source = self.scenes[global_phoenix.SOURCE]
            minimum = source.phoenix_min_level
            now = self.world.clock()
            deadline = destination.copy_deadline
            if (
                now >= ready_deadline
                or (deadline is not None and now >= deadline)
                or any(
                    role is None
                    or role["scene_class"] != global_phoenix.SOURCE
                    or role["scene_instance"] not in (None, source.instance)
                    or not source.accepts_saved_position(tuple(role[axis] for axis in "xyz"), source.ground_profile)
                    or role["hp"] == 0
                    or role["level"] < minimum
                    for role in roles
                )
            ):
                return None
            admitted = {role["id"] for role in roles}
            if len(admitted) != len(entries) or not self.phoenix_readiness.accepts(admitted):
                return None
            memberships = [party_store.party_for(database, role["id"]) for role in roles]
            if any(member is None or member["id"] != memberships[0]["id"] for member in memberships):
                return None
            if {role_id for role_id, _ in party_store.member_ids(database, memberships[0]["id"])} != admitted:
                return None
            destination = self.visit_room(visits.open_room(database, memberships[0]["id"], destination))
            for role, membership in zip(roles, memberships, strict=True):
                visits.begin(database, role, membership, source, destination)
            return tuple(
                self.save_copy_position(database, account_id, role, destination)
                for (account_id, _), role in zip(entries, roles, strict=True)
            )

    def visit_active(self, database, scene):
        """Use the original room's deadline and outcome across its floors."""
        return (scene.copy_deadline is None or self.world.clock() < scene.copy_deadline) and (
            not scene.copy_progress or self._group_copy_progress(database, scene)["status"] == "active"
        )

    def recover_stuck(self, account_id, cast):
        """Restore a preparing character to a checked destination atomically.

        Args:
            account_id: Account expected to own the character.
            cast: Recovery bound to a specific role, scene, position and visit.

        Returns:
            Restored role, or None if the cast is stale or no destination is usable.

        Raises:
            storage_errors.Error: Position or visit transaction failed.
        """
        scene = cast.scene
        point = scene.recovery_point
        checked_point = (
            point is not None
            and scene.accepts_entry_position(point, scene.ground_profile)
            and (not scene.require_ground_contact or valid_return(scene, point, scene.ground_correction(point)))
        )
        with self.world.transaction(write=True) as database:
            role = owned_role(database, account_id, cast.role_id)
            if (
                role is None
                or role["hp"] == 0
                or role["scene_class"] != scene.class_id
                or role["scene_instance"] not in (None, scene.instance)
                or tuple(role[key] for key in "xyz") != cast.origin
            ):
                return None
            if cast.visit is not None:
                visit = visits.current(database, cast.role_id)
                if visit is None or dict(visit) != cast.visit or role["scene_instance"] != scene.instance:
                    return None
                root = self._visit_scene(database, role, visit)
                if root is not None and root.copy_progress:
                    status = self._group_copy_progress(database, root)["status"]
                    if status == "cleared":
                        return None
                    active = status == "active"
                else:
                    active = root is not None and self.visit_active(database, root)
                if not active or not checked_point:
                    return self.return_group_origin(database, account_id, role, visit)
            elif not checked_point or not self.permits_room_action(database, role, scene):
                return None
            if (
                role_store.update_role_position(database, account_id, cast.role_id, point, scene, scene.ground_profile)
                != 1
            ):
                return None
            return dict(
                role, scene_instance=scene.instance, ground_profile=scene.ground_profile, **dict(zip("xyz", point))
            )

    def restore_group_visit(self, account_id, role):
        """Resume an active visit or restore its personal origin atomically.

        A blocked return retains the visit so a corrected map can be retried.

        Args:
            account_id: Account that owns the character.
            role: Character selected for reconnection.

        Returns:
            The restored character, or None when the visit cannot be resolved.
        """
        if role["scene_class"] not in self.visit_maps:
            with self.world.transaction() as database:
                if visits.current(database, role["id"]) is None:
                    return role
        with self.world.transaction(write=True) as database:
            current = owned_role(database, account_id, role["id"])
            if current is None or any(current[key] != role[key] for key in ("scene_class", "scene_instance")):
                return None
            role = current
            visit = visits.current(database, role["id"])
            if visit is None:
                if self.group_admission:
                    return None
                scene = self.scenes.get(role["scene_class"])
                if scene is not None and role["scene_instance"] not in (None, scene.instance):
                    return None
                return role
            scene = self._visit_scene(database, role, visit)
            if scene is not None and self.visit_active(database, scene):
                return role
            return self.return_group_origin(database, account_id, role, visit)

    def return_group_origin(self, database, account_id, role, visit):
        """Save the personal origin and remove the visit in the caller's transaction.

        Args:
            database: Write transaction with the revalidated role and admission.
            account_id: Account expected to own the character.
            role: Current owned character.
            visit: Personal visit whose origin was saved on admission.

        Returns:
            Restored role, or None if neither the origin nor its Safe is usable.

        Raises:
            storage_errors.Error: Position or visit update failed.
        """
        source = self.scenes.get(visit["origin"])
        point = visits.return_point(visit, source)
        if point is None:
            if source is None:
                reason = "origin_missing"
            elif source.instance != visit["origin_instance"]:
                reason = "origin_instance"
            else:
                reason = "origin_surface"
            record(
                "game_visit_restore_rejected",
                role_id=role["id"],
                origin=visit["origin"],
                origin_instance=visit["origin_instance"],
                reason=reason,
            )
            return None
        restored = self.save_copy_position(database, account_id, role, source, position=point)
        visits.finish(database, role["id"], expected=visit)
        return restored

    def restore_wedding_scene(self, account_id, role):
        """Revalidate a saved wedding instance before advertising the room.

        Args:
            account_id: Account expected to own the reconnecting role.
            role: Saved role currently assigned to the authored venue.

        Returns:
            The saved role and its authorized venue or committed source scene.
        """
        source, venue = self.wedding_route
        with self.world.transaction(write=True) as database:
            if self.world.partnership_appointment is not None:
                row = local_partners.active_ceremony(database, role["id"], self.world.clock())
                if row is not None and 0 < row["id"] < 2**31 and row["id"] == role["scene_instance"]:
                    return role, replace(venue, instance=row["id"])
            return self.save_copy_position(database, account_id, role, source), source

    def start_story_timer(self, role_id, quest, now):
        """Start an attempt on first acknowledgement or restore its original deadline.

        Args:
            role_id: Current character.
            quest: Timed story in the acknowledged scene.
            now: World clock in seconds.

        Returns:
            The persistent deadline in Unix seconds.

        Raises:
            storage_errors.IntegrityError: The accepted objective could not be updated.
        """
        with self.world.transaction(write=True) as database:
            deadline = math.ceil(now) + quest.copy_scene.time_limit_seconds
            return mission_store.start_attempt(database, role_id, quest.mission_id, deadline)

    def copy_result_until(self, database, role_id, quest):
        """Read the pending victory deadline for a particular role and quest."""
        return mission_store.result_until(database, role_id, quest.mission_id)

    def settle_copy_victory(self, account_id, role_id, quest, *, now):
        """Complete a due victory and save its return in the same transaction.

        A failed position write leaves the result available for the next tick
        or login. A settled role already has its authoritative return position.

        Args:
            account_id: Account expected to own the character.
            role_id: Current role returning from its story copy.
            quest: Story copy whose victory was recorded.
            now: World clock for the settlement attempt.

        Returns:
            The saved role in the return scene, or None if no return is due.

        Raises:
            storage_errors.Error: The mission result or return position could not be saved.
        """
        copy = quest.copy_scene
        with self.world.transaction(write=True) as database:
            role = owned_role(database, account_id, role_id)
            deadline = self.copy_result_until(database, role_id, quest)
            copied_scene = self.scenes[copy.scene_class]
            if (
                role is None
                or (role["scene_class"], role["scene_instance"]) != (copy.scene_class, copied_scene.instance)
                or deadline is None
                or deadline > int(now * 1000)
            ):
                return None
            mission_store.finish_result(database, role_id, quest.mission_id)
            return self.save_copy_position(
                database, account_id, role, self.scenes[quest.copy_source_scene_class], position=copy.return_position
            )

    def advance_copy_event(self, account_id, role_id, quest, request):
        """Commit the next expected event and save the return on completion.

        Args:
            account_id: Account expected to own the role.
            role_id: Selected character ID from the game session.
            quest: Scripted copy mission assigned to the role's scene.
            request: Message ID and the normalized action or exact event acknowledgement.

        Returns:
            The acknowledged event index and the updated role on completion,
            or None when the request cannot advance the saved state.

        Raises:
            storage_errors.Error: The event or return position could not be committed.
        """
        copy = quest.copy_scene
        with self.world.transaction(write=True) as database:
            phase = current_copy_event(database, role_id, quest.mission_id)
            if phase is None or phase >= len(copy.events) or request != copy.events[phase].request:
                return None
            role = owned_role(database, account_id, role_id)
            if role is None or role["scene_class"] != copy.scene_class:
                return None
            interaction = copy.events[phase].interaction
            if interaction is not None and not self.scenes[copy.scene_class].reaches_objective(
                tuple(role[axis] for axis in "xyz"), interaction, inclusive=False
            ):
                return None
            if copy.time_limit_seconds is not None:
                deadline = mission_store.copy_deadline(database, role_id, quest.mission_id)
                if deadline is None or self.world.clock() >= deadline:
                    return None
            if phase + 1 == len(copy.events) and not copy.defeat_targets:
                if not quest.advance(database, role_id, ACCEPTED, COMPLETED):
                    database.rollback()
                    return None
                returned = self.save_copy_position(
                    database,
                    account_id,
                    role,
                    self.scenes[quest.copy_source_scene_class],
                    position=copy.return_position,
                )
                return phase, returned
            mission_store.save_event(database, role_id, quest.mission_id, phase + 1)
            return phase, None

    def advance_level(self, account_id, role_id):
        """Advance an eligible character using the configured progression table.

        Args:
            account_id: ID of the local account.
            role_id: ID of the affected character.

        Returns:
            The updated character, or None if an advancement is unavailable.
        """
        if not self.progression:
            return None
        with self.world.transaction(write=True) as database:
            role = owned_role(database, account_id, role_id)
            if role is None or role["experience"] is None or role["level"] not in self.progression:
                return None
            if (gate := self.level_gate) is not None and (
                role["level"] != gate.max_auto_level
                or int(self.world.clock()) < gate.unlock_time
                or not gate.is_mission_complete(database, role_id)
            ):
                return None
            if self.automatic_level_rule(role) is not None:
                return None
            updated = grow_role(role, self.progression[role["level"]])
            if updated is not None:
                role_store.save_role_progression(database, updated)
            return updated

    def grant_experience(self, account_id, role_id, amount):
        """Credit an explicit server-side award and publish committed experience to the owner."""
        if type(amount) is not int or not 1 <= amount <= MAX_EXPERIENCE:
            raise ValueError("Invalid experience amount")
        if not (self.progression or self.automatic_progression):
            return False
        account = self.world.account_for_session(account_id)
        with account.lock if account is not None else nullcontext():
            with self.world.transaction(write=True) as database:
                role = owned_role(database, account_id, role_id)
                if role is None or role["experience"] is None:
                    return False
                updated = self.credit_experience(database, role, amount)
            if account is not None:
                handler = self.active_handler(account, role_id)
                if handler is not None:
                    try:
                        handler.publish_experience(updated, amount, advanced=updated["level"] != role["level"])
                    except OSError:
                        pass
        return True

    def spawn_bag_drop(self, account_id, role_id, item_id, quantity, *, position=None, party=False):
        """Place a personal or explicitly scoped party item from server code."""
        if not all(map(positive_item_integer, (role_id, item_id, quantity))):
            raise ValueError("Invalid role, item or quantity")
        if position is not None and not valid_position(position):
            raise ValueError("Invalid ground item position")
        item = self.bag.items.get(item_id) if self.bag is not None else None
        if item is None or item.pickup_bound is None or quantity > item.max_stack:
            return None
        account = self.world.account_for_session(account_id)
        with account.lock if account is not None else nullcontext():
            with self.world.transaction(write=True) as database:
                role = owned_role(database, account_id, role_id)
                if role is None:
                    return None
                scene = self.scenes.get(role["scene_class"] or self.scene.class_id)
                if self.group_admission and role["scene_class"] in self.visit_maps:
                    root = self.assigned_copy(database, role)
                    if root is None or not self.visit_active(database, root):
                        return None
                    scene = self.visit_map(root, role["scene_class"])
                elif scene is not None and role_store.has_public_line(database, role_id):
                    scene = self.public_line_scene(scene, role["scene_instance"])
                drop_position = tuple(role[axis] for axis in "xyz") if position is None else tuple(position)
                if scene is None or not scene.accepts_saved_position(drop_position, scene.ground_profile):
                    return None
                party_id = None
                if party:
                    handler = self.active_handler(account, role_id) if account is not None else None
                    if (
                        not scene.party_ground_loot
                        or handler is None
                        or handler.scene is not scene
                        or (membership := local_party.party_for(database, role_id)) is None
                    ):
                        return None
                    party_id = membership["id"]
                drop = place_ground_drop(
                    database,
                    role_id,
                    scene,
                    item_id,
                    item.pickup_bound,
                    quantity,
                    drop_position,
                    party_id=party_id,
                    expires_at=self.ground_deadline(),
                    public_at=self.ground_release(item_id),
                )
                if drop is None:
                    return None
            if (
                not self.public_ground_items
                and not party
                and account is not None
                and (handler := self.active_handler(account, role_id)) is not None
            ):
                try:
                    handler.reply(DROP_ITEM_INFO, drop.packet())
                except OSError:
                    pass
        if party or self.public_ground_items:
            self.refresh_shared_rooms({(scene.class_id, scene.instance)})
        record("game_bag_drop_spawned", role_id=role_id, obj_id=drop.obj_id, item_id=item_id, quantity=quantity)
        return drop.obj_id

    def fate_charm_state(self, account, role_id, change=None, *, native=None):
        """Read or edit the owner's selected set in a single transaction.

        Args:
            account: Authenticated account.
            role_id: Selected character.
            change: Optional slot or rank request.
            native: Optional parsed request from the Global game connection.

        Returns:
            The current set and its contribution to displayed strength.

        Raises:
            RuleError: The role, profile, slot, or upgrade is unavailable.
            storage_errors.Error: The database could not read or save the set.
        """
        if self.fate_charms is None or native is not None and not self.native_fate_operations:
            raise RuleError("fate_charms_unavailable", 404)
        changed_slots = {}
        with self.world.transaction(write=change is not None or native is not None) as database:
            role = owned_role(database, account.id, role_id)
            if role is None:
                raise RuleError("character_not_found", 404)
            if role["level"] < (self.fate_min_level or 1):
                raise RuleError("fate_level_required", 409)
            if native is not None:
                change = self.fate_charms.owned_native_change(database, role_id, native, level=role["level"])
            if change is not None and self.fate_charms.native_wire:
                stacks = load_bag(database, role_id)
                before = self.fate_charms.wire_items(database, role_id, stacks.values(), level=role["level"])
            state = self.fate_charms.state(
                database,
                role_id,
                change,
                level=role["level"],
                changed_slots=changed_slots,
                upgrade_material=native.materials if native is not None and native.action == "upgrade" else None,
            )
            if change is not None and self.fate_charms.native_wire:
                fate_items = self.fate_charms.wire_items(database, role_id, stacks.values(), level=role["level"])
                changed_slots.update(
                    {
                        slot: stack
                        for slot, stack in stacks.items()
                        if before.get(stack.guid) != fate_items.get(stack.guid)
                    }
                )
        formation = self.native_fate_deployments and change is not None and change.get("action") == "deploy"
        if (formation or changed_slots) and (handler := self.active_handler(account, role_id)):
            with suppress(OSError):
                if formation:
                    handler.reply(global_eidolons.SYNC_FORMATION, global_eidolons.fate_formation(state["companions"]))
                if changed_slots:
                    handler.publish_bag_slots(changed_slots, recipient_id=role_id)
        return state

    def card_formation_state(self, account, role_id, *, upgrade=False):
        """Read or raise the authenticated role's authored card rank.

        The optional purchase spends the backpack material and saves the rank
        under the same write transaction. Reads use a consistent snapshot.

        Args:
            account: Authenticated account that owns the role.
            role_id: Role whose prepared card is requested.
            upgrade: Whether to spend material to raise the card once.

        Returns:
            The card identifier, rank, and current ordinary formation slot.

        Raises:
            RuleError: The role, material, or one-rank upgrade is unavailable.
            storage_errors.Error: SQLite could not read or save the card state.
        """
        formation = self.card_formation
        if formation is None or formation.upgrade_material_id is None or role_id != formation.role_id:
            raise RuleError("card_formation_unavailable", 404)
        changed_slots = None
        with self.world.transaction(write=upgrade) as database:
            if owned_role(database, account.id, role_id) is None:
                raise RuleError("character_not_found", 404)
            if not formation.available(database):
                raise RuleError("card_formation_unavailable", 404)
            rank = formation.card_rank(database)
            if upgrade:
                if rank:
                    raise RuleError("card_upgrade_max_rank", 409)
                changed_slots = spend_material(
                    database, role_id, formation.upgrade_material_id, formation.upgrade_material_quantity
                )
                if changed_slots is None:
                    raise RuleError("card_upgrade_material_unavailable", 409)
                formation.save_rank(database)
                rank = 1
            slot = formation.equipped_slot(database)
        if changed_slots and (handler := self.active_handler(account, role_id)):
            with suppress(OSError):
                handler.publish_bag_slots(changed_slots, recipient_id=role_id)
        return {
            "guid": formation.guid,
            "card_id": formation.card_id,
            "rank": rank,
            "equipped_slot": slot,
        }

    def inventory_snapshot(self, account_id, role_id, restore):
        """Read an owned role's main bag with an optional restoration filter.

        Args:
            account_id: Authenticated owner of the role.
            role_id: ID of the character whose bag is requested.
            restore: Configured restoration resource, or None to list every stack.

        Returns:
            Backpack capacity and matching stacks at their saved slots.

        Raises:
            RuleError: The backpack, role, or filter is unavailable.
        """
        if self.bag is None:
            raise RuleError("inventory_unavailable", 404)
        if restore not in (None, "hp", "mp", "vigor"):
            raise RuleError("invalid_inventory_filter", 400)
        with self.world.transaction() as database:
            if owned_role(database, account_id, role_id) is None:
                raise RuleError("character_not_found", 404)
            slots = load_bag(database, role_id)
        if restore is not None:
            slots = {
                slot: stack
                for slot, stack in slots.items()
                if (item := self.bag.items.get(stack.item_id)) is not None and item.restore_resource == restore
            }
        return pack_view(self.bag.slots, slots)

    def change_inventory_stack(self, account, role_id, request_id, action, *arguments):
        """Organize a backpack and save its receipt in the same transaction.

        Preserve the existing command format for replaying saved split receipts.

        Args:
            account: Authenticated account owning the role, with its lock held.
            role_id: Role whose backpack contains the source and destination.
            request_id: Identifier for replaying the recorded response.
            action: Validated operation name from the local inventory route.
            arguments: Validated stack identifiers, quantity or destination slot in command order.

        Returns:
            The backpack snapshot at the time of the operation.

        Raises:
            RuleError: The backpack, role, request or destination is unavailable.
            storage_errors.Error: A required database operation failed.
        """
        if self.bag is None:
            raise RuleError("inventory_unavailable", 404)
        command = json.dumps(arguments if action == "split" else (action, *arguments))
        with self.world.transaction(write=True) as database:
            if owned_role(database, account.id, role_id) is None:
                raise RuleError("character_not_found", 404)
            receipt = load_receipt(database, role_id, request_id)
            if receipt is not None:
                if receipt[0] != command:
                    raise RuleError("request_id_reused", 409)
                return json.loads(receipt[1])
            letter = None
            if action == "exchange":
                changes, letter = exchange_festival_item(
                    database,
                    role_id,
                    self.bag,
                    int(self.world.clock()),
                    *arguments,
                    runs=self.festivals,
                    delivery=self.world.settings.economy.delivery.get("event", "bag"),
                )
            elif action == "move":
                changes = move_bag_stack(database, role_id, self.bag, *arguments)
            elif action == "split":
                changes = split_stack(database, role_id, self.bag, *arguments)
            elif action == "merge":
                guid, destination_guid = arguments
                changes = merge_stacks(database, role_id, self.bag, guid, destination_guid=destination_guid)
            else:
                if bag_store.stack_count(database, role_id) > self.bag.slots:
                    raise RuleError("inventory_sort_unavailable", 409)
                changes = sort_bag(database, role_id)
            if changes is None:
                raise RuleError(f"inventory_{action}_unavailable", 409)
            state = pack_view(self.bag.slots, load_bag(database, role_id))
            save_receipt(database, role_id, request_id, command, json.dumps(state))

        if handler := self.active_handler(account, role_id):
            with suppress(OSError):
                handler.publish_bag_slots(changes)
                if letter is not None:
                    handler.sync_deliveries([letter], int(self.world.clock()))
        return state

    def item_refinement(self, account, role_id, guid, *, improve=False, request=None, auto_order=None):
        """Read, improve, or automatically refine one item held by the account's role.

        Persist the material cost, rank and newly completed mission objectives
        together before publishing any backpack or mission changes.

        Args:
            account: Authenticated owner of the role.
            role_id: Role holding the item and upgrade material.
            guid: Identifier of the owned item.
            improve: Whether to apply the next authored upgrade.
            request: Optional native request identifying the pack and material stack.
            auto_order: Optional authored target rank and order key.

        Returns:
            The item GUID, item ID and refinement level, with a receipt for an auto order.

        Raises:
            RuleError: The profile, role, item or upgrade requirements are unavailable.
            storage_errors.Error: A required database operation failed.
        """
        if self.bag is None or self.bag.refinement is None:
            raise RuleError("refinement_unavailable", 404)
        completed = []
        with self.world.transaction(write=improve or auto_order is not None) as database:
            role = owned_role(database, account.id, role_id)
            if role is None:
                raise RuleError("character_not_found", 404)
            if auto_order is not None:
                state, changes, upgraded = lab_refinement.refine_automatically(
                    database,
                    role,
                    guid,
                    self.bag.refinement,
                    *auto_order,
                )
            else:
                state, changes, upgraded = lab_refinement.refinement_state(
                    database,
                    role,
                    guid,
                    self.bag.refinement,
                    improve=improve,
                    request=request,
                )
            if upgraded is not None:
                pack, slot, stack, previous_level = upgraded
                level = state["level"]
                completed = [
                    mission.mission_id
                    for mission in self.refinement_missions
                    if mission.complete_refinement_objective(database, role, stack.item_id, previous_level, level)
                ]
        if upgraded is not None and (handler := self.active_handler(account, role_id)) is not None:
            with suppress(OSError) if request is None else nullcontext():
                if request is not None:
                    handler.reply(
                        lab_refinement.REFINE_RESULT, command_type(lab_refinement.REFINE_RESULT)(f1=1, f2=level)
                    )
                if pack == EQUIPMENT_PACK:
                    handler.publish_bag_slots(changes)
                    handler.publish_equipment_slot(slot, stack, refinement_level=level)
                    if (
                        slot == WEAPON_SLOT
                        and self.has_fixed_weapon_attack
                        and self.bag.refinement.physical_attack_bonus_by_rank
                    ):
                        handler.sync_attributes(self.role(account.id, role_id))
                else:
                    handler.publish_bag_slots(changes | {slot: stack}, refinement_levels={guid: level})
                for mission_id in completed:
                    handler.publish_completed_mission(mission_id)
        return state

    def transfer_item_refinement(self, account, role_id, source_guid, destination_guid, request_id):
        """Transfer one stored rank between two backpack items of an owned role.

        Args:
            account: Authenticated account with its session lock held.
            role_id: Role holding both items.
            source_guid: Validated GUID of the ranked item.
            destination_guid: Validated GUID of the distinct destination item.
            request_id: Role-scoped key for replaying this transfer.

        Returns:
            The receipt containing the source, destination, item ID and moved rank.
        Raises:
            RuleError: The profile, role, items or replay request are unavailable.
            storage_errors.Error: A required database operation failed.
        """
        if self.bag is None or self.bag.refinement is None or not self.bag.refinement.allow_transfer:
            raise RuleError("refinement_transfer_unavailable", 404)
        with self.world.transaction(write=True) as database:
            if owned_role(database, account.id, role_id) is None:
                raise RuleError("character_not_found", 404)
            return lab_refinement.transfer_refinement(
                database,
                role_id,
                source_guid,
                destination_guid,
                self.bag.refinement,
                request_id,
            )

    def equipped_container_state(self, account, role_id, *, operation=None):
        """Read or change the owned role's configured container under the account lock."""
        if self.bag is None or self.bag.container is None:
            raise RuleError("equipped_container_unavailable", 404)
        rule = self.bag.container
        equipment_change = bag_change = None
        with self.world.transaction(write=operation is not None) as database:
            role = owned_role(database, account.id, role_id)
            if role is None:
                raise RuleError("character_not_found", 404)
            equipped = load_equipment(database, role_id).get(EQUIPPED_CONTAINER_SLOT)
            if equipped is not None and equipped.item_id != rule.item_id:
                equipped = None
            if operation is not None:
                action, guid = operation
                if action == "equip":
                    source = owned_bag_stack(database, role_id, guid)
                    if source is not None and source[1].item_id == rule.item_id:
                        equipment_change = move_equipment(database, self.bag, role, guid, equip=True)
                        if equipment_change is not None:
                            equipped = equipment_change[2]
                elif action == "unequip":
                    if equipped is not None and equipped.guid == guid:
                        equipment_change = move_equipment(database, self.bag, role, guid, equip=False)
                        if equipment_change is not None:
                            equipped = None
                elif action in ("deposit", "withdraw") and equipped is not None:
                    bag_change = move_container_stack(
                        database, self.bag, role_id, equipped.guid, guid, deposit=action == "deposit"
                    )
                if equipment_change is None and bag_change is None:
                    raise RuleError("equipped_container_operation_unavailable", 409)
            state = {"bag": pack_view(self.bag.slots, load_bag(database, role_id)), "container": None}
            if equipped is not None:
                contents = load_equipped_container(database, equipped.guid)
                state["container"] = {"guid": equipped.guid, **pack_view(rule.slots, contents)}
        if operation is not None and (handler := self.active_handler(account, role_id)) is not None:
            with suppress(OSError):
                if equipment_change is not None:
                    handler.publish_equipment_change(equipment_change, equip=action == "equip")
                else:
                    handler.publish_bag_slots(bag_change)
        return state

    def item_gem_socket(self, account, role_id, guid, *, gem_guid=None):
        """Read or fill the socket of an owned instance.

        Publish the spent material and any exact attack update after commit.

        Args:
            account: Authenticated owner of the role, with the account lock held.
            role_id: Role holding the equipment and gem.
            guid: Target equipment instance.
            gem_guid: Backpack stack to consume from, or None to read.
        Returns:
            The target GUID, item ID and installed gem item ID or None.
        Raises:
            RuleError: The profile, role, item or installation order is unavailable.
            storage_errors.Error: A required database operation failed.
        """
        if self.gem_socket is None or self.native_role_socket:
            raise RuleError("gem_socket_unavailable", 404)
        if not 0 < guid <= MAX_BAG_GUID:
            raise RuleError("invalid_gem_socket_request", 400)
        with self.world.transaction(write=gem_guid is not None) as database:
            role = owned_role(database, account.id, role_id)
            if role is None:
                raise RuleError("character_not_found", 404)
            state, changes = lab_gem_socket.gem_socket_state(
                database,
                role_id,
                guid,
                self.gem_socket,
                gem_guid,
                equipment_slot=self.bag.equipment[self.gem_socket.item_id].slot,
                role_level=role["level"],
            )
        if changes and (handler := self.active_handler(account, role_id)) is not None:
            with suppress(OSError):
                handler.publish_bag_slots(changes)
                if self.has_fixed_weapon_attack and self.gem_socket.physical_attack_bonus:
                    handler.sync_attributes(role)
        return state

    def shared_storage_state(self, account, role_id, *, transfer=None, guild=False):
        """Read or transfer shared stacks for an owned role.

        Hold the authenticated account lock across this call. Store the move
        atomically before notifying a connected character of its bag changes.

        Args:
            account: Authenticated account owning the selected role.
            role_id: ID of the character whose bag is involved.
            transfer: Pair of deposit flag and stack GUID, or None to read.
            guild: Use the role's current guild instead of the account store.

        Returns:
            Backpack and shared storage capacity and occupied slots.

        Raises:
            RuleError: The feature, role, or stack transfer is unavailable.
        """
        capacity = self.guild_storage_slots if guild else self.account_storage_slots
        if capacity is None:
            raise RuleError("guild_storage_unavailable" if guild else "account_storage_unavailable", 404)
        with self.world.transaction(write=transfer is not None or (guild and self.test_guild_auction)) as database:
            if not role_store.owns_role(database, account.id, role_id):
                raise RuleError("character_not_found", 404)
            guild_id = None
            if guild:
                current = local_guild.membership(database, role_id)
                if current is None:
                    raise RuleError("guild_membership_required", 403)
                guild_id = current["id"]
                if self.test_guild_auction:
                    local_auction_bid.advance_event_rewards(
                        database, int(self.world.clock()), bag=self.bag, guild_storage_slots=capacity, guild_id=guild_id
                    )
                if (
                    transfer is not None
                    and not transfer[0]
                    and current["leader_id"] != role_id
                    and not current["can_withdraw"]
                ):
                    raise RuleError("guild_withdraw_permission_required", 403)
            if transfer is not None:
                deposit, guid = transfer
                moved = move_shared_storage(
                    database,
                    account.id,
                    role_id,
                    self.bag,
                    capacity,
                    guid,
                    deposit=deposit,
                    guild_id=guild_id,
                )
                if moved is None:
                    raise RuleError("storage_transfer_unavailable", 409)
            state = {
                "bag": pack_view(self.bag.slots, load_bag(database, role_id)),
                "storage": pack_view(capacity, load_shared_storage(database, account.id, guild_id=guild_id)),
            }
        if transfer is not None and (handler := self.active_handler(account, role_id)) is not None:
            source, destination, stack = moved
            with suppress(OSError):
                handler.publish_bag_slots({source: None} if deposit else {destination: stack})
        return state

    def prepare_artifact(self, account_id, role_id, position, data_id):
        """Seed an empty artifact pack position for its owner before scene entry.

        Args:
            account_id: Account expected to own the target character.
            role_id: Character receiving the prepared artifact.
            position: Zero-based position in the dedicated artifact pack.
            data_id: Configured artifact ID from the authored profile.
        Returns:
            True when the entry was added and is available for scene entry.
        """
        pack = self.artifacts
        if (
            pack is None
            or not positive_item_integer(role_id)
            or not positive_item_integer(data_id)
            or data_id not in pack.artifacts
            or type(position) is not int
            or not 0 <= position < pack.capacity
        ):
            return False
        with self.world.transaction(write=True) as database:
            if owned_role(database, account_id, role_id) is None:
                return False
            return pack.acquire(database, role_id, data_id, position)

    def grant_item(self, account_id, role_id, item_id, quantity):
        """Grant a configured item from server code and publish only committed slot changes."""
        if not all(map(positive_item_integer, (role_id, item_id, quantity))):
            raise ValueError("Invalid role, item or quantity")
        if self.bag is None or item_id not in self.bag.items:
            return False
        account = self.world.account_for_session(account_id)
        with account.lock if account is not None else nullcontext():
            with self.world.transaction(write=True) as database:
                role = owned_role(database, account_id, role_id)
                if role is None:
                    return False
                slots = add_items(database, role_id, self.bag, item_id, quantity)
                if slots is None:
                    return False
            if account is not None and (handler := self.active_handler(account, role_id)) is not None:
                try:
                    handler.publish_bag_slots(slots)
                except OSError:
                    pass
        record("game_item_granted", role_id=role_id, item_id=item_id, quantity=quantity, slots=list(slots))
        return True

    def apply_meridian_request(self, account_id, role_id, message, payload, *, decoded=None):
        """Commit a node or manual change with its material cost.

        Args:
            account_id: Account expected to own the selected role.
            role_id: Selected character making the request.
            message: Game opcode for the submitted action.
            payload: Body of the requested node or manual action.
            decoded: Optional request model from the dispatcher.

        Returns:
            Changed backpack slots, the manual update, and the optional manual operation.
            Returns None if rejected.
        """
        profile = self.meridians
        operation = None
        if message == global_meridians.MANUAL_OPERATION:
            operation = global_meridians.request_manual_operation(payload, profile, decoded=decoded)
            if operation is None:
                return None
        elif (slot := global_meridians.request_slot(payload, profile, decoded=decoded)) is None:
            return None
        with self.world.transaction(write=True) as database:
            role = owned_role(database, account_id, role_id)
            if role is None or role["level"] < profile.min_role_level:
                return None
            if operation == global_meridians.LEARN:
                result = global_meridians.learn_manual(database, role_id, profile)
            elif operation == global_meridians.UPGRADE:
                result = global_meridians.upgrade_manual(database, role_id, profile)
            else:
                result = global_meridians.activate_node(database, role_id, profile, slot)
        return (*result, operation) if result is not None else None

    def train_guild_rank(self, account_id, role_id, payload, *, decoded=None):
        """Apply one validated training request for the current role.

        Args:
            account_id: Account expected to own the selected role.
            role_id: Selected character requesting training.
            payload: Protobuf body of the training request.
            decoded: Optional request model from the dispatcher.

        Returns:
            The encoded rank and both balances after committing, or None if refused.
        """
        profile = self.guild_training
        if (
            profile is None
            or (guild_id := global_guild_training.training_request(payload, profile.attribute_index, decoded=decoded))
            is None
        ):
            return None
        with self.world.transaction(write=True) as database:
            if owned_role(database, account_id, role_id) is None:
                return None
            return global_guild_training.advance_rank(
                database,
                role_id,
                guild_id,
                profile,
                starting_contribution=self.starting_contribution,
                starting_silver=self.wallet_defaults[SILVER_COIN],
            )

    def set_guild_addition(self, account_id, role_id, payload, *, decoded=None):
        """Apply one validated direction change by the authored guild leader.

        Args:
            account_id: Account expected to own the selected role.
            role_id: Selected character requesting the change.
            payload: Protobuf body of the guild-addition request.
            decoded: Optional request model from the dispatcher.

        Returns:
            True when the configured state was saved, otherwise False.
        """
        profile = self.guild_training
        if (
            profile is None
            or (
                request := global_guild_training.guild_addition_request(
                    payload, profile.attribute_index, decoded=decoded
                )
            )
            is None
        ):
            return False
        guild_id, opened = request
        with self.world.transaction(write=True) as database:
            if owned_role(database, account_id, role_id) is None:
                return False
            return global_guild_training.save_guild_addition(database, role_id, guild_id, opened, profile)

    def exchange_reward_box(self, account_id, role_id, guid, choice):
        """Consume an owned reward box and grant the chosen item atomically.

        Args:
            account_id: Account expected to own the current role.
            role_id: Current role exchanging the box.
            guid: GUID of the box stack in the current bag.
            choice: One index in the authored reward list.

        Returns:
            The committed bag slot updates, or None if the exchange fails.
        """
        profile = self.bag
        box = profile.reward_box
        try:
            with self.world.transaction(write=True) as database:
                role = owned_role(database, account_id, role_id)
                if role is None or (role["hp"] is not None and role["hp"] <= 0):
                    return None
                selected = item_for_use(database, role, profile, guid, 1, additional_item_ids=(box.item_id,))
                if selected is None:
                    return None
                slot, stack, _ = selected
                changes = redeem_reward_box(database, role_id, profile, slot, stack, choice)
                if changes is None:
                    database.rollback()
                return changes
        except storage_errors.Error:
            return None

    def item_credit(self, database, role, item):
        """Resolve the same balance credit for manual use and automatic sorting."""
        if (
            self.pneuma
            and item.restore_resource == "pneuma_shards"
            and item.auto_use_category == AUTO_USE_A_SHARDS
            and item.pneuma_color == 4
            and global_pneuma.can_dismantle(database, role, item.pneuma_card)
        ):
            return SOULDUST, global_pneuma.DUST_PER_A_SHARD
        return item.wallet_credit

    def use_inventory_item(self, account_id, role_id, guid, count=1):
        """Commit a consumable's effect, stack and any cooldown together.

        An opted-in aerogear reward registers wardrobe ownership before the
        item is removed. Catch failure at commit so the same use can be retried.

        Args:
            account_id: Account expected to own the current role.
            role_id: Current role using the item.
            guid: Stack identifier from the backpack request.
            count: Number of items to consume.

        Returns:
            The updated role, slots, item rule and balances, or None if rejected.
        """
        with self.world.transaction(write=True) as database:
            role = owned_role(database, account_id, role_id)
            if role is None or (role["hp"] is not None and role["hp"] <= 0):
                return None
            acquisitions = self.artifacts.acquisitions if self.artifacts is not None else {}
            flight = self.flight_activations.get(role["scene_class"] or self.scene.class_id)
            reward_item = flight.tutorial_reward.item_id if flight is not None else None
            additional_items = acquisitions.keys() | {reward_item} if flight is not None else acquisitions.keys()
            box = self.bag.reward_box
            if box is not None:
                additional_items = additional_items | {box.item_id}
            if self.pneuma:
                additional_items = additional_items | {global_pneuma.SNOWFOX_ITEM}
            page = self.meridians.page_item_id if self.meridians else None
            if self.practice_pills:
                additional_items = additional_items | self.practice_pills.keys()
            prepared = item_for_use(
                database, role, self.bag, guid, count, additional_item_ids=additional_items, batch_item_id=page
            )
            if prepared is None:
                return None
            slot, stack, item = prepared
            if rule := self.practice_pills.get(stack.item_id):
                if rule.native:
                    return None
                try:
                    update = rule.charge_with_pill(database, role)
                    if update is None:
                        return None
                    slots = consume_item_stack(database, role_id, slot, stack, 1)
                    return dict(role, practice_charge=update), slots, item, {}
                except storage_errors.IntegrityError:
                    database.rollback()
                    return None
            if box is not None and stack.item_id == box.item_id:
                if box.accepts(stack, item.max_stack):
                    return dict(role, reward_box_guid=guid), {}, item, {}
                return None
            if stack.item_id == page:
                try:
                    if global_meridians.collect_pages(database, role, self.meridians, item, count) != count:
                        database.rollback()
                        return None
                    slots = consume_item_stack(database, role_id, slot, stack, count)
                    update = global_meridians.manual_snapshot(database, role_id, self.meridians)
                    return dict(role, manual_update=update), slots, item, {}
                except storage_errors.IntegrityError:
                    database.rollback()
                    return None
            if item.exp_rune_card is not None:
                formation = self.card_formation
                try:
                    if not formation or not formation.grant_exp_runes(database, role_id, item.exp_rune_card, count):
                        return None
                    slots = consume_item_stack(database, role_id, slot, stack, count)
                    return dict(role, rune_update=formation.snapshot(database)), slots, item, {}
                except storage_errors.IntegrityError:
                    database.rollback()
                    return None
            intro_scroll = self.pneuma and stack.item_id == global_pneuma.SNOWFOX_ITEM
            scroll = intro_scroll or item.restore_resource == "pneuma_scroll"
            credit = self.item_credit(database, role, item)
            if scroll or (item.restore_resource == "pneuma_shards" and credit is None):
                if not self.pneuma or (scroll and count != 1):
                    return None
                card_id = global_pneuma.SNOWFOX if intro_scroll else item.pneuma_card
                try:
                    update = global_pneuma.card_update(
                        database,
                        role,
                        card_id,
                        acquire=scroll,
                        add_shards=0 if scroll else count,
                        grade=item.pneuma_grade,
                    )
                    if update is None:
                        return None
                    slots = consume_item_stack(database, role_id, slot, stack, count)
                except storage_errors.IntegrityError:
                    database.rollback()
                    return None
                return dict(role, pneuma_update=update), slots, item, {}
            if stack.item_id == reward_item:
                if (
                    not role["hp"]
                    or role["profession"] != flight.profession
                    or not flight_tutorial_claimed(database, role_id)
                ):
                    return None
                fashion_base_id = flight.tutorial_reward.fashion_base_id
                try:
                    if not register_flight_fashion(database, role_id, fashion_base_id):
                        return None
                    slots = consume_item_stack(database, role_id, slot, stack, count)
                    database.commit()
                except storage_errors.Error as error:
                    database.rollback()
                    record("game_flight_wardrobe_write_rejected", role_id=role_id, reason=type(error).__name__)
                    return None
                return dict(role, flight_fashion_base_id=fashion_base_id), slots, item, {}
            if (acquisition := acquisitions.get(stack.item_id)) is not None:
                data_id, position = acquisition
                try:
                    if not self.artifacts.acquire(database, role_id, data_id, position):
                        return None
                    slots = consume_item_stack(database, role_id, slot, stack, count)
                    pack = self.artifacts.snapshot(database, role_id)
                except storage_errors.IntegrityError:
                    database.rollback()
                    return None
                return dict(role, acquired_artifact=data_id, artifact_pack_update=pack), slots, item, {}
            if self.chat_frame and stack.item_id == global_chat_frames.CHAT_FRAME_ITEM:
                try:
                    expires = global_chat_frames.grant_chat_frame(database, role_id, int(self.world.clock()))
                    if expires is None:
                        return None
                    slots = consume_item_stack(database, role_id, slot, stack, count)
                except storage_errors.Error:
                    database.rollback()
                    return None
                return dict(role, chat_frame_expires=expires), slots, item, {}
            if item.costume is not None:
                if not global_costumes.unlock_costume(database, role_id, item.costume):
                    return None
                return role, consume_item_stack(database, role_id, slot, stack, count), item, {}
            if (skin := item.mount_skin) is not None:
                now = int(self.world.clock())
                if item.mount_skin_duration_seconds:
                    skin = replace(skin, expires_at=now + item.mount_skin_duration_seconds)
                    item = replace(item, mount_skin=skin)
                if not collect_mount_skin(database, role_id, skin, now=now):
                    return None
                if skin.auto_mount_id:
                    role = dict(
                        role,
                        mount_charm_value=sum(
                            owned.charm_value for owned in load_mount_skins(database, role_id, now=now)
                        ),
                    )
                return role, consume_item_stack(database, role_id, slot, stack, count), item, {}
            if item.restore_resource == "reputation":
                try:
                    update = global_reputation.sync(
                        database, role_id, self.world.clock(), credit=item.restore_amount * count
                    )
                    if update is None:
                        return None
                    slots = consume_item_stack(database, role_id, slot, stack, count)
                except storage_errors.IntegrityError:
                    database.rollback()
                    return None
                return dict(role, reputation_update=update), slots, item, {}
            if item.restore_resource in PILL_FIELDS:
                resource = item.restore_resource
                amount = (role[resource] or 0) + item.restore_amount * count
                if amount > PILL_LIMITS[resource]:
                    return None
                slots = consume_item_stack(database, role_id, slot, stack, count)
                role_store.save_pill_balance(database, role_id, resource, amount)
                return dict(role, **{resource: amount}), slots, item, {}
            if credit is not None:
                currency, amount = credit
                balance = wallet_balance(database, role_id, currency, self.wallet_defaults[currency]) + amount * count
                if balance > CURRENCY_BALANCE_LIMITS.get(currency, MAX_BALANCE):
                    return None
                slots = consume_item_stack(database, role_id, slot, stack, count)
                save_wallet_balance(database, role_id, currency, balance)
                return role, slots, item, {currency: balance}
            if role["hp"] is None:
                return None
            if self.craft is not None and (cap := self.craft.ap_caps.get(role["level"])) is not None:
                vigor, gathered, made = craft_state(database, role_id, self.craft.starting_vigor)
                role = dict(role, vigor=vigor, max_vigor=cap)
            if item.restore_resource == "contribution" and self.starting_contribution is not None:
                contribution = contribution_balance(database, role_id, self.starting_contribution)
                role = dict(role, contribution=contribution, max_contribution=MAX_ITEM_INTEGER)
            change = consume_restorative(database, role, slot, stack, item, count, time_ns() // 1_000_000)
            if change is None:
                return None
            slots, value = change
            resource = item.restore_resource
            if resource == "vigor":
                save_craft_state(database, role_id, (value, gathered, made))
            elif resource == "contribution":
                save_craft_contribution(database, role_id, value)
            else:
                role_store.save_stats(database, role_id, **{resource: value})
            return dict(role, **{resource: value}), slots, item, {}

    def starting_missions(self, profession):
        """Select missions granted before the first scene assignment.

        Args:
            profession: Profession chosen at character creation.

        Returns:
            Matching missions in the order specified by the profile.
        """
        return tuple(quest for quest in self.missions.values() if profession in quest.start_professions)

    def create_role(self, account_id, name, fields, appearance):
        """Create a character and its playable role in one transaction.

        Save the game role before committing the name and initial state.

        Args:
            account_id: Account that will own the role.
            name: Requested character name.
            fields: Decoded role attributes from the creation request.
            appearance: Appearance values to save with the role.

        Returns:
            The saved role with its character and initial state.

        Raises:
            ValueError: The name or role attributes are invalid.
            storage_errors.IntegrityError: The name is already in use.
            storage_errors.OperationalError: The game role or its mandatory starting state was not recorded.
        """
        if type(fields.get(2)) is not int or type(fields.get(3)) is not int:
            raise ValueError("Missing role attributes")
        attributes = [fields.get(field, 0) for field in range(2, 7)]
        if any(type(value) is not int or 2**31 <= value < 2**64 - 2**31 for value in attributes):
            raise ValueError("Invalid role attributes")
        attributes = [value if value < 2**31 else value - 2**64 for value in attributes]
        if self.creation_models is not None and (attributes[1], attributes[0]) not in self.creation_models:
            raise ValueError("This profession and sex are unavailable for character creation")
        with self.world.account_store.new_character(account_id, name) as (character, database):
            role_id = character["id"]
            if role_id >= 2**31:
                raise ValueError("Role ID cannot be represented in the game protocol")
            initial = self.start_scenes.get(attributes[1], self.scene)
            insert_role(
                database,
                role_id,
                attributes,
                struct.pack(f"<{len(appearance)}I", *appearance),
                initial.spawn,
                initial.ground_profile,
                initial.class_id,
            )
            self.initialize_missing_stats(database, attributes[1], attributes[0], role_id=role_id)
            for quest in self.starting_missions(attributes[1]):
                if not quest.accept(database, role_id, now=self.world.clock()):
                    raise storage_errors.OperationalError("Could not initialize starting mission")
            return owned_role(database, account_id, role_id)

    def save_position(
        self,
        account_id,
        role_id,
        position,
        *,
        scene=None,
        ground_profile=None,
        mission_progress=False,
        move_from=None,
        maze_walk=False,
    ):
        """Store a position before publishing it and advance any reached objectives.

        Args:
            account_id: Account expected to own the character.
            role_id: Character whose position is being saved.
            position: Validated world coordinates.
            scene: Character's current scene, or None to use the default.
            ground_profile: Identifier for the ground used to validate the position.
            mission_progress: Whether to advance objectives reached by this move.
            move_from: Starting position of a walking request, if this save is a move.
            maze_walk: Whether the move is an ordinary client walk in the opt-in maze.

        Returns:
            Completed missions and any newly reached authored maze event, or
            None for a closed passage or lapsed admission.

        Raises:
            storage_errors.IntegrityError: The position update did not affect exactly one row.
        """
        scene = scene or self.scene
        quests, speech_visits = (), ()
        if mission_progress:
            quests = tuple(
                quest
                for quest in self.missions.values()
                if quest.action is not None
                and not quest.requires_interaction
                and not quest.speak
                and not quest.turn_in_on_move
                and not quest.arrival_report
                and quest.scene_class == scene.class_id
                and scene.reaches_objective(position, quest.action)
            )
            if move_from is not None:
                speech_visits = tuple(
                    quest
                    for quest in self.missions.values()
                    if quest.visit_before_speech is not None
                    and quest.scene_class == scene.class_id
                    and not scene.reaches_objective(move_from, quest.visit_before_speech)
                    and scene.reaches_objective(position, quest.visit_before_speech)
                )
        copy_quest = self.copy_event_quests.get(scene.class_id) if move_from is not None else None
        events = copy_quest.copy_scene.events if copy_quest else ()
        check_passage = any(event.closed_passage is not None for event in events)
        checkpoint = scene.maze_phase_checkpoint
        crossed_maze_checkpoint = (
            maze_walk
            and checkpoint is not None
            and move_from is not None
            and math.dist(move_from, checkpoint) > 1.0
            and math.dist(position, checkpoint) <= 1.0
        )
        maze_event = None
        turn_ins = []
        with self.world.transaction(write=True) as database:
            walking_quests, report_quests = (), ()
            if scene.arrival_only or self.group_admission and scene.class_id in self.visit_maps:
                role = owned_role(database, account_id, role_id)
                if role is None or not self.permits_room_action(database, role, scene):
                    return None
                if (
                    scene.arrival_only
                    and mission_progress
                    and move_from is not None
                    and math.dist(move_from, position) > 0
                    and math.dist(move_from, tuple(role[axis] for axis in "xyz")) < 0.001
                    and scene.accepts_move(move_from, position)
                ):
                    walking_quests = tuple(
                        quest
                        for quest in self.arrival_walk_quests.get(scene.class_id, ())
                        if mission_stage(database, role_id, quest.mission_id) == ACCEPTED
                        and scene.reaches_objective(position, quest.action, inclusive=False)
                    )
                    report_quests = tuple(
                        quest
                        for quest in self.arrival_report_quests.get(scene.class_id, ())
                        if mission_stage(database, role_id, quest.mission_id) == ACCEPTED
                        and scene.reaches_objective(position, quest.action, inclusive=False)
                    )
            if check_passage:
                phase = current_copy_event(database, role_id, copy_quest.mission_id)
                if phase is not None and phase < len(events):
                    passage = events[phase].closed_passage
                    if passage is not None and passage.blocks_move(move_from, position):
                        return None
            updated = role_store.update_role_position(database, account_id, role_id, position, scene, ground_profile)
            if updated != 1:
                raise storage_errors.IntegrityError("Could not save role position")
            if crossed_maze_checkpoint and floors.advance_maze(database, role_id):
                maze_event = 2
            for quest in speech_visits:
                if quest.prerequisite_met(database, role_id):
                    mission_store.record_dialogue_visit(database, role_id, quest.mission_id, quest.speech_visit_key)
            completed = tuple(
                quest.mission_id
                for quest in (*quests, *report_quests)
                if quest.advance(database, role_id, ACCEPTED, COMPLETED)
            )
            for quest in walking_quests:
                result = self.change_mission(account_id, role_id, quest, commit=True, from_move=True, database=database)
                if result is None:
                    database.rollback()
                    return None
                turn_ins.append((quest, result))
            return PositionSaveResult(completed, maze_event, tuple(turn_ins))
