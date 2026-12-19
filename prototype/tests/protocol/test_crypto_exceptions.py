"""XOR exception rules mirrored from the Global 1.799.0 client.

NetworkLogic.IsCryptoPacket (libil2cpp RVA 0x4DC9E3C) decides which opcodes
travel without XOR in both directions. Only heartbeat, the session/login
handshake and a few small legacy opcodes are plaintext; role creation
(10004/10005), scene and gameplay opcodes are masked. The server and the
loopback test double must classify every opcode exactly like the client.
"""

import unittest

from pwm.protocol.global_wire import is_crypto_packet

PLAINTEXT = (1, 2, 1000, 1001, 1002, 1003, 1004, 1005, 1007, 1008, 10001, 10002, 10003)
CRYPTO = (0, 3, 999, 1006, 1009, 1010, 10004, 10005, 10276, 11542, 13032, 12035, 32768, 65535)


class CryptoExceptionTest(unittest.TestCase):
    def test_handshake_and_legacy_small_opcodes_are_plaintext(self):
        for message in PLAINTEXT:
            with self.subTest(message=message):
                self.assertFalse(is_crypto_packet(message))

    def test_role_scene_and_gameplay_opcodes_are_masked(self):
        for message in CRYPTO:
            with self.subTest(message=message):
                self.assertTrue(is_crypto_packet(message))

    def test_matches_client_instruction_semantics_for_every_opcode(self):
        """Compare against an independent emulation of the client branch logic."""
        for mid in range(0x10000):
            sxth = mid if mid < 0x8000 else mid - 0x10000
            if sxth <= 0x3ED:
                u = mid & 0xFFFF
                if (u - 0x3E8) & 0xFFFFFFFF < 6:
                    expected = False
                elif ((u - 1) & 0xFFFFFFFF) >= 2:
                    expected = True
                else:
                    expected = False
            elif (mid & 0x7FFE) == 0x2712 or mid == 0x2711:
                expected = False
            else:
                total = ((mid - 0x3F1) & 0xFFFFFFFF) + 3
                carry = total > 0xFFFFFFFF
                zero = (total & 0xFFFFFFFF) == 0
                expected = not (carry and not zero)
            self.assertEqual(is_crypto_packet(mid), expected, msg=f"opcode {mid}")
