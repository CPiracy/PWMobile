"""Verify ownership and riding rules for timed mount appearances."""

import sqlite3
import unittest

from pwm.game.global_mount_skins import (
    MountSkin,
    collect_mount_skin,
    create_mount_skin_schema,
    load_mount_skins,
    mark_owned_mount,
    update_mount_riding,
)

ROLE_ID = 1
PERMANENT_FASHION = 91
TEMPORARY_FASHION = 119
PERMANENT_MOUNT = 14
TEMPORARY_MOUNT = 17


class TimedMountSelectionTest(unittest.TestCase):
    def setUp(self):
        self.database = sqlite3.connect(":memory:")
        create_mount_skin_schema(self.database)

    def tearDown(self):
        self.database.close()

    def save(self, skin):
        with self.database:
            self.assertTrue(collect_mount_skin(self.database, ROLE_ID, skin, now=0))

    def set_riding(self, fashion_id):
        with self.database:
            self.database.execute(
                "UPDATE global_mount_skins SET riding = 1 WHERE character_id = ? AND fashion_id = ?",
                (ROLE_ID, fashion_id),
            )

    def test_selects_active_timed_mount_and_clears_the_previous_selection(self):
        self.save(MountSkin(PERMANENT_FASHION, 0, 7, 3, auto_mount_id=PERMANENT_MOUNT, riding=True))
        self.save(MountSkin(TEMPORARY_FASHION, 0, 13, 3, expires_at=1200))

        with self.database:
            selected = mark_owned_mount(
                self.database,
                ROLE_ID,
                TEMPORARY_MOUNT,
                {PERMANENT_FASHION: PERMANENT_MOUNT, TEMPORARY_FASHION: TEMPORARY_MOUNT},
                now=1199,
            )

        self.assertEqual(
            (selected.fashion_id, selected.auto_mount_id, selected.expires_at),
            (TEMPORARY_FASHION, TEMPORARY_MOUNT, 1200),
        )
        owned = {skin.fashion_id: skin for skin in load_mount_skins(self.database, ROLE_ID, now=1199)}
        self.assertEqual((owned[PERMANENT_FASHION].auto_mount_id, owned[PERMANENT_FASHION].riding), (0, False))
        self.assertEqual(
            (owned[TEMPORARY_FASHION].auto_mount_id, owned[TEMPORARY_FASHION].expires_at), (TEMPORARY_MOUNT, 1200)
        )

    def test_riding_preserves_deadline_and_rejects_the_exact_expiry_time(self):
        self.save(MountSkin(TEMPORARY_FASHION, 0, 13, 3, auto_mount_id=TEMPORARY_MOUNT, expires_at=1200))

        with self.database:
            active = update_mount_riding(self.database, ROLE_ID, TEMPORARY_MOUNT, True, now=1199)
        self.assertEqual((active.riding, active.expires_at), (True, 1200))

        with self.database:
            expired = update_mount_riding(self.database, ROLE_ID, TEMPORARY_MOUNT, False, now=1200)
        self.assertIsNone(expired)
        self.assertEqual(
            self.database.execute(
                "SELECT riding, expires_at FROM global_mount_skins WHERE character_id = ? AND fashion_id = ?",
                (ROLE_ID, TEMPORARY_FASHION),
            ).fetchone(),
            (1, 1200),
        )

    def test_selecting_permanent_mount_clears_expired_selection_state(self):
        self.save(MountSkin(TEMPORARY_FASHION, 0, 13, 3, auto_mount_id=TEMPORARY_MOUNT, riding=True, expires_at=1200))
        self.save(MountSkin(PERMANENT_FASHION, 0, 7, 3))
        self.set_riding(TEMPORARY_FASHION)

        with self.database:
            selected = mark_owned_mount(
                self.database, ROLE_ID, PERMANENT_MOUNT, {PERMANENT_FASHION: PERMANENT_MOUNT}, now=1200
            )

        self.assertEqual((selected.fashion_id, selected.auto_mount_id), (PERMANENT_FASHION, PERMANENT_MOUNT))
        stale = self.database.execute(
            "SELECT auto_mount_id, riding FROM global_mount_skins WHERE character_id = ? AND fashion_id = ?",
            (ROLE_ID, TEMPORARY_FASHION),
        ).fetchone()
        self.assertEqual(stale, (0, 0))

    def test_regranting_expired_timed_mount_resets_old_selection(self):
        self.save(MountSkin(TEMPORARY_FASHION, 0, 13, 3, auto_mount_id=TEMPORARY_MOUNT, riding=True, expires_at=1200))
        self.save(MountSkin(PERMANENT_FASHION, 0, 7, 3, auto_mount_id=PERMANENT_MOUNT, riding=True))
        self.set_riding(TEMPORARY_FASHION)
        self.set_riding(PERMANENT_FASHION)

        with self.database:
            granted = collect_mount_skin(
                self.database,
                ROLE_ID,
                MountSkin(TEMPORARY_FASHION, 0, 13, 3, auto_mount_id=TEMPORARY_MOUNT, expires_at=2400),
                now=1200,
            )

        self.assertTrue(granted)
        skins = {skin.fashion_id: skin for skin in load_mount_skins(self.database, ROLE_ID, now=1200)}
        self.assertEqual(
            (
                skins[TEMPORARY_FASHION].auto_mount_id,
                skins[TEMPORARY_FASHION].riding,
                skins[TEMPORARY_FASHION].expires_at,
            ),
            (TEMPORARY_MOUNT, False, 2400),
        )
        self.assertEqual((skins[PERMANENT_FASHION].auto_mount_id, skins[PERMANENT_FASHION].riding), (0, False))


if __name__ == "__main__":
    unittest.main()
