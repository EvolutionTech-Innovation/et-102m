"""Synthetic, isolated profiles. No device, terminal or live config access."""

import contextlib
import io
import json
import math
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import adaptation
from commissioning import TrialEvidence
from equipment import digest, mapping
import evt
import session


def fixture(side):
    profile = dict(
        side=side,
        port="/dev/serial/by-path/test-" + side,
        can_serial="PRIVATE_SERIAL_" + side,
        button="off" if side == "left" else "momentary",
        reference_deg=[0] * 6,
        grip_deg=[0, 30, 60] if side == "left" else [70, 44, 20],
        signs=[-1, 1, -1, -1, 1, -1],
        order=list(range(6)),
    )
    profile["verified"] = digest(profile)
    return profile


class TestPlan(unittest.TestCase):
    def test_default_and_restart_keep_preferences_without_pairing(self):
        with tempfile.TemporaryDirectory() as t:
            path=Path(t)/"hd.json"
            with patch.object(adaptation,"CONFIG",path), patch.object(adaptation,"inventory",return_value=({},{})):
                empty=adaptation.current_plan()
                self.assertFalse(path.exists())
                for side in ("left","right"):
                    self.assertFalse(empty["sides"][side]["paired"])
                    self.assertEqual(empty["sides"][side]["button"],"latching")
                path.write_text(json.dumps(self.config))
                before=path.read_bytes()
                for _ in range(3):
                    d=adaptation.current_plan()
                    self.assertEqual([d["sides"][s]["button"] for s in ("left","right")],["off","momentary"])
                    self.assertEqual(path.read_bytes(),before)

    def setUp(self):
        self.config = {s: fixture(s) for s in ("left", "right")}
        self.ports = {self.config[s]["port"]: f"/dev/ttyUSB{i}" for i, s in enumerate(self.config)}
        self.cans = {
            "can3": self.config["right"]["can_serial"],
            "can5": self.config["left"]["can_serial"],
        }

    def plan(self, side="auto"):
        return adaptation.plan(self.config, self.ports, self.cans, side)

    def test_failed_recovery_and_next_launch_do_not_rewrite_modes(self):
        import equipment
        self.config["left"]["button"] = "latching"
        self.config["left"]["verified"] = digest(self.config["left"])
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            path = root/"hd.json"
            path.write_text(json.dumps(self.config))
            before = path.read_bytes()
            with (patch.object(evt, "CONFIG", path),
                  patch.object(evt, "STATE", root),
                  patch.object(evt, "STATUS", root/"status.json"),
                  patch.object(equipment, "STATUS", root/"status.json"),
                  patch.object(evt.os, "geteuid", return_value=1000),
                  patch.object(evt, "check_shutdown"),
                  patch.object(evt, "inventory", return_value=(self.ports, self.cans)),
                  patch.object(evt, "restore_links") as links,
                  patch.object(evt, "start", side_effect=[RuntimeError("mock input gap"), None]) as start,
                  patch("builtins.print"),
                  patch("sys.argv", ["evt.py", "adapt", "--run", "--recover"])):
                with self.assertRaisesRegex(RuntimeError, "mock input gap"):
                    evt.main()
                self.assertEqual(path.read_bytes(), before)
                evt.main()
                self.assertEqual(links.call_count, 2)
                self.assertEqual(start.call_count, 2)
                for call in start.call_args_list:
                    self.assertEqual([call.args[1][s]["button"] for s in ("left","right")],
                                     ["latching", "momentary"])
                self.assertEqual(path.read_bytes(), before)

    def test_adapter_reenumeration_and_grip_curves(self):
        result = self.plan()
        self.assertTrue(result["ready"])
        self.assertEqual(result["selected"], ["left", "right"])
        left, right = (result["sides"][s] for s in result["selected"])
        self.assertEqual((left["channel"], right["channel"]), ("can5", "can3"))
        self.assertEqual(left["grip_deg"], [0, 2.4, 30, 60])
        self.assertEqual(right["grip_deg"], [70, 68, 44, 20])
        self.assertEqual(right["grip_target"], [0, 0, 0.7, 1.0])
        for side in ("left", "right"):
            model = mapping(self.config[side], False)
            rec = result["sides"][side]
            for raw, target in zip(rec["grip_deg"], rec["grip_target"]):
                self.assertAlmostEqual(model.map_position([0] * 6 + [math.radians(raw)])[6], target)
        self.cans["can1"] = self.cans.pop("can5")
        self.assertEqual(self.plan("both")["sides"]["left"]["channel"], "can1")

    def test_plan_redaction(self):
        self.config["left"]["reference_deg"] = ["private login"] * 6
        self.config["left"]["button"] = "private login"
        self.cans["private login"] = self.cans.pop("can3")
        result = self.plan()
        self.assertFalse(result["ready"])
        rendered = json.dumps(result, allow_nan=False)
        for s in ("private login", "PRIVATE_SERIAL_", "/dev/", "test-right", "verified_hash"):
            self.assertNotIn(s, rendered)

    def test_no_downgrade_on_missing_left(self):
        self.cans.pop("can5")
        self.assertFalse(self.plan()["ready"])
        self.assertFalse(self.plan("both")["ready"])
        self.assertEqual(self.plan()["selected"], ["left", "right"])
        self.assertTrue(self.plan("right")["ready"])

    def test_single_pair_and_extra_adapters(self):
        self.config.pop("right")
        self.assertFalse(self.plan()["ready"])
        self.assertFalse(self.plan("right")["ready"])
        self.cans.pop("can3")
        self.assertTrue(self.plan()["ready"])
        self.assertEqual(self.plan()["selected"], ["left"])

    def test_swapped_profiles_fail(self):
        self.config["right"], self.config["left"] = self.config["left"], self.config["right"]
        self.assertFalse(self.plan()["ready"])
        self.assertFalse(self.plan("right")["ready"])
        self.assertFalse(self.plan("left")["ready"])

    def test_duplicate_paths_fail(self):
        self.ports[self.config["left"]["port"]] = self.ports[self.config["right"]["port"]]
        self.assertFalse(self.plan()["ready"])
        self.assertFalse(self.plan("right")["ready"])

    def test_duplicate_serial_fails(self):
        self.cans["can7"] = self.cans["can3"]
        self.assertFalse(self.plan()["ready"])
        self.assertIsNone(self.plan()["sides"]["right"]["channel"])

    def test_unverified_fail(self):
        self.config["right"]["grip_deg"][1] = 48
        self.assertFalse(self.plan()["ready"])
        self.assertFalse(self.plan()["sides"]["right"]["verified"])
        self.config["right"]["verified"] = digest(self.config["right"])
        self.assertTrue(self.plan()["ready"])
        self.config["right"]["grip_deg"] = [1, 1, 1]
        self.config["right"]["verified"] = digest(self.config["right"])
        self.assertFalse(self.plan()["ready"])

    def test_unreadable_profile(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "profile.json"
            path.write_text('{"left":')
            with (
                patch.object(adaptation, "CONFIG", path),
                patch.object(adaptation, "inventory", return_value=({}, {})),
            ):
                self.assertFalse(adaptation.current_plan()["ready"])

    def test_only_read_plan_by_default(self):
        output = io.StringIO()
        with (
            patch.object(evt, "current_plan", return_value=self.plan()),
            patch.object(evt, "lock", side_effect=AssertionError("unexpected lock")),
            patch.object(evt, "start", side_effect=AssertionError("unexpected start")),
            patch.object(evt.sys, "argv", ["evt.py", "adapt"]),
            contextlib.redirect_stdout(output),
        ):
            evt.main()
        self.assertTrue(json.loads(output.getvalue())["ready"])

    def test_adapt_run_existing_supervisor(self):
        with tempfile.TemporaryDirectory() as d:
            profile = Path(d) / "profile.json"
            profile.write_text(json.dumps(self.config))
            with (
                patch.object(evt, "CONFIG", profile),
                patch.object(evt, "STATE", Path(d)),
                patch.object(evt, "report"),
                patch.object(evt.os, "geteuid", return_value=1000),
                patch.object(evt, "inventory", return_value=(self.ports, self.cans)),
                patch.object(evt, "start") as start,
                patch("builtins.print"),
                patch.object(evt.sys, "argv", ["evt.py", "adapt", "--run"]),
            ):
                evt.main()
                start.assert_called_once_with(
                    "start",
                    self.config,
                    self.config,
                    expected_channels={"left": "can5", "right": "can3"},
                    recalibrate=False,
                )
                self.cans.pop("can3")
                with self.assertRaises(RuntimeError):
                    evt.main()
                self.assertEqual(start.call_count, 1)

    def test_changed_channel_stops_before_open(self):
        with tempfile.TemporaryDirectory() as d:
            with (
                patch.object(session, "STOP", Path(d) / "STOP"),
                patch.object(session, "identity", return_value=("tty", "can8")),
                patch.object(session, "Leader", side_effect=AssertionError("unexpected open")),
                self.assertRaisesRegex(RuntimeError, "changed"),
            ):
                session.start(
                    "start",
                    self.config,
                    self.config,
                    expected_channels={"left": "can5", "right": "can3"},
                    recalibrate=False,
                )

    def test_clipped_leader_never_counts_as_parked(self):
        model = mapping(self.config["left"], True)
        proof = TrialEvidence(model)
        for seq in range(6):
            leader = [0, -0.4, 0, 0, 0, 0, 0]
            q = model.map_position(leader)
            proof.observe({"position": leader}, q, q, seq, False)
        self.assertFalse(proof.export()["parked"])
        self.assertEqual(proof.export()["hand_phase"], 0)
