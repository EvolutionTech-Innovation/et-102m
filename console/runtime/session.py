"""Supervised, local ET-102M session. No remote commands or automatic restarts."""

import contextlib
import json
import math
import multiprocessing as mp
import os
import signal
import sys
import time
from types import SimpleNamespace

from equipment import (
    CONFIG,
    LIMITS,
    ROOT,
    STATE,
    STOP,
    ArmSettling,
    check_stable_window,
    UnsteadyCapture,
    YAMFeedbackUnavailable,
    aligned,
    disabled_yam_snapshot,
    digest,
    identity,
    lock,
    mapping,
    ready_can,
    report,
    save,
    stable,
)
from leader import BadLeaderReply, Gap, Leader, level, status
from mapping import DAILY_ENTRY_DEG, FOLD_CAP_DEG, PAIR_TOLERANCE_DEG, YAM_START_DEG, follower_reference
from mapping import ChangedDuringGap, FollowerTarget, ResumeCheck, pose_rows, vector
from motion import ActionToken, ParkTrajectory
from commissioning import TrialEvidence, confirmed

sys.path.insert(0, str(ROOT / "vendor"))


def log(*args, **kwargs):
    # A closed terminal must never skip the second side during shutdown.
    with contextlib.suppress(OSError, ValueError):
        print(*args, **kwargs)


class Flag:
    """Single-direction, shared byte. Killing a worker cannot strand a flag mutex."""

    def __init__(self, ctx):
        self.value = ctx.RawValue("B", 0)

    def set(self):
        self.value.value = 1

    def clear(self):
        self.value.value = 0

    def is_set(self):
        return self.value.value == 1

    def wait(self, seconds):
        deadline = time.monotonic() + seconds
        while not self.is_set() and time.monotonic() < deadline:
            time.sleep(min(0.005, seconds))
        return self.is_set()


def disable(cfg, channel):
    from i2rt.motor_drivers.dm_driver import DMSingleMotorCanInterface

    from equipment import inventory

    serials = inventory()[1]
    if (
        serials.get(channel) != cfg["can_serial"]
        or list(serials.values()).count(cfg["can_serial"]) != 1
    ):
        raise RuntimeError("USB-CAN identity changed. Use hardware stop NOW.")
    link = DMSingleMotorCanInterface(channel=channel)
    failed = []
    try:
        for sid in range(1, 8):
            try:
                link.motor_off(sid)
            except Exception:
                failed.append(sid)
    finally:
        link.close()
    if failed:
        raise RuntimeError(f"No disable reply {channel} IDs {failed}. Use hardware stop NOW.")
    log(channel, "disable requests returned for all seven motors. Verify physically.", flush=True)


def read_yam(robot, st):
    if not robot._server_thread.is_alive():
        raise RuntimeError("Follower control thread stopped")
    data = robot.get_telemetry()
    previous = st.get("yam", {})
    seq = data["sequence"]
    stamp = data["monotonic_ns"]
    if not 0 <= time.monotonic_ns() - stamp < 100_000_000:
        raise RuntimeError("CAN feedback expired")
    if previous:
        if seq < previous["sequence"] or stamp < previous["monotonic_ns"]:
            raise RuntimeError("Follower sequence rolled back")
        if (seq == previous["sequence"]) != (stamp == previous["monotonic_ns"]):
            raise RuntimeError("Follower sequence and time disagree")
    st["yam"] = dict(
        monotonic_ns=stamp,
        position=vector(data["position"]),
        sequence=data["sequence"],
        temperature_c=[max(a, b) for a, b in zip(vector(data["temp_mos"]), vector(data["temp_rotor"]))],
    )
    if max(st["yam"]["temperature_c"]) >= 55:
        raise RuntimeError("YAM thermal guard. Stop and allow to cool.")
    return st["yam"]["position"]


class ReturnInterrupt(RuntimeError):
    """Recoverable operator interlock. Never re-start a trajectory automatically."""


class LeaderReadFault(Gap):
    """Reject this observation and require fresh, operator-confirmed recovery."""


def read_live(leader, st):
    # Only wrap the established input link. Never reinterpret CAN, identity,
    # tracking, thermal, actuator or start-up errors as leader packet loss.
    try:
        return leader.read()
    except Gap:
        raise
    except (BadLeaderReply, OSError) as exc:
        if st is not None:
            st["leader_bad_reads"] = st.get("leader_bad_reads", 0) + 1
            st["last_bad_read"] = str(exc)[:160]
            if isinstance(exc, BadLeaderReply) and exc.duplicate is not None:
                st["last_duplicate_id"] = exc.duplicate
            st.update(angles_deg=[], received=[], button="unknown")
        if isinstance(exc, OSError):
            time.sleep(0.01)  # An unplugged serial descriptor may fail immediately.
        raise LeaderReadFault([]) from exc


def read_return_input(leader, last, st=None):
    if leader.goal is not None or leader.decoder.locked:
        raise RuntimeError("Unlock the leader before returning")
    sample = read_live(leader, st)  # Monitor the switch without actuating any leader joint.
    before, after = last["button_raw"], sample["button_raw"]
    if (before is None) != (after is None):
        raise RuntimeError("Leader button identity changed during return")
    if after is not None and level(after) == 180:
        raise ReturnInterrupt("Leader button changed during return")
    return sample


def return_epoch(motion):
    return tuple(v.value for v in motion.interrupts.values())


def return_blocked(motion):
    return return_epoch(motion) != tuple(v.value for v in motion.ack.values())


class ReturnGuard:
    """Each worker owns one interrupt generation. Only a new PARK may acknowledge it."""

    def __init__(self, motion, side):
        self.motion = motion
        self.counter = motion.interrupts[side]
        self.epoch = return_epoch(motion)
        self.count = 0
        self.bad = False
        self.last = None

    def check(self, leader, last, st, actual):
        reason = None
        try:
            s = read_return_input(leader, last, st)
        except ReturnInterrupt:
            reason = "button"
            st["button"] = "locked"
        except Gap:
            reason = "feedback"
            st["button"] = "missing"
        else:
            st["button"] = "off" if s["button_raw"] is None else "unlocked"
        if reason:
            if not self.bad:
                self.counter.value += 1
            self.bad = True
            st["return_reason"] = reason
        else:
            self.bad = False
        epoch = return_epoch(self.motion)
        if epoch != self.epoch:
            self.count, self.last = 0, None
            self.epoch = epoch
        if not return_blocked(self.motion) and not reason:
            return True
        ParkTrajectory.check_tracking(actual, st["command"])
        if reason:
            self.count, self.last = 0, None
        else:
            current = (s["source_id"], s["timestamp_ns"], st["yam"]["sequence"])
            if not 0 <= time.time_ns() - current[1] < 100_000_000:
                raise RuntimeError("Expired return input")
            if self.last is not None and (not all(a > b for a,b in zip(current, self.last))
                                          or current[1] - self.last[1] >= 100_000_000):
                self.count = 0
            self.count += 1
            self.last = current
        st.update(state="return_wait", at_entry=False, return_epoch=epoch,
                  return_ready=self.count >= 3)
        return False


class TrialReturnCheck:
    """Stationary, read-only checkpoint after input loss. Never resume following."""

    def __init__(self, motion):
        self.motion = motion
        self.last = None
        self.count = 0
        self.start = 0
        self.offer = None
        self.generation = 0

    def invalidate(self):
        self.generation += 1
        self.motion.trial_epoch.value = self.generation
        self.last = self.offer = None
        self.count = 0

    def observe(self, leader, previous, st, actual):
        st.update(state="paused", trial_action="", ready_before_return=False, parked=False)
        try:
            sample = read_live(leader, st)
        except Gap:
            st["trial_reason"] = "feedback"
            st["button"] = "missing" if 7 in st.get("missing", []) else "unknown"
            self.invalidate()
            return
        actual = actual()
        raw = sample["button_raw"]
        if (raw is None) != (previous["button_raw"] is None):
            raise RuntimeError("Leader button identity changed during trial pause")
        held = leader.goal is not None or leader.decoder.locked
        high = raw is not None and level(raw) == 180
        st["button"] = "off" if raw is None else "locked" if held else "unknown" if high else "unlocked"
        st["trial_reason"] = "steady"
        if high:
            self.invalidate()
            st["trial_reason"] = "button"
            return
        if held and raw is None:
            raise RuntimeError("Invalid lock state")
        try:
            ParkTrajectory.check_tracking(actual, st["command"])
        except RuntimeError:
            self.invalidate()
            st["trial_reason"] = "tracking"
            return
        current = (sample["source_id"], sample["timestamp_ns"], st["yam"]["sequence"])
        if not (0 <= time.time_ns() - current[1] < 100_000_000 and
                0 <= time.monotonic_ns() - st["yam"]["monotonic_ns"] < 100_000_000):
            self.invalidate()
            st["trial_reason"] = "feedback"
            return
        if self.last and (not all(a>b for a,b in zip(current,self.last))
                          or current[1]-self.last[1] >= 100_000_000):
            self.invalidate()
        angles = vector(sample["angles_deg"])
        if self.last and any(abs(x-y)>2 for x,y in zip(angles, self.anchor)):
            self.invalidate()
        if self.last is None:
            self.start = current[1]
            self.anchor = angles
        self.last = current
        self.count += 1
        if self.count >= 3 and current[1]-self.start >= 200_000_000:
            action = "unlock" if held else "park"
            if self.offer != action:
                self.generation += 1
                self.motion.trial_epoch.value = self.generation
                self.offer = action
            st.update(trial_reason="ready", trial_action=action, trial_epoch=self.generation)

    def requested(self):
        if not self.offer:
            return False
        value = self.generation if self.offer == "park" else -self.generation
        return self.motion.trial_request.value == value

    def confirm(self, leader, previous, st, actual, verify, stopping):
        if not self.requested() or stopping():
            return False
        verify()
        # A second independent observation after confirmation. No stale offer
        # can turn a release into a return or carry across another interruption.
        self.observe(leader, previous, st, actual)
        if not self.requested() or stopping():
            self.invalidate()
            st["trial_action"] = ""
            return False
        action = self.offer
        st["trial_action"] = ""
        if action == "unlock":
            self.invalidate()
            leader.release()
            leader.decoder.locked = False
            st.update(button="unlocked", trial_reason="steady")
            return False
        return True


def resume_veto(motion):
    return motion and motion.resume.value and motion.veto.value == motion.resume.value


def observe_grip(st, previous, angle, command, feedback, now):
    """Retain the largest consecutive closing command, paired with pre-command feedback."""
    if previous is not None:
        prev_angle, prev_q, prev_actual, prev_time = previous
        drop = prev_q - command
        if drop > st.get("jaw_peak", {}).get("drop", 0):
            st["jaw_peak"] = dict(drop=drop, angle_deg=[prev_angle, angle],
                                  command=[prev_q, command], feedback_before=[prev_actual, feedback],
                                  interval_ms=round((now - prev_time)*1000, 2), sample=st.get("samples"))
    return angle, command, feedback, now


class StartupWatch:
    """Observe only existing startup reads. Never change a sample or a control decision."""

    def __init__(self, leader, side, reference):
        self.leader = leader
        self.side = side
        self.lo, self.hi = list(reference), list(reference)
        self.peak, self.joint = 0.0, 0
        self.reported = 0.0
        self.pending = False

    @property
    def stats(self):
        return self.leader.stats

    def _emit(self, phase):
        event = dict(side=self.side, joint=self.joint, degrees=round(self.peak, 3), phase=phase)
        log("ET_LEADER_SHIFT " + json.dumps(event, separators=(",", ":")), flush=True)
        self.reported = self.peak

    def read(self):
        row = self.leader.read()
        # Include the pose displayed before ENABLE and all six joints, not the handle.
        changed = False
        for i, angle in enumerate(row["angles_deg"][:6]):
            self.lo[i] = min(self.lo[i], angle)
            self.hi[i] = max(self.hi[i], angle)
            span = self.hi[i] - self.lo[i]
            if span > self.peak:
                self.peak, self.joint = span, i + 1
                changed = True
        if self.peak > 1.0 and changed and (not self.reported or self.peak >= self.reported + 0.5):
            self.pending = True
            self._emit("moving")
        return row

    def steady(self):
        if self.pending:
            self._emit("steady")
            self.pending = False


def startup_capture(leader, stopping, *, first=False, monitor=None):
    """Let brief leader motion settle within the original startup retry window."""
    end = time.monotonic() + 0.5
    gap = movement = window = None
    while True:
        if stopping():
            raise RuntimeError("Cancelled during alignment")
        if monitor:
            monitor()
        if (gap or movement) and time.monotonic() >= end:
            raise gap or movement
        try:
            if window is not None:
                fresh = leader.read()
                if (fresh["source_id"] <= window[-1]["source_id"] or
                        fresh["timestamp_ns"] <= window[-1]["timestamp_ns"]):
                    raise ValueError("Startup readings are not advancing")
                sample = check_stable_window(window[1:] + [fresh])
            else:
                sample = leader.read() if first and not gap else stable(leader)
        except ArmSettling as exc:
            movement = exc
            window = exc.rows
            continue
        except Gap as exc:
            gap = exc
            # Never combine a partial pre-gap window with post-gap readings.
            window = None
            continue
        if stopping():
            raise RuntimeError("Cancelled during alignment")
        if (gap or movement) and time.monotonic() >= end:
            raise gap or movement
        if gap:
            leader.stats["startup_recoveries"] = leader.stats.get("startup_recoveries",0) + 1
        if movement:
            leader.stats["startup_settled"] = leader.stats.get("startup_settled",0) + 1
        return sample


def daily_entry(cfg, matrix, preview):
    """Bind only temporary joint origins after the original profile passed verification."""
    leader = vector(preview["reference_deg"], 6)
    follower = follower_reference(preview)
    for measured, saved in ((leader, vector(cfg["reference_deg"], 6)),
                            (follower, follower_reference(cfg))):
        if any(abs(a-b) > DAILY_ENTRY_DEG for a,b in zip(measured, saved)):
            raise ValueError("Entry changed beyond the daily preview window")
    origin = list(map(math.radians, follower))
    if not all(lo <= a <= hi for a,(lo,hi) in zip(origin, matrix.limits)):
        raise ValueError("Entry outside YAM joint range")
    matrix.leader_reference = list(map(math.radians, leader))
    matrix.follower_reference = origin
    return dict(cfg, reference_deg=leader, follower_reference_deg=follower)


def worker(side, cfg, channel, trial, stop, run, pause, ready, powered, pipe, parent, *, preview=None):
    signal.signal(signal.SIGINT, signal.SIG_IGN)
    st = status(cfg["button"])
    leader = robot = None
    code = 0

    def stopping():
        return stop.is_set() or os.getppid() != parent or STOP.exists()

    original = cfg

    def check_start(sample):
        aligned(cfg, sample, DAILY_ENTRY_DEG)
        if preview is not None:
            # A new measurement cannot stack a second tolerance on top of the first.
            aligned(original, sample, DAILY_ENTRY_DEG)

        watch.steady()

    def guard():
        if stopping() or STOP.exists():
            raise RuntimeError("Cancelled during YAM startup")
        if not powered.is_set():
            if identity(cfg)[1] != channel:
                raise RuntimeError("CAN identity changed before enable")
            check_start(startup_capture(watch, stopping))
            if stopping() or STOP.exists():
                raise RuntimeError("Start cancelled")
            powered.set()

    try:
        import numpy as np
        from i2rt.motor_drivers import dm_driver
        from i2rt.robots.get_robot import get_yam_robot

        dm_driver.startup_guard = guard
        matrix = mapping(cfg, trial)
        if preview is not None:
            if trial:
                raise ValueError("Daily preview not valid for a trial")
            cfg = daily_entry(cfg, matrix, preview)
        paired = identity(cfg)
        if paired[1] != channel:
            raise RuntimeError("CAN identity changed")
        ready_can(channel)
        leader = Leader(cfg["port"], cfg["button"])
        watch = StartupWatch(leader, side, cfg["reference_deg"])
        st = leader.stats
        check_start(startup_capture(watch, stopping))
        st.update(state="calibrating", tested=[], lock_cycles=0, parked=False)
        pipe.send(st)
        robot = get_yam_robot(channel=channel, zero_gravity_mode=False, enable_auto_recovery=False,
                              folded_reference_rad=matrix.follower_reference)
        seed = read_yam(robot, st)
        control = FollowerTarget(matrix, seed, button_mode=leader.mode)
        check_start(startup_capture(watch, stopping, monitor=lambda: read_yam(robot, st)))
        ready.set()
        while not stopping() and not run.wait(0.02):
            read_yam(robot, st)
        entry = read_yam(robot, st)
        motion = getattr(pause, "motion", None)
        path = None
        park_guard = None
        trial_check = None
        checker = None
        request_seen = released = 0

        def verify_identity():
            if identity(cfg) != paired or not os.path.samestat(
                os.stat(cfg["port"]), os.fstat(leader.serial.fileno())
            ):
                raise RuntimeError("Original paired devices changed; stop and pair again")

        due = 0.0
        last_grip = None
        prev_jaw = None
        evidence = TrialEvidence(matrix) if trial else None
        while not stopping():
            actual = read_yam(robot, st)
            if pause.is_set() or control.gap is not None or (motion and motion.park.is_set()):
                prev_jaw = None
            if motion and motion.park.is_set():
                if pause.is_set() or control.gap is not None or control.last is None:
                    raise RuntimeError(
                        "Input fault while returning; stopping without further motion"
                    )
                if park_guard is None:
                    if trial:
                        st["ready_before_return"] = trial_check is None and confirmed(st, cfg["button"])
                    park_guard = ReturnGuard(motion, side)
                if not park_guard.check(leader, control.last, st, actual):
                    path = None
                    st["ready_before_return"] = False
                    read_yam(robot, st)
                else:
                    if path is None:
                        verify_identity()
                    actual = read_yam(robot, st)
                    now = time.monotonic()
                    if path is None:
                        path = ParkTrajectory(matrix, entry, actual, st["command"], now)
                    q, arrived = path.tick(actual, st["yam"]["sequence"], now)
                    st["return_skipped"] = path.skipped
                    if q is None:
                        st.update(state="parking", at_entry=False, return_ready=False)
                    elif not stopping() and not pause.is_set() and not return_blocked(motion):
                        robot.command_joint_pos(np.asarray(q, dtype=float))
                        st.update(state="parking", command=q, at_entry=arrived,
                                  return_epoch=park_guard.epoch, return_ready=False)
            elif trial and motion and pause.is_set() and control.last and "command" in st:
                if trial_check is None:
                    trial_check = TrialReturnCheck(motion)
                    st["pause_cause"] = st.get("error", "")
                trial_check.observe(leader, control.last, st, lambda: read_yam(robot, st))
                if trial_check.confirm(leader, control.last, st, lambda: read_yam(robot, st),
                                       verify_identity, stopping):
                    # Single worker only. Go directly to the existing monitored
                    # return path, never through a following tick or an approval.
                    control.gap = None
                    st.update(state="parking", ready_before_return=False)
                    pause.clear()
                    motion.park.set()
            elif motion and not trial and (
                pause.is_set()
                or checker is not None
                or motion.resume.value
                and motion.resume.value != released
            ):
                request = motion.resume.value
                st.update(state="paused", resume_aligned=False, resume_ready=0)
                if request != request_seen:
                    request_seen = request
                    checker = None
                    if request:
                        verify_identity()
                if resume_veto(motion):
                    pause.set()
                    time.sleep(0.01)
                else:
                    try:
                        sample = read_live(leader, st)
                    except Gap as exc:
                        reason = str(exc)
                    else:
                        # Device identity, CAN and thermal errors terminate the session.
                        actual = read_yam(robot, st)
                        seq = st["yam"]["sequence"]
                        reason = None
                        try:
                            if checker is None:
                                checker = ResumeCheck(control)
                            if request and motion.commit.value == request:
                                if checker.accepted is None:
                                    verify_identity()
                                checker.commit(sample, actual, seq, leader.decoder.locked)
                                st["resume_committed"] = request
                                if (
                                    motion.release.value == request
                                    and not pause.is_set()
                                    and not resume_veto(motion)
                                    and motion.resume.value == request
                                ):
                                    checker.release(time.monotonic())
                                    checker = None
                                    released = request
                                    st.update(state="resumed", resume_done=request, error="")
                                    last_grip = None
                            elif checker.observe(sample, actual, seq, leader.decoder.locked):
                                st.update(resume_aligned=True, resume_ready=request)
                        except ValueError as exc:
                            reason = str(exc)
                    if reason:
                        checker = None
                        st.update(error=reason)
                        if request and motion.resume.value == request:
                            motion.veto.value = request
                            st["resume_rejected"] = request
                            pause.set()
            elif pause.is_set():
                st["state"] = "paused"
                time.sleep(0.02)
            else:
                try:
                    sample = (read_live(leader, st) if control.last else
                              startup_capture(watch, stopping,
                                              monitor=lambda: read_yam(robot, st)))
                    if not control.last:
                        check_start(sample)
                        if "follower_reference_deg" in cfg:
                            entry = read_yam(robot, st)
                            control.engage(sample, entry, tolerance=DAILY_ENTRY_DEG)
                            if trial:
                                # Score motion about the actual live origin, never about
                                # a pose the operator left while the jaw was cycling.
                                evidence = TrialEvidence(control.mapping)
                    if control.gap and not control.gap.can_retry(time.monotonic()):
                        pause.set()
                        continue
                    if (
                        stopping()
                        or pause.is_set()
                        or resume_veto(motion)
                        or (motion and motion.park.is_set())
                    ):
                        continue
                    recovering = control.gap is not None
                    switch_recheck = recovering and control.gap.button_only and leader.mode == "latching"
                    if switch_recheck:
                        # The serial read may have taken an entire receive timeout.
                        actual = read_yam(robot, st)
                    q = control.step(sample, leader.apply_button, time.monotonic(), feedback=st["yam"])
                    if (
                        q is not None
                        and not stopping()
                        and not pause.is_set()
                        and not resume_veto(motion)
                        and not (motion and motion.park.is_set())
                    ):
                        # Revalidate after waiting for a serial response or a lock release.
                        actual = read_yam(robot, st)
                        if time.monotonic() - control.t >= 0.1:
                            raise ChangedDuringGap("Control decision expired before dispatch")
                        if (
                            stopping()
                            or pause.is_set()
                            or resume_veto(motion)
                            or (motion and motion.park.is_set())
                        ):
                            continue
                        robot.command_joint_pos(np.asarray(q, dtype=float))
                        if recovering:
                            st["recovered"] = st.get("recovered", 0) + 1
                            if switch_recheck:
                                st["switch_recovered"] = st.get("switch_recovered", 0) + 1
                        st.update(state="running", limited_axes=control.limited, command=q,
                                  lag_deg=control.lag_deg, jaw_request=control.jaw_request,
                                  rate_rad_s=round(control.rate, 3))
                        if control.closing or recovering:
                            prev_jaw = None
                        else:
                            prev_jaw = observe_grip(st, prev_jaw, sample["angles_deg"][6],
                                                    q[6], actual[6], control.t)
                        if evidence:
                            evidence.observe(
                                sample, q, actual, st["yam"]["sequence"], leader.decoder.locked
                            )
                            st.update(evidence.export())
                        if trial or control.closing or actual[6] < 0.1 or actual[6] > 0.9:
                            if abs(q[6] - actual[6]) > 0.35:
                                if last_grip is None:
                                    last_grip = time.monotonic()
                                if time.monotonic() - last_grip > 1.0:
                                    raise RuntimeError(
                                        "Gripper tracking error. Inspect travel and zero with support."
                                    )
                            else:
                                last_grip = None
                        else:
                            last_grip = None
                except LeaderReadFault:
                    # Never classify ambiguous frames as an ordinary auto-retry.
                    if not control.last or "command" not in st:
                        raise
                    st.update(state="paused", error=st["last_bad_read"])
                    pause.set()
                except ChangedDuringGap as exc:
                    st.update(state="paused", error=str(exc))
                    pause.set()
                except Gap as exc:
                    control.missing(exc, time.monotonic())
                    st["state"] = "gap"
                    if not control.gap.can_retry(time.monotonic()):
                        pause.set()
            if time.monotonic() >= due:
                pipe.send(st)
                due = time.monotonic() + (0.05 if st["state"] == "return_wait" else 0.15)
    except BaseException as exc:
        st.update(state="error", error=str(exc) or type(exc).__name__)
        log(side, st["error"], file=sys.stderr, flush=True)
        stop.set()
        code = 1
    finally:
        if leader:
            try:
                leader.release()
            except Exception as exc:
                log(side, "Leader release failed. Support and power off.", exc, flush=True)
                code = 1
            finally:
                with contextlib.suppress(Exception):
                    leader.close()
        with contextlib.suppress(Exception):
            pipe.send(st)
        if robot:
            try:
                robot.close()
            except Exception as exc:
                log(side, "YAM close error", exc, flush=True)
                code = 1
        if os.getppid() != parent and powered.is_set():
            if not robot:
                with contextlib.suppress(Exception):
                    dm_driver.active_chain.close()
            with contextlib.suppress(Exception):
                disable(cfg, channel)
        # A vendor constructor can raise after launching its internal threads.
        # End this isolated process before supervisor-side motor_off.
        os._exit(code)


def inspect_fold(cfg, channel, *, learn=False, daily=False):
    """Sample disabled motors only. Never learn on a daily start or on resume."""
    learning = learn and "follower_reference_deg" not in cfg
    tolerance = FOLD_CAP_DEG if learning else YAM_START_DEG if daily else PAIR_TOLERANCE_DEG
    target = follower_reference(cfg)
    history = []
    for _ in range(3):
        if STOP.exists():
            raise RuntimeError("Cancelled")
        angles, temps = disabled_yam_snapshot(channel)
        if len(temps) != 7 or any(type(t) is not int or not 0 <= t <= 255 for t in temps):
            raise RuntimeError("Invalid YAM thermal feedback")
        rows = pose_rows(target, angles, tolerance)
        for row, (lo, hi) in zip(rows, LIMITS):
            # Allow only sensor noise near the J2/J3 lower stops; never command past XML bounds.
            a = row["actual"]
            if (abs(a) > FOLD_CAP_DEG or not
                    lo - ParkTrajectory.POSITION_TOL <= math.radians(a) <= hi + ParkTrajectory.POSITION_TOL):
                row["outside"] = True
        if max(temps) >= 50:
            log(f"YAM temperature / 电机温度 ID {temps.index(max(temps)) + 1} {max(temps)}°C.", flush=True)
        if max(temps) >= 50 or any(row["outside"] for row in rows):
            return None, rows, max(temps)
        history.append([row["actual"] for row in rows])
        if len(history) < 3:
            time.sleep(0.06)
    reference = []
    for i, (values, (lo, hi)) in enumerate(zip(zip(*history), LIMITS)):
        if max(values) - min(values) > 0.3:
            raise UnsteadyCapture(f"Support YAM J{i + 1} and hold still.")
        reference.append(min(math.degrees(hi), max(math.degrees(lo), sorted(values)[1])))
    return reference if learning or daily else target, rows, max(temps)


def align_start(cfg, leader, channel, *, trial):
    """Verify both starting poses before offering attended enable."""
    deadline = time.monotonic() + 180
    last_error = None
    if trial:
        print("Fold and align both arms. Hold still, close the handle and release hold. "
              "ENABLE confirms the displayed leader pose for this trial. PASS saves it.", flush=True)
    else:
        print("Align both arms and close the handle. The stable entry is used for this session only.", flush=True)
    while time.monotonic() < deadline:
        if STOP.exists():
            raise RuntimeError("Cancelled")
        try:
            sample = stable(leader)
        except UnsteadyCapture as exc:
            last_error = exc
            print("ET_ALIGN_WAIT steady", flush=True)
        except Gap as exc:
            last_error = exc
            print("ET_ALIGN_WAIT feedback", flush=True)
        else:
            # Only finite complete feedback may supply a candidate.
            candidate = dict(cfg)
            if trial:
                candidate["reference_deg"] = vector(sample["angles_deg"])[:6]
            tolerance = PAIR_TOLERANCE_DEG if trial else DAILY_ENTRY_DEG
            try:
                # The attended trial measures a new leader frame. The old pairing
                # still owns the port, hand curve, switch, axis order and signs.
                aligned(candidate, sample, tolerance)
            except ValueError as exc:
                last_error = exc
                rows = pose_rows(candidate["reference_deg"], sample["angles_deg"], tolerance)
                grip = abs(sample["angles_deg"][6] - cfg["grip_deg"][0]) > 2
                print("ET_ALIGN " + json.dumps(dict(rows=rows, close=grip, side=cfg.get("side"))), flush=True)
            else:
                try:
                    ref, rows, peak = inspect_fold(cfg, channel, learn=trial, daily=True)
                except UnsteadyCapture as exc:
                    last_error = exc
                    print("ET_ALIGN_WAIT follower_steady", flush=True)
                except YAMFeedbackUnavailable as exc:
                    last_error = exc
                    print("ET_ALIGN_WAIT follower_feedback", flush=True)
                else:
                    if ref is not None:
                        if trial:
                            candidate["follower_reference_deg"] = ref
                            mapping(candidate, True)
                            log("Leader trial reference (degrees)", candidate["reference_deg"], flush=True)
                            log("YAM folded reference (degrees)", [round(x, 2) for x in ref], flush=True)
                        else:
                            candidate["reference_deg"] = vector(sample["angles_deg"])[:6]
                            candidate["follower_reference_deg"] = ref
                            # This copy is never used as an authorization or saved.
                            candidate.pop("verified", None)
                            log("ET_ENTRY", cfg.get("side"), " / ".join(
                                " ".join(f"{v:+.1f}" for v in pose)
                                for pose in (candidate["reference_deg"], ref)), flush=True)
                        return candidate
                    axes = ", ".join(f"J{i + 1} {r['actual']:+.2f}°"
                                     for i, r in enumerate(rows) if r["outside"])
                    last_error = f"YAM joint deviation: {axes or 'none'}. Peak temperature: {peak}°C."
                    print("ET_ALIGN " + json.dumps(dict(rows=rows, close=False, follower=True,
                                                        side=cfg.get("side"), learning=trial and "follower_reference_deg" not in cfg,
                                                        peak_temp=peak)), flush=True)
        time.sleep(0.35)
    raise RuntimeError(f"Start alignment timed out. {last_error}")


def require_fold(cfg, channel, *, session_origin=False):
    # Last disabled measurement before motor enable. Never learn from powered drift.
    ref, rows, peak = inspect_fold(cfg, channel, daily=session_origin)
    if peak >= 50:
        raise RuntimeError(f"YAM temperature / 电机温度 {peak}°C. Allow cooling before retry.")
    if ref is None:
        axes = ", ".join(f"J{i+1} {r['actual']:+.2f}° (Δ{r['delta']:+.2f}°)"
                         for i, r in enumerate(rows) if r["outside"])
        raise RuntimeError(f"YAM folded pose / 回折姿态 {axes}.")
    return ref


def start(mode, selected, config, *, expected_channels=None, recalibrate=False):
    if recalibrate and (mode != "trial" or len(selected) != 1):
        raise ValueError("Recalibration requires a single attended trial")
    trial = mode == "trial"
    channels = {}
    pending = {}
    ttys = set()
    STOP.unlink(missing_ok=True)
    with contextlib.ExitStack() as stack:
        for side, cfg in selected.items():
            if cfg.get("side") != side:
                raise RuntimeError("Side binding missing or changed. Repeat pair and trial.")
            tty, ch = identity(cfg)
            if expected_channels is not None and expected_channels.get(side) != ch:
                raise RuntimeError("Hardware changed since the adaptive plan. Review a new plan.")
            if tty in ttys or ch in channels.values():
                raise RuntimeError("Duplicate left/right hardware assignment")
            channels[side] = ch
            ttys.add(tty)
            mapping(cfg, trial)
            stack.enter_context(lock(STATE / f"yam-{cfg['can_serial']}.lock"))
            stack.enter_context(lock(STATE / f"yam-{ch}.lock"))
            ready_can(ch)
            with contextlib.closing(Leader(cfg["port"], cfg["button"])) as leader:
                preview = dict(cfg)
                if recalibrate:
                    preview.pop("follower_reference_deg", None)
                pending[side] = align_start(preview, leader, ch, trial=trial)
            log(side, cfg["port"], ch, cfg["can_serial"], cfg["button"])
        log("PHYSICAL START. Standard YAM, linear 4310 gripper only. Grippers WILL cycle.")
        log(
            "Confirm the displayed pairs. Park and support both arms, clear travel, keep E-stop in reach."
        )
        log("RC25 adaptive following up to 1.6 rad/s. Keep still until FOLLOWING. Start with small movements.")
        # Load the shutdown driver before enable so a missing dependency or
        # slow first import cannot block shutdown after physical motion.
        from i2rt.motor_drivers import dm_driver

        if not callable(dm_driver.DMSingleMotorCanInterface):
            raise RuntimeError("Missing YAM shutdown driver")
        if not sys.stdin.isatty() or input("Type ENABLE to confirm. ") != "ENABLE" or STOP.exists():
            raise RuntimeError("Cancelled")
        # ENABLE can be delayed. Reject movement or a device swap since preview.
        for side, cfg in selected.items():
            if identity(cfg)[1] != channels[side]:
                raise RuntimeError("CAN identity changed after preflight")
            with contextlib.closing(Leader(cfg["port"], cfg["button"])) as leader:
                watch = StartupWatch(leader, side, pending[side]["reference_deg"])
                current = startup_capture(watch, STOP.exists)
                aligned(pending[side], current, DAILY_ENTRY_DEG)
                if not trial:
                    aligned(cfg, current, DAILY_ENTRY_DEG)
                watch.steady()
            ref = require_fold(pending[side], channels[side], session_origin=True)
            if not recalibrate and "follower_reference_deg" in cfg:
                for j,(x,old) in enumerate(zip(ref, follower_reference(cfg)), 1):
                    if abs(x-old) > YAM_START_DEG:
                        raise RuntimeError(f"YAM folded pose / 回折姿态 J{j} {x:+.2f}° (Δ{x-old:+.2f}°)")
            # Only this session's private candidate is touched. The normal
            # witness and PASS checks still own any change to disk.
            pending[side]["follower_reference_deg"] = ref
            log("YAM pre-enable origin", side, [round(x, 2) for x in ref], flush=True)
        if trial:
            for side, cfg in selected.items():
                original = config[side]
                if original.get("verified") == digest(original):
                    save(STATE / f"accepted-{side}.json", original)
                original.pop("verified", None)
                cfg.pop("verified", None)
            save(CONFIG, config)
            # The candidate lives only in the running trial. Commit it with PASS.
            for preview in pending.values():
                preview.pop("verified", None)
            selected = pending
            supervise(mode, selected, channels, trial, config)
        else:
            supervise(mode, selected, channels, trial, config, previews=pending)


def supervise(mode, selected, channels, trial, config, *, previews=None):
    ctx = mp.get_context("spawn")
    stop, run, pause = [Flag(ctx) for _ in range(3)]
    procs = {}
    stats = {}
    old = {}
    failed = False
    cancelled = []
    last_seen = {}
    commands = None
    motion = None
    if os.environ.get("ET_SESSION_ID") and sys.stdin.isatty():
        commands = ActionToken(lambda message: log(message, flush=True))
        motion = SimpleNamespace(
            park=Flag(ctx),
            trial_epoch=ctx.RawValue("I", 0),
            trial_request=ctx.RawValue("i", 0),
            interrupts={s: ctx.RawValue("I", 0) for s in selected},
            ack={s: ctx.RawValue("I", 0) for s in selected},
            resume=ctx.RawValue("I", 0),
            commit=ctx.RawValue("I", 0),
            release=ctx.RawValue("I", 0),
            veto=ctx.RawValue("I", 0),
        )
        pause.motion = motion
    trial_offer = trial_sent = 0
    next_resume = 0
    resume_deadline = 0.0
    completed_park = False
    waiting_epoch = None
    recovery_latched = False

    def interrupt(*args):
        cancelled.append(True)
        stop.set()

    def drain():
        for side, (p, ready, powered, rx, tx) in procs.items():
            while rx.poll():
                try:
                    stats[side] = rx.recv()
                except (EOFError, OSError):
                    break
                last_seen[side] = time.monotonic()

    try:
        for sig in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
            old[sig] = signal.signal(sig, interrupt)
        from recovery import clear_latch, latch

        latch(selected)
        recovery_latched = True
        begin = time.monotonic()
        for side, cfg in selected.items():
            stats[side] = status(cfg["button"])
            rx, tx = ctx.Pipe(duplex=False)
            ready, powered = Flag(ctx), Flag(ctx)
            p = ctx.Process(
                target=worker,
                kwargs={"preview": previews[side]} if previews is not None else {},
                args=(
                    side,
                    cfg,
                    channels[side],
                    trial,
                    stop,
                    run,
                    pause,
                    ready,
                    powered,
                    tx,
                    os.getpid(),
                ),
            )
            p.start()
            tx.close()
            procs[side] = (p, ready, powered, rx, tx)
        due = 0.0
        paused = False
        announced = False
        while not cancelled and not STOP.exists() and not stop.is_set():
            drain()
            if any(not v[0].is_alive() for v in procs.values()):
                failed = True
                break
            if run.is_set() and any(
                time.monotonic() - last_seen.get(side, begin) > 1.0 for side in selected
            ):
                raise RuntimeError(
                    "Control worker heartbeat expired. Check power and support arms."
                )
            if not run.is_set():
                if all(v[1].is_set() for v in procs.values()):
                    last_seen.update({s: time.monotonic() for s in selected})
                    run.set()
                elif time.monotonic() - begin > 45:
                    raise RuntimeError("YAM startup timed out")
            if pause.is_set() and not paused:
                log(
                    "Input gap. BOTH targets frozen. Support arms, stop and inspect cables.",
                    flush=True,
                )
                paused = True
            if commands:
                if trial_sent and motion.trial_epoch.value != abs(trial_sent):
                    log("ET_TRIAL_RECHECK", flush=True)
                    trial_sent = 0
                tracking = run.is_set() and all(s["state"] == "running" for s in stats.values())
                offer = None
                if motion.park.is_set():
                    if trial_sent:
                        paused = False
                        trial_sent = 0
                        log("ET_PARKING", flush=True)
                    if pause.is_set():
                        raise RuntimeError("Return interrupted by an input fault")
                    epoch = return_epoch(motion)
                    if return_blocked(motion):
                        if epoch != waiting_epoch:
                            commands.offer(None)
                            waiting_epoch = epoch
                            log("ET_PARK_WAIT", flush=True)
                        if all(s["state"] == "return_wait" and s.get("return_ready")
                               and s.get("return_epoch") == epoch
                               and 0 <= time.monotonic_ns()-s["yam"]["monotonic_ns"] < 300_000_000
                               for s in stats.values()):
                            offer = "park"
                    elif all(s.get("at_entry") and s["state"] == "parking"
                             and s.get("return_epoch", epoch) == epoch for s in stats.values()):
                        completed_park = True
                        break
                elif motion.resume.value:
                    n = motion.resume.value
                    if (
                        any(s.get("resume_rejected") == n for s in stats.values())
                        or resume_veto(motion)
                        or (motion.release.value == n and pause.is_set())
                        or time.monotonic() > resume_deadline
                    ):
                        pause.set()
                        motion.resume.value = motion.commit.value = motion.release.value = 0
                        for s in stats.values():
                            s["resume_aligned"] = False
                        log("ET_RESUME_FAILED", flush=True)
                        log(
                            "Resume not completed. Remain supported, realign and confirm again.",
                            flush=True,
                        )
                    elif not motion.commit.value and all(
                        s.get("resume_ready") == n and s["state"] == "paused"
                        for s in stats.values()
                    ):
                        motion.commit.value = n
                    elif not motion.release.value and all(
                        s.get("resume_committed") == n for s in stats.values()
                    ):
                        # Every side has committed while ordinary motion was still inhibited.
                        motion.release.value = n
                        pause.clear()
                    elif not pause.is_set() and all(
                        s.get("resume_done") == n for s in stats.values()
                    ):
                        motion.resume.value = motion.commit.value = motion.release.value = 0
                        paused = False
                        log("ET_RESUMED", flush=True)
                elif pause.is_set():
                    if trial and len(stats) == 1:
                        row = next(iter(stats.values()))
                        epoch = motion.trial_epoch.value
                        if trial_offer != epoch:
                            commands.offer(None)
                            trial_offer = epoch
                        if (not trial_sent and epoch and row.get("trial_epoch") == epoch
                                and row["state"] == "paused" and row.get("trial_action") in ("park","unlock")
                                and 0 <= time.monotonic_ns()-row["yam"]["monotonic_ns"] < 300_000_000):
                            offer = row["trial_action"]
                    if not trial and announced and all(
                        s["state"] == "paused" and s.get("resume_aligned") for s in stats.values()
                    ):
                        offer = "resume"
                elif (
                    announced
                    and tracking
                    and all(s["button"] in ("off", "unlocked") for s in stats.values())
                ):
                    offer = "park"
                commands.offer(offer)
                action = commands.poll(sys.stdin.fileno())
                if (trial and action in ("unlock", "park") and pause.is_set()
                        and not motion.park.is_set() and not stop.is_set() and not STOP.exists()):
                    if offer == action and trial_offer and trial_offer == motion.trial_epoch.value:
                        trial_sent = trial_offer if action == "park" else -trial_offer
                        motion.trial_request.value = trial_sent
                    else:
                        log("ET_TRIAL_RECHECK", flush=True)
                elif (
                    action == "park"
                    and not pause.is_set()
                    and not stop.is_set()
                    and not STOP.exists()
                ):
                    if motion.park.is_set():
                        if not waiting_epoch or waiting_epoch != return_epoch(motion):
                            log("ET_PARK_WAIT", flush=True)
                            continue
                        for ack, value in zip(motion.ack.values(), waiting_epoch):
                            ack.value = value
                        waiting_epoch = None
                    motion.park.set()
                    log("ET_PARKING", flush=True)
                elif (
                    action == "resume" and not trial
                    and pause.is_set()
                    and not stop.is_set()
                    and not STOP.exists()
                ):
                    next_resume += 1
                    motion.resume.value = next_resume
                    resume_deadline = time.monotonic() + 2.0
            if time.monotonic() >= due:
                state = "paused" if paused else ("gap" if announced else "starting")
                if run.is_set() and not paused and all(s["state"] == "running" for s in stats.values()):
                    state = "running"
                    if not announced:
                        log(
                            "FOLLOWING. Park and support before Ctrl+C. Torque will switch off.",
                            flush=True,
                        )
                        announced = True
                    if trial:
                        log(
                            "Tested axes",
                            {
                                k: dict(
                                    axes=s["tested"],
                                    grip=s["hand_phase"],
                                    locks=s["lock_cycles"],
                                    parked=s["parked"],
                                )
                                for k, s in stats.items()
                            },
                            flush=True,
                        )
                if motion and motion.park.is_set():
                    state = "return_wait" if return_blocked(motion) else "parking"
                report(mode, state, stats)
                due = time.monotonic() + (0.10 if state == "return_wait" else 0.20)
            time.sleep(0.025)
    except BaseException:
        failed = True
        raise
    finally:
        stop.set()
        if commands:
            commands.offer(None)
        shutdown_confirmed = True
        until = time.monotonic() + 1.0
        for side, (p, ready, powered, rx, tx) in procs.items():
            try:
                p.join(max(0.0, until - time.monotonic()))
                if p.is_alive():
                    p.kill()
                    p.join(1)
                    if p.is_alive():
                        shutdown_confirmed = False
                    log("Worker stalled. Use hardware stop now.", flush=True)
                    failed = True
                if p.exitcode != 0:
                    failed = True
            except BaseException as exc:
                failed = True
                shutdown_confirmed = False
                log(side, exc, "Worker shutdown failed. Use hardware stop immediately.", flush=True)
        for side, (_, _, powered, _, _) in procs.items():
            if powered.is_set():
                try:
                    disable(selected[side], channels[side])
                except BaseException as exc:
                    failed = True
                    shutdown_confirmed = False
                    log(side, exc, "Verify power off immediately.", flush=True)
        if recovery_latched and shutdown_confirmed:
            try:
                clear_latch()
            except OSError as exc:
                failed = True
                log("Cannot clear shutdown record; check storage before restart.", exc, flush=True)
        for sig, handler in old.items():
            signal.signal(sig, handler)
        drain()
        report(mode, "error" if failed else "stopped", stats)
        if completed_park and not failed and not cancelled and not STOP.exists():
            log("ET_PARKED", flush=True)
    if failed or pause.is_set():
        raise RuntimeError("Inspect diagnostic state before restarting. Verify power off.")
    if trial:
        if motion and motion.park.is_set():
            if not completed_park or cancelled or STOP.exists():
                raise RuntimeError("Return interrupted. Verify support and shutdown.")
            if not all(row.get("at_entry") and row.get("ready_before_return")
                       and row["state"] == "parking" for row in stats.values()):
                log("ET_TRIAL_UNVERIFIED", flush=True)
                return
        elif not all(confirmed(stats[k], v["button"]) for k, v in selected.items()):
            raise RuntimeError(
                "Incomplete trial. Verify every axis, a complete grip cycle, two fitted lock cycles and parked pose."
            )
        if (
            input("All joints, signs, grip, hold, left/right and shutdown verified? Type PASS. ")
            == "PASS"
        ):
            for side, cfg in selected.items():
                cfg["verified"] = digest(cfg)
                config[side] = cfg
            save(CONFIG, config)
            log("Pairing verified for", *selected.keys())
