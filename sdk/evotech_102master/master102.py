# Copyright (c) 2026 Evolution Tech
# SPDX-License-Identifier: Apache-2.0
"""ET-102M pose acquisition adapted from the Evolution Tech 102master SDK."""

from __future__ import annotations

import math
import os
import struct
import time
from dataclasses import dataclass

import serial

# A single, fixed batch monitor request for the six joints, handle and button.
_REQUEST = bytes.fromhex("12 4c 19 0b 16 01 08 00 01 02 03 04 05 06 07 bd")
_IDS = range(8)
_HEADER = b"\x05\x1c\x16\x10"
_ANGLE = struct.Struct("<B9xi2x")  # channel and signed tenths of a degree
_FRAME_SIZE = len(_HEADER) + _ANGLE.size + 1
_GAP_S = 0.010


class Master102Error(Exception):
    """Base class for ET-102M acquisition errors."""


class TransportError(Master102Error):
    """The serial connection failed."""


class InvalidSample(Master102Error):
    """A reply was ambiguous or outside the supported range."""


class FrameTimeout(Master102Error):
    """The host did not receive a complete sample before the deadline."""

    def __init__(self, missing: list[int]):
        self.missing = missing
        super().__init__(f"Timed out waiting for channels {missing}")


@dataclass(frozen=True)
class MasterSample:
    """Host reception time in Unix seconds and ET-102M measurements in degrees."""

    timestamp: float
    angles: tuple[float, ...]
    button_angle: float

    @property
    def joints(self) -> dict[int, float]:
        return dict(enumerate(self.angles[:6]))

    @property
    def button_pressed(self) -> bool:
        """True for the high signal, which can persist on a latching handle."""
        return abs(self.button_angle - 180) <= 5

    def as_pose(self) -> dict[int, float]:
        """Return six joints and the handle, excluding the button signal."""
        return dict(enumerate(self.angles))


def _consume(buffer: bytearray, readings: dict[int, float]) -> None:
    """Extract complete monitor frames and keep partial data for the next read."""
    while len(buffer) >= _FRAME_SIZE:
        start = buffer.find(_HEADER)
        if start == -1:
            del buffer[: -(len(_HEADER) - 1)]
            return
        del buffer[:start]
        if len(buffer) < _FRAME_SIZE:
            return
        if sum(buffer[:_FRAME_SIZE - 1]) & 255 != buffer[_FRAME_SIZE - 1]:
            del buffer[0]
            continue
        channel, tenths = _ANGLE.unpack_from(buffer, len(_HEADER))
        del buffer[:_FRAME_SIZE]
        if channel not in _IDS:
            continue
        if channel in readings:
            raise InvalidSample(f"Duplicate reply for channel {channel}")
        angle = tenths / 10
        if abs(angle) > 360:
            raise InvalidSample(f"Channel {channel} outside the single-turn range")
        if channel == 7 and all(abs(angle - level) > 5 for level in (0, 90, 180)):
            raise InvalidSample("Unrecognized button signal")
        readings[channel] = angle


class Master102Controller:
    """Read one ET-102M on a dedicated serial port, from a single thread."""

    def __init__(self, port: str, *, timeout_s: float = 0.09):
        if not port or not math.isfinite(timeout_s) or timeout_s <= 0:
            raise ValueError("Provide a serial port and a finite positive timeout")
        self._timeout_s = timeout_s
        try:
            self._serial = serial.Serial(
                port, baudrate=1_000_000, timeout=min(timeout_s, 0.005),
                write_timeout=timeout_s, exclusive=True if os.name == "posix" else None,
            )
        except (OSError, ValueError) as exc:
            raise TransportError(f"Cannot open {port}: {exc}") from exc
        self._next_request = time.monotonic() + 0.25  # USB adapter settling time

    def __enter__(self) -> Master102Controller:
        return self

    def __exit__(self, *exc_info) -> None:
        self.close()

    def close(self) -> None:
        """Close the serial port without sending any packets."""
        self._serial.close()

    def read(self) -> MasterSample:
        """Request a complete sample. Never reuse a reading from a previous call."""
        delay = self._next_request - time.monotonic()
        if delay > 0:
            time.sleep(delay)
        buffer = bytearray()
        readings: dict[int, float] = {}
        try:
            self._serial.reset_input_buffer()
            if self._serial.write(_REQUEST) != len(_REQUEST):
                raise TransportError("Incomplete monitor request")
            self._serial.flush()
            now = time.monotonic()
            self._next_request = now + _GAP_S
            deadline = now + self._timeout_s
            while len(readings) < len(_IDS):
                chunk = self._serial.read(self._serial.in_waiting or 1)
                if time.monotonic() > deadline:
                    raise FrameTimeout([i for i in _IDS if i not in readings])
                buffer.extend(chunk)
                _consume(buffer, readings)
        except OSError as exc:
            raise TransportError(f"Cannot read ET-102M: {exc}") from exc
        return MasterSample(time.time(), tuple(readings[i] for i in range(7)), readings[7])
