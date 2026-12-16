import unittest
from contextlib import redirect_stderr
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from verify_forge_store import main, verify_purchase


class ForgeStoreVerificationTest(unittest.TestCase):
    def test_exact_purchase_and_bag_delta_are_required(self):
        before = (100, {0: (6100, 51, 1, 2)})
        weapon = {**before[1], 1: (96568, 52, 1, 1)}
        trade = {"event": "game_shop_trade", "role_id": 7, "operation": "buy", "shop_id": 8, "slots": [1]}
        verify_purchase(before, (50, weapon), [trade])
        for after, events in (
            ((51, weapon), [trade]),
            ((50, before[1]), [trade]),
            ((50, weapon), [trade, trade]),
            ((50, weapon), [dict(trade, shop_id=1)]),
            ((50, weapon), [dict(trade, slots=[0])]),
        ):
            with self.subTest(after=after, events=events), self.assertRaises(ValueError):
                verify_purchase(before, after, events)

    def test_runner_rejects_an_unseeded_balance_before_touching_the_ui(self):
        """Reject incorrect fixture balances before any interaction.

        Check the CLI diagnostic and the absence of captures and taps.
        """
        with TemporaryDirectory() as directory:
            root = Path(directory)
            log = root / "world.log"
            log.write_text('{"event":"game_scene_acknowledged","role_id":1,"scene":592}\n', encoding="utf-8")
            command = [
                "verify_forge_store.py",
                "--serial",
                "emulator-5554",
                "--state",
                str(root / "world.sqlite3"),
                "--server-log",
                str(log),
                "--role",
                "1",
                "--entry-offset",
                "0",
                "--speak",
                "626",
                "320",
            ]
            for balance in (50, 150):
                with (
                    self.subTest(balance=balance),
                    patch("sys.argv", [*command, "--out", str(root / f"frames-{balance}")]),
                    patch("verify_forge_store.read_device", return_value="emulator-5554"),
                    patch("verify_forge_store.read_gles"),
                    patch("verify_forge_store.snapshot", return_value=(balance, {})),
                    patch("verify_forge_store.adb") as adb,
                    patch("verify_forge_store.image", side_effect=AssertionError("unexpected frame capture")) as image,
                    redirect_stderr(StringIO()) as stderr,
                ):
                    with self.assertRaises(SystemExit) as failure:
                        main()
                    self.assertEqual(failure.exception.code, 2)
                    self.assertIn("exactly 100 silver", stderr.getvalue())
                    adb.assert_not_called()
                    image.assert_not_called()
