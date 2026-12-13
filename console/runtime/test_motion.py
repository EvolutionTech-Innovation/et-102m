"""Offline tests. Fake input, feedback, and a pipe substitute for the operator PTY."""

import os
import time
import unittest

from equipment import mapping
from mapping import FollowerTarget, ResumeCheck
from motion import ActionToken, ParkTrajectory
from test_runtime import DEFAULT, sample


class TestTrialReturn(unittest.TestCase):
    def test_button_gap_recheck_and_separate_park(self):
        from types import SimpleNamespace as Box
        from unittest.mock import Mock, patch
        from session import TrialReturnCheck
        from leader import Gap
        m = Box(trial_epoch=Box(value=0), trial_request=Box(value=0))
        check = TrialReturnCheck(m)
        leader = Mock(goal=[0]*6)
        leader.decoder.locked = True
        leader.release.side_effect = lambda: setattr(leader, "goal", None)
        st = dict(command=[0]*7)
        original = dict(sample(1), button_raw=180)
        tick = 0
        def actual():
            st["yam"] = dict(sequence=tick, monotonic_ns=time.monotonic_ns())
            return [0]*7
        def read():
            nonlocal tick
            tick += 1
            return dict(sample(tick), button_raw=signal)
        leader.read.side_effect = read
        def observe():
            check.observe(leader, original, st, actual)
        def confirm():
            return check.confirm(leader, original, st, actual, lambda: None, lambda: False)
        with patch("time.time_ns", side_effect=lambda: tick*50_000_000):
            signal = 180
            for _ in range(7):
                observe()
            self.assertEqual(st["trial_reason"], "button")
            signal = 0
            for _ in range(6):
                observe()
            self.assertEqual(st["trial_action"], "unlock")
            m.trial_request.value = -st["trial_epoch"]
            leader.read.side_effect = Gap([7])
            self.assertFalse(confirm())
            leader.release.assert_not_called()
            leader.read.side_effect = read
            for _ in range(6):
                observe()
            self.assertFalse(confirm())
            leader.release.assert_not_called()
            m.trial_request.value = -st["trial_epoch"]
            self.assertFalse(confirm())
            leader.release.assert_called_once()
            self.assertFalse(st["trial_action"])
            for _ in range(6):
                observe()
            self.assertEqual(st["trial_action"], "park")
            self.assertFalse(confirm())
            m.trial_request.value = st["trial_epoch"]
            signal = 180
            self.assertFalse(confirm())
            signal = 0
            for _ in range(6):
                observe()
            self.assertFalse(confirm())
            m.trial_request.value = st["trial_epoch"]
            self.assertTrue(confirm())
            self.assertFalse(st["ready_before_return"])
            leader.apply_button.assert_not_called()


class TestActions(unittest.TestCase):
    def test_state_bound_single_use_and_fragmented_input(self):
        events = []
        actions = ActionToken(events.append)
        rx, tx = os.pipe()
        try:
            actions.offer("park")
            token = actions.token
            self.assertRegex(token, r"^[a-f0-9]{32}$")
            os.write(tx, f"PARK {token[:6]}".encode())
            self.assertIsNone(actions.poll(rx))
            actions.offer(None)
            actions.offer("park")
            current = actions.token
            self.assertNotEqual(current, token)
            os.write(tx, f"{token[6:]}\nRESUME {current}\n".encode())
            self.assertIsNone(actions.poll(rx))
            os.write(tx, f"PARK {current}\r\nPARK {current}\n".encode())
            self.assertEqual(actions.poll(rx), "park")
            self.assertIsNone(actions.consume(f"PARK {current}"))
            self.assertEqual(events[-1], "ET_REJECTED park")
        finally:
            os.close(rx)
            os.close(tx)


class TestReturn(unittest.TestCase):
    def setUp(self):
        self.m = mapping(DEFAULT, True)
        self.start = [-0.08, 0.05, 0.06, 0.03, 0.02, -0.02, 0.72]
        self.goal = [0.01, 0.02, 0.03, -0.01, 0.0, 0.0, 0.0]

    def test_actual_settle_velocity_and_constant_jaw(self):
        p = ParkTrajectory(self.m, self.goal, self.start, self.start, 0)
        actual = self.start[:]
        reached = None
        for i in range(1, 201):
            q, done = p.tick(actual, i, i * 0.01)
            for j in range(6):
                self.assertLessEqual(abs(q[j] - actual[j]), self.m.velocity_limit[j] * 0.01 + 1e-12)
            self.assertEqual(q[6], self.start[6])
            actual = q
            if done:
                reached = i * 0.01
                break
        self.assertIsNotNone(reached)
        self.assertGreaterEqual(reached, p.duration + p.SETTLE - 0.02)
        self.assertEqual(actual[:6], self.goal[:6])

    def test_return_monitors_button_without_applying_hold_or_release(self):
        from unittest.mock import Mock
        from session import read_return_input

        leader = Mock(goal=None)
        leader.decoder.locked = False
        previous = dict(button_raw=90)
        leader.read.return_value = dict(button_raw=89)
        read_return_input(leader, previous)
        leader.read.return_value = dict(button_raw=180)
        with self.assertRaisesRegex(RuntimeError, "button changed"):
            read_return_input(leader, previous)
        leader.decoder.locked = True
        with self.assertRaisesRegex(RuntimeError, "Unlock"):
            read_return_input(leader, previous)
        leader.apply_button.assert_not_called()
        leader.send.assert_not_called()
        leader.release.assert_not_called()

    def test_stall_tracking_and_elapsed_timeout(self):
        p = ParkTrajectory(self.m, self.goal, self.start, self.start, 0)
        with self.assertRaisesRegex(RuntimeError, "not tracking"):
            p.tick([1] * 6 + [0.72], 2, 0.01)
        self.assertEqual(p.tick(self.start, 2, 0.2), (None,False))
        self.assertEqual(p.tick(self.start, 2, 0.21), (None,False))
        self.assertEqual(p.progress,0)
        q,done = p.tick(self.start,3,0.22)
        self.assertFalse(done)
        self.assertAlmostEqual(p.progress,0.01)
        self.assertEqual(p.skipped,1)
        with self.assertRaisesRegex(RuntimeError, "timed out.*tick"):
            p.tick(q, 4, 0.73)
        p = ParkTrajectory(self.m, self.goal, self.start, self.start, 0)
        with self.assertRaises(RuntimeError):
            for i in range(1, 1601):
                _, done = p.tick(self.start, i, i * 0.01)
                self.assertFalse(done)

    def test_production_arrival_separate_from_start_projection(self):
        import math
        for degrees,jaw,expected in [(1.05,.07,True),(2,.08,True),(2.01,0,False),(0,.081,False)]:
            p = ParkTrajectory(self.m,self.goal,self.goal,self.goal,0)
            self.assertEqual(p.timeout,15)
            actual = self.goal[:]
            actual[5] += math.radians(degrees)
            actual[6] += jaw
            for i in range(1,90):
                _,done = p.tick(actual,i,.01*i)
            self.assertEqual(done,expected)
        self.assertAlmostEqual(math.degrees(p.POSITION_TOL),1)

    def test_delayed_step_discards_settle_time(self):
        p = ParkTrajectory(self.m,self.goal,self.goal,self.goal,0)
        for i in range(1,50):
            p.tick(self.goal,i,i*.01)
        self.assertEqual(p.tick(self.goal,50,.601),(None,False))
        self.assertFalse(p.tick(self.goal,51,.611)[1])
        for i in range(52,80):
            _,done = p.tick(self.goal,i,.611+.01*(i-51))
        self.assertTrue(done)

    def test_fresh_measured_arrival_required(self):
        p = ParkTrajectory(self.m, self.goal, self.goal, self.goal, 0)
        for i in range(1, 100):
            self.assertFalse(p.tick(self.goal, 9, i * 0.01)[1])
        self.assertTrue(p.tick(self.goal, 10, 1.0)[1])

    def test_out_of_range_engagement_refused(self):
        with self.assertRaisesRegex(ValueError, "outside"):
            ParkTrajectory(self.m, [0, -0.15, 0, 0, 0, 0, 0], self.start, self.start, 0)


class TestResume(unittest.TestCase):
    def setUp(self):
        self.c = FollowerTarget(mapping(DEFAULT, True), [0] * 7)
        self.c.step(sample(1), False, time.monotonic())
        self.q = self.c.q[:]

    def test_commit_without_rebase_recalibration_or_new_commands(self):
        r = ResumeCheck(self.c)
        for i in (2, 3, 4):
            self.assertEqual(i == 4, r.observe(sample(i), self.q, i, False))
        now = time.monotonic()
        r.commit(sample(5), self.q, 5, False)
        self.assertEqual(1, self.c.last["source_id"])
        r.release(now)
        self.assertEqual(self.q, self.c.q)
        self.assertEqual(5, self.c.last["source_id"])
        self.assertEqual(now, self.c.t)

    def test_reject_unaligned_handle_lock_stale_and_repeats(self):
        old = self.c.last
        bad = sample(2)
        bad["timestamp_ns"] -= 200_000_000
        for s, q, locked in [
            (bad, self.q, False),
            (sample(2, handle=0.5), self.q, False),
            (sample(2, axis=0.2), self.q, False),
            (sample(2), self.q, True),
            (sample(2), self.q[:6] + [0.45], False),
        ]:
            with self.subTest(s=s, q=q, locked=locked), self.assertRaises(ValueError):
                ResumeCheck(self.c).observe(s, q, 4, locked)
        self.assertIs(self.c.last, old)
        r = ResumeCheck(self.c)
        r.observe(sample(2), self.q, 2, False)
        with self.assertRaises(ValueError):
            r.observe(sample(2), self.q, 3, False)
        with self.assertRaises(RuntimeError):
            r.commit(sample(3), self.q, 3, False)

    def test_recheck_at_commit(self):
        r = ResumeCheck(self.c)
        for i in (2, 3, 4):
            r.observe(sample(i), self.q, i, False)
        bad = sample(5)
        bad["button_raw"] = 180
        with self.assertRaises(ValueError):
            r.commit(bad, self.q, 5, False)
        self.assertEqual(1, self.c.last["source_id"])


class TestWorkerBarrier(unittest.TestCase):
    def test_no_follower_command_before_peer_commit_even_after_retry(self):
        self.exercise(False)

    def test_real_worker_latching_gap_during_release(self):
        self.exercise(True)

    def test_daily_duplicate_requires_explicit_resume(self):
        self.exercise(False, fault="daily")

    def test_trial_chain_loss_then_duplicate_reply(self):
        self.exercise(True, fault="chain")

    def test_trial_duplicate_during_live_follow(self):
        self.exercise(True, fault="live")

    def exercise(self, trial, fault=None):
        import itertools
        import tempfile
        import threading
        from pathlib import Path
        from types import SimpleNamespace
        from unittest.mock import Mock, patch
        import session
        from leader import status

        with tempfile.TemporaryDirectory() as td, tempfile.TemporaryFile(dir=td) as serial:
            m = SimpleNamespace(
                park=threading.Event(),
                **{k: SimpleNamespace(value=0) for k in ("resume", "commit", "release", "veto")},
            )
            stop, run, pause, ready, powered = (threading.Event() for _ in range(5))
            pause.motion = m
            if trial:
                m.trial_epoch, m.trial_request = SimpleNamespace(value=0), SimpleNamespace(value=0)
                m.interrupts = dict(left=SimpleNamespace(value=0))
                m.ack = dict(left=SimpleNamespace(value=0))
            run.set()
            stats = status("off")
            ids, seq = itertools.count(1), itertools.count(1)
            leader = Mock(stats=stats, goal=None, serial=serial)
            leader.decoder.locked = False
            leader.apply_button.return_value = False

            if trial:
                from leader import Button, Gap, Leader
                leader.decoder, leader.mode, leader.sent = Button("latching"), "latching", 0
                leader.apply_button.side_effect = lambda s: Leader.apply_button(leader, s)
                leader.release.side_effect = lambda: Leader.release(leader)

            reclicks = []
            simulated = [0.] * 7
            path_steps = []
            def read():
                time.sleep(0.005)
                i = next(ids)
                if fault and trial:
                    if i <= 30:
                        return sample(i, axis=0.003*i)
                    i -= 30
                    from leader import read_frames
                    from test_runtime import reply
                    if fault == "chain" and i <= 100:
                        raise Gap(list(range(8)) if i==2 else [4,5,6,7])
                    if i == (101 if fault=="chain" else 1):
                        read_frames(bytearray(reply(4,0)*2), list(range(8)), {})
                        self.fail("Repeated ID must invalidate the entire sample")
                    if fault=="live" and m.park.is_set() and not m.interrupts["left"].value:
                        raise OSError("Interruption after park confirmation")
                    if fault=="chain" and i == 102:
                        raise OSError("Serial link not ready")
                    return sample(i)
                if fault=="daily" and i==1:
                    from leader import BadLeaderReply
                    raise BadLeaderReply("Duplicate ID 4",duplicate=4)
                if trial and i == 2:
                    raise Gap([7])
                return dict(sample(i), button_raw=180 if trial and i==1 else 0)

            leader.read.side_effect = read
            robot = Mock()
            robot._server_thread.is_alive.return_value = True
            robot.get_telemetry.side_effect = lambda: dict(
                sequence=next(seq),
                monotonic_ns=time.monotonic_ns(),
                position=simulated[:],
                temp_mos=[25] * 7,
                temp_rotor=[25] * 7,
            )
            commands, committed, exits = [], [], []
            trials = 0

            def dispatch(q):
                if trial:
                    if fault:
                        simulated[:] = list(q)
                        path_steps.append(q[0])
                    commands.append((pause.is_set(), m.park.is_set()))
                    return
                commands.append((m.resume.value, m.release.value))
                if len(commands) == 1:
                    if not fault:
                        pause.set()
                else:
                    stop.set()

            robot.command_joint_pos.side_effect = dispatch

            def peer(st):
                nonlocal trials
                if trial:
                    if fault and st.get("state")=="return_wait" and st.get("return_ready"):
                        self.assertNotEqual(m.ack["left"].value,m.interrupts["left"].value)
                        reclicks.append(m.interrupts["left"].value)
                        m.ack["left"].value = reclicks[-1]
                    if st.get("trial_action"):
                        committed.append(st["trial_action"])
                        m.trial_request.value = st["trial_epoch"] * (-1 if committed[-1]=="unlock" else 1)
                    if st.get("at_entry"):
                        stop.set()
                    return
                if st["state"] != "paused":
                    return
                n = m.resume.value
                if not n and st.get("resume_aligned"):
                    trials += 1
                    m.resume.value = trials
                elif n and m.veto.value == n:
                    m.resume.value = m.commit.value = 0
                elif n and st.get("resume_committed") == n:
                    committed.append(n)
                    if committed.count(n) >= 2:
                        if n == 1:
                            m.veto.value = n  # Other side rejected after this side committed.
                        else:
                            m.release.value = n  # All sides now committed.
                            pause.clear()
                elif n and st.get("resume_ready") == n:
                    m.commit.value = n

            cfg = dict(DEFAULT, button="latching" if trial else "off", port=f"/proc/self/fd/{serial.fileno()}")
            watchdog = threading.Timer(5.0, stop.set)
            with (
                patch.object(session, "STOP", Path(td) / "STOP"),
                patch.object(session, "identity", return_value=(cfg["port"], "mockcan")),
                patch.object(session, "stable", side_effect=lambda leader: sample(0)),
                patch.object(session, "aligned"),
                patch.object(session, "ready_can"),
                patch.object(session, "mapping", return_value=mapping(DEFAULT, True)),
                patch.object(session, "Leader", return_value=leader),
                patch("i2rt.robots.get_robot.get_yam_robot", return_value=robot),
                patch("i2rt.motor_drivers.dm_driver.startup_guard"),
                patch("signal.signal"),
                patch("os._exit", side_effect=exits.append),
            ):
                watchdog.start()
                try:
                    session.worker(
                        "left",
                        cfg,
                        "mockcan",
                        trial,
                        stop,
                        run,
                        pause,
                        ready,
                        powered,
                        SimpleNamespace(send=peer),
                        os.getppid(),
                    )
                finally:
                    watchdog.cancel()
                    watchdog.join()
            if trial:
                self.assertEqual(exits, [0], stats)
                if fault:
                    self.assertEqual(["park"], committed, stats)
                    self.assertTrue(stats.get("at_entry"))
                    self.assertFalse(stats.get("ready_before_return"))
                    self.assertEqual((False,False), commands[0])
                    self.assertTrue(all(not paused and park for paused,park in commands[31:]))
                    self.assertGreater(abs(path_steps[30]), 0.07)
                    self.assertAlmostEqual(path_steps[-1], 0., places=4)
                    self.assertEqual(reclicks, [1] if fault=="live" else [])
                    self.assertGreaterEqual(stats.get("leader_bad_reads",0),1)
                    self.assertEqual(stats.get("last_duplicate_id"),4)
                    return
                self.assertEqual(["unlock","park"], committed, stats)
                self.assertTrue(stats.get("at_entry"))
                self.assertFalse(stats.get("ready_before_return"))
                self.assertEqual((False,False), commands[0])
                self.assertEqual((False,False), commands[1])
                self.assertTrue(all(not paused and park for paused,park in commands[2:]))
                return
            self.assertGreaterEqual(committed.count(1), 2)
            self.assertGreaterEqual(committed.count(2), 2)
            self.assertEqual([(0, 0), (2, 2)], commands)
            self.assertEqual([0], exits)


def simulated_side(side, cfg, channel, trial, stop, run, pause, ready, powered, tx, parent):
    """A child publishing both phases, with no CAN, USB, or motion dependencies."""
    from leader import status

    st = status("off")
    held = False
    if trial:
        st.update(tested=[], hand_phase=1, lock_cycles=0, parked=False)
    powered.set()
    ready.set()
    run.wait(2)
    start = time.monotonic()
    once = False
    commit_started = {}
    while not stop.is_set():
        if pause.motion.park.is_set():
            from session import return_blocked, return_epoch
            m = pause.motion
            if cfg["hold"] and side == "left" and not held:
                m.interrupts[side].value += 1
                held = True
            if return_blocked(m):
                st.update(state="return_wait", at_entry=False, return_epoch=return_epoch(m),
                          return_ready=True, yam=dict(monotonic_ns=time.monotonic_ns()))
            else:
                st.update(state="parking", at_entry=True, return_epoch=return_epoch(m))
        elif trial and pause.is_set():
            m = pause.motion
            epoch = 2 if m.trial_request.value in (-1, 2) else 1
            m.trial_epoch.value = epoch
            st.update(state="paused", trial_epoch=epoch, trial_reason="ready",
                      trial_action="unlock" if epoch == 1 else "park",
                      button="locked" if epoch == 1 else "unlocked",
                      yam=dict(monotonic_ns=time.monotonic_ns()))
            if m.trial_request.value == 2:
                pause.clear()
                m.park.set()
        elif pause.is_set():
            n = pause.motion.resume.value
            st.update(state="paused", resume_aligned=True, resume_ready=n)
            if n and pause.motion.commit.value == n:
                commit_started.setdefault(n, time.monotonic())
                if side == "left" or time.monotonic() - commit_started[n] > 0.17:
                    if cfg["reject_once"] and side == "right" and n == 1:
                        pause.motion.veto.value = n
                        st["resume_rejected"] = n
                    else:
                        st["resume_committed"] = n
        else:
            n = pause.motion.resume.value
            if n:
                if st.get("resume_committed") != n or pause.motion.release.value != n:
                    raise RuntimeError("Supervisor released a side before both sides committed")
                st["resume_done"] = n
            st["state"] = "running"
            if cfg["interrupt"] and side == "left" and not once and time.monotonic() - start > 0.6:
                once = True
                pause.set()
        tx.send(st)
        time.sleep(0.015)


class TestSupervisor(unittest.TestCase):
    def run_session(self, interrupt, ordinary_stop=False, reject_once=False, trial=False, hold=False):
        import tempfile
        import threading
        from pathlib import Path
        from types import SimpleNamespace
        from unittest.mock import patch
        import session

        events = []
        rx, tx = os.pipe()
        try:
            with tempfile.TemporaryDirectory() as td:
                root = Path(td)
                latch = root / "pending"
                stop = root / "STOP"
                watchdog = threading.Timer(4.5, stop.touch)

                def log(*words, **kwargs):
                    if not words:
                        return
                    msg = words[0]
                    events.append(msg)
                    if msg.startswith("ET_CONTROL resume "):
                        os.write(tx, ("RESUME " + msg.split()[2] + "\n").encode())
                    elif msg.startswith("ET_CONTROL unlock "):
                        os.write(tx, ("UNLOCK " + msg.split()[2] + "\n").encode())
                    elif msg.startswith("ET_CONTROL park ") and (
                        not interrupt or "ET_RESUMED" in events or (trial and "ET_TRIAL_RECHECK" in events)
                    ):
                        if ordinary_stop:
                            stop.touch()
                        else:
                            os.write(tx, ("PARK " + msg.split()[2] + "\n").encode())

                with (
                    patch.dict(os.environ, ET_SESSION_ID="attended-test"),
                    patch.object(session, "worker", simulated_side),
                    patch.object(session, "log", log),
                    patch.object(session, "disable") as disable,
                    patch.object(session, "STOP", stop),
                    patch("sys.stdin", SimpleNamespace(isatty=lambda: True, fileno=lambda: rx)),
                    patch("equipment.STATUS", root / "status.json"),
                    patch("recovery.LATCH", latch),
                ):
                    cfg = {
                        s: {"button": "off", "hold": hold, "interrupt": interrupt, "reject_once": reject_once}
                        for s in (("left",) if trial else ("left", "right"))
                    }
                    watchdog.start()
                    try:
                        session.supervise(
                            "trial" if trial else "start", cfg, {"left": "simL", "right": "simR"}, trial, cfg
                        )
                    finally:
                        watchdog.cancel()
                        watchdog.join()
                    self.assertFalse(latch.exists())
                    self.assertEqual(1 if trial else 2, disable.call_count)
            return events
        finally:
            os.close(rx)
            os.close(tx)

    def test_trial_gap_no_resume_or_pass(self):
        events = self.run_session(True, trial=True)
        self.assertEqual(1, sum(m.startswith("ET_CONTROL unlock ") for m in events))
        self.assertLess(events.index("ET_TRIAL_RECHECK"), events.index("ET_PARKING"))
        self.assertEqual(events.count("ET_PARKING"), 1)
        self.assertLess(events.index("ET_PARKED"), events.index("ET_TRIAL_UNVERIFIED"))
        self.assertNotIn("ET_RESUMED", events)

    def test_explicit_dual_resume_then_park(self):
        events = self.run_session(True)
        self.assertEqual(1, events.count("ET_RESUMED"))
        self.assertEqual(1, events.count("ET_PARKING"))
        self.assertEqual(1, events.count("ET_PARKED"))
        self.assertLess(events.index("ET_RESUMED"), events.index("ET_PARKING"))
        self.assertLess(events.index("ET_PARKING"), events.index("ET_PARKED"))

    def test_slow_peer_rejection_requires_fresh_bilateral_resume(self):
        events = self.run_session(True, reject_once=True)
        self.assertEqual(1, events.count("ET_RESUME_FAILED"))
        self.assertEqual(1, events.count("ET_RESUMED"))
        self.assertLess(events.index("ET_RESUME_FAILED"), events.index("ET_RESUMED"))
        self.assertEqual(2, sum(msg.startswith("ET_CONTROL resume ") for msg in events))

    def test_return_pause_requires_new_token_for_one_or_two_sides(self):
        for trial in (True, False):
            events = self.run_session(False, trial=trial, hold=True)
            tokens = [m for m in events if m.startswith("ET_CONTROL park ")]
            self.assertEqual(len(tokens), 2)
            self.assertNotEqual(*tokens)
            self.assertLess(events.index("ET_PARK_WAIT"), events.index(tokens[1]))
            self.assertLess(events.index(tokens[1]), events.index("ET_PARKED"))
            self.assertEqual(events.count("ET_PARKING"), 2)

    def test_ordinary_stop_never_returns(self):
        events = self.run_session(False, True)
        self.assertNotIn("ET_PARKING", events)
        self.assertNotIn("ET_PARKED", events)

    def test_trial_return_never_creates_acceptance(self):
        events = self.run_session(False, trial=True)
        self.assertLess(events.index("ET_PARKING"), events.index("ET_PARKED"))
        self.assertLess(events.index("ET_PARKED"), events.index("ET_TRIAL_UNVERIFIED"))
        self.assertFalse(any("resume" in event for event in events))

class TestReturnGuard(unittest.TestCase):
    def setUp(self):
        import multiprocessing
        from types import SimpleNamespace
        from unittest.mock import Mock
        from session import ReturnGuard
        from leader import Gap
        self.leader = Mock(goal=None)
        self.leader.decoder.locked = False
        self.leader.read.side_effect = [dict(sample(1), button_raw=180), Gap([7]),
                                    sample(3), sample(4), sample(5), sample(6),
                                    dict(sample(7),button_raw=180)]
        self.motion = SimpleNamespace(**{k:{s:multiprocessing.RawValue("I",0) for s in ("left","right")}
                                         for k in ("interrupts","ack")})
        self.g = ReturnGuard(self.motion, "right")
        self.st = dict(yam=dict(sequence=0),command=[0]*7)
        self.last = sample(0)

    def tick(self):
        self.st["yam"]["sequence"]+=1
        return self.g.check(self.leader, self.last, self.st, [0]*7)

    def test_button_gap_recovery_and_relock(self):
        from session import return_blocked
        self.assertFalse(self.tick())
        self.assertEqual(self.st["button"],"locked")
        self.assertFalse(self.tick())
        self.assertEqual(self.st["return_reason"],"feedback")
        for ready in (False,False,True):
            self.assertFalse(self.tick())
            self.assertEqual(self.st["return_ready"],ready)
        self.assertTrue(return_blocked(self.motion))
        self.motion.ack["right"].value=1
        self.assertTrue(self.tick())
        self.assertFalse(self.tick())
        self.assertTrue(return_blocked(self.motion))
        self.assertEqual(self.g.counter.value,2)
        self.leader.send.assert_not_called()

    def test_duplicate_during_return_requires_new_confirmation(self):
        from leader import read_frames
        from test_runtime import reply
        from session import return_blocked
        from unittest.mock import Mock
        self.leader.read.side_effect = lambda: read_frames(bytearray(reply(4,0)*2),range(8),{})
        self.assertFalse(self.tick())
        self.assertTrue(return_blocked(self.motion))
        self.assertFalse(self.st["return_ready"])
        self.leader.read.side_effect = OSError("Serial disconnected")
        self.assertFalse(self.tick())
        self.leader.read.side_effect = [sample(n) for n in range(4)]
        for _ in range(3):
            self.assertFalse(self.tick())
        self.assertTrue(self.st["return_ready"])
        self.assertTrue(return_blocked(self.motion))
        self.motion.ack["right"].value = self.g.counter.value
        self.assertTrue(self.tick())

    def test_malformed_reply_does_not_hide_hardware_fault(self):
        from session import read_live, LeaderReadFault
        from leader import BadLeaderReply, Gap
        self.leader.read.side_effect = BadLeaderReply("bad data",duplicate=5)
        with self.assertRaises(LeaderReadFault):
            read_live(self.leader,self.st)
        self.assertEqual(self.st["last_duplicate_id"],5)
        self.leader.read.side_effect = Gap([7])
        with self.assertRaises(Gap) as caught:
            read_live(self.leader,self.st)
        self.assertEqual(caught.exception.missing,[7])
        self.leader.read.side_effect = RuntimeError("identity changed")
        with self.assertRaisesRegex(RuntimeError,"identity changed"):
            read_live(self.leader,self.st)

    def test_tracking_fault_during_return_wait_still_aborts(self):
        self.st["command"][0]=1.
        with self.assertRaisesRegex(RuntimeError, "not tracking"):
            self.tick()

    def test_unlocked_levels_are_equivalent_only_for_return(self):
        from session import read_return_input
        self.leader.read.side_effect=[dict(sample(1),button_raw=90)]
        read_return_input(self.leader,self.last)

    def test_startup_gap_requires_new_stable_capture(self):
        from leader import Gap
        from session import startup_capture
        from unittest.mock import Mock
        leader=Mock(stats={})
        leader.read.side_effect=[Gap([7])]+[sample(i) for i in range(1,19)]
        self.assertEqual(startup_capture(leader,lambda:False,first=True)["source_id"],18)
        self.assertEqual(leader.stats["startup_recoveries"],1)

    def test_startup_cancel_and_identity_errors_are_not_retried(self):
        from session import startup_capture
        from unittest.mock import Mock
        leader=Mock()
        leader.read.side_effect=ValueError("Duplicate ID")
        with self.assertRaises(ValueError):
            startup_capture(leader,lambda:False,first=True)
        with self.assertRaises(RuntimeError):
            startup_capture(leader,lambda:True,first=True)
        self.assertEqual(leader.read.call_count,1)
