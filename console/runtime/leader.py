"""Evolution Tech ET-102M · Wire-compatible subset of the 102master SDK.
No persistent writes, no factory commands. Every sample needs fresh replies.
"""

import fcntl
import math
import select
import struct
import subprocess
import termios
import time

MONITOR = struct.Struct("<BHHHHBih")
GOAL = struct.Struct("<BlLHHH")
MODES = ("latching", "momentary", "off")


def frame(code, payload):
    head = b"\x12\x4c" + bytes([code, len(payload)]) + payload
    return head + bytes([sum(head) & 255])


def request(ids):
    return frame(0x19, bytes([0x16, 1, len(ids), *ids]))


def hold_packet(angles):
    if len(angles) != 6 or any(abs(angle) > 360 for angle in angles):
        raise ValueError("Invalid hold pose")
    return frame(
        0x19,
        bytes([0x0E, GOAL.size, 6])
        + b"".join(
            GOAL.pack(i, round(angle * 10), 100, 50, 50, 4095) for i, angle in enumerate(angles)
        ),
    )


class BadLeaderReply(ValueError):
    """One unusable wire observation, never evidence of identity or a pose."""

    def __init__(self, message, *, duplicate=None):
        self.duplicate = duplicate
        super().__init__(message)


def read_frames(buf, ids, replies):
    """Incremental fixed-length monitor decoder. Retain incomplete frame tails."""
    signature = b"\x05\x1c\x16" + bytes([MONITOR.size])
    size = MONITOR.size + 5
    while len(buf) >= size:
        k = buf.find(signature)
        if k < 0:
            del buf[:-3]
            return
        del buf[:k]
        if len(buf) < size:
            return
        if sum(buf[: size - 1]) & 255 != buf[size - 1]:
            del buf[0]
            continue
        fields = MONITOR.unpack_from(buf, 4)
        del buf[:size]
        sid, raw = fields[0], fields[6]
        if sid not in ids or (raw == -235929599 and fields[7] == 0):
            continue
        if sid in replies:
            raise BadLeaderReply(f"Duplicate ID {sid} in one reply set. Check IDs and other serial users.",
                                 duplicate=sid)
        if abs(raw) > 3600:
            raise BadLeaderReply(f"ID {sid} outside the commissioned single-turn workspace.")
        replies[sid] = raw / 10


def level(angle):
    for value in (0, 90, 180):
        if abs(value - angle) <= 5:
            return value
    raise BadLeaderReply("Invalid button level. Check the ID 7 button board.")


class Button:
    """Explicit hardware generation avoids treating a long press as a different board."""

    def __init__(self, mode):
        if mode not in MODES:
            raise ValueError("Unknown button type")
        self.mode, self.locked = mode, False
        self.low_since = None
        self.last = None

    def update(self, angle, now):
        if self.mode == "off":
            return False
        current = level(angle)
        if self.last is None and current == 180:
            raise ValueError("Start with the leader button released and unlocked.")
        if self.mode == "latching":
            self.locked = current == 180
        elif current in (0, 90):
            if self.last not in (0, 90):
                self.low_since = now
        elif current == 180 and self.last != 180:
            if self.low_since is not None and now - self.low_since >= 0.15:
                self.locked = not self.locked
        self.last = current
        return self.locked


class Gap(TimeoutError):
    def __init__(self, missing, *, observed_deg=None):
        # Evidence for gap classification only. Never feed a partial read to the mapper.
        self.observed_deg = observed_deg
        self.missing = missing
        super().__init__(f"No fresh reply from leader IDs {missing}")


def status(mode):
    return dict(
        state="waiting",
        received=[],
        missing=[],
        missing_counts={},
        samples=0,
        complete=0,
        angles_deg=[],
        button="off" if mode == "off" else "unknown",
        error="",
    )


class Leader:
    def __init__(self, port, mode):
        import serial

        self.ids = list(range(7 if mode == "off" else 8))
        self.stats = status(mode)
        self.mode = mode
        self.decoder = Button(mode)
        self.goal = None
        self.sent = self.deadline = 0.0
        # pySerial exclusive guards cooperating flock users. Also screen for an
        # already-open legacy port and prevent other unprivileged opens.
        probe = subprocess.run(["fuser", port], check=False, capture_output=True, timeout=3)
        if probe.returncode != 1 or probe.stdout.strip() or probe.stderr.strip():
            raise RuntimeError("Leader USB serial port in use. Close all other serial viewers.")
        import os

        expected = os.path.realpath(port)
        self.serial = serial.Serial(
            port, baudrate=1_000_000, timeout=0, write_timeout=0.06, exclusive=True
        )
        try:
            fcntl.ioctl(self.serial.fileno(), termios.TIOCEXCL)
            time.sleep(0.25)
            if os.path.realpath(port) != expected or not os.path.samestat(
                os.stat(port), os.fstat(self.serial.fileno())
            ):
                raise RuntimeError("USB assignment changed. Recheck pairing.")
        except BaseException:
            self.serial.close()
            raise

    def close(self):
        if self.serial.is_open:
            try:
                fcntl.ioctl(self.serial.fileno(), termios.TIOCNXCL)
            finally:
                self.serial.close()

    def send(self, packet, quiet=0.010):
        time.sleep(max(0.0, self.deadline - time.monotonic()))
        if self.serial.write(packet) != len(packet):
            raise OSError("Incomplete leader write")
        self.deadline = time.monotonic() + quiet

    def read(self):
        time.sleep(max(0.0, self.deadline - time.monotonic()))
        self.serial.reset_input_buffer()
        buf, replies = bytearray(), {}
        end = time.monotonic() + 0.060
        arm_complete = False
        self.send(request(self.ids))
        while len(replies) < len(self.ids):
            left = end - time.monotonic()
            if left <= 0 or not select.select([self.serial], [], [], left)[0]:
                break
            buf.extend(self.serial.read(max(1, self.serial.in_waiting)))
            read_frames(buf, self.ids, replies)
            if not arm_complete and all(i in replies for i in range(7)):
                arm_complete = time.monotonic() <= end
        st = self.stats
        st["samples"] += 1
        st["received"] = sorted(replies)
        st["missing"] = missing = sorted(set(self.ids) - set(replies))
        st["angles_deg"] = []
        st["error"] = ""
        st.pop("button_level_deg", None)
        if 7 in missing:
            st["button"] = "missing"
        if missing or time.monotonic() > end:
            if missing:
                st["last_missing_group"] = list(missing)
            for sid in missing:
                counts = st["missing_counts"]
                counts[str(sid)] = counts.get(str(sid), 0) + 1
            st["error"] = str(Gap(missing)) if missing else "Host receive deadline exceeded"
            if missing == [7] and arm_complete:
                st["button_only_misses"] = st.get("button_only_misses", 0) + 1
                raise Gap(missing, observed_deg=tuple(replies[i] for i in range(7)))
            raise Gap(missing)
        angles = [replies[i] for i in range(7)]
        st["angles_deg"] = angles
        st["complete"] += 1
        if 7 in replies:
            st["button_level_deg"] = level(replies[7])
            levels = st.setdefault("button_history", [])
            if not levels or levels[-1] != st["button_level_deg"]:
                levels.append(st["button_level_deg"])
                del levels[:-8]
                edges = st.setdefault("button_edges", [])
                edges.append(dict(sample=st["samples"], time_ns=time.time_ns(),
                                  level=levels[-1], gaps=st["missing_counts"].get("7", 0)))
                del edges[:-8]
        return dict(
            position=list(map(math.radians, angles)),
            source_id=st["samples"],
            timestamp_ns=time.time_ns(),
            button_raw=replies.get(7),
            angles_deg=angles,
        )

    def apply_button(self, sample):
        """Hold only IDs 0 through 5 at their measured positions. No gripper lock."""
        now = time.monotonic()
        locked = self.decoder.update(sample["button_raw"], now)
        if self.mode != "off":
            self.stats["button"] = "locked" if locked else "unlocked"
        if locked:
            angles = sample["angles_deg"][:6]
            if self.goal and max(abs(a - b) for a, b in zip(angles, self.goal)) > 4.0:
                raise RuntimeError(
                    "Leader moved while held. Support it and inspect the lock before reuse."
                )
            if self.goal is None:
                self.goal = list(angles)
            if now - self.sent >= 0.030:
                self.send(hold_packet(self.goal), 0.012)
                self.sent = time.monotonic()
        elif self.goal is not None:
            self.release()
        return locked

    def release(self):
        if self.goal is not None:
            for sid in range(6):
                self.send(frame(0x18, struct.pack("<BBH", sid, 0x10, 0)), 0.012)
            self.goal = None
