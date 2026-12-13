"""Run the PTY interface only against an isolated command fixture.

No physical device is opened and all generated files are in TemporaryDirectory.
"""

import ast
import json
from pathlib import Path
import shutil
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

import wizard

PORT = "/dev/serial/by-path/fixture-0"
SERIAL = "fixture-CAN"
DEVICES = dict(
    ports=[dict(path=PORT, tty="/dev/ttyUSB33")], cans=[dict(serial=SERIAL, channel="can8", up=True)]
)
PAIR = dict(action="pair", side="left", port=PORT, serial=SERIAL, button="off")

# For pairing, use the shipping capture routine and feed synthetic samples
# without importing any serial library. The follower is a no-I/O stand-in.
FAKE = r"""
import json
import sys
import time
from pathlib import Path
from types import SimpleNamespace
assert sys.stdin.isatty()
assert not sys.flags.optimize
mode=sys.argv[1]
print("Fixture arguments",json.dumps(sys.argv[1:]),flush=True)
try:
    if mode=='pair':
        import equipment
        equipment.CONFIG=Path(__file__).parent/'paired.json'
        equipment.identity=lambda cfg: ("fixture0","can8")
        class Fake:
            def __init__(self,port,button):
                poses = [(0,0),(0,30),(0,60),(0,0)]
                if button=='latching':
                    poses = [(3.7,0),(7.2,30),(16.0,59),(15.7,60),(-9,0),(7.2,3),(7.2,0)]
                self.samples=iter(x for x in poses for _ in range(18))
            def read(self):
                return dict(angles_deg=[0.]*5+list(next(self.samples)),button_raw=None)
            def close(self):
                pass
        equipment.Leader=Fake
        equipment.pair(SimpleNamespace(side=sys.argv[2],port=sys.argv[4],can_serial=sys.argv[6],button=sys.argv[8]),{})
    elif mode=="check":
        print("Read only",flush=True)
        time.sleep(.04)
    elif mode in ("trial","adapt"):
        if mode=="trial" and sys.argv[3]=="left":
            rows=[dict(actual=0.0,target=0.0,delta=0.0,outside=False) for _ in range(6)]
            rows[4]=dict(actual=-1.3,target=2.4,delta=-3.7,outside=True)
            print("ET_ALIGN "+json.dumps(dict(rows=rows,close=False)),flush=True)
            while True:
                time.sleep(.03)
        if input('Type ENABLE to confirm. ')!='ENABLE':
            sys.exit(3)
        print('FOLLOWING. Park and support before Ctrl+C. Torque will switch off.',flush=True)
        try:
            while True:
                time.sleep(.03)
        except KeyboardInterrupt:
            print('Fixture normal shutdown complete',flush=True)
        if mode=='trial':
            reply=input('All joints, signs, grip, hold, left/right and shutdown verified? Type PASS. ')
            if not reply:
                print('Fixture rejected',flush=True)
                sys.exit(0)
            if reply!='PASS':
                sys.exit(4)
            print('Fixture accepted',flush=True)
except KeyboardInterrupt:
    sys.exit(130)
"""


class WizardTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.kit = Path(tmp.name)
        self.runtime = self.kit / "runtime"
        py = self.runtime / ".venv/bin/python"
        py.parent.mkdir(parents=True)
        py.symlink_to(sys.executable)
        self.script = self.runtime / "evt.py"
        self.script.write_text(FAKE)
        shutil.copy2(wizard.ROOT / "wizard.py", self.kit / "wizard.py")
        for name in ("leader.py", "mapping.py", "equipment.py"):
            shutil.copy2(wizard.RUNTIME / name, self.runtime / name)
        path = self.runtime / "vendor/i2rt/robot_models/arm/yam/v1/yam.xml"
        path.parent.mkdir(parents=True)
        shutil.copy2(wizard.RUNTIME / path.relative_to(self.runtime), path)
        for item in (
            patch.object(wizard, "ROOT", self.kit),
            patch.object(wizard, "RUNTIME", self.runtime),
            patch.object(wizard, "LOCK", self.kit / "hardware.lock"),
            patch.object(wizard, "_devices", return_value=DEVICES),
        ):
            item.start()
            self.addCleanup(item.stop)
        self.w = wizard.Wizard()
        self.addCleanup(self.w.close)

    def wait(self, state=None, key=None):
        until = time.monotonic() + 5
        while time.monotonic() < until:
            snap = self.w.status()
            if key and (snap["prompt"] or {}).get("key") == key:
                return snap
            if state is not None and snap["state"] == state:
                return snap
            if not snap["active"]:
                break
            time.sleep(0.01)
        self.fail(f"Expected {state} or {key}, received {snap}")

    def answer(self, key, value):
        snap = self.wait(key=key)
        return self.w.submit(
            dict(action="answer", id=snap["id"], nonce=snap["prompt"]["nonce"], value=value)
        )

    def test_handle_pairing_retries_only_the_current_step(self):
        self.w.submit(dict(PAIR, button="latching"))
        self.answer("closed", "")
        self.answer("comfort", "")  # Real J6 3.7 -> 7.2 regression
        snap = self.wait(key="open")
        self.answer("open", "")
        retry = self.wait(key="open")
        self.assertIn("J6", retry["prompt"]["retry"]["zh"])
        self.assertNotEqual(snap["prompt"]["nonce"], retry["prompt"]["nonce"])
        with self.assertRaises(wizard.WizardError):
            self.w.submit(dict(action="answer", id=snap["id"], nonce=snap["prompt"]["nonce"], value=""))
        self.answer("open", "")
        self.answer("reclose", "")
        self.assertIn("J6", self.wait(key="reclose")["prompt"]["retry"]["en"])
        self.answer("reclose", "")
        self.assertIn("handle", self.wait(key="reclose")["prompt"]["retry"]["en"])
        self.answer("reclose", "")
        self.wait(key="save")
        self.assertFalse((self.runtime / "paired.json").exists())
        self.answer("save", "left")
        self.wait("done")
        row = json.loads((self.runtime / "paired.json").read_text())["left"]
        self.assertEqual(row["reference_deg"][5], 3.7)
        self.assertEqual(row["grip_deg"], [0, 30, 60])

    def test_real_calibration_prompts(self):
        self.assertTrue(self.w.devices()["installed"])
        self.w.submit(PAIR)
        for key in ("closed", "comfort", "open", "reclose"):
            self.answer(key, "")
        with self.assertRaises(wizard.WizardError):
            self.answer("save", "right")
        self.answer("save", "left")
        self.wait("done")
        record = json.loads((self.runtime / "paired.json").read_text())
        self.assertEqual(record["left"]["grip_deg"], [0.0, 30.0, 60.0])
        self.assertNotIn("verified", record["left"])

    def test_reference_renewal_only_for_explicit_single_trial(self):
        for action in ("check", "run", "restart", "trial"):
            with self.assertRaises(wizard.WizardError):
                wizard._arguments(dict(action=action, side="both", reference="renew"))
        self.assertEqual(wizard._arguments(dict(action="trial", side="left", reference="renew")),
                         ["trial", "--side", "left", "--recalibrate-yam"])
        self.assertEqual(wizard._arguments(dict(action="trial", side="right")), ["trial", "--side", "right"])

    def test_pair_mode_change_is_explicit(self):
        self.assertNotIn("--change-button", wizard._arguments(PAIR))
        self.assertIn("--change-button", wizard._arguments(dict(PAIR, change_button="yes")))
        for flag in [False, "no", "true", ""]:
            with self.assertRaises(wizard.WizardError):
                wizard._arguments(dict(PAIR, change_button=flag))

    def test_hold_mode_override_is_trial_only(self):
        self.assertEqual(wizard._arguments(dict(action="trial", side="left", hold="latching")),
                         ["trial", "--side", "left", "--hold-mode", "latching"])
        for action, side, hold in [("trial", "left", "off"), ("trial", "both", "latching"),
                                   ("restart", "left", "momentary"), ("run", "left", "latching")]:
            with self.assertRaises(wizard.WizardError):
                wizard._arguments(dict(action=action, side=side, hold=hold))

    def test_fixed_check(self):
        self.w.submit(dict(action="check", side="both"))
        result = self.wait("done")
        self.assertIn('["check", "--side", "both", "--seconds", "15"]', result["lines"][0])

    def test_trial_reload_stop_and_confirm(self):
        self.w.submit(dict(action="trial", side="right"))
        snap = self.wait(key="enable")
        self.assertEqual(snap["prompt"]["nonce"], self.w.status()["prompt"]["nonce"])
        with self.assertRaises(wizard.WizardError):
            self.answer("enable", "ENABLE\nPASS")
        self.answer("enable", "ENABLE")
        self.wait("running")
        self.w.submit(dict(action="stop", id=snap["id"]))
        self.wait(key="pass")
        self.assertFalse(self.w.stopping)
        self.assertEqual(self.w.stop_at, 0)
        with self.assertRaises(wizard.WizardError):
            self.w.submit(
                dict(action="answer", id=snap["id"], nonce=snap["prompt"]["nonce"], value="PASS")
            )
        self.answer("pass", "PASS")
        self.assertIn("Fixture accepted", self.wait("done")["lines"])

    def test_alignment_has_no_enable_prompt_and_can_cancel(self):
        self.w.submit(dict(action="trial", side="left"))
        snap = self.wait("aligning")
        self.assertEqual(snap["alignment"]["rows"][4]["delta"], -3.7)
        self.assertTrue(snap["alignment"]["rows"][4]["outside"])
        self.assertIsNone(snap["prompt"])
        with self.assertRaises(wizard.WizardError):
            self.w.submit(dict(action="answer", id=snap["id"], nonce="0" * 32, value="ENABLE"))
        self.w.submit(dict(action="cancel", id=snap["id"]))
        self.assertIsNone(self.wait("cancelled")["alignment"])

    def test_cancel_trial_never_accepts(self):
        self.w.submit(dict(action="trial", side="right"))
        self.answer("enable", "ENABLE")
        snap = self.wait("running")
        self.w.submit(dict(action="cancel", id=snap["id"]))
        lines = self.wait("cancelled")["lines"]
        self.assertIn("Fixture rejected", lines)
        self.assertNotIn("Fixture accepted", lines)

    def test_cancel_at_pass_prompt_rejects(self):
        self.w.submit(dict(action="trial", side="right"))
        self.answer("enable", "ENABLE")
        snap = self.wait("running")
        self.w.submit(dict(action="stop", id=snap["id"]))
        self.wait(key="pass")
        self.w.submit(dict(action="cancel", id=snap["id"]))
        lines = self.wait("cancelled")["lines"]
        self.assertIn("Fixture rejected", lines)
        self.assertNotIn("Fixture accepted", lines)

    def test_adapt_reject_parallel_and_stale_controls(self):
        self.w.submit(dict(action="run", side="auto"))
        snap = self.wait(key="enable")
        self.assertTrue(self.w.devices()["busy"])
        for body in (dict(action="cancel", id="old-session"), dict(action="run", side="right"), PAIR):
            with self.assertRaises(wizard.WizardError):
                self.w.submit(body)
        self.answer("enable", "ENABLE")
        self.wait("running")
        self.w.submit(dict(action="stop", id=snap["id"]))
        result = self.wait("done")
        self.assertIn('["adapt", "--side", "auto", "--run"]', result["lines"][0])
        self.assertIn("Fixture normal shutdown complete", result["lines"])

    def test_paused_trial_separate_actions(self):
        from unittest.mock import Mock
        w = self.w
        w.action, w.side, w.id = "trial", "left", "trial-test"
        w.state = "running"
        w.active = w.enabled = True
        w.child = Mock()
        w.child.poll.return_value = None
        try:
            w._capture(wizard.PAUSE + "\n")
            self.assertEqual(w.state, "paused")
            def issue(action, token, button):
                row = dict(state="paused", button=button, trial_action=action, trial_reason="ready")
                data = dict(schema=1, mode="trial", state="paused", session=w.id, sides=dict(left=row),
                            timestamp=time.time(), stamp=time.monotonic())
                (self.kit / "hd-status.json").write_text(json.dumps(data))
                import support
                with patch.object(support, "STATE", self.kit):
                    self.assertEqual(support.snapshot()["sides"]["left"], row)
                w._capture(f"ET_CONTROL {action} {token}\n")
                return dict(action=action, value=action.upper(), id=w.id, nonce=token)
            with patch.object(wizard.os, "write", side_effect=lambda fd, data: len(data)) as sent:
                old = issue("unlock", "a"*32, "missing")
                with self.assertRaises(wizard.WizardError):
                    w.submit(old)
                old = issue("unlock", "b"*32, "locked")
                w.submit(old)
                w._capture("ET_CONTROL clear\nET_TRIAL_RECHECK\n")
                self.assertEqual(w.state, "paused")
                request = issue("park", "c"*32, "unlocked")
                with self.assertRaises(wizard.WizardError):
                    w.submit(old)
                w.submit(request)
                w._capture("ET_CONTROL clear\nET_PARKING\n")
                self.assertEqual(w.state, "parking")
                self.assertEqual(sent.call_count, 2)
        finally:
            w.active, w.child = False, None

    def test_paused_requires_stop_and_does_not_resume(self):
        self.script.write_text(
            FAKE.replace(
                "        try:\n            while True:",
                f"        print({wizard.PAUSE!r}, flush=True)\n"
                f"        print({wizard.FOLLOWING!r}, flush=True)\n"
                "        try:\n            while True:",
            )
        )
        self.w.submit(dict(action="run", side="right"))
        self.answer("enable", "ENABLE")
        snap = self.wait("paused")
        self.assertTrue(snap["active"])
        self.w.submit(dict(action="stop", id=snap["id"]))
        stopped = self.wait("error")
        self.assertFalse(stopped["active"])
        self.assertIn("Torque may be off", stopped["error"])
        self.assertNotIn("Targets frozen", stopped["error"])

    def test_expiry_never_enables(self):
        with patch.dict(wizard.EXPIRY, enable=0.12):
            self.w.submit(dict(action="run", side="right"))
            self.wait(key="enable")
            result = self.wait("error")
            self.assertIn("expired", result["error"])
            self.assertNotIn(wizard.FOLLOWING, result["lines"])

    def test_nonzero_exit_and_no_restart(self):
        self.script.write_text("import sys\nsys.exit('Fixture: fault')")
        self.w.submit(dict(action="trial", side="left"))
        failure = self.wait("error")
        self.assertIn("fault", failure["error"])
        self.assertFalse(failure["active"])

    def test_whitelist(self):
        for value in (
            dict(action="exec", side="both"),
            dict(action="run", side="other"),
            dict(action="trial", side="both"),
            dict(PAIR, button="unknown"),
            dict(PAIR, serial="anything"),
            dict(PAIR, port=PORT + "\nx"),
            dict(action="check", side="both", argv=[]),
            dict(action="answer", value="ENABLE"),
        ):
            with self.assertRaises(wizard.WizardError):
                self.w.submit(value)
        self.assertEqual(self.w.status()["state"], "idle")

    def test_service_shutdown(self):
        self.w.submit(dict(action="run", side="left"))
        self.answer("enable", "ENABLE")
        self.wait("running")
        self.w.close()
        self.assertIn("Fixture normal shutdown complete", self.wait("cancelled")["lines"])


class LeaderShift(unittest.TestCase):
    def test_scoped_notices(self):
        w = wizard.Wizard()
        w.action, w.side, w.state = "trial", "left", "working"
        def event(side="left", joint=2, delta=3.5, phase="moving"):
            w._capture("ET_LEADER_SHIFT "+json.dumps(dict(side=side, joint=joint, degrees=delta, phase=phase))+"\n")
        event()
        w.enabled = True
        event("right")
        event(delta=float('nan'))
        event(joint=7)
        event(phase="park")
        w._capture("ET_LEADER_SHIFT bad\n")
        self.assertFalse(w.status()["leader_shift"])
        event()
        event(phase="steady",delta=2)
        self.assertEqual(w.status()["leader_shift"]["left"],dict(joint=2, degrees=3.5, phase="steady"))
        self.assertEqual(w.state,"working")
        w._capture(wizard.FOLLOWING+"\n")
        self.assertTrue(w.status()["leader_shift"])
        with patch("wizard._clock", return_value=w.shift_until+1):
            self.assertFalse(w.status()["leader_shift"])
        w._reset()
        self.assertFalse(w.status()["leader_shift"])

class FixedPrompts(unittest.TestCase):
    def test_native_enable_and_pass_match(self):
        ast_data = ast.parse((wizard.RUNTIME / "session.py").read_text())
        strings = {
            node.value
            for node in ast.walk(ast_data)
            if isinstance(node, ast.Constant) and isinstance(node.value, str)
        }
        for _, prompt, _ in wizard._prompts("trial", "left"):
            self.assertIn(prompt, strings)
        self.assertIn(wizard.FOLLOWING, strings)
        self.assertIn(wizard.PAUSE, strings)
