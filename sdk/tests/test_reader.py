# Copyright (c) 2026 Evolution Tech
# SPDX-License-Identifier: Apache-2.0
"""Offline tests. Every serial connection is replaced by a local mock."""

import struct
import unittest
from unittest.mock import call, patch

from evotech_102master import (
    FrameTimeout,
    InvalidSample,
    Master102Controller,
    TransportError,
)


def reply(channel, tenths):
    body = struct.pack("<BHHHHBih", channel, 1, 2, 3, 4, 0, tenths, 0)
    data = bytes([5, 28, 22, len(body)]) + body
    return data + bytes([sum(data) & 255])


POSE = b"".join(reply(i, -321 + i) for i in range(7))
SAMPLE = POSE + reply(7, 1800)
REQUEST = bytes.fromhex("12 4c 19 0b 16 01 08 00 01 02 03 04 05 06 07 bd")


class ReaderTests(unittest.TestCase):
    def setUp(self):
        port = patch("evotech_102master.master102.serial.Serial")
        self.serial = port.start().return_value
        self.addCleanup(port.stop)
        self.serial.write.return_value = len(REQUEST)
        self.serial.in_waiting = len(SAMPLE)
        delay = patch("evotech_102master.master102.time.sleep")
        delay.start()
        self.addCleanup(delay.stop)

    def test_no_packets_on_open_or_close(self):
        with Master102Controller("test"):
            pass
        self.serial.write.assert_not_called()
        self.serial.close.assert_called_once_with()

    def test_one_fixed_request_per_snapshot(self):
        self.serial.read.side_effect = [SAMPLE[:13], SAMPLE[13:], reply(7, 900) + POSE]
        with Master102Controller("test") as unit:
            first = unit.read()
            second = unit.read()
        self.assertEqual(first.joints, {i: (-321 + i) / 10 for i in range(6)})
        self.assertEqual(first.as_pose(), {**first.joints, 6: -31.5})
        self.assertTrue(first.button_pressed)
        self.assertEqual(second.button_angle, 90.0)
        self.assertFalse(second.button_pressed)
        self.assertEqual(self.serial.write.call_args_list, [call(REQUEST), call(REQUEST)])
        self.assertEqual(self.serial.reset_input_buffer.call_count, 2)

    def test_recovers_from_noise_and_wrong_frame_length(self):
        bad = bytearray(reply(7, 1800))
        bad[-1] ^= 1
        self.serial.read.side_effect = [
            b"noise\x05\x1c\x16\xff" + bad + SAMPLE[:3], SAMPLE[3:],
        ]
        with Master102Controller("test") as unit:
            self.assertTrue(unit.read().button_pressed)

    def test_partial_sample_never_reuses_previous_readings(self):
        bad = bytearray(reply(7, 1800))
        bad[-1] ^= 1
        self.serial.read.side_effect = [SAMPLE, POSE + bad + reply(42, 0), b""]
        with patch("evotech_102master.master102.time.monotonic") as clock:
            clock.side_effect = [0, 1, 1, 1, 2, 2, 2, 3]
            with Master102Controller("test") as unit:
                unit.read()
                with self.assertRaises(FrameTimeout) as raised:
                    unit.read()
        self.assertEqual(raised.exception.missing, [7])
        self.assertEqual(self.serial.write.call_args_list, [call(REQUEST), call(REQUEST)])

    def test_duplicate_channels_and_impossible_readings(self):
        for packet in (reply(1, 0) + SAMPLE, reply(0, 3601), POSE + reply(7, 500)):
            with self.subTest(packet=packet):
                self.serial.read.return_value = packet
                with Master102Controller("test") as unit, self.assertRaises(InvalidSample):
                    unit.read()

    def test_disconnected_device(self):
        self.serial.read.side_effect = OSError("disconnected")
        with self.assertRaises(TransportError), Master102Controller("test") as unit:
            unit.read()
        self.serial.close.assert_called_once_with()
        self.serial.write.assert_called_once_with(REQUEST)

    def test_short_write(self):
        self.serial.write.return_value = 1
        with self.assertRaises(TransportError), Master102Controller("test") as unit:
            unit.read()
        self.serial.read.assert_not_called()
        self.serial.write.assert_called_once_with(REQUEST)


if __name__ == "__main__":
    unittest.main()
