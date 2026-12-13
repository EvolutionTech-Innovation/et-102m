"""Leading joint mapping and input recovery from the ET workstation."""

import copy
import math
import time
from typing import Any

from leader import Gap, level


def vector(values: Any, length: int = 7) -> list[float]:
    result = [float(x) for x in values]
    if len(result) != length or not all(math.isfinite(x) for x in result):
        raise ValueError(f"Expected {length} finite numeric values")
    return result


class JointMapping:
    def __init__(self, calibration: dict[str, Any]):
        if calibration.get("verified_on_hardware") is not True:
            raise ValueError("A calibration verified on the actual arm pair is required")
        self._load(calibration)

    def _load(self, calibration: dict[str, Any]) -> None:
        self.order = list(calibration["joint_permutation"])
        if any(type(i) is not int for i in self.order) or sorted(self.order) != list(range(6)):
            raise ValueError("joint_permutation must contain IDs 0..5 exactly once")
        self.direction = vector(calibration["joint_direction"], 6)
        if any(x not in (-1, 1) for x in self.direction):
            raise ValueError("Joint direction must be +1 or -1")
        self.scale = vector(calibration["scale"], 6)
        if any(x <= 0 for x in self.scale):
            raise ValueError("Joint scales must be positive")
        self.leader_reference = vector(calibration["leader_reference_rad"], 6)
        self.follower_reference = vector(calibration["follower_reference_rad"], 6)
        self.limits = [vector(x, 2) for x in calibration["software_limits_rad"]]
        if len(self.limits) != 6 or any(a >= b for a, b in self.limits):
            raise ValueError("Six valid software limits are required")
        if any(not lo <= q <= hi for q, (lo, hi) in zip(self.follower_reference, self.limits)):
            raise ValueError("Reference pose is outside the software limits")
        self.velocity_limit = vector(calibration["velocity_limits_rad_s"], 6)
        if any(x <= 0 for x in self.velocity_limit):
            raise ValueError("Velocity limits must be positive")
        self.grip_closed, self.grip_open = vector(
            [calibration["gripper_closed_raw_rad"], calibration["gripper_open_raw_rad"]], 2
        )
        if abs(self.grip_open - self.grip_closed) < 1e-6:
            raise ValueError("Gripper endpoints must differ")
        deadband = calibration.get("gripper_closed_deadband_raw_rad")
        comfort = calibration.get("gripper_comfort_raw_rad")
        comfort_target = calibration.get("gripper_comfort_target")
        if all(value is None for value in (deadband, comfort, comfort_target)):
            self.grip_curve = None
        elif any(value is None for value in (deadband, comfort, comfort_target)):
            raise ValueError("Gripper comfort curve requires deadband, comfort point and target")
        else:
            span = self.grip_open - self.grip_closed
            deadband_fraction = (float(deadband) - self.grip_closed) / span
            comfort_fraction = (float(comfort) - self.grip_closed) / span
            comfort_target = float(comfort_target)
            if not all(
                math.isfinite(value) for value in (deadband_fraction, comfort_fraction, comfort_target)
            ) or not (0 < deadband_fraction < comfort_fraction < 1 and 0 < comfort_target < 1):
                raise ValueError("Gripper comfort curve must lie between closed and open endpoints")
            self.grip_curve = (deadband_fraction, comfort_fraction, comfort_target)
        grip_velocity = calibration["gripper_velocity_limit_per_s"]
        self.grip_velocity = None if grip_velocity is None else float(grip_velocity)
        if self.grip_velocity is not None and (
            not math.isfinite(self.grip_velocity) or self.grip_velocity <= 0
        ):
            raise ValueError("Gripper velocity limit must be positive or null for direct commands")

    def map_position(self, leader_rad: Any) -> list[float]:
        """Follower SDK coordinates: six radians plus gripper 0=closed, 1=open."""
        return self.map_details(leader_rad)["position"]

    def map_details(self, leader_rad: Any) -> dict[str, Any]:
        """Expose the requested angles and clipping for live diagnosis."""
        raw = vector(leader_rad)
        requested = []
        for i, leader_index in enumerate(self.order):
            target = self.follower_reference[i] + self.direction[i] * self.scale[i] * (
                raw[leader_index] - self.leader_reference[leader_index]
            )
            requested.append(target)
        grip_linear = (raw[6] - self.grip_closed) / (self.grip_open - self.grip_closed)
        if self.grip_curve is None:
            grip = grip_linear
        else:
            deadband, comfort, comfort_target = self.grip_curve
            if grip_linear <= deadband:
                grip = 0.0
            elif grip_linear <= comfort:
                grip = comfort_target * (grip_linear - deadband) / (comfort - deadband)
            else:
                grip = comfort_target + (1.0 - comfort_target) * (grip_linear - comfort) / (
                    1.0 - comfort
                )
        requested.append(grip)
        clipped = [min(hi, max(lo, q)) for q, (lo, hi) in zip(requested, self.limits + [[0.0, 1.0]])]
        return {
            "position": clipped,
            "requested_position": requested,
            "limited_axes": [
                i for i, (a, b) in enumerate(zip(requested, clipped)) if abs(a - b) > 1e-9
            ],
        }

    def hold_position(self, measured: Any) -> list[float]:
        """Freeze an in-range command without modifying actual CAN feedback.

        External forces can push the measured pose past a command boundary.
        A hold must remain a valid command so a later resume can use it as
        the previous target in the normal velocity limiter.
        """
        actual = vector(measured)
        return [min(hi, max(lo, q)) for q, (lo, hi) in zip(actual, self.limits + [[0.0, 1.0]])]

    def limit_step(self, target: Any, previous: Any, dt_s: float, *, arm_rate=None) -> list[float]:
        if not math.isfinite(dt_s) or dt_s <= 0:
            raise ValueError("A positive finite control interval is required")
        desired, last = vector(target), vector(previous)
        limits = self.velocity_limit
        if arm_rate is not None:
            if not math.isfinite(arm_rate) or arm_rate <= 0:
                raise ValueError("Invalid arm rate")
            limits = [min(speed, arm_rate) for speed in limits]
        limits = limits + [self.grip_velocity]
        command = []
        for q, p, speed, (lo, hi) in zip(desired, last, limits, self.limits + [[0.0, 1.0]]):
            if not lo <= p <= hi or not lo <= q <= hi:
                raise ValueError("Control state is outside the calibrated limits")
            # Use the exact target when the step reaches it. Reconstructing
            # it as p + (q - p) can round outside a calibrated boundary.
            if speed is None:
                command.append(q)
            elif q >= p:
                command.append(min(q, p + speed * dt_s))
            else:
                command.append(max(q, p - speed * dt_s))
        return command


def transient_input_error(error: Exception) -> bool:
    """Retry expiry/monitor timeouts, never identity, angle or device errors."""
    return isinstance(error, TimeoutError) or (
        isinstance(error, RuntimeError)
        and ("telemetry is stale" in str(error) or "Star feedback deadline exceeded:" in str(error))
    )


class ShortInputGap:
    """Three authentic observations end a fixed-position input pause."""

    WINDOW_S = 0.5
    REQUIRED_SAMPLES = 3
    SWITCH_STABLE_S = 0.080

    def __init__(self, error: Exception, last_sample: dict, now: float, *, until_fresh: bool = False):
        if type(until_fresh) is not bool:
            raise ValueError("Input recovery mode must be a boolean")
        self.button_only = self._button_only(error, last_sample)
        self.candidate = self.stable_since = self.last_observation = None
        self.enabled = transient_input_error(error)
        self.until_fresh = until_fresh
        self.deadline = None if until_fresh else now + self.WINDOW_S
        self.last_id = last_sample["source_id"]
        self.last_timestamp = last_sample["timestamp_ns"]
        self.complete_samples = 0

    def can_retry(self, now: float) -> bool:
        return self.enabled and (self.deadline is None or now < self.deadline)

    @staticmethod
    def _button_only(error, last):
        if not isinstance(error, Gap) or error.missing != [7] or error.observed_deg is None:
            return False
        # A missing button is only isolated if all axes and handle replied in
        # time and remained close to the last accepted input throughout.
        angles = vector(error.observed_deg)
        return all(abs(a - math.degrees(b)) <= 2.0
                   for a, b in zip(angles, vector(last["position"])))

    def interrupted(self, error: Exception, last=None) -> None:
        self.button_only = self.button_only and last is not None and self._button_only(error, last)
        self.candidate = None
        self.complete_samples = 0
        if not transient_input_error(error):
            self.enabled = False

    def observe(self, sample: dict, now: float) -> bool:
        if not self.can_retry(now):
            return False

        vector(sample["position"])
        timestamp = sample["timestamp_ns"]
        if type(timestamp) is not int or timestamp > time.time_ns():
            raise ValueError("invalid or future leader timestamp during recovery")
        extra = sample.get("extra", {})
        if (
            time.time_ns() - timestamp > 100_000_000
            or extra.get("button_feedback_missing")
            or extra.get("button_transition", "idle") != "idle"
        ):
            self.complete_samples = 0
            return False
        source_id = sample["source_id"]
        if type(source_id) is not int or source_id < self.last_id or timestamp < self.last_timestamp:
            raise ValueError("leader identity or sequence changed during recovery")
        if source_id == self.last_id or timestamp == self.last_timestamp:
            return False
        self.last_id, self.last_timestamp = source_id, timestamp
        self.complete_samples += 1
        return self.complete_samples >= self.REQUIRED_SAMPLES


# Software coordinate origins only. Never change encoder zeros or model limits.
# Only the unpowered preview can learn a temporary entry pose. After ENABLE
# the operator-confirmed preview remains the tighter reference.
FOLD_CAP_DEG = 12.0
DAILY_ENTRY_DEG = 8.0
MAX_FOLLOW_RAD_S = 1.6
BASE_FOLLOW_RAD_S = 1.0
GAP_TRAVEL_DEG = 10.0
PAIR_TOLERANCE_DEG = 3.0


def follower_reference(cfg):
    ref = vector(cfg.get("follower_reference_deg", [0] * 6), 6)
    if max(map(abs, ref)) > FOLD_CAP_DEG:
        raise ValueError("YAM reference outside the folded commissioning range. Repeat pairing.")
    return ref


# Only startup and gripper calibration use this window. Trial evidence,
# physical joint limits and measured return checks remain separate.
YAM_START_DEG = 8.0


def folded_ok(actual_rad, reference_rad, *, tolerance_deg=PAIR_TOLERANCE_DEG):
    return all(abs(a) <= math.radians(FOLD_CAP_DEG)
               and abs(a - b) <= math.radians(tolerance_deg) + 1e-12
               for a, b in zip(vector(actual_rad, 6), vector(reference_rad, 6)))


def check_yam_start(actual_rad, reference_rad):
    actual, reference = vector(actual_rad, 6), vector(reference_rad, 6)
    if folded_ok(actual, reference, tolerance_deg=YAM_START_DEG):
        return
    reasons = []
    for j, (a, r) in enumerate(zip(actual, reference), 1):
        if abs(a) > math.radians(FOLD_CAP_DEG):
            cause = f"absolute / 绝对角 > {FOLD_CAP_DEG:g}°"
        elif abs(a-r) > math.radians(YAM_START_DEG)+1e-12:
            cause = f"offset / 偏差 > {YAM_START_DEG:g}°"
        else:
            continue
        reasons.append(f"J{j} {math.degrees(a):+.2f}° (Δ{math.degrees(a-r):+.2f}°, {cause})")
    raise ValueError("YAM folded pose / 回折姿态 " + ", ".join(reasons))


def build_mapping(config, limits, trial):
    # The folded envelope only validates the startup posture. Once engaged,
    # both workflows use the same XML travel and production motion profile.
    follower = list(map(math.radians, follower_reference(config)))
    closed, comfort, opened = vector(config["grip_deg"], 3)
    if not 10 <= abs(opened - closed) <= 150 or not 0.1 < (comfort - closed) / (opened - closed) < 0.95:
        raise ValueError("Handle calibration is incomplete. Repeat pairing.")
    ref = vector(config["reference_deg"], 6)
    if max(map(abs, ref)) > 360:
        raise ValueError("Check physical leader alignment")
    data = dict(
        joint_permutation=config["order"],
        joint_direction=config["signs"],
        scale=[1] * 6,
        leader_reference_rad=list(map(math.radians, ref)),
        follower_reference_rad=follower,
        software_limits_rad=limits,
        velocity_limits_rad_s=[MAX_FOLLOW_RAD_S] * 6,
        gripper_closed_raw_rad=math.radians(closed),
        gripper_open_raw_rad=math.radians(opened),
        gripper_closed_deadband_raw_rad=math.radians(closed + 0.04 * (opened - closed)),
        gripper_comfort_raw_rad=math.radians(comfort),
        gripper_comfort_target=0.70,
        gripper_velocity_limit_per_s=None,
    )
    if trial:
        # First-use evidence is collected with the same motion profile. Production requires separate approval.
        instance = JointMapping.__new__(JointMapping)
        instance._load(data)
        return instance
    return JointMapping(dict(data, verified_on_hardware=config.get("accepted", False)))


def pose_rows(reference, angles, tolerance=PAIR_TOLERANCE_DEG):
    actual = vector(angles)
    return [
        dict(actual=a, target=b, delta=a - b, outside=abs(a - b) > tolerance)
        for a, b in zip(actual, vector(reference, 6))
    ]


def aligned(cfg, sample, tolerance=PAIR_TOLERANCE_DEG):
    actual = vector(sample["angles_deg"])
    for i, row in enumerate(pose_rows(cfg["reference_deg"], actual, tolerance)):
        if row["outside"]:
            raise ValueError(f"Return leader ID {i} to its paired pose (delta {row['delta']:.1f} degrees)")
    if abs(actual[6] - cfg["grip_deg"][0]) > 2:
        raise ValueError("Fully close the leader handle")
    if sample["button_raw"] is not None and abs(sample["button_raw"] - 180) <= 5:
        raise ValueError("Release the leader button before starting")


class ChangedDuringGap(RuntimeError):
    """Hold the current target and wait for an attended stop."""


class FollowerTarget:
    """Single pair state machine. Use no cached input as a new measurement."""

    def __init__(self, mapping, seed, *, button_mode=None):
        self.button_mode = button_mode
        self.mapping = mapping
        self.q = mapping.hold_position(seed)
        check_yam_start(seed[:6], mapping.follower_reference)
        if not -0.03 <= seed[6] <= 1.03:
            raise ValueError("Follower gripper outside the detected endpoints")
        self.last = None
        self.gap = None
        self.t = time.monotonic()
        self.frozen = None
        self.closing = True
        self.limited = []
        self.rate = BASE_FOLLOW_RAD_S
        self.settling = False

    def engage(self, sample, measured, *, tolerance=PAIR_TOLERANCE_DEG):
        """Anchor exactly once after paired checks. Leave saved evidence and grip untouched."""
        if self.last is not None or getattr(self, "_engaged", False) or self.gap is not None:
            raise RuntimeError("An active or interrupted session cannot be re-anchored")
        leader = vector(sample["position"])[:6]
        measured = vector(measured)
        if not 0 <= time.time_ns() - sample["timestamp_ns"] < 100_000_000:
            raise ValueError("Leader feedback expired")
        if any(abs(a - b) > math.radians(tolerance)
               for a, b in zip(leader, self.mapping.leader_reference)):
            raise ValueError("Return the leader to its paired pose")
        check_yam_start(measured[:6], self.mapping.follower_reference)
        held = self.mapping.hold_position(measured)
        if any(abs(a - b) > math.radians(1) for a, b in zip(measured[:6], held[:6])):
            raise ValueError("Measured home outside the command envelope")
        if not -0.03 <= measured[6] <= 1.03:
            raise ValueError("Follower gripper outside the detected endpoints")
        self.mapping = copy.copy(self.mapping)
        self.mapping.leader_reference = leader
        self.mapping.follower_reference = held[:6]
        self.q = held
        self._engaged = True

    def missing(self, error, now):
        if not self.last:
            raise error
        if not self.gap:
            self.gap = ShortInputGap(error, self.last, min(self.t, now))
        else:
            self.gap.interrupted(error, self.last)

    def step(self, sample, locked, now, *, feedback=None):
        if self.last and now - self.t >= ShortInputGap.WINDOW_S:
            raise ChangedDuringGap("Leader input stream stalled. Park with support, stop and inspect.")
        raw = vector(sample["position"])
        if not 0 <= time.time_ns() - sample["timestamp_ns"] < 100_000_000:
            raise ValueError("Leader feedback expired")
        recovering = self.gap is not None
        # Rate increases require current, well-tracked YAM feedback. Missing,
        # stale, or delayed feedback must never qualify for faster catch-up.
        tracking = jaw_error = math.inf
        if feedback is not None:
            actual = vector(feedback["position"])
            if 0 <= time.monotonic_ns() - feedback["monotonic_ns"] < 30_000_000:
                jaw_error = abs(actual[6] - self.q[6])
                tracking = math.degrees(max(abs(a-b) for a,b in zip(actual[:6], self.q[:6])))
        if self.gap:
            if not self.gap.can_retry(now):
                raise ChangedDuringGap("Leader link interrupted. Support the follower and stop.")
            old_button = self.last.get("button_raw")
            new_button = sample.get("button_raw")
            if (old_button is None) != (new_button is None):
                raise ChangedDuringGap("Button identity changed during input loss.")
            changed = old_button is not None and abs(old_button - new_button) > 10
            isolated = self.button_mode == "latching" and self.gap.button_only and old_button is not None
            if isolated:
                # A latching board reports the selected state on every read.
                # Require three independent full sets at the same level. A
                # bounce or another miss restarts the count, never the timer.
                candidate = level(new_button)
                if (self.gap.candidate != candidate or self.gap.complete_samples == 0
                        or now - self.gap.last_observation >= 0.060):
                    self.gap.complete_samples = 0
                    self.gap.candidate = candidate
                    self.gap.stable_since = now
                if any(abs(a-b) > math.radians(2) for a,b in zip(raw, self.last["position"])):
                    self.gap.button_only = False
                    isolated = False
            if changed and not isolated:
                raise ChangedDuringGap("Button changed while the leader link was interrupted.")
            prev_count = self.gap.complete_samples
            ready = self.gap.observe(sample, now)
            if self.gap.complete_samples > prev_count:
                self.gap.last_observation = now
            elif isolated:
                self.gap.complete_samples = 0
            if not ready or (changed and now - self.gap.stable_since < ShortInputGap.SWITCH_STABLE_S):
                return None
            if changed and (not math.isfinite(tracking) or tracking > 3.0 or jaw_error > 0.10):
                raise ChangedDuringGap("Check follower tracking before accepting a changed switch.")
            travel = math.degrees(max(abs(a-b) for a,b in zip(raw[:6], self.last["position"][:6])))
            if travel > GAP_TRAVEL_DEG:
                raise ChangedDuringGap("Leader moved too far during input loss. Realign to resume.")
            if travel > 5.0:
                desired = self.mapping.map_position(raw)
                distance = max(abs(a-b) for a,b in zip(desired[:6], self.q[:6]))
                if (tracking > 3.0 or distance > math.radians(GAP_TRAVEL_DEG)
                        or jaw_error > 0.10):
                    raise ChangedDuringGap("Check follower tracking and realign to resume.")
            if (
                abs(
                    self.mapping.map_position(raw)[6]
                    - self.mapping.map_position(self.last["position"])[6]
                )
                > 0.10
            ):
                raise ChangedDuringGap("Handle moved during input loss. Support arms and stop.")
            self.gap = None
        details = self.mapping.map_details(raw)
        target = details["position"]
        self.limited = details["limited_axes"]
        if self.last and max(
            abs(a - b) for a, b in zip(raw[:6], self.last["position"][:6])
        ) > math.radians(35):
            raise RuntimeError("Leader data jump. Inspect the bus and pairing.")
        # Apply lock/release packets only after input validity and gap recovery.
        if callable(locked):
            locked = locked(sample)
        if recovering or locked or self.frozen is not None:
            self.settling = True
        if locked:
            if self.frozen is None:
                self.frozen = self.q[:6]
            target[:6] = self.frozen
        else:
            self.frozen = None
        dt = max(0.001, min(0.02, now - self.t))
        if self.closing:
            # Only the initial transition from the calibration endpoint is ramped.
            requested = target[6]
            target[6] = max(self.q[6] - dt, min(self.q[6] + dt, target[6]))
            self.closing = abs(target[6] - requested) > 0.001
        # Never repay missed time in one large step. On unlock or gap recovery,
        # use the original rate until the command is close to the live target.
        if recovering:
            dt = min(dt, 0.01)
        lag = max(abs(a-b) for a,b in zip(target[:6], self.q[:6]))
        if not (recovering or locked) and lag < math.radians(2):
            self.settling = False
        gain = 0.0 if self.settling or self.closing else min(1.0, max(0.0, (3.0-tracking)/2.0))
        ceiling = BASE_FOLLOW_RAD_S + gain * (MAX_FOLLOW_RAD_S - BASE_FOLLOW_RAD_S)
        self.rate = min(ceiling, self.rate + 6.0 * dt)
        self.q = self.mapping.limit_step(target, self.q, dt, arm_rate=self.rate)
        self.lag_deg = [round(math.degrees(a-b), 2) for a,b in zip(target[:6], self.q[:6])]
        self.jaw_request = details["requested_position"][6]
        self.t, self.last = now, sample
        return self.q[:]


class ResumeCheck:
    """Read-only checks while the original follower controller holds its last target."""

    def __init__(self, control):
        if control.last is None:
            raise ValueError("No engaged position to resume")
        self.control = control
        self.id = control.last["source_id"]
        self.stamp = control.last["timestamp_ns"]
        self.yam_seq = None
        self.count = 0
        self.accepted = None

    def observe(self, sample, actual, yam_seq, locked):
        c = self.control
        raw, actual = vector(sample["position"]), vector(actual)
        sid, stamp = sample["source_id"], sample["timestamp_ns"]
        if not (
            type(sid) is int
            and sid > self.id
            and type(stamp) is int
            and stamp > self.stamp
            and 0 <= time.time_ns() - stamp < 100_000_000
        ):
            raise ValueError("Need fresh consecutive leader readings")
        if self.yam_seq is not None and (
            yam_seq <= self.yam_seq or stamp - self.stamp >= 100_000_000
        ):
            raise ValueError("Need consecutive independent paired readings")
        self.id, self.stamp, self.yam_seq = sid, stamp, yam_seq
        old, new = c.last.get("button_raw"), sample.get("button_raw")
        if (
            (old is None) != (new is None)
            or old is not None
            and abs(old - new) > 10
            or locked != (c.frozen is not None)
        ):
            raise ValueError("Restore the original lock/button state")
        target = c.mapping.map_position(raw)
        if max(abs(a - b) for a, b in zip(raw[:6], c.last["position"][:6])) > math.radians(GAP_TRAVEL_DEG):
            raise ValueError("Realign the leader to its pre-pause pose")
        for pose in (actual, target):
            if max(abs(a - b) for a, b in zip(pose[:6], c.q[:6])) > math.radians(3):
                raise ValueError("Realign the leader and follower to the held position")
            if abs(pose[6] - c.q[6]) > 0.10:
                raise ValueError("Match the handle and actual jaw opening to the held target")
        self.count += 1
        return self.count >= ShortInputGap.REQUIRED_SAMPLES

    def commit(self, sample, actual, seq, locked):
        if self.count < ShortInputGap.REQUIRED_SAMPLES:
            raise RuntimeError("Both controllers must be ready before resume")
        self.observe(sample, actual, seq, locked)
        self.accepted = sample

    def release(self, now):
        if self.accepted is None:
            raise RuntimeError("Final paired sample not committed")
        if not 0 <= time.time_ns() - self.accepted["timestamp_ns"] < 100_000_000:
            raise ValueError("Committed feedback expired before global release")
        # No controller state changes before the supervisor releases all sides.
        self.control.last = self.accepted
        self.control.gap = None
        self.control.settling = True
        self.control.rate = BASE_FOLLOW_RAD_S
        self.control.t = now
