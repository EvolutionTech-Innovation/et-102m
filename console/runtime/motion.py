"""Attended return and recovery in the existing, already enabled control session."""

import math
import os
import re
import secrets
import select

from mapping import ShortInputGap, vector


def skip_delayed_control_step(elapsed_s: float) -> bool:
    """A late step keeps the submitted target; it never disables the robot.

    The caller waits for a future tick and rereads the real state before its
    next movement. Ordinary control intervals use the unchanged mapping.
    Nonfinite/backward intervals still reach the clock-validation boundary.
    """
    return math.isfinite(elapsed_s) and elapsed_s > .1


class ActionToken:
    """A command authorizes exactly one transition in the current PTY session."""

    def __init__(self, output):
        self.output = output
        self.action = None
        self.token = None
        self.buffer = b""

    def offer(self, action):
        if self.action == action:
            return
        self.action = action
        self.token = secrets.token_hex(16) if action else None
        self.output(f"ET_CONTROL {action} {self.token}" if action else "ET_CONTROL clear")

    def consume(self, line):
        if self.action and line == f"{self.action.upper()} {self.token}":
            action = self.action
            self.offer(None)
            return action
        rejected = re.fullmatch(r"(PARK|RESUME|UNLOCK) [0-9a-f]{32}", line)
        if rejected:
            self.output("ET_REJECTED " + rejected.group(1).lower())
        return None

    def poll(self, fd):
        if not select.select([fd], [], [], 0)[0]:
            return None
        data = os.read(fd, 4096)
        if not data:
            raise EOFError("Operator terminal disconnected")
        self.buffer += data
        if len(self.buffer) > 8192:
            raise ValueError("Invalid operator input")
        action = None
        while b"\n" in self.buffer:
            line, self.buffer = self.buffer.split(b"\n", 1)
            accepted = self.consume(line.rstrip(b"\r").decode("ascii", errors="replace"))
            if accepted:
                action = accepted
        return action


class ParkTrajectory:
    """Return six follower axes to the observed engagement pose and hold the present jaw opening."""

    POSITION_TOL = math.radians(1)  # projection at XML stops, not measured arrival
    ARRIVAL_TOL = math.radians(2)
    JAW_TOL = 0.08
    TRACKING_TOL = math.radians(5)
    SETTLE = 0.25

    def __init__(self, mapping, entry, actual, previous, now):
        actual, entry, previous = vector(actual), vector(entry), vector(previous)
        self.origin, self.goal = mapping.hold_position(previous), mapping.hold_position(entry)
        self.origin[6] = mapping.hold_position(actual)[6]
        # Fractional SDK overrun at a physical end-stop is acceptable only inside
        # final arrival tolerance. Never substitute a substantially different home pose.
        if max(abs(a - b) for a, b in zip(self.goal[:6], entry[:6])) > self.POSITION_TOL:
            raise ValueError("Measured engagement pose is outside commanded joint limits")
        self.goal[6] = self.origin[6]
        self.measured_goal = entry[:6]
        self.check_tracking(actual, previous)
        self.check_tracking(actual, self.origin)
        self.delta = [q - p for q, p in zip(self.goal[:6], self.origin[:6])]
        # Cubic smoothstep has peak slope 1.5; every axis respects its configured speed.
        self.duration = max(
            0.30, *(1.5 * abs(d) / min(v, 0.35) for d, v in zip(self.delta, mapping.velocity_limit))
        )
        self.start = self.last = now
        self.progress = 0.0
        # Same minimum return window as the production model-range session.
        # An already-settled side continues holding while its peer returns.
        self.timeout = max(15.0, self.duration + 4.0)
        self.skipped = 0
        self.wait_seq = None
        self.last_command = self.origin[:]
        self.settled_at = self.last_seq = None

    @classmethod
    def check_tracking(cls, actual, target):
        if max(abs(a - b) for a, b in zip(actual[:6], target[:6])) > cls.TRACKING_TOL:
            raise RuntimeError("Return stopped: follower is not tracking the joint command")
        if abs(actual[6] - target[6]) > 0.12:
            raise RuntimeError("Return stopped: follower jaw is not holding its opening")

    def tick(self, actual, sequence, now):
        actual = vector(actual)
        dt = now - self.last
        if not 0 <= dt < ShortInputGap.WINDOW_S or now - self.start > self.timeout:
            residual = [abs(math.degrees(a-b)) for a,b in zip(actual[:6], self.measured_goal)]
            cause = "tick / 周期中断" if not 0 <= dt < ShortInputGap.WINDOW_S else "duration / 未稳定到位"
            raise RuntimeError(
                f"Return timed out; support the arm and verify shutdown ({cause}, "
                f"dt={dt*1000:.1f}ms, elapsed={now-self.start:.2f}s, "
                f"path={self.progress:.2f}/{self.duration:.2f}s, "
                f"J{1+residual.index(max(residual))} error={max(residual):.3f} deg, "
                f"grip error={abs(actual[6]-self.origin[6]):.4f})"
            )
        self.check_tracking(actual, self.last_command)
        self.last = now
        if skip_delayed_control_step(dt):
            # Never replay the time debt or count a stall as measured settling.
            self.skipped += 1
            self.wait_seq = sequence
            self.settled_at = None
            return None, False
        if self.wait_seq is not None:
            if sequence <= self.wait_seq:
                return None, False
            self.wait_seq = None
        self.progress = min(self.duration, self.progress + min(0.04, dt))
        x = self.progress / self.duration
        u = x * x * (3.0 - 2.0 * x)
        desired = [p + d * u for p, d in zip(self.origin[:6], self.delta)] + [self.origin[6]]
        if self.progress == self.duration:
            desired = self.goal[:]
        self.last_command = desired
        at_pose = (
            self.progress == self.duration
            and all(abs(a - g) <= self.ARRIVAL_TOL for a, g in zip(actual[:6], self.measured_goal))
            and abs(actual[6] - self.origin[6]) <= self.JAW_TOL
        )
        if not at_pose:
            self.settled_at = None
        elif self.settled_at is None:
            self.settled_at = now
        arrived = at_pose and sequence != self.last_seq and now - self.settled_at >= self.SETTLE
        self.last_seq = sequence
        return desired, arrived
