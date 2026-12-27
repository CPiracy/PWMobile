"""Choose persistent game features from a validated world profile."""

from pwm.db import (
    achievements,
    activeness,
    activity_matches,
    auto_sell,
    books,
    chat_energy,
    chat_frames,
    combat,
    copy_rewards,
    costumes,
    depot,
    dungeon_trials,
    eidolons,
    engraving,
    equipment,
    fate,
    flight,
    floors,
    gem_sockets,
    gifts,
    ground_items,
    guild_commissions,
    guild_supplies,
    guild_training,
    homestead,
    inventory,
    limit_shop,
    mentor_results,
    meridians,
    mount_spirit,
    party,
    practice,
    practice_battle,
    recast,
    recharges,
    reputation,
    roles,
    rounds,
    shop,
    standings,
    stars,
    sworn_circles,
    sworn_expeditions,
    talismans,
    tames,
    titles,
    token_shop,
    visits,
    vouchers,
)
from pwm.db.query import table_exists
from pwm.db.schema import ensure_tables
from pwm.game import (
    global_auction,
    global_card_formation,
    global_constellation,
    global_fate_presets,
    global_phoenix,
    global_pneuma,
    global_practice,
    global_practice_battle,
    global_sacred_books,
    global_starplate,
    lab_refinement,
    lab_test_recharges,
    local_auction_bid,
)
from pwm.game.global_artifacts import initialize_artifacts
from pwm.game.global_combat import initialize_shared_spawns
from pwm.game.global_craft import initialize_craft, initialize_craft_ranks
from pwm.game.global_exchange import create_exchange_schema
from pwm.game.global_ground_items import initialize_contributions, initialize_ground_drops
from pwm.game.global_inventory import MAX_BACKPACK_SLOTS_WITH_KITBAG
from pwm.game.global_mail import deliver as deliver_mail
from pwm.game.global_mail import initialize_mail
from pwm.game.global_market import initialize_market
from pwm.game.global_missions import initialize_missions
from pwm.game.global_mount_skins import create_mount_skin_schema
from pwm.game.global_shop import initialize_wallet


def initialize_game(server, database):
    """Apply active game features and any startup deliveries in one transaction.

    Args:
        server: Configured game server with an already bound listener.
        database: Write session owned by the caller.
    """
    _restore_roles(server, database)
    if server.world_chat_cooldown is not None or server.bigworld_chat is not None:
        chat_energy.ensure_schema(database)
    _initialize_progress(server, database)
    _initialize_combat(server, database)
    _initialize_backpack(server, database)
    _initialize_advancement(server, database)
    _initialize_limits(server, database)
    _initialize_competitions(server, database)
    _initialize_shop(server, database)
    _initialize_claims(server, database)
    _initialize_deliveries(server, database)
    _initialize_companions(server, database)


def _restore_roles(server, database):
    """Restore entry roles before applying progress or delivering items."""
    ensure_tables(database, roles.Role, rounds.CujuEntry, practice_battle.MatchEntry, party.Target)
    practice_battle.ensure_observer_column(database)
    for scene_class, admission in server.practice_battles.items():
        admission.restore_entry_roles(database, server.scenes[scene_class])
    if server.maze_phase_checkpoint is not None:
        ensure_tables(database, floors.MazePhase)
    if server.home_scene is not None:
        ensure_tables(database, homestead.Home)
        if server.homestead_map:
            ensure_tables(database, homestead.Settlement)
    ensure_tables(database, roles.Stats)
    server.has_group_visits = server.group_admission or table_exists(database, visits.Visit)
    if server.has_group_visits:
        ensure_tables(database, visits.Visit, visits.InstanceCounter, visits.RoomOwner)
        if destination := server.scenes.get(global_phoenix.DESTINATION):
            visits.cap_deadlines(database, destination)
    if server.group_admission:
        destination = max((server.scenes[key] for key in server.protected_visit_maps), key=lambda room: room.instance)
        visits.initialize_counter(database, destination, server.visit_maps)
    for profession, sex in server.starting_stats:
        server.initialize_missing_stats(database, profession, sex)


def _initialize_progress(server, database):
    """Install progress, collection and book records for active features."""
    if (
        server.missions
        or any(node.mission_id is not None for node in server.practice.values())
        or any(rule.required_mission for rule in server.practice_pills.values())
    ):
        initialize_missions(database)
    if server.dungeon_missions:
        ensure_tables(database, dungeon_trials.ClearReceipt)
    if server.guild_commissions is not None:
        ensure_tables(database, guild_commissions.Room, guild_commissions.Assignment, guild_commissions.BaseOrigin)
    if server.guild_supplies is not None:
        ensure_tables(database, guild_supplies.SupplyDay)
    if server.guild_commissions is not None or server.mentor_result_quests:
        ensure_tables(database, mentor_results.EarnedResult)
    if server.mentor_result_quests:
        ensure_tables(database, mentor_results.Attempt)
    if server.talismans:
        ensure_tables(database, talismans.Activation)
    initialize_artifacts(database, server.artifacts)
    if server.pneuma:
        global_pneuma.create_schema(database)
    if server.pneuma_formation is not None:
        global_pneuma.create_deployment_schema(database)
    if server.reputation:
        ensure_tables(database, reputation.Reputation)
    ensure_tables(database, titles.Award, titles.Selection)
    if server.chat_frame:
        ensure_tables(database, chat_frames.ChatFrame)
    if server.brotherhood is not None:
        ensure_tables(database, sworn_circles.Circle, sworn_circles.Member)
    if server.sworn_expeditions is not None:
        ensure_tables(database, sworn_expeditions.Expedition, sworn_expeditions.Participant)
    if server.activity_matches is not None:
        ensure_tables(database, activity_matches.Match, activity_matches.Member, activity_matches.Briefing)
    if server.class_training:
        ensure_tables(database, combat.TrainedClassSkill, combat.SkillRank)
    if server.sacred_books:
        global_sacred_books.initialize_books(
            database,
            server.sacred_books,
            first_slot=server.sacred_book_first_slot_level is not None,
        )


def _initialize_combat(server, database):
    """Enable combat, scene rewards and traversal features used by the world."""
    if server.attacks or server.heavenfall_tower is not None:
        ensure_tables(database, combat.PrivateTarget)
    if server.attacks:
        ensure_tables(database, combat.Cooldown, combat.GroupCooldown)
    if server.shared_targets:
        initialize_shared_spawns(database)
        if any(profile.party_ground_loot or profile.share_experience for profile in server.scenes.values()):
            initialize_contributions(database)
    if any(profile.copy_reward is not None for profile in server.scenes.values()):
        ensure_tables(database, copy_rewards.CopyReward)
    if server.abyssal_origins:
        ensure_tables(database, floors.AbyssalFloor)
    if server.heavenfall_tower is not None:
        ensure_tables(database, floors.HeavenfallAdmission)
    if server.skill_bars:
        ensure_tables(database, combat.SkillSlot)
    if server.has_practice_upgrades:
        ensure_tables(database, combat.SkillRank)
    if any(bar.learning_skills for bar in server.skill_bars.values()):
        ensure_tables(database, combat.LearnedSkill)
    if server.has_practice_flight:
        ensure_tables(database, flight.Flight)
    if server.has_flight_tutorial:
        ensure_tables(database, flight.TutorialClaim)
    if server.flight_activations:
        ensure_tables(database, flight.Appearance)
    if server.has_practice_tames:
        tames.initialize(database)
    server.has_flight_table = table_exists(database, flight.Flight)


def _initialize_backpack(server, database):
    """Restore backpack, equipment and ground-item state before opening the shop."""
    if server.bag is None:
        return
    ensure_tables(database, inventory.BagStack)
    if server.engraving:
        ensure_tables(database, engraving.EngravingSlot)
    if server.recast:
        ensure_tables(database, recast.PendingRecast, recast.RecastAttribute)
    if server.festivals:
        ensure_tables(database, inventory.FestivalExchange)
    ensure_tables(database, auto_sell.Preference, books.StudyMaterial)
    if server.constellation is not None:
        global_constellation.initialize_slots(database)
        if server.constellation.star_shift is not None:
            ensure_tables(database, stars.Shift)
    ensure_tables(database, inventory.BagReceipt, inventory.Cooldown)
    initialize_ground_drops(database)
    server.timed_ground_items = (
        server.public_ground_items
        or server.world.settings.game.ground_seconds is not None
        or ground_items.has_expiration(database)
    )
    ensure_tables(database, equipment.Equipment, equipment.ContainerStack)
    if server.bag.refinement is not None:
        lab_refinement.create_refinement_schema(database)
    if server.native_role_socket:
        ensure_tables(database, gem_sockets.RoleSocket)
    elif server.gem_socket is not None:
        ensure_tables(database, gem_sockets.ItemSocket)
    if server.bag.mount_skins_enabled:
        create_mount_skin_schema(database)
    if server.costumes_enabled:
        ensure_tables(database, costumes.Outfit, costumes.Selection, costumes.Hidden, costumes.Dye)


def _initialize_advancement(server, database):
    """Restore optional advancement and Knapsack state against the current item catalog."""
    if server.starplate is not None:
        ensure_tables(database, stars.Trait)
        global_starplate.create_experience_schema(database)
        if server.starplate.balance_upgrade:
            ensure_tables(database, stars.Stargaze)
        if server.starplate.experience_feed is not None and server.starplate.experience_feed.weekly_limit is not None:
            ensure_tables(database, stars.Quota)
    if server.meridians is not None:
        ensure_tables(database, meridians.Node)
        if server.meridians.page_item_id is not None:
            ensure_tables(database, meridians.ManualPoints)
        if (
            server.meridians.page_item_id is not None
            or server.meridians.upgrade_cost is not None
            or server.meridians.learn_material_id is not None
        ):
            ensure_tables(database, meridians.Rank)
        if server.meridians.learn_material_id is not None or server.meridians.page_item_id is not None:
            ensure_tables(database, meridians.Learned)
    if server.kitbag_items is not None:
        inventory.initialize_kitbag(
            database, MAX_BACKPACK_SLOTS_WITH_KITBAG, server.kitbag_items & server.bag.items.keys()
        )


def _initialize_limits(server, database):
    """Allocate balances, unlocks and redemption counters for active policies."""
    if server.wallet_defaults or server.class_training or server.test_bid_credits is not None:
        initialize_wallet(database, server.wallet_defaults)
    if server.common_limit_shop is not None:
        ensure_tables(database, limit_shop.CommonPurchase)
        if server.common_limit_shop.weekly_quota:
            ensure_tables(database, limit_shop.WeeklyPurchase)
    if server.limit_shop is not None:
        ensure_tables(database, limit_shop.DailyPurchase)
    if server.practice:
        global_practice.ensure_practice_schema(database)
        if server.practice_breakthroughs:
            ensure_tables(database, practice.Breakthrough)
            if server.practice_pills:
                ensure_tables(database, practice.Charge)
            if any(rule.native for rule in server.practice_breakthroughs.values()):
                ensure_tables(database, practice.OpenStage)
    if server.test_bid_credits is not None:
        local_auction_bid.initialize(database)
    if server.vouchers is not None:
        ensure_tables(database, vouchers.VoucherReceipt)
    if server.test_recharges is not None:
        lab_test_recharges.create_test_recharge_schema(database)
    if server.weekly_recharge is not None:
        ensure_tables(database, recharges.WeeklyClaim)
    if server.depot is not None:
        ensure_tables(database, depot.DepotStack)
        if server.depot.group_levels:
            ensure_tables(database, depot.DepotFlag)
    if server.tournament_lottery is not None:
        ensure_tables(database, gifts.TournamentClaim)


def _initialize_competitions(server, database):
    """Restore active practice matches and their pending rewards."""
    if not server.practice_scoring:
        return
    ensure_tables(
        database,
        combat.PrivateTarget,
        practice_battle.Reward,
        standings.BattleResult,
        standings.BattleGuilds,
        practice_battle.Result,
        practice_battle.Match,
        practice_battle.Target,
        practice_battle.Upgrade,
    )
    server.practice_battle_conflicts.update(
        scene_class
        for scene_class, admission in server.practice_scoring.items()
        if not global_practice_battle.prepare(database, server.scenes[scene_class], admission)
    )


def _initialize_shop(server, database):
    """Allocate purchase limits only in scopes used by the active offers."""
    if server.account_storage_slots is not None:
        ensure_tables(database, depot.AccountStack)
    if server.shop is not None:
        if server.shop.buyback:
            ensure_tables(database, shop.Buyback)
        daily_limit_scopes = {
            offer.daily_limit_scope
            for catalog in server.shop.catalogs.values()
            for offer in catalog.values()
            if offer.daily_limit is not None
        }
        if "role" in daily_limit_scopes:
            ensure_tables(database, shop.RolePurchase)
        if "account" in daily_limit_scopes:
            ensure_tables(database, shop.AccountPurchase)
    if server.exchange is not None:
        create_exchange_schema(database)


def _initialize_claims(server, database):
    """Prepare calendar, achievement and token counters before startup delivery."""
    if server.daily_sign_in:
        server.daily_sign_in.create_schema(database)
    if server.new_server_gift:
        ensure_tables(database, gifts.GiftProgress)
    if server.automatic_progression is not None and server.automatic_progression.achievement_level_records:
        ensure_tables(database, achievements.RecordClaim)
    if server.achievement_point_rewards:
        ensure_tables(database, achievements.PointClaim)
    if server.activeness is not None:
        ensure_tables(database, activeness.Progress)
        if server.activeness.additional_rewards:
            ensure_tables(database, activeness.ExtraClaim)
    if server.token_shop is not None:
        ensure_tables(database, token_shop.TokenWallet, token_shop.TokenCount)


def _initialize_deliveries(server, database):
    """Install mail, trading and crafting features in delivery order."""
    if server.mail is not None:
        initialize_mail(database)
        if any(not roles.role_exists(database, mail.role_id) for mail in server.mail):
            raise ValueError("Mail recipient is missing from the game database")
        for mail in server.mail:
            deliver_mail(database, mail)
    if server.market is not None:
        initialize_market(database)
    if server.auction is not None:
        global_auction.initialize_auction(database)
    if server.craft is not None:
        if any(source.scene_class not in server.scenes for source in server.craft.sources):
            raise ValueError("Gather source scene is missing from the game profile")
        initialize_craft(database)
    elif server.guild_training is not None:
        initialize_craft_ranks(database)
    if server.guild_training is not None:
        ensure_tables(database, guild_training.Rank, guild_training.Addition)


def _initialize_companions(server, database):
    """Restore pets, charm presets and card ranks without losing previous upgrades."""
    if server.mount_spirit_mission:
        ensure_tables(database, mount_spirit.Deployment, mount_spirit.Passive)
    if server.eidolon_missions:
        ensure_tables(database, eidolons.Selection, eidolons.Skill)
    if server.fate_presets:
        ensure_tables(database, fate.Preset)
        if server.fate_charms is not None:
            global_fate_presets.create_slot_schema(database)
            if server.fate_charms.slot_companions:
                ensure_tables(database, fate.Companion)
    if server.fate_charms is not None or table_exists(database, fate.Upgrade):
        global_fate_presets.create_upgrade_schema(database)
    if server.card_formation is not None:
        global_card_formation.initialize(
            database,
            ranks=server.card_formation.upgrade_material_id is not None
            or server.card_formation.rank_material_guid is not None,
        )
