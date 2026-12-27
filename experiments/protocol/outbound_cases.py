"""Additional local TCP tests with expected outbound models or projected values."""

from protocol.examples import example_body


def example(number, name):
    """Match a named local example by message value, independent of field ordering.

    Args:
        number: Local response number.
        name: Fixture name in the synthetic corpus.

    Returns:
        A predicate that compares complete message values.
    """

    def check(message):
        """Compare a received model with the selected example.

        Args:
            message: Decoded response from the local test.

        Returns:
            Whether the message matches, including presence and repeated field order.
        """
        return message == type(message).FromString(example_body(number, name))

    return check


OUTBOUND_CASES = {
    "test_growth_class_training::test_class_skill_lesson_requires_every_eligible_purchased_rank": {
        10373: lambda m: list(m.f1) == [101],
    },
    "test_global_game::test_birth_scene_is_selected_once_and_keeps_saved_position": {
        12017: lambda m: list(m.f1) == [42] and list(m.f2) == [True],
    },
    "test_authored_home::test_owner_relocates_one_saved_object_through_the_native_editor": {
        10971: lambda m: m.f3 == 2 and (m.f4.f2, m.f4.f5, m.f4.f6, m.f4.f7) == (732403, 12, 7, 82),
    },
    "test_authored_home::test_owner_upgrades_a_configured_function_and_keeps_it_after_restart": {
        12966: example(12966, "hue_house_levelup_example"),
    },
    "test_auto_sell::test_independent_shop_switches_and_lists_survive_restart_without_selling": {
        10959: example(10959, "empty_market_enabled"),
        11915: example(11915, "market_off"),
    },
    "test_campaign_practice_follow_up::test_horse_exclusions_and_guard_timer_survive_reentry": {
        11347: lambda m: (m.f1, m.f2) == (919, 1),
        11525: lambda m: m.f1 == 256 and m.f4 == 15,
    },
    "test_card_online_material::test_card_upgrade_publishes_material_change_only_after_commit": {
        11656: lambda m: any((card.f1, card.f2) == (74091011, 74092) for card in m.f1),
    },
    "test_cuju_board::test_committed_goal_is_published_once_and_result_is_restored": {
        10068: example(10068, "show_result"),
        13041: lambda m: (m.f3, m.f4, m.f6) == ("CujuRed", 1, 1),
    },
    "test_eidolon_selection::test_earned_moon_shift_book_is_spent_once_for_the_selected_eidolon": {
        11999: lambda m: m.HasField("f1") and m.f1 == 0 and m.f2 == 1,
        11652: example(11652, "earned"),
        12923: example(12923, "moon_shift"),
    },
    "test_global_game::test_authored_loudspeaker_spends_one_bag_item_and_rejects_replay": {
        11284: lambda m: not m.ListFields(),
    },
    "test_global_game::test_authored_phoenix_admission_is_atomic_and_restores_the_roster": {
        11038: lambda m: (m.f1, m.f2, m.f3, m.f4) == (1, 1, 43, 1100),
        11354: example(11354, "initial_three"),
    },
    "test_global_game::test_authored_title_luck_follows_the_displayed_reward_across_relogin": {
        12951: lambda m: m.f3 == 820101,
    },
    "test_global_game::test_conrad_pearl_is_granted_once_and_persists_after_reentry": {
        11229: example(11229, "healing_pearl"),
        12794: example(12794, "hide"),
    },
    "test_global_game::test_copy_mount_and_pose_are_published_before_the_trigger_and_cleared_on_exit": {
        10263: lambda m: m.f1 == m.f2 == 1 and m.f3 == 60128,
        10272: lambda m: not m.ListFields(),
        10534: lambda m: m.f1 == 1 and m.f2 == 1.5 and m.f3,
        10912: lambda m: (m.f1, m.f2, m.f3) == (7, 106, 2),
        11412: lambda m: m.f2 == 53201 and m.f3 == 1 and m.f10,
        11858: lambda m: m.f1 == 1 and m.f3 == 1 and m.f4,
    },
    "test_global_game::test_local_public_channels_respect_recipient_blocks_and_resume_after_unblocking": {
        12508: lambda m: list(m.f1) == ["Lake"] and list(m.f4) == [1],
    },
    "test_global_game::test_player_can_mail_local_silver_to_an_offline_role_once": {
        12524: lambda m: 2**44 <= m.f1 < 2**44 + 2**42,
    },
    "test_global_game::test_practice_onsite_revival_debits_once_and_keeps_the_defeat_position": {
        12643: lambda m: (m.f2, m.f3, m.f4) == (2.0, 0.0, 0.0) and m.HasField("f3") and m.HasField("f4"),
    },
    "test_global_game::test_reward_box_exchanges_one_owned_box_for_the_selected_item": {
        10598: lambda m: m.f1 == 1,
    },
    "test_global_game::test_story_copy_timeout_preserves_the_mission_and_allows_a_fresh_attempt": {
        11977: lambda m: m.HasField("f1") and (m.f1, m.f2, m.f11) == (0, 605, 30000),
    },
    "test_global_game::test_timed_limit_shop_counts_down_to_the_same_purchase_deadline": {
        10787: lambda m: m.HasField("f1") and m.f1 == 0 and m.f6,
    },
    "test_global_game::test_two_accounts_settle_market_purchase_and_claim_offline_payout": {
        10486: lambda m: m.f3 == 1 and m.f11 > 0 and any(row.f2.f4 == 2 for row in m.f9),
        12599: lambda m: m.f1 and m.f23 > 0 and any(row.f2.f4 == 2 for row in m.f20),
    },
    "test_global_pneuma::test_universal_shards_are_stored_by_grade_without_assigning_a_card": {
        11109: example(11109, "both_grades"),
    },
    "test_pneuma_formation::test_native_formation_routes_apply_card_and_same_formation_combination": {
        10769: example(10769, "snowfox_euphoria_active"),
    },
    "test_global_practice::test_xiu_zhen_cleared_scenes_precede_breakthrough_and_stay_scoped_to_the_role": {
        12713: lambda m: (
            [row.f1 for row in m.f1] == [139, 379] and all(row.HasField("f2") and row.f2 == 0 for row in m.f1)
        ),
    },
    "test_global_reputation::test_manual_use_and_sort_share_cap_across_restart_and_reset_at_four": {
        11123: example(11123, "item_limit"),
    },
    "test_guild_signup::test_league_checks_every_member_and_collects_only_live_replies": {
        12110: example(12110, "initial_army"),
    },
    "test_mount_spirit::test_receive_select_and_recall_after_relogin": {
        10397: example(10397, "earned"),
        11906: example(11906, "fighting"),
        12828: example(12828, "four_slots"),
    },
    "test_practice_admission::test_reused_guild_league_arena_requires_admission_for_the_current_match": {
        11155: lambda m: m.f3 == 1000,
    },
    "test_practice_battle_deadline::test_strike_waiting_for_a_writer_cannot_win_after_the_deadline": {
        10943: lambda m: m.f1 == 9485,
        12487: lambda m: (m.f1, m.f7, m.f8) == (1, "DeadlineStrike", 9485),
        13057: lambda m: m.f1 == 9485 and m.f3 == 9486 and m.HasField("f2") and m.HasField("f4") and m.f2 == m.f4 == 0,
    },
    "test_quick_depot_tcp::test_selected_category_survives_restart_and_deposits_only_its_items": {
        11057: example(11057, "same_item_only"),
    },
    "test_solo_floor::test_choice_is_personal_and_restored_after_restart": {
        10044: example(10044, "first_floor"),
        10358: example(10358, "two_destinations"),
    },
    "test_solo_floor::test_selected_abyssal_floor_restores_its_event_and_accepts_a_free_repeat": {
        10606: lambda m: any(i.f1 == 1 and i.f2 == 2 for i in m.f4),
    },
    "test_study_bag::test_sort_study_materials_respects_level_capacity_and_atomicity": {
        12092: example(12092, "two_materials"),
    },
    "test_talismans::test_activate_once_and_sort_only_surplus_after_restart": {
        11840: lambda m: any(row.f1 == 45 and row.f2 and row.f3 for row in m.f2),
        12230: lambda m: m.f1 == 1,
    },
}
