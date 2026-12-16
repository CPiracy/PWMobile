"""Verify Global 17990 payload fixtures using the reconstructed schemas."""

import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from google.protobuf import descriptor_pb2, descriptor_pool, message_factory
from google.protobuf.message import DecodeError
from protocol.coverage_report import (
    field_counts,
    field_evidence,
    field_shapes,
    load_schemas,
    nested_field_layouts,
    observed_fields,
)
from protocol.examples import PACKETS, example_body


class Global17990ProtocolTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        """Compile the checked-in schemas into an isolated descriptor pool."""
        cls.pool, _ = load_schemas()

    def test_payload_fixtures(self):
        """Check field presence, values and serialization for each payload."""
        for opcode, packet in PACKETS.items():
            descriptor = self.pool.FindMessageTypeByName(f"pwmobile.global17990.{packet['message']}")
            message_type = message_factory.GetMessageClass(descriptor)
            for name, case in packet["cases"].items():
                with self.subTest(opcode=opcode, case=name):
                    body = bytes.fromhex(" ".join(case["body_hex"]))
                    expected = message_type(**case["fields"])
                    decoded = message_type.FromString(body)
                    self.assertEqual(decoded, expected)
                    encoded = bytes.fromhex(" ".join(case.get("encoded_hex", case["body_hex"])))
                    self.assertEqual(decoded.SerializeToString(deterministic=True), encoded)

    def test_character_snapshot_skips_tag_27_and_preserves_wire_types(self):
        """Check sparse updates on both sides of the gap without counting them as server traffic."""
        descriptor = self.pool.FindMessageTypeByName("pwmobile.global17990.RoleSilverBalance")
        self.assertEqual(set(descriptor.fields_by_number), set(range(1, 198)) - {27})
        body = bytes.fromhex(
            "c8 01 00 d0 01 80 80 80 80 80 80 80 80 80 01 e0 01 01 f2 03 02 d0 90 fd 07 00 00 00 3f a8 0c 01"
        )
        update = message_factory.GetMessageClass(descriptor).FromString(body)
        self.assertTrue(update.HasField("returning_bonus"))
        self.assertFalse(update.returning_bonus)
        self.assertEqual(update.domain_map_id, 1 << 63)
        self.assertEqual(update.pvp_spectator, 1)
        self.assertEqual(update.ranking_notice, "А")
        self.assertEqual(update.divinity_bonus, 0.5)
        self.assertEqual(update.pearl_coins, 1)
        self.assertEqual(update.SerializeToString(deterministic=True), body)

    def test_home_snapshot_separates_production_attributes_and_steward_position(self):
        """Decode sparse fields across the five gaps in the home update."""
        descriptor = self.pool.FindMessageTypeByName("pwmobile.global17990.HomeFunctionSnapshot")
        self.assertEqual(set(descriptor.fields_by_number), set(range(1, 112)) - {13, 29, 36, 37, 53})
        body = bytes.fromhex(
            "82 01 04 08 03 10 00 9a 02 06 2a 04 12 02 d0 90 "
            "a0 04 01 a0 04 02 a8 04 09 a8 04 0a "
            "ed 06 00 00 80 3f f5 06 00 00 00 00 fd 06 00 00 00 bf"
        )
        snapshot = message_factory.GetMessageClass(descriptor).FromString(body)
        self.assertEqual(snapshot.zones[0].zone_id, 3)
        self.assertTrue(snapshot.zones[0].HasField("unlocked"))
        self.assertFalse(snapshot.zones[0].unlocked)
        self.assertEqual(snapshot.production[0].worker.name, "А")
        self.assertEqual(list(snapshot.attribute_ids), [1, 2])
        self.assertEqual(list(snapshot.attribute_values), [9, 10])
        self.assertEqual((snapshot.steward_x, snapshot.steward_y, snapshot.steward_z), (1, 0, -0.5))
        self.assertEqual(snapshot.SerializeToString(deterministic=True), body)

    def test_explicit_zero_and_nested_repeated_fields_count_only_when_present(self):
        """Keep zero values distinct from omitted fields, even inside repeated data."""
        cls = message_factory.GetMessageClass(self.pool.FindMessageTypeByName("pwmobile.global17990.MissionSyncList"))
        packet = cls(missions=[{"mission_id": 0}, {"targets": [{"state": 1}, {"parameters": [0]}]}])
        self.assertEqual(
            observed_fields(packet),
            {
                "MissionSyncList.missions",
                "Mission.mission_id",
                "Mission.targets",
                "MissionTarget.state",
                "MissionTarget.parameters",
            },
        )
        self.assertEqual(observed_fields(cls()), set())

    def test_rejected_fields_are_not_counted_as_supported_by_a_sibling_case(self):
        """Keep zero-valued options in negative examples separate from accepted fields."""
        reviews = {"10426": {"cases": {"phoenix": "local", "grade_zero": "rejected"}}}
        evidence = field_evidence(self.pool, reviews, {"10426": PACKETS["10426"]})
        self.assertEqual(evidence["local"], {"OpenCopyScene.scene_id", "OpenCopyScene.mode"})
        self.assertEqual(evidence["rejected"] - evidence["local"], {"OpenCopyScene.grade"})
        self.assertEqual(evidence["unchecked"], evidence["local"])

    def test_nested_counts_distinguish_partial_empty_and_missing_declarations(self):
        """Ignore presence flags and avoid matching a class by a common prefix."""
        listing = """public class _HOME_ELEMENT_EXTRA {
    private int m_Id;
}
public class _HOME_ELEMENT // TypeDefIndex: 1
{
    private bool m_isHave_Guid;
    private ulong m_Guid;
    private List<int> m_Dir;
}
public class _HOME_FUNCTION
{
}
"""
        layouts = {name: (schema, client) for name, _, schema, client in nested_field_layouts(self.pool, listing)}
        self.assertEqual(
            layouts["HomeElement"], (["ulong", "int", "int", "float", "float", "float"], ["ulong", "List<int>"])
        )
        self.assertEqual(layouts["HomeFunction"], (["ulong", "int"], []))
        self.assertEqual(layouts["HomeFurniture"], (["int", "int"], None))
        with self.assertRaisesRegex(ValueError, "Ambiguous type declaration"):
            list(nested_field_layouts(self.pool, listing + listing))

    def test_nested_layouts_expose_equal_size_type_swaps(self):
        """Keep declaration order visible for review without inferring tag numbers."""
        listing = """public class _HOME_FUNCTION
{
    private int m_Id;
    private ulong m_Guid;
}
"""
        matches = [
            (schema, client)
            for name, _, schema, client in nested_field_layouts(self.pool, listing)
            if name == "HomeFunction"
        ]
        self.assertEqual(matches, [(["ulong", "int"], ["int", "ulong"])])

    def test_solo_progress_round_trips_large_damage_and_repeated_skills(self):
        """Check the codec independently of the server's current reward calculation."""
        descriptor = self.pool.FindMessageTypeByName("pwmobile.global17990.SoloFloorSnapshot.Progress")
        cls = message_factory.GetMessageClass(descriptor)
        data = bytes.fromhex("08 02 10 81 80 80 80 10 18 03 20 05 20 07")
        decoded = cls.FromString(data)
        self.assertEqual(decoded.damage, 4294967297)
        self.assertEqual(list(decoded.skills), [5, 7])
        self.assertEqual(decoded.SerializeToString(deterministic=True), data)

    def test_item_extensions_keep_trade_time_lists_and_high_tags(self):
        """Check storage widths without assuming the trade timestamp unit."""
        descriptor = self.pool.FindMessageTypeByName("pwmobile.global17990.ItemStack")
        cls = message_factory.GetMessageClass(descriptor)
        data = bytes.fromhex(
            "30 07 7a 01 41 80 01 02 80 01 03 90 01 81 80 80 80 10 98 01 00 c8 01 02 80 02 08 88 02 09"
        )
        decoded = cls.FromString(data)
        self.assertEqual(
            decoded,
            cls(
                dynamic_data_1=7,
                maker_name="A",
                random_attribute_ids=[2, 3],
                can_trade_time=4294967297,
                treasure_in_stall=False,
                additional_attribute_types=[2],
                dynamic_extra_7=8,
                dynamic_extra_8=9,
            ),
        )
        self.assertEqual(decoded.SerializeToString(deterministic=True), data)

    def test_companion_records_keep_skill_groups_equipment_and_long_ids_separate(self):
        """Check nested records independently of the companion skills enabled in gameplay."""
        for name, body, expected in (
            (
                "FairySlot",
                "45 00 00 c0 3f c0 03 00 c0 03 01 82 05 04 08 01 10 02 "
                "8a 05 06 38 81 80 80 80 10 b0 05 07 b0 05 08 b8 05 09",
                dict(
                    growth=1.5,
                    senior_cores=[False, True],
                    equipment=[dict(data_id=1, guid=2)],
                    evolution=dict(submitted_guid=4294967297),
                    active_eidolons=[7, 8],
                    last_inherit_time=9,
                ),
            ),
            (
                "EidolonSlot",
                "4d 00 00 00 3f ca 02 02 08 01 d2 02 02 08 02 da 02 02 08 03 "
                "e2 02 02 28 00 b2 03 02 08 04 d0 03 81 80 80 80 10",
                dict(
                    growth=0.5,
                    core_skills=[dict(skill_id=1)],
                    passive_skills=[dict(skill_id=2)],
                    variant_skills=[dict(skill_id=3)],
                    breeding=dict(cooldown=False),
                    elemental_skills=[dict(skill_id=4)],
                    cores=[4294967297],
                ),
            ),
        ):
            with self.subTest(message=name):
                descriptor = self.pool.FindMessageTypeByName(f"pwmobile.global17990.{name}")
                cls = message_factory.GetMessageClass(descriptor)
                data = bytes.fromhex(body)
                decoded = cls.FromString(data)
                self.assertEqual(decoded, cls(**expected))
                self.assertEqual(decoded.SerializeToString(deterministic=True), data)

    def test_compare_top_level_fields_by_number_without_guessing_tags(self):
        rows = [
            {"id": None, "fields": []},
            {"id": 11541, "fields": []},
            {"id": 10562, "fields": ["one", "two", "three", "four", "five"]},
            {"id": 10004, "fields": None},
        ]
        self.assertEqual(
            list(field_counts(self.pool, rows)),
            [
                (11541, "QuickDepotRequest", 0, 0),
                (10562, "BagSort", 4, 5),
                (10004, "CreateRole", 9, None),
            ],
        )

    def test_field_shapes_distinguish_named_messages_and_enums(self):
        """Check message identity and repetition even when cardinality stays constant."""
        rows = [
            {"id": 10358, "fields": ["_DARKSHADOWDOOR first", "_DARKSHADOWDOOR second"]},
            {"id": 10358, "fields": ["_DARKSHADOWDOOR first", "_DARKSHADOW_FIGHTDATA second"]},
            {"id": 11306, "fields": ["_MISSION missions", "List<uint> flags"]},
            {"id": 11999, "fields": ["GC_EIDOLON_FIGHT.RET_TYPE result", "ulong guid"]},
            {"id": 11999, "fields": ["int result", "ulong guid"]},
            {"id": 11999, "fields": ["Unknown.Type result", "ulong guid"]},
        ]
        self.assertEqual(
            list(field_shapes(self.pool, rows)),
            [
                (10358, [], []),
                (10358, ["_DARKSHADOWDOOR"], ["_DARKSHADOW_FIGHTDATA"]),
                (11306, ["List<_MISSION>"], ["_MISSION"]),
                (11999, [], []),
                (11999, ["GC_EIDOLON_FIGHT.RET_TYPE"], ["int"]),
            ],
        )

    def test_field_shapes_check_width_and_repetition_without_assuming_tag_order(self):
        """Detect incompatible scalar layouts even when field totals agree."""
        change = {"id": 12526, "fields": ["List<int> authority", "ulong guildGuid"]}
        signed = {"id": 12526, "fields": ["long guildGuid", "List<int> authority"]}
        single = {"id": 12526, "fields": ["ulong guildGuid", "int authority"]}
        missing = {"id": 12526, "fields": None}
        partial = {"id": 12526, "fields": ["ulong guildGuid"]}
        opaque = {"id": 12526, "fields": ["Custom guid", "List<int> authority"]}
        empty = {"id": 12274, "fields": []}
        rows = [change, signed, single, missing, partial, opaque, empty]
        self.assertEqual(
            list(field_shapes(self.pool, rows)),
            [
                (12526, [], []),
                (12526, ["ulong"], ["long"]),
                (12526, ["List<int>"], ["int"]),
                (12274, [], []),
            ],
        )

    def test_optional_fields_preserve_presence_repeats_and_long_time(self):
        for name, body, fields in (
            ("RoleSilverBalance", "80 02 01 a8 03 02", {"guild_contribution": 1, "honor_coins": 2}),
            ("SoloFloorSnapshot", "38 01 38 02 40 00", {"pa_list": [1, 2], "coin": 0}),
            ("GuildWarStart", "68 00", {"is_bwgw": False}),
            ("CreateRole", "40 00 48 83 01", {"is_user_precreate": False, "relat_friend_num": 131}),
            ("CreateRoleResult", "48 80 80 80 80 10", {"create_role_time": 1 << 32}),
        ):
            with self.subTest(message=name):
                descriptor = self.pool.FindMessageTypeByName(f"pwmobile.global17990.{name}")
                message = message_factory.GetMessageClass(descriptor).FromString(bytes.fromhex(body))
                self.assertEqual({field.name: value for field, value in message.ListFields()}, fields)
                self.assertEqual(message.SerializeToString(), bytes.fromhex(body))

    def test_riverside_deals_and_pending_reviews_are_distinct(self):
        review = "08 01 10 02 18 03 20 04 28 05 30 06 38 07 40 08 4a 01 41 52 01 42 58 09 60 0a"
        fields = dict(
            data_id=1,
            price=2,
            item_guid=3,
            due_time=4,
            deal_time=5,
            item_count=6,
            review_state=7,
            price_type=8,
            seller_name="A",
            buyer_name="B",
            seller_guid=9,
            buyer_guid=10,
        )
        for name, body, expected in (
            ("RiversidePublic", f"52 1a {review}", dict(reviews=[fields])),
            (
                "RiversideOwner",
                f"aa 01 02 08 02 b2 01 1a {review} e0 01 00",
                dict(deals=[dict(data_id=2)], reviews=[fields], review_enabled=False),
            ),
        ):
            with self.subTest(message=name):
                descriptor = self.pool.FindMessageTypeByName(f"pwmobile.global17990.{name}")
                cls = message_factory.GetMessageClass(descriptor)
                self.assertEqual(cls(**expected).SerializeToString(), bytes.fromhex(body))

    def test_pneuma_card_plan_and_collection_selection_are_independent(self):
        descriptor = self.pool.FindMessageTypeByName("pwmobile.global17990.PneumaSync")
        card = dict(
            show_mode=1,
            plan_info=[2, 3],
            stored_shards=4,
            awakened=False,
            raise_soul_count=5,
            fixed_soul_count=6,
            raise_soul_item_index=7,
        )
        message = message_factory.GetMessageClass(descriptor)(
            cards=[card],
            open_slots=[8, 9],
            open_formations=[10],
            active_fate_ids=[11],
            red_dot_formations=[12],
            current_plan_id=0,
            attribute_profession=13,
            universal_shards=[14],
        )
        self.assertEqual(
            message.SerializeToString(),
            bytes.fromhex(
                "0a 10 40 01 50 02 50 03 58 04 60 00 68 05 70 06 78 07 10 08 10 09 20 0a 28 0b 30 0c 38 00 40 0d 48 0e"
            ),
        )

    def test_invalid_payloads_do_not_decode(self):
        """Reject truncated values and incomplete submessages in the standard codec."""
        for name, body in (
            ("CreateRole", "38 83"),
            ("BagSort", "08 80"),
            ("SoloFloorAction", "12 01 80"),
            ("SoloFloorSnapshot", "12 03 08 01"),
            ("GuildWarAgreement", "00"),
        ):
            with self.subTest(message=name, body=body):
                cls = message_factory.GetMessageClass(self.pool.FindMessageTypeByName(f"pwmobile.global17990.{name}"))
                with self.assertRaises(DecodeError):
                    cls.FromString(bytes.fromhex(body))

    def test_unknown_optional_field_survives_without_counting_as_a_known_field(self):
        """Allow compatible additions without inflating reviewed schema coverage."""
        cls = message_factory.GetMessageClass(self.pool.FindMessageTypeByName("pwmobile.global17990.SoloFloorAction"))
        body = bytes.fromhex("08 00 f8 07 2a")
        packet = cls.FromString(body)
        self.assertEqual(observed_fields(packet), {"SoloFloorAction.operation"})
        self.assertEqual(packet.SerializeToString(deterministic=True), body)

    def test_exported_descriptors_reload_without_the_schema_sources(self):
        """Decode a nested example using only the exported local descriptor set."""
        with TemporaryDirectory() as directory:
            output = Path(directory) / "global.pb"
            load_schemas(descriptor_set=output)
            with self.assertRaises(FileExistsError):
                load_schemas(descriptor_set=output)
            saved = descriptor_pb2.FileDescriptorSet.FromString(output.read_bytes())
        pool = descriptor_pool.DescriptorPool()
        for schema in saved.file:
            pool.Add(schema)
        for packet in PACKETS.values():
            pool.FindMessageTypeByName("pwmobile.global17990." + packet["message"])
        cls = message_factory.GetMessageClass(pool.FindMessageTypeByName("pwmobile.global17990.SoloDoorChoices"))
        pair = cls.FromString(example_body(10358, "two_destinations"))
        self.assertEqual((pair.first.object_id, pair.second.object_id), (901, 902))
