"""Exercise two synthetic device histories with virtual time and no I/O."""

import unittest
from itertools import permutations

from two_devices import DAY, Screen, World


class TwoDeviceTest(unittest.TestCase):
    """Check observable transitions for two imaginary devices on one account."""

    def setUp(self):
        """Begin each exercise with A playing and B at sign-in."""
        self.world = World()
        self.a, self.b = self.world.a, self.world.b
        self.a.sign_in()
        self.a.choose_play()
        self.assertTrue(self.a.accept())
        self.assertIs(self.world.active, self.a)

    def test_only_acceptance_switches_the_player(self):
        """Keep A active through sign-in, renewal and ticket issue on B."""
        self.b.sign_in()
        self.assertIs(self.world.active, self.a)
        self.b.resume()
        self.assertIs(self.world.active, self.a)
        self.b.choose_play()
        self.assertIs(self.world.active, self.a)
        self.assertTrue(self.b.accept())
        self.assertIs(self.world.active, self.b)
        self.assertEqual(self.a.screen, Screen.REPLACED)
        self.assertTrue(self.a.remembered)
        self.a.resume()
        self.assertIs(self.world.active, self.b)
        self.assertFalse(self.a.accept())
        self.a.choose_play()
        self.assertTrue(self.a.accept())
        self.assertIs(self.world.active, self.a)
        self.assertEqual(self.a.sign_ins, 1)

    def test_bad_code_then_correction(self):
        """A wrong answer keeps B on the code screen with no admission."""
        self.b.sign_in(code_ok=False)
        self.assertEqual(self.b.screen, Screen.CODE)
        self.assertFalse(self.b.remembered)
        self.assertFalse(self.b.choose_play())
        self.assertFalse(self.b.accept())
        self.assertIs(self.world.active, self.a)
        self.b.answer(code_ok=True)
        self.assertEqual(self.b.screen, Screen.READY)
        self.assertTrue(self.b.remembered)
        self.assertIs(self.world.active, self.a)

    def test_invalid_and_expired_admissions(self):
        """An absent, incorrect or outdated admission cannot displace A."""
        self.b.sign_in()
        self.assertFalse(self.b.accept())
        self.b.choose_play()
        self.assertFalse(self.b.accept(valid=False))
        self.assertIs(self.world.active, self.a)
        self.b.choose_play()
        self.world.now += self.world.admission_lifetime
        self.assertFalse(self.b.accept())
        self.assertIs(self.world.active, self.a)

    def test_single_use_after_success(self):
        """An already consumed admission has no effect after A returns."""
        self.b.sign_in()
        self.b.choose_play()
        self.assertTrue(self.b.accept())
        self.a.choose_play()
        self.assertTrue(self.a.accept())
        self.assertFalse(self.b.accept())
        self.assertIs(self.world.active, self.a)

    def test_device_local_pending_state(self):
        """A different actor cannot consume B's pending admission."""
        self.b.sign_in()
        self.b.choose_play()
        self.assertFalse(self.a.accept())
        self.assertIs(self.world.active, self.a)
        self.assertTrue(self.b.accept())
        self.assertIs(self.world.active, self.b)

    def test_logout_clears_pending_choice(self):
        """A new sign-in on B cannot inherit a pre-logout play request."""
        self.b.sign_in()
        self.b.choose_play()
        self.b.logout()
        self.b.sign_in()
        self.assertFalse(self.b.accept())
        self.assertIs(self.world.active, self.a)

    def test_both_serial_orders(self):
        """Explore both logical orders without claiming concurrent execution."""
        self.b.sign_in()
        for first, last in permutations((self.a, self.b)):
            with self.subTest(first=first.label):
                first.choose_play()
                last.choose_play()
                self.assertTrue(first.accept())
                self.assertIs(self.world.active, first)
                self.assertTrue(last.accept())
                self.assertIs(self.world.active, last)
                self.assertEqual(first.screen, Screen.REPLACED)

    def test_restart_after_two_days(self):
        """Recover remembered devices from a simulated persistent snapshot."""
        self.b.sign_in()
        self.world.now += 2 * DAY
        self.world.restart()
        self.assertIsNone(self.world.active)
        for device in (self.a, self.b):
            device.resume()
            self.assertEqual(device.screen, Screen.READY)
            self.assertEqual(device.sign_ins, 1)
        self.assertIsNone(self.world.active)

    def test_expiry_slides_per_device(self):
        """An active device stays remembered while its idle sibling expires."""
        self.b.sign_in()
        self.world.now += 2 * DAY
        self.b.resume()
        self.world.now = self.world.remember_lifetime
        self.a.resume()
        self.b.resume()
        self.assertEqual(self.a.screen, Screen.LOGIN)
        self.assertEqual(self.b.screen, Screen.READY)

    def test_revocation(self):
        """Only a confirmed denial clears the remembered state on B."""
        self.b.sign_in()
        self.b.choose_play()
        self.world.revoke(self.b)
        self.assertFalse(self.b.accept())
        self.b.resume()
        self.assertEqual(self.b.screen, Screen.LOGIN)
        self.assertFalse(self.b.remembered)
        self.assertIs(self.world.active, self.a)

    def test_local_logout(self):
        """Logging out on inactive A cannot interrupt B."""
        self.b.sign_in()
        self.b.choose_play()
        self.b.accept()
        self.a.logout()
        self.assertFalse(self.a.remembered)
        self.assertTrue(self.b.remembered)
        self.assertIs(self.world.active, self.b)
        self.b.logout()
        self.assertIsNone(self.world.active)

    def test_network_failure_before_processing(self):
        """A temporary outage preserves B and does not affect A."""
        self.b.sign_in()
        self.b.resume(offline=True)
        self.assertEqual(self.b.screen, Screen.RETRY)
        self.assertTrue(self.b.remembered)
        self.b.resume()
        self.assertEqual(self.b.screen, Screen.READY)
        self.assertEqual(self.b.sign_ins, 1)
        self.assertIs(self.world.active, self.a)

    def test_reply_lost_after_processing(self):
        """Model a strict renewal policy with no recovery of a lost response."""
        self.b.sign_in()
        self.b.resume(reply_lost=True)
        self.assertEqual(self.b.screen, Screen.RETRY)
        self.assertTrue(self.b.remembered)
        self.assertFalse(self.b.choose_play())
        self.b.resume()
        self.assertEqual(self.b.screen, Screen.LOGIN)
        self.assertFalse(self.b.remembered)
        self.assertIs(self.world.active, self.a)


if __name__ == "__main__":
    unittest.main()
