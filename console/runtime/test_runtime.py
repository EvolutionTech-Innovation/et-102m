"""Offline tests only. No hardware device or physical CAN interface is used."""

import json
import math
import struct
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from equipment import LIMITS, digest, identity, lock, mapping, ready_can, save
from leader import MONITOR, Button, Gap, Leader, hold_packet, read_frames, request
from mapping import FollowerTarget, aligned
from session import confirmed, disable, read_yam

DEFAULT = dict(
    reference_deg=[0] * 6,
    grip_deg=[0.0, 30.0, 60.0],
    order=list(range(6)),
    signs=[-1, 1, -1, -1, 1, -1],
    button="off",
    port="usb-A",
    can_serial="TEST01",
)


def reply(sid, raw):
    data = b"\x05\x1c\x16\x10" + MONITOR.pack(sid, 12000, 0, 0, 0, 0, raw, 0)
    return data + bytes([sum(data) & 255])


def sample(n, axis=0.0, handle=0.0):
    a = [axis, 0, 0, 0, 0, 0, handle]
    return dict(
        source_id=n,
        timestamp_ns=time.time_ns(),
        position=a,
        angles_deg=list(map(math.degrees, a)),
        button_raw=0,
    )


class TestHandlePairing(unittest.TestCase):
    def test_jitter_settles_and_median_rejects_last_sample_outlier(self):
        import equipment
        rows = [sample(i, axis=math.radians(x)) for i, x in enumerate([0, 6]*9+[4]*17+[7])]
        src = SimpleNamespace(read=iter(rows).__next__)
        self.assertAlmostEqual(equipment.stable(src, pairing=True)["angles_deg"][0], 4)
        with self.assertRaises(equipment.UnsteadyCapture):
            equipment.stable(SimpleNamespace(read=iter(rows[-18:]).__next__))

    def test_unstable_grip_or_lock_cannot_be_accepted(self):
        import equipment
        rows = [sample(i, handle=math.radians(i % 2 * 2)) for i in range(54)]
        with self.assertRaisesRegex(equipment.UnsteadyCapture, "ID 6"):
            equipment.stable(SimpleNamespace(read=iter(rows).__next__), pairing=True)
        rows[4]["button_raw"] = 180
        with self.assertRaisesRegex(equipment.UnsteadyCapture, "Release hold"):
            equipment.stable(SimpleNamespace(read=iter(rows).__next__), pairing=True)


class TestSwitchHint(unittest.TestCase):
    def hint(self, *intervals, gap=False):
        from equipment import switch_hint
        return switch_hint([(i / 100, any(a <= i < b for a, b in intervals))
                            for i in range(650) if not gap or i not in range(230, 270)])

    def test_retained_signal(self):
        self.assertEqual(self.hint((100, 562)), "latching")

    def test_two_momentary_taps(self):
        self.assertEqual(self.hint((100, 112), (311, 331)), "momentary")

    def test_ambiguous_samples(self):
        for intervals in ([], [(100, 115)], [(0, 150)], [(10, 355)], [(100, 649)],
                          [(100, 110), (114, 123)], [(100, 181)], [(100, 101), (300, 301)]):
            self.assertEqual(self.hint(*intervals), "unclear")
        self.assertEqual(self.hint((100, 562), gap=True), "unclear")


class TestSerial(unittest.TestCase):
    def test_continuous_100hz_momentary(self):
        for low in (0, 90):
            b = Button("momentary")
            # Continuous readings, no gaps. Four physical presses.
            for i in range(200):
                expected = bool((i // 40) % 2)
                value = 180 if i >= 40 and i % 40 < 12 else low
                self.assertEqual(expected, b.update(value, i * 0.01), i)

    def test_latching(self):
        b = Button("latching")
        for i in range(200):
            value = 180 if (i // 40) % 2 else 90
            self.assertEqual(value == 180, b.update(value, i * 0.01))

    def test_two_presses_latching_board(self):
        for mode, expected in [("latching", [False, True, False, True, False]),
                               ("momentary", [False, True, True, False, False])]:
            b = Button(mode)
            self.assertEqual([b.update(raw, i * 0.5) for i, raw in enumerate([0, 180, 90, 180, 0])],
                             expected)

    def test_rejects_stuck_button(self):
        with self.assertRaises(ValueError):
            Button("momentary").update(180, 0)
        self.assertFalse(Button("off").update(None, 0))
        with self.assertRaises(ValueError):
            Button("latching").update(37, 0)

    def test_partial_crc_duplicate(self):
        sample = reply(3, -172)
        buf = bytearray(b"garbage") + sample[:10]
        out = {}
        read_frames(buf, [3, 4], out)
        self.assertFalse(out)
        buf.extend(sample[10:] + reply(4, 1)[:-1] + b"\x00" + reply(4, 15))
        read_frames(buf, [3, 4], out)
        self.assertEqual(out, {3: -17.2, 4: 1.5})
        with self.assertRaises(ValueError):
            read_frames(bytearray(sample), [3, 4], out)

    def test_invalid_encoder_marker(self):
        out = {}
        read_frames(bytearray(reply(2, -235929599)), [2], out)
        self.assertEqual(out, {})

    def test_wire(self):
        self.assertEqual(request(range(8))[:-1].hex(), "124c190b1601080001020304050607")
        data = hold_packet([0] * 6)
        self.assertEqual(data[4:7], b"\x0e\x0f\x06")
        self.assertEqual(list(data[7:-1:15]), list(range(6)))
        self.assertEqual(data[-1], sum(data[:-1]) & 255)

    def test_gap_never_substitutes_zero(self):
        from leader import status

        obj = Leader.__new__(Leader)
        obj.ids = list(range(8))
        obj.stats = status("latching")
        obj.deadline = 0
        frames = b"".join(reply(i, 10 * i) for i in range(4))
        obj.serial = SimpleNamespace(
            reset_input_buffer=lambda: None, read=lambda n: frames, write=len, in_waiting=len(frames)
        )
        with patch("leader.select.select", side_effect=[([True], [], []), ([], [], [])]):
            with self.assertRaises(Gap):
                obj.read()
        self.assertEqual(obj.stats["received"], list(range(4)))
        self.assertEqual(obj.stats["missing"], list(range(4, 8)))
        self.assertEqual(obj.stats["angles_deg"], [])
        self.assertEqual(obj.stats["button"], "missing")
        self.assertEqual(obj.stats["last_missing_group"], list(range(4, 8)))
        frames = b"".join(reply(i, 0) for i in range(8))
        with patch("leader.select.select", return_value=([True], [], [])):
            obj.read()
        self.assertEqual(obj.stats["last_missing_group"], list(range(4, 8)))
        self.assertFalse(obj.stats["missing"])


class TestControl(unittest.TestCase):
    def setUp(self):
        self.target = FollowerTarget(mapping(DEFAULT, True), [0] * 7)
        self.t = self.target.t

    def test_pairing_integrity(self):
        with self.assertRaises(ValueError):
            mapping(DEFAULT, False)
        c = dict(DEFAULT, verified=digest(DEFAULT))
        self.assertEqual(mapping(c, False).limits, LIMITS)
        for field, data in [
            ("port", "B"),
            ("can_serial", "SECOND"),
            ("signs", [1] * 6),
            ("button", "momentary"),
        ]:
            with self.assertRaises(ValueError):
                mapping(dict(c, **{field: data}), False)

    def test_handle(self):
        for values in ([0, 30, 60], [60, 30, 0]):
            m = mapping(dict(DEFAULT, grip_deg=values), True)
            for raw, expected in zip(values, [0, 0.70, 1.0]):
                self.assertAlmostEqual(m.map_position([0] * 6 + [math.radians(raw)])[-1], expected)

    def test_axes_and_limit(self):
        m = self.target.mapping
        for j, sgn in enumerate(DEFAULT["signs"]):
            q = [0] * 7
            q[j] = sgn * 0.06
            self.assertAlmostEqual(m.map_position(q)[j], 0.06)
            q[j] *= 10
            self.assertAlmostEqual(m.map_position(q)[j], 0.60)

    def test_trial_and_daily_share_one_motion_profile(self):
        cfg = dict(DEFAULT, follower_reference_deg=[-1.13, 0.05, 0.14, -4.47, 1.65, 0.69])
        cfg["verified"] = digest(cfg)
        trial, daily = mapping(cfg, True), mapping(cfg, False)
        for m in trial, daily:
            self.assertEqual(m.limits, LIMITS)
            self.assertEqual(m.velocity_limit, [1.6] * 6)
            self.assertIsNone(m.grip_velocity)
        for angle in (-35, -20, -10, 0, 10, 20, 35):
            raw = [0, 0, 0, math.radians(angle), 0, 0, 0]
            self.assertEqual(trial.map_details(raw), daily.map_details(raw))
            self.assertAlmostEqual(math.degrees(trial.map_position(raw)[3]), -4.47 - angle)

    def test_saturated_joint_returns_without_stopping_other_axes(self):
        high = LIMITS[0][1]
        for i in range(1, 341):
            reading = sample(i, -min(i * 0.01, high + math.radians(0.4)))
            reading["position"][4] = 0.06 if i < 330 else 0.09
            q = self.target.step(reading, False, self.t + i * 0.01)
        self.assertEqual(self.target.limited, [0])
        self.assertAlmostEqual(q[0], high)
        self.assertAlmostEqual(q[4], 0.09)
        q = self.target.step(sample(341, -high + math.radians(0.5)), False, self.t + 3.41)
        self.assertLess(q[0], high)
        self.assertFalse(self.target.limited)

    def test_hold_and_unlock(self):
        q = self.target.step(sample(1, -0.03), False, self.t + 0.01)
        self.assertEqual(q, self.target.step(sample(2, -0.05), True, self.t + 0.02))
        self.assertGreater(self.target.step(sample(3, -0.05), False, self.t + 0.03)[0], q[0])

    def test_recovery(self):
        self.target.step(sample(1), False, self.t)
        self.target.missing(Gap([4]), self.t + 0.01)
        for i in range(2, 4):
            self.assertIsNone(self.target.step(sample(i), False, self.t + i * 0.01))
        self.assertIsNotNone(self.target.step(sample(4), False, self.t + 0.04))

    def test_recovery_refuses_jumps(self):
        self.target.step(sample(1), False, self.t)
        self.target.missing(Gap([4]), self.t)
        for i in range(2, 4):
            self.target.step(sample(i, 0.2), False, self.t + i * 0.01)
        with self.assertRaises(RuntimeError):
            self.target.step(sample(4, 0.2), False, self.t + 0.04)

    def test_stale(self):
        a = sample(1)
        a["timestamp_ns"] -= 120_000_000
        with self.assertRaises(ValueError):
            self.target.step(a, False, self.t)

    def test_arm_gate(self):
        for a in (sample(1, axis=0.07), sample(1, handle=0.07)):
            with self.assertRaises(ValueError):
                aligned(DEFAULT, a)
        with self.assertRaises(ValueError):
            FollowerTarget(mapping(DEFAULT, True), [math.radians(8.01)] + [0] * 6)
        state = dict(state="running", tested=list(range(1, 8)), parked=True)
        self.assertFalse(confirmed(state, "latching"))
        self.assertTrue(confirmed(state, "off"))
        self.assertTrue(confirmed(dict(state, lock_cycles=2), "latching"))


class TestOwnership(unittest.TestCase):
    def test_lock_and_status(self):
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / "hardware.lock"
            with lock(path), self.assertRaises(RuntimeError), lock(path):
                self.fail("Lock failed")
            with lock(path):
                pass
            save(Path(root) / "state", {"id": 4})
            self.assertEqual(json.loads((Path(root) / "state").read_text()), {"id": 4})

    def test_serial_order(self):
        ports = {"usb-A": "ttyUSB0"}
        with patch("equipment.inventory", return_value=(ports, {"can2": "TEST01", "can0": "TEST02"})):
            self.assertEqual(identity(DEFAULT), ("ttyUSB0", "can2"))
        with patch("equipment.inventory", return_value=(ports, {"can2": "TEST01", "can1": "TEST01"})):
            with self.assertRaises(ValueError):
                identity(DEFAULT)

    def test_bitrate(self):
        for rate in [1000000, 500000]:
            payload = [
                dict(
                    flags=["UP"],
                    linkinfo=dict(info_data=dict(state="ERROR-ACTIVE", bittiming=dict(bitrate=rate))),
                )
            ]
            with (
                patch("equipment.subprocess.check_output", return_value=json.dumps(payload)),
                patch("equipment.Path.glob", return_value=[]),
            ):
                if rate == 1000000:
                    ready_can("can0")
                else:
                    with self.assertRaises(ValueError):
                        ready_can("can0")


class TestI2rt(unittest.TestCase):
    def test_shutdown_all_ids_even_after_timeout(self):
        with (
            patch("equipment.inventory", return_value=({}, dict(can0="TEST01"))),
            patch("i2rt.motor_drivers.dm_driver.DMSingleMotorCanInterface") as cls,
        ):
            cls.return_value.motor_off.side_effect = [
                None,
                None,
                TimeoutError(),
                None,
                None,
                None,
                None,
            ]
            with self.assertRaises(RuntimeError):
                disable(DEFAULT, "can0")
            self.assertEqual(
                [x.args[0] for x in cls.return_value.motor_off.call_args_list], list(range(1, 8))
            )
            cls.return_value.close.assert_called_once()

    def test_block_config_writes(self):
        from i2rt.motor_config_tool import dm_motor_registers as regs
        from i2rt.motor_drivers import dm_driver as dm

        for fn, args in [
            (regs.write_register, (None, 1, 1, 1)),
            (regs.save_register_to_flash, (None, 1, 1)),
            (dm.startup_guard, ()),
        ]:
            with self.assertRaises(RuntimeError):
                fn(*args)

    @patch("builtins.print")
    def test_fake_bus(self, _quiet):
        # Run the vendor motor chain, startup grip travel, physics and command loop.
        # All CAN I/O is replaced by a pure in-memory plant.
        import numpy as np
        from i2rt.motor_drivers import dm_driver as dm
        from i2rt.robots.get_robot import get_yam_robot

        home = list(map(math.radians, [-1.02, 0.08, 0.14, -4.43, 2.24, 0.69]))

        class Plant:
            def __init__(self, **kwargs):
                self.p = 0.0

            def _drain_bus(self, **kwargs):
                pass

            def motor_on(self, motor_id, motor_type):
                return self.set_control(motor_id, motor_type)

            def set_control(self, motor_id, motor_type, torque=0.0, kp=0.0, pos=0.0, **kwargs):
                if motor_id == 7:
                    if kp > 0:
                        self.p = pos
                    elif torque:
                        self.p = 2.6 if torque > 0 else -2.6
                return dm.FeedbackFrameInfo(
                    motor_id, "0x1", "OK", self.p if motor_id == 7 else home[motor_id - 1], 0.0, 0.0, 25, 25
                )

            def close(self):
                pass

        with (
            patch.object(dm, "DMSingleMotorCanInterface", Plant),
            patch.object(dm, "run_startup_checks") as checks,
            patch.object(dm, "startup_guard"),
            patch("can.interface.Bus", side_effect=AssertionError("No CAN access")),
        ):
            robot = get_yam_robot(channel="mockcan", zero_gravity_mode=False, folded_reference_rad=home)
            try:
                self.assertFalse(checks.call_args.kwargs["repair"])
                q = read_yam(robot, {})
                self.assertEqual(len(q), 7)
                self.assertAlmostEqual(q[3], home[3], places=4)
                robot.command_joint_pos(np.array(home + [0.60]))
                time.sleep(0.05)
                self.assertAlmostEqual(read_yam(robot, {})[-1], 0.60, places=2)
            finally:
                robot.close()


def fake_worker(side, cfg, channel, trial, stop, run, pause, ready, powered, tx, parent):
    # Explicitly no vendor or device imports in this spawned process.
    tx.send(dict(state="calibrating"))
    powered.set()
    ready.set()
    if not run.wait(8):
        raise RuntimeError("Both workers failed to start")
    for _ in range(10):
        tx.send(dict(state="running", source=side, tested=list(range(1, 8)),
                     hand_phase=3, lock_cycles=2, parked=True))
        if stop.wait(0.04):
            return
    stop.set()


class TestSupervisor(unittest.TestCase):
    def test_two_process_shutdown(self):
        import session

        with tempfile.TemporaryDirectory() as td:
            status_path = Path(td) / "test.json"
            pairs = dict(left=DEFAULT, right=DEFAULT)
            channels = dict(left="fakeL", right="fakeR")
            with (
                patch.object(session, "worker", fake_worker),
                patch("builtins.print"),
                patch.object(session, "disable") as off,
                patch.object(session, "STOP", Path(td) / "STOP"),
                patch("equipment.STATUS", status_path),
            ):
                session.supervise("start", pairs, channels, False, pairs)
            report = json.loads(status_path.read_text())
            self.assertEqual(report["state"], "stopped")
            self.assertEqual(set(report["sides"]), {"left", "right"})
            self.assertTrue(all(item["source"] == side for side, item in report["sides"].items()))
            self.assertEqual([call.args[1] for call in off.call_args_list], ["fakeL", "fakeR"])

    def test_pass_commits_only_the_witnessed_side(self):
        import session

        ref = [-1.13, 0.05, 0.14, -4.47, 1.65, 0.69]
        original = dict(left=dict(DEFAULT, side="left"), right=dict(DEFAULT, side="right"))
        pending = dict(left=dict(original["left"], follower_reference_deg=ref, reference_deg=[6, 0, 0, 0, -5, 0]))
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "pair.json"
            save(path, original)
            with (
                patch.object(session, "worker", fake_worker),
                patch("builtins.print"),
                patch("builtins.input", return_value="PASS"),
                patch.object(session, "disable"),
                patch.object(session, "CONFIG", path),
                patch.object(session, "STOP", Path(td) / "STOP"),
                patch("equipment.STATUS", Path(td) / "status.json"),
            ):
                session.supervise("trial", pending, {"left": "fakeL"}, True, original)
            saved = json.loads(path.read_text())
            self.assertEqual(saved["right"], dict(DEFAULT, side="right"))
            self.assertEqual(saved["left"]["follower_reference_deg"], ref)
            self.assertEqual(saved["left"]["reference_deg"], [6, 0, 0, 0, -5, 0])
            self.assertEqual(mapping(saved["left"], False).follower_reference, list(map(math.radians, ref)))

    def test_disable_checks_state(self):
        from i2rt.motor_drivers.dm_driver import DMSingleMotorCanInterface

        obj = DMSingleMotorCanInterface.__new__(DMSingleMotorCanInterface)
        obj.cmd_idoffset = 0
        for state in (0, 1, 8):
            obj._send_message_get_response = lambda *args: SimpleNamespace(
                data=bytes([state << 4]) + bytes(7)
            )
            if state == 0:
                obj.motor_off(7)
            else:
                with self.assertRaises(RuntimeError):
                    obj.motor_off(7)


class TestAdaptiveEntry(unittest.TestCase):
    def test_stable_daily_entry_does_not_modify_approval_or_pull_to_saved_home(self):
        import session
        cfg = dict(DEFAULT, side="right", follower_reference_deg=[4,0,0,0,0,0])
        cfg["verified"] = digest(cfg)
        old = json.dumps(cfg)
        measured = [11.0] + [0] * 6
        leader = sample(1, -math.radians(7))
        with (
            tempfile.TemporaryDirectory() as folder,
            patch.object(session, "STOP", Path(folder)/"stop"),
            patch.object(session.time, "monotonic", side_effect=[0, 1, 62]),
            patch.object(session.time, "sleep"),
            patch.object(session, "stable", side_effect=[sample(0, .20), leader]),
            patch.object(session, "disabled_yam_snapshot", return_value=(measured, [30]*7)) as poll,
            patch("builtins.print"),
        ):
            preview = session.align_start(cfg, object(), "fake", trial=False)
            self.assertEqual(poll.call_count, 3)
        self.assertNotIn("verified", preview)
        matrix = mapping(cfg, False)
        entry = session.daily_entry(cfg, matrix, preview)
        aligned(entry, leader)
        actual = list(map(math.radians, measured))
        control = FollowerTarget(matrix, actual)
        control.engage(leader, actual)
        self.assertEqual(control.step(leader, False, control.t+.01), actual)
        self.assertEqual(old, json.dumps(cfg))
        with self.assertRaises(ValueError):
            aligned(entry, sample(2))
        with self.assertRaises(ValueError):
            mapping(preview, False)
        for key, values in (("reference_deg", [8.1,0,0,0,0,0]),
                            ("follower_reference_deg", [13,0,0,0,0,0]),
                            ("follower_reference_deg", [0,-3,0,0,0,0])):
            with self.assertRaises(ValueError):
                session.daily_entry(cfg, matrix, dict(preview, **{key: values}))

    def test_evt_left_46_degree_drift_after_enable_keeps_first_command_still(self):
        import session
        cfg = dict(DEFAULT, side="left")
        drift = sample(2, math.radians(-4.6))
        with (
            tempfile.TemporaryDirectory() as directory,
            patch.object(session, "STATE", Path(directory)),
            patch.object(session, "STOP", Path(directory)/"STOP"),
            patch.object(session, "identity", return_value=("fake","can0")),
            patch.object(session, "ready_can"),
            patch.object(session, "Leader"),
            patch.object(session, "stable", side_effect=[sample(1), drift]),
            patch.object(session, "disabled_yam_snapshot", return_value=([0]*7,[27]*7)),
            patch.object(session.sys.stdin, "isatty", return_value=True),
            patch("builtins.input", return_value="ENABLE"),
            patch("builtins.print"), patch.object(session, "save"),
            patch.object(session, "supervise") as run,
        ):
            session.start("trial", {"left":cfg}, {"left":cfg})
        candidate = run.call_args.args[1]["left"]
        self.assertEqual(candidate["reference_deg"], [0]*6)
        c = FollowerTarget(mapping(candidate,True), [0]*7)
        obs = sample(3, math.radians(-4.6))
        c.engage(obs,[0]*7,tolerance=session.DAILY_ENTRY_DEG)
        q = c.step(obs,False,c.t+.01)
        self.assertEqual(q,[0]*7)
        proof = session.TrialEvidence(c.mapping)
        for seq in range(3):
            proof.observe(obs,q,q,seq,False)
        self.assertEqual(proof.hand_phase,1)

    def test_daily_preview_never_persists_or_skips_confirmation(self):
        import session
        cfg = dict(DEFAULT, side="right", follower_reference_deg=[0]*6)
        cfg["verified"] = digest(cfg)
        selected = {"right": cfg}
        before = json.dumps(selected)
        for shift in (0, .15):
            with (
                tempfile.TemporaryDirectory() as directory,
                patch.object(session, "STATE", Path(directory)),
                patch.object(session, "STOP", Path(directory)/"STOP"),
                patch.object(session, "identity", return_value=("fake","can0")),
                patch.object(session, "ready_can"),
                patch.object(session, "Leader"),
                patch.object(session, "stable", side_effect=[sample(1,.1), sample(2,.1+shift)]),
                patch.object(session, "disabled_yam_snapshot", return_value=([6]+[0]*6,[28]*7)),
                patch.object(session.sys.stdin, "isatty", return_value=True),
                patch("builtins.input", return_value="ENABLE"),
                patch("builtins.print"),
                patch.object(session, "save") as saved,
                patch.object(session, "supervise") as run,
            ):
                if shift:
                    with self.assertRaisesRegex(ValueError, "ID 0"):
                        session.start("start", selected, selected)
                    run.assert_not_called()
                else:
                    session.start("start", selected, selected)
                    self.assertIs(run.call_args.args[1], selected)
                    self.assertEqual(run.call_args.kwargs["previews"]["right"]["follower_reference_deg"][0],6)
                self.assertEqual(before, json.dumps(selected))
                saved.assert_not_called()

    def test_daily_window_has_absolute_and_relative_bounds_and_xml_limits(self):
        import session
        cfg = dict(DEFAULT, follower_reference_deg=[5,0,0,0,0,0])
        with (
            tempfile.TemporaryDirectory() as directory,
            patch.object(session, "STOP", Path(directory)/"stop"),
            patch.object(session.time, "sleep"),
            patch.object(session, "disabled_yam_snapshot") as poll,
        ):
            for a,b,temp,ok in [(12,0,28,True),(12.1,0,28,False),(-3.1,0,28,False),
                                (5,-2,28,False),(5,0,50,False)]:
                poll.return_value = ([a,b,0,0,0,0,0],[temp]*7)
                self.assertEqual(session.inspect_fold(cfg, "fake", daily=True)[0] is not None, ok)

    @staticmethod
    def feedback(q, age=0):
        return dict(position=q[:], monotonic_ns=time.monotonic_ns()-age)

    def test_adaptive_slew_and_fallback_all_joints(self):
        for j in range(6):
            c = FollowerTarget(mapping(DEFAULT,True), [0]*7)
            t = c.t
            for n in range(1, 55):
                obs = sample(n)
                obs["position"][j] = DEFAULT["signs"][j] * math.radians(30) * min(1,n/20)
                q = c.step(obs, False, t+n*.01, feedback=self.feedback(c.q))
                if n == 20:
                    self.assertGreater(math.degrees(q[j]),15)
                    self.assertLessEqual(c.rate, 1.6)
                if n == 40:
                    self.assertAlmostEqual(math.degrees(q[j]),30)
            for fb in (self.feedback([0]*7), self.feedback(q,50_000_000),None):
                c.step(sample(n+1), False, c.t+.01, feedback=fb)
                self.assertEqual(c.rate,1.0)

    def test_gap_travel_requires_consistent_feedback_and_rate_limited_restart(self):
        from mapping import ChangedDuringGap
        for angle, error, expected in [(8,0,True),(10,0,True),(10.2,0,False),(8,4,False),(8,None,False)]:
            c = FollowerTarget(mapping(DEFAULT,True), [0]*7)
            t = c.t
            c.step(sample(1),False,t)
            c.missing(Gap([1]),t+.01)
            for n in (2,3):
                self.assertIsNone(c.step(sample(n,-math.radians(angle)),False,t+.01*n))
            fb = None if error is None else self.feedback([math.radians(error)]+[0]*6)
            obs = sample(4,-math.radians(angle))
            if not expected:
                with self.assertRaises(ChangedDuringGap):
                    c.step(obs, False, t+.09,feedback=fb)
            else:
                recovered = c.step(obs, False, t+.09,feedback=fb)
                self.assertGreater(recovered[0],0)
                self.assertLessEqual(recovered[0],.01)
                self.assertEqual(c.rate,1.)
                self.assertIsNone(c.gap)


class TestStartupMotion(unittest.TestCase):
    def reader(self, rows):
        from types import SimpleNamespace
        stream=iter(rows)
        def read():
            row=next(stream)
            if isinstance(row,Exception):
                raise row
            return row
        return SimpleNamespace(read=read, stats={})

    def test_each_joint_both_directions_settles_without_replay(self):
        from session import startup_capture, aligned, DAILY_ENTRY_DEG
        for trial in (True,False):
            cfg=dict(DEFAULT, follower_reference_deg=[0]*6)
            cfg["verified"]=digest(cfg)
            for j in range(6):
                for deg in (-7.9,-3.5,1.1,3.5,8.0):
                    rows=[sample(i) for i in range(24)]
                    for row in rows[6:]:
                        row["position"][j]=math.radians(deg)
                        row["angles_deg"][j]=deg
                    leader=self.reader(rows)
                    obs=startup_capture(leader, lambda:False)
                    self.assertIs(obs,rows[-1])
                    self.assertEqual(leader.stats,{"startup_settled":1})
                    aligned(cfg,obs,DAILY_ENTRY_DEG)
                    ctrl=FollowerTarget(mapping(cfg,trial),[0]*7)
                    ctrl.engage(obs,[0]*7,tolerance=DAILY_ENTRY_DEG)
                    self.assertEqual(ctrl.step(obs,False,ctrl.t+.01),[0]*7)
                    self.assertEqual(cfg["verified"],digest(cfg))

    def test_no_rolling_over_lock_handle_gap_or_cancel(self):
        from session import startup_capture
        from equipment import UnsteadyCapture
        rows=[sample(i,axis=.1 if i>=6 else 0) for i in range(18)]
        for fault in ({"button_raw":180},{"angles_deg":[0]*6+[5]}):
            mixed=rows+[dict(sample(18,.1),**fault)]
            with self.assertRaises(UnsteadyCapture):
                startup_capture(self.reader(mixed),lambda:False)
        checks=iter([False,True])
        with self.assertRaisesRegex(RuntimeError,"Cancelled"):
            startup_capture(self.reader(rows),lambda:next(checks))
        leader=self.reader(rows+[Gap([7])]+[sample(i,.1) for i in range(19,37)])
        self.assertEqual(startup_capture(leader,lambda:False)["source_id"],36)
        self.assertEqual(leader.stats,{"startup_recoveries":1,"startup_settled":1})

    def test_does_not_hide_excessive_offset_or_continued_motion(self):
        from session import startup_capture, aligned, DAILY_ENTRY_DEG
        from equipment import ArmSettling
        rows=[sample(i,axis=.2 if i>=6 else 0) for i in range(24)]
        obs=startup_capture(self.reader(rows),lambda:False)
        with self.assertRaisesRegex(ValueError,"ID 0"):
            aligned(DEFAULT,obs,DAILY_ENTRY_DEG)
        with patch("session.time.monotonic",side_effect=[0,0,.51]):
            with self.assertRaisesRegex(ArmSettling,"J1"):
                startup_capture(self.reader(rows),lambda:False)
        with self.assertRaisesRegex(ValueError,"advancing"):
            startup_capture(self.reader(rows[:18]+[rows[17]]),lambda:False)
        def monitor():
            if getattr(monitor,"seen",False):
                raise RuntimeError("CAN feedback expired")
            monitor.seen=True
        with self.assertRaisesRegex(RuntimeError,"CAN feedback expired"):
            startup_capture(self.reader(rows),lambda:False,monitor=monitor)


    def test_enable_notice_has_peak_and_no_extra_reads(self):
        from session import StartupWatch, startup_capture
        rows = [sample(n) for n in range(19)]
        rows[0]["angles_deg"][5] = -3.5
        leader = self.reader(rows)
        watch = StartupWatch(leader, "left", [0]*6)
        with patch("session.log") as sent:
            self.assertIs(startup_capture(watch, lambda:False), rows[-1])
            watch.steady()
            watch.steady()
        events = [json.loads(x.args[0].split(" ",1)[1]) for x in sent.call_args_list]
        self.assertEqual(events, [dict(side="left", joint=6, degrees=3.5, phase=p)
                                  for p in ("moving","steady")])
        self.assertEqual(leader.stats["startup_settled"], 1)
        with self.assertRaises(StopIteration):
            leader.read()

    def test_enable_notice_measures_from_preview_but_never_overrides_failure(self):
        from session import StartupWatch, startup_capture, aligned
        for delta in (0.1, 1.0, 3.5, 9.0):
            rows = [sample(n, math.radians(delta)) for n in range(18)]
            watch = StartupWatch(self.reader(rows), "right", [0]*6)
            with patch("session.log") as sent:
                current = startup_capture(watch, lambda:False)
                if delta > 8:
                    with self.assertRaises(ValueError):
                        aligned(DEFAULT, current, 8)
                    self.assertEqual(sent.call_count, 1)
                else:
                    aligned(DEFAULT, current, 8)
                    watch.steady()
                    self.assertEqual(sent.call_count, 2 if delta>1 else 0)

    def test_peak_grip_diagnostic(self):
        from session import observe_grip
        st = {}
        prev = None
        for n,(angle,cmd) in enumerate(((30,.78),(15,.71),(10,.49),(5,.48),(55,1))):
            prev = observe_grip(st,prev,angle,cmd,.72,n*.01)
        self.assertEqual(st["jaw_peak"]["angle_deg"],[15,10])
        self.assertAlmostEqual(st["jaw_peak"]["drop"],.22)
        self.assertEqual(st["jaw_peak"]["interval_ms"],10)
        self.assertEqual(st["jaw_peak"]["command"],[.71,.49])

class TestIsolatedSwitch(unittest.TestCase):
    def start(self, mode="latching", trial=True, held=True):
        cfg = dict(DEFAULT, button=mode)
        cfg["verified"] = digest(cfg)
        self.ctrl = FollowerTarget(mapping(cfg, trial), [0]*7, button_mode=mode)
        self.t = self.ctrl.t
        self.calls = []
        self.seq = 0
        self.button = Button(mode)
        self.feed(0, 0)
        if held:
            self.feed(10, 180)
        self.calls.clear()

    def feed(self, ms, raw, *, axis=0, age=0, position=None):
        self.seq += 1
        obs = dict(sample(self.seq, axis), button_raw=raw)
        fb = dict(position=self.ctrl.q[:] if position is None else position,
                  monotonic_ns=time.monotonic_ns()-age)
        def apply(row):
            self.calls.append(row["button_raw"])
            return self.button.update(row["button_raw"], self.t+ms/1000)
        return self.ctrl.step(obs, apply, self.t+ms/1000, feedback=fb)

    def miss(self, ids=(7,), degrees=(0,)*7, ms=70):
        self.ctrl.missing(Gap(list(ids), observed_deg=degrees), self.t+ms/1000)

    def test_reader_only_classifies_verified_arm_data(self):
        from leader import status
        obj = Leader.__new__(Leader)
        obj.ids = list(range(8))
        obj.stats = status("latching")
        obj.deadline = 0
        for n in (7,6):
            frames = b"".join(reply(i, 10*i) for i in range(n))
            obj.serial = SimpleNamespace(reset_input_buffer=lambda:None, read=lambda count:frames,
                                         write=len, in_waiting=len(frames))
            with patch("leader.select.select", side_effect=[([True], [], []), ([], [], [])]):
                with self.assertRaises(Gap) as caught:
                    obj.read()
            self.assertEqual(caught.exception.observed_deg, tuple(range(7)) if n==7 else None)
            self.assertEqual(obj.stats["angles_deg"], [])
        self.assertEqual(obj.stats["button_only_misses"],1)

    def test_fresh_switch_change_in_first_second_or_third_set(self):
        for trial in (True,False):
            for new in (0,90,180):
                for before in (0,1,2):
                    self.start(trial=trial,held=new!=180)
                    self.miss()
                    for i in range(before):
                        self.assertIsNone(self.feed(80+10*i,180 if new!=180 else 0))
                    t = 80+10*before
                    for elapsed in (0,10,20,30,40,50,60,70,79):
                        self.assertIsNone(self.feed(t+elapsed,new))
                    self.assertFalse(self.calls)
                    self.assertEqual(self.button.locked,new!=180)
                    self.assertIsNotNone(self.feed(t+81,new))
                    self.assertEqual(self.calls,[new])
                    self.assertEqual(self.button.locked,new==180)
                    self.assertIsNone(self.ctrl.gap)

    def test_one_bad_level_does_not_unlock(self):
        self.start()
        self.miss()
        for ms,v in [(80,180),(90,0),(100,180),(110,180)]:
            self.assertIsNone(self.feed(ms,v))
        self.assertIsNotNone(self.feed(120,180))
        self.assertEqual(self.calls,[180])

    def test_no_pulse_replay_after_second_loss_or_long_silence(self):
        for missed in (False, True):
            self.start()
            self.miss()
            for ms in (80,100,130):
                self.assertIsNone(self.feed(ms,0))
            if missed:
                self.miss(ms=190)
            for ms in (200,220,250,270):
                self.assertIsNone(self.feed(ms,0))
            self.assertFalse(self.calls)
            self.assertIsNotNone(self.feed(285,0))

    def test_mixed_loss_never_downgraded_to_switch_only(self):
        from mapping import ChangedDuringGap
        for kind in ("momentary","mixed","later","no_evidence","arm","moving","host"):
            self.start(mode="momentary" if kind=="momentary" else "latching")
            if kind=="mixed":
                self.miss((4,7))
            elif kind=="host":
                self.miss(())
            elif kind=="arm":
                self.miss(degrees=(4,0,0,0,0,0,0))
            elif kind=="no_evidence":
                self.miss(degrees=None)
            else:
                self.miss()
            if kind=="later":
                self.miss((6,7),ms=130)
            self.miss(ms=190)
            with self.assertRaises(ChangedDuringGap):
                self.feed(210,0,axis=.08 if kind=="moving" else 0)
            self.assertFalse(self.calls)

    def test_untracked_or_expired_feedback_does_not_unlock(self):
        from mapping import ChangedDuringGap
        for kw in [dict(age=100_000_000),dict(position=[.1]+[0]*6),dict(position=[0]*6+[.2])]:
            self.start()
            self.miss()
            for ms in (80,110,140):
                self.assertIsNone(self.feed(ms,0))
            with self.assertRaises(ChangedDuringGap):
                self.feed(165,0,**kw)
            self.assertFalse(self.calls)
            self.assertTrue(self.button.locked)

    def test_no_deadline_extension(self):
        from mapping import ChangedDuringGap
        self.start()
        self.miss()
        for ms in range(80,510,10):
            self.assertIsNone(self.feed(ms,0 if ms%20 else 90))
        with self.assertRaises(ChangedDuringGap):
            self.feed(515,0)
        self.assertFalse(self.calls)


class TestRegression(unittest.TestCase):
    def test_evt_entry_bumpless_both_modes(self):
        home = [-1.13, 0.05, 0.14, -4.47, 1.65, 0.69]
        cfg = dict(DEFAULT, follower_reference_deg=home)
        cfg["verified"] = digest(cfg)
        for trial in (True, False):
            matrix = mapping(cfg, trial)
            entry = list(map(math.radians, home)) + [0]
            entry[5] -= math.radians(0.02)
            control = FollowerTarget(matrix, entry)
            live = sample(1)
            live["position"][4] = math.radians(-2.9)
            control.engage(live, entry)
            q = control.step(live, False, control.t + 0.01)
            self.assertEqual(q[:6], entry[:6])
            self.assertEqual(matrix.leader_reference, [0] * 6)
            self.assertEqual(matrix.follower_reference, list(map(math.radians, home)))
            self.assertEqual(cfg["verified"], digest(cfg))
            next_sample = sample(2)
            next_sample["position"][4] = math.radians(-2.8)
            after = control.step(next_sample, False, control.t + 0.01)
            self.assertAlmostEqual(after[4] - entry[4], math.radians(0.1))
            with self.assertRaises(RuntimeError):
                control.engage(next_sample, entry)
            with self.assertRaises(ValueError):
                FollowerTarget(matrix, entry).engage(sample(3, axis=0.4), entry)
            rebased = FollowerTarget(matrix, entry)
            rebased.engage(sample(4), [0]*7)
            self.assertEqual(rebased.q, [0]*7)
            self.assertEqual(matrix.follower_reference, list(map(math.radians,home)))
            with self.assertRaisesRegex(ValueError, "J4"):
                FollowerTarget(matrix, entry).engage(sample(5), [0]*3+[math.radians(4)]+[0]*3)

    def test_evt_learnt_reference_no_jump_or_drift(self):
        import session
        from commissioning import TrialEvidence
        home = [-1.02, 0.08, 0.14, -4.43, 2.24, 0.69]
        cfg = dict(DEFAULT, side="left")
        with (
            tempfile.TemporaryDirectory() as directory,
            patch.object(session, "STOP", Path(directory) / "stop"),
            patch.object(session.time, "sleep"),
            patch.object(session, "disabled_yam_snapshot", return_value=(home + [4.23], [28] * 7)) as poll,
        ):
            ref, rows, _ = session.inspect_fold(cfg, "can0", learn=True)
            self.assertEqual(poll.call_count, 3)
            self.assertNotIn("follower_reference_deg", cfg)
            self.assertAlmostEqual(ref[3], -4.43)
            cfg.update(follower_reference_deg=ref)
            cfg["verified"] = digest(cfg)
            for trial in (True, False):
                matrix = mapping(cfg, trial)
                seed = list(map(math.radians, home)) + [0.0]
                control = FollowerTarget(matrix, seed)
                self.assertEqual(control.q, matrix.map_position([0.0] * 7))
                proof = TrialEvidence(matrix)
                for k in range(4):
                    proof.observe(sample(k), seed, seed, k, False)
                self.assertTrue(proof.export()["parked"])
                FollowerTarget(matrix, [0] * 7)  # J4 differs by 4.43 degrees.
                with self.assertRaisesRegex(ValueError, "J4"):
                    FollowerTarget(matrix, [0]*3+[math.radians(4)]+[0]*3)
            poll.return_value = ([0] * 7, [28] * 7)
            self.assertIsNone(session.inspect_fold(cfg, "can0", learn=True)[0])
            with self.assertRaisesRegex(RuntimeError, "J4"):
                session.require_fold(cfg, "can0")
            self.assertEqual(cfg["verified"], digest(cfg))
            cfg["follower_reference_deg"][3] = 0
            with self.assertRaises(ValueError):
                mapping(cfg, False)

    def test_no_capture_if_moving_hot_or_unfolded(self):
        import session
        from equipment import UnsteadyCapture
        with (
            tempfile.TemporaryDirectory() as directory,
            patch.object(session, "STOP", Path(directory) / "stop"),
            patch.object(session.time, "sleep"),
            patch.object(session, "disabled_yam_snapshot") as poll,
        ):
            poll.return_value = ([0, -0.6, -0.4, -4.47, 0, 0, 0], [26] * 7)
            ref, _, _ = session.inspect_fold(DEFAULT, "can0", learn=True)
            self.assertEqual(ref[1:3], [0, 0])
            for index, value, peak in [(3, -12.1, 26), (2, -3, 26), (0, 0, 50)]:
                pos = [0.0] * 7
                pos[index] = value
                poll.return_value = (pos, [peak] * 7)
                self.assertIsNone(session.inspect_fold(DEFAULT, "can0", learn=True)[0])
            poll.side_effect = [([v] + [0] * 6, [28] * 7) for v in (0, 0.6, 0)]
            with self.assertRaises(UnsteadyCapture):
                session.inspect_fold(DEFAULT, "can0", learn=True)
            for ref in ([0] * 5, [float("nan")] * 6, [20] * 6):
                with self.assertRaises(ValueError):
                    mapping(dict(DEFAULT, follower_reference_deg=ref), True)

    def test_attended_leader_rebase_is_preview_only(self):
        import session

        old = [4.9, .2, .5, 0., -5.1, -1.7]
        current = [-1.5, .1, .4, -.4, .1, 0., -.5]
        cfg = dict(DEFAULT, side="right", button="latching", reference_deg=old[:])
        obs = dict(sample(1), angles_deg=current, position=list(map(math.radians, current)))
        with self.assertRaises(ValueError):
            aligned(cfg, obs)
        with tempfile.TemporaryDirectory() as td, (
            patch.object(session, "STOP", Path(td) / "STOP")
        ), patch.object(session, "stable", return_value=obs), patch.object(
            session, "disabled_yam_snapshot", return_value=([0]*7, [28]*7)
        ), patch("builtins.print"):
            candidate = session.align_start(cfg, object(), "test", trial=True)
        self.assertEqual(candidate["reference_deg"], current[:6])
        self.assertEqual(cfg["reference_deg"], old)
        self.assertNotIn("follower_reference_deg", cfg)
        for k in ("grip_deg","signs","order","button","port","can_serial"):
            self.assertEqual(candidate[k], cfg[k])
        aligned(candidate, obs)
        target = FollowerTarget(mapping(candidate, True), [0]*7)
        obs["timestamp_ns"] = time.time_ns()
        target.engage(obs, [0]*7)
        self.assertEqual(target.mapping.map_position(obs["position"])[:6], [0]*6)
        with self.assertRaises(ValueError):
            aligned(candidate, dict(obs, angles_deg=old+[0]))

    def test_trial_refuses_move_after_confirming_reference(self):
        import session
        cfg = dict(DEFAULT, side="right")
        with (
            tempfile.TemporaryDirectory() as directory,
            patch.object(session, "STATE", Path(directory)),
            patch.object(session, "STOP", Path(directory)/"STOP"),
            patch.object(session, "identity", return_value=("fake","can0")),
            patch.object(session, "ready_can"),
            patch.object(session, "Leader"),
            patch.object(session, "stable", side_effect=[sample(1, .2), sample(2)]),
            patch.object(session, "disabled_yam_snapshot", return_value=([0]*7,[28]*7)),
            patch.object(session.sys.stdin, "isatty", return_value=True),
            patch("builtins.input", return_value="ENABLE"),
            patch("builtins.print"),
            patch.object(session, "save") as save_config,
            patch.object(session, "supervise") as run,
        ):
            with self.assertRaisesRegex(ValueError, "ID 0"):
                session.start("trial", {"right": cfg}, {"right": cfg})
            save_config.assert_not_called()
            run.assert_not_called()

    def test_trial_requires_closed_handle_and_fresh_feedback(self):
        import session
        from equipment import UnsteadyCapture

        cfg = dict(DEFAULT, reference_deg=[0, 0, 0, 0, 2.4, 0], follower_reference_deg=[0] * 6)
        wrong = dict(angles_deg=[0, 0, 0, 0, -1.3, 0, 10], button_raw=None)
        correct = dict(angles_deg=cfg["reference_deg"] + [0], button_raw=None)
        follower_wrong = [0, 0, 0, -8.01, 0, 0, 4]
        with (
            tempfile.TemporaryDirectory() as directory,
            patch.object(session, "STOP", Path(directory) / "STOP"),
            patch.object(session, "stable",
                         side_effect=[wrong, Gap([4]), UnsteadyCapture(), correct, correct, correct]) as read,
            patch.object(session, "disabled_yam_snapshot", side_effect=[
                (follower_wrong, [28] * 7), ([0] * 7, [50] * 7), *[([0] * 7, [27] * 7)] * 3,
            ]),
            patch.object(session.time, "sleep"),
            patch("builtins.print") as output,
            patch("builtins.input") as ask,
        ):
            session.align_start(cfg, object(), "can0", trial=True)
            self.assertEqual(read.call_count, 6)
            ask.assert_not_called()
        messages = [call.args[0] for call in output.call_args_list]
        first = json.loads(messages[1].split(" ", 1)[1])
        self.assertTrue(first["close"])
        self.assertFalse(first["rows"][4]["outside"])
        self.assertEqual(messages[2:4], ["ET_ALIGN_WAIT feedback", "ET_ALIGN_WAIT steady"])
        follower, hot = (json.loads(message.split(" ", 1)[1]) for message in messages[4:] if message.startswith("ET_ALIGN "))
        self.assertTrue(follower["follower"])
        self.assertTrue(follower["rows"][3]["outside"])
        self.assertEqual(follower["rows"][3]["actual"], -8.01)
        self.assertEqual(hot["peak_temp"], 50)

    def test_follower_preflight_sends_status_queries_only(self):
        import equipment

        frame = struct.Struct("=IB3x8s")
        with patch.object(equipment.socket, "socket") as open_socket, patch.object(equipment.select, "select") as wait:
            bus = open_socket.return_value.__enter__.return_value
            wait.side_effect = [([], [], [])] + [([bus], [], [])] * 7
            bus.recv.side_effect = [
                frame.pack(16 + sid, 8, bytes((sid, 0x80, 0, 0, 0, 0, 25, 27)))
                for sid in range(1, 8)
            ]
            angles, temperatures = equipment.disabled_yam_snapshot("can0")
            self.assertLess(max(map(abs, angles)), 0.02)
            self.assertEqual(temperatures, [27] * 7)
            self.assertEqual(
                [frame.unpack(call.args[0]) for call in bus.send.call_args_list],
                [(0x7FF, 8, bytes((sid, 0, 0xCC, 0, 0, 0, 0, 0))) for sid in range(1, 8)],
            )

    def test_aliases(self):
        from equipment import unique_ports

        self.assertEqual(unique_ports({"x-legacy": "t0", "x": "t0", "y": "t1"}), {"x": "t0", "y": "t1"})

    def test_pair_modes_fresh_saved_and_explicit(self):
        from equipment import pairing_button
        for side in ("left", "right"):
            self.assertEqual(pairing_button({}, side), "latching")
            for mode in ("latching", "momentary", "off"):
                stored = {side: {"button": mode}}
                for requested in ("latching", "momentary", "off"):
                    self.assertEqual(pairing_button(stored, side, requested), mode)
                    self.assertEqual(pairing_button(stored, side, requested, True), requested)
                self.assertEqual(stored[side]["button"], mode)
            with self.assertRaises(ValueError):
                pairing_button({side:{}}, side)
            with self.assertRaises(ValueError):
                pairing_button({}, side, None, True)

    @patch("builtins.print")
    def test_real_repair_keeps_saved_button(self, _quiet):
        import equipment
        cfg = {"left":dict(DEFAULT,button="latching"), "right":dict(DEFAULT,button="off",can_serial="OTHER")}
        args = SimpleNamespace(side="left", button="momentary", port="ttyTest", can_serial="TEST01")
        with tempfile.TemporaryDirectory() as t:
            path = Path(t)/"pair.json"
            for change, expected in [(False,"latching"),(True,"momentary"),(False,"momentary")]:
                args.change_button = change
                poses = [sample(i,handle=math.radians(a)) for i,a in enumerate((0,30,60,0))]
                with (patch.object(equipment, "identity",return_value=("x","can0")),
                      patch.object(equipment,"Leader") as leader,
                      patch.object(equipment,"CONFIG",path),
                      patch.object(equipment,"stable",side_effect=poses),
                      patch("builtins.input",side_effect=["","","","","left"])):
                    equipment.pair(args,cfg)
                leader.assert_called_once_with("ttyTest",expected)
                cfg=json.loads(path.read_text())
                self.assertEqual(cfg["left"]["button"],expected)
                self.assertEqual(cfg["right"]["button"],"off")

    @patch("builtins.print")
    def test_pair_revoke_and_verify(self, _quiet):
        import equipment
        import session

        poses = [sample(i, handle=math.radians(a)) for i, a in enumerate((0, 30, 60, 0))]
        args = SimpleNamespace(side="left", button="off", port="ttyTest", can_serial="TEST01")
        pair = {}
        with tempfile.TemporaryDirectory() as t:
            path = Path(t) / "pair.json"
            with (
                patch.object(equipment, "identity", return_value=("x", "can0")),
                patch.object(equipment, "Leader"),
                patch.object(equipment, "CONFIG", path),
                patch.object(equipment, "stable", side_effect=poses),
                patch("builtins.input", side_effect=["", "", "", "", "left"]),
            ):
                equipment.pair(args, pair)
            self.assertEqual([round(x, 6) for x in pair["left"]["grip_deg"]], [0, 30, 60])
            pair["left"]["verified"] = digest(pair["left"])
            with (
                patch.object(session, "identity", return_value=("x", "can0")),
                patch.object(session, "STATE", Path(t)),
                patch.object(session, "STOP", Path(t) / "stop"),
                patch.object(session, "CONFIG", path),
                patch.object(session, "ready_can"),
                patch.object(session, "Leader"),
                patch.object(session, "stable", return_value=sample(1)),
                patch.object(session, "disabled_yam_snapshot", return_value=([0] * 7, [28] * 7)),
                patch.object(session.sys.stdin, "isatty", return_value=True),
                patch("builtins.input", return_value="ENABLE"),
                patch.object(session, "supervise", side_effect=RuntimeError("failed trial")),
            ):
                with self.assertRaisesRegex(RuntimeError, "failed trial"):
                    session.start("trial", pair, pair)
            saved = json.loads((Path(t)/"accepted-left.json").read_text())
            self.assertEqual(saved["verified"], digest(saved))
            self.assertNotIn("verified", json.loads(path.read_text())["left"])
            self.assertNotIn("follower_reference_deg", json.loads(path.read_text())["left"])

    def test_moved_while_missing_does_not_touch_button(self):
        from mapping import ChangedDuringGap

        actions = []
        t = FollowerTarget(mapping(DEFAULT, True), [0] * 7)
        now = t.t
        t.step(sample(0), False, now)
        t.missing(Gap([7]), now + 0.01)
        t.step(sample(1), actions.append, now + 0.025)
        s = sample(2)
        s["button_raw"] = 180
        with self.assertRaises(ChangedDuringGap):
            t.step(s, actions.append, now + 0.042)
        self.assertEqual(actions, [])

    def test_scheduler_stall_without_serial_timeout(self):
        from mapping import ChangedDuringGap

        t = FollowerTarget(mapping(DEFAULT, True), [0] * 7)
        now = t.t
        t.step(sample(0), False, now)
        with self.assertRaises(ChangedDuringGap):
            t.step(sample(1, handle=0.35), lambda _: self.fail("button acted after stall"), now + 0.65)

    def test_stationary_and_inverted_motion_fail(self):
        from commissioning import TrialEvidence

        proof = TrialEvidence(mapping(DEFAULT, True))
        for i in range(12):
            q = [0.05] * 6 + [0]
            s = sample(i)
            s["position"] = [x * y for x, y in zip(DEFAULT["signs"], q)] + [0]
            proof.observe(s, q, q, i, False)
        self.assertFalse(proof.tested)
        for i in range(12, 24):
            q = [0.12] + [0.05] * 5 + [0]
            s = sample(i)
            s["position"] = [x * y for x, y in zip(DEFAULT["signs"], q)] + [0]
            proof.observe(s, q, [-0.02] + q[1:], i, False)
        self.assertFalse(proof.tested)

    def test_valid_trial_requires_park_and_grip_return(self):
        from commissioning import TrialEvidence

        matrix = mapping(DEFAULT, True)
        proof = TrialEvidence(matrix)
        n = 0

        def exercise(q, locked=False):
            nonlocal n
            raw = [x * y for x, y in zip(DEFAULT["signs"], q)] + [q[6] * math.pi / 3]
            for _ in range(4):
                n += 1
                proof.observe(dict(position=raw), q, q, n, locked)

        rest = [0] * 7
        exercise(rest)
        for j in range(6):
            q = rest.copy()
            q[j] = 0.07
            exercise(q)
            exercise(rest)
        for _ in range(2):
            exercise(rest, True)
            exercise(rest)
        exercise([0] * 6 + [1])
        self.assertFalse(confirmed(dict(state="running", **proof.export()), "latching"))
        exercise(rest)
        self.assertTrue(confirmed(dict(state="running", **proof.export()), "latching"))

    def test_duplicate_feedback_does_not_prove_motion(self):
        from commissioning import TrialEvidence

        proof = TrialEvidence(mapping(DEFAULT, True))
        for seq in (1, 2, 3):
            proof.observe(sample(0), [0] * 7, [0] * 7, seq, False)
        for i in range(6):
            q = [0.1] + [0] * 6
            proof.observe(sample(i + 1, -0.1), q, q, 4, False)
        self.assertFalse(proof.tested)

    def test_stale_roll_back_dead_server(self):
        data = dict(
            position=[0] * 7,
            temp_mos=[20] * 7,
            temp_rotor=[21] * 7,
            sequence=11,
            monotonic_ns=time.monotonic_ns(),
        )
        robot = SimpleNamespace(
            _server_thread=SimpleNamespace(is_alive=lambda: True), get_telemetry=lambda: data
        )
        st = {}
        read_yam(robot, st)
        for delta, seq in ((-200_000_000, 12), (0, 10), (100_000_000, 12)):
            data.update(sequence=seq, monotonic_ns=time.monotonic_ns() + delta)
            with self.assertRaises(RuntimeError):
                read_yam(robot, st)
        robot._server_thread.is_alive = lambda: False
        with self.assertRaises(RuntimeError):
            read_yam(robot, st)

    def test_actual_can_class_on_in_memory_bus(self):
        import can
        import threading
        from i2rt.motor_drivers.dm_driver import DMSingleMotorCanInterface

        name = "ET-102M-offline-only"
        # Two python-can in-memory endpoints. No kernel CAN interfaces.
        with can.interface.Bus(interface="virtual", channel=name, ignore_config=True) as fake:
            interface = DMSingleMotorCanInterface(channel=name, bustype="virtual")
            messages = []

            def answer():
                for status in (1, 1, 0):
                    msg = fake.recv(timeout=0.4)
                    if not msg:
                        return
                    messages.append(msg.arbitration_id)
                    fake.send(
                        can.Message(
                            arbitration_id=msg.arbitration_id + 16,
                            is_extended_id=False,
                            data=[16 * status + 1, 128, 0, 128, 8, 0, 26, 27],
                        )
                    )

            thread = threading.Thread(target=answer)
            thread.start()
            try:
                info = interface.motor_on(1, "DM4340")
                self.assertEqual(info.id, 1)
                self.assertEqual(info.temperature_rotor, 27)
                interface.set_control(1, "DM4340", 0, 0, 0, 0, 0)
                interface.motor_off(1)
            finally:
                interface.close()
                thread.join()
            self.assertEqual(messages, [1, 1, 1])

    def test_thermal_and_expired_batch_before_commit(self):
        from i2rt.motor_drivers import dm_driver as d

        obj = d.DMChainCanInterface.__new__(d.DMChainCanInterface)
        obj.motor_list = [(1, "DM4340")]
        hot = d.FeedbackFrameInfo(1, "0x1", "normal", 0.0, 0.0, 0.0, 25, 55)
        with self.assertRaisesRegex(RuntimeError, "thermal"):
            obj._commit_feedback([hot], time.monotonic_ns())
        with self.assertRaisesRegex(RuntimeError, "expired"):
            obj._commit_feedback([hot], time.monotonic_ns() - 120_000_000)

    def test_calibration_relative_window_all_axes(self):
        from mapping import check_yam_start, folded_ok
        for j in range(6):
            for sign in (-1, 1):
                ref = [0.0]*6
                ref[j] = math.radians(-sign*2)
                for delta in (3.5, 7.99, 8.0, 8.01):
                    position = ref[:]
                    position[j] += math.radians(sign*delta)
                    if delta > 8:
                        with self.assertRaisesRegex(ValueError, f"J{j+1} .*offset"):
                            check_yam_start(position, ref)
                    else:
                        check_yam_start(position, ref)
                        self.assertFalse(folded_ok(position, ref))  # Trial evidence is separate.
        with self.assertRaisesRegex(ValueError, "absolute"):
            check_yam_start([math.radians(12.1)]+[0]*5, [math.radians(10)]+[0]*5)

    def test_real_calibration_loop_accepts_offset_and_reports_failures(self):
        from i2rt.robots.utils import detect_gripper_limits
        def run(kind):
            commands = []
            def snapshot():
                jaw = (2.6 if commands[-1][-1]>0 else -2.6) if commands else 0
                q = [0]*5+[math.radians(8),jaw]
                if kind=="missing":
                    q.pop()
                age = 110_000_000 if kind=="late" else 0
                return dict(monotonic_ns=time.monotonic_ns()-age,
                            motor_states=[SimpleNamespace(pos=x) for x in q])
            chain = SimpleNamespace(motor_direction=[1]*7, motor_list=list(range(7)),
                         running=kind!="offline", get_feedback_snapshot=snapshot,
                         set_commands=lambda torques:commands.append(torques.tolist()))
            with patch("i2rt.motor_drivers.dm_driver.startup_guard"):
                return detect_gripper_limits(chain,6,check_interval=.001)
        self.assertAlmostEqual(max(run("valid")),2.6)
        for kind,reason in [("missing","6/7"),("late","expired"),("offline","worker stopped")]:
            with self.assertRaisesRegex(RuntimeError,reason):
                run(kind)

    def test_gripper_fold_guard_unwinds(self):
        from i2rt.robots.utils import detect_gripper_limits

        calls = []

        def read():
            q = [0] * 7
            if calls:
                q[0] = math.radians(8.1)
            return dict(
                monotonic_ns=time.monotonic_ns(), motor_states=[SimpleNamespace(pos=x) for x in q]
            )

        chain = SimpleNamespace(
            motor_direction=[1] * 7,
            motor_list=list(range(7)),
            running=True,
            get_feedback_snapshot=read,
            set_commands=lambda torques: calls.append(torques.tolist()),
        )
        with (
            patch("i2rt.motor_drivers.dm_driver.startup_guard"),
            self.assertRaisesRegex(RuntimeError, "folded"),
        ):
            detect_gripper_limits(chain, 6, check_interval=0.001)
        self.assertEqual(calls[0][:6], [0] * 6)
        self.assertEqual(calls[-1], [0] * 7)


def terminating_worker(side, cfg, channel, trial, stop, run, pause, ready, powered, tx, parent):
    import os

    powered.set()
    ready.set()
    if not run.wait(5):
        os._exit(4)
    if side == "left":
        # Emulate a native extension terminating the motor worker unexpectedly.
        os._exit(9)
    if not stop.wait(5):
        os._exit(3)


class TestAbnormalStop(unittest.TestCase):
    def test_single_worker_failure_and_terminal_closed(self):
        import session

        with tempfile.TemporaryDirectory() as td:
            status_path = Path(td) / "state.json"
            pairs = dict(left=DEFAULT, right=DEFAULT)
            channels = dict(left="fakeL", right="fakeR")
            with (
                patch("recovery.LATCH", Path(td) / "enable_pending.json"),
                patch.object(session, "worker", terminating_worker),
                patch.object(session, "disable", side_effect=[OSError("disconnected"), None]) as off,
                patch("builtins.print", side_effect=BrokenPipeError()),
                patch.object(session, "STOP", Path(td) / "STOP"),
                patch("equipment.STATUS", status_path),
                self.assertRaises(RuntimeError),
            ):
                session.supervise("start", pairs, channels, False, pairs)
            self.assertEqual([c.args[1] for c in off.call_args_list], ["fakeL", "fakeR"])
            self.assertEqual(json.loads(status_path.read_text())["state"], "error")
