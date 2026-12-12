"""Isolated reboot and network link tests. No system CAN calls."""
from contextlib import ExitStack
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import can_link
import recovery


class Restart(unittest.TestCase):
    def setUp(self):
        s = ExitStack()
        self.addCleanup(s.close)
        root = Path(s.enter_context(tempfile.TemporaryDirectory()))
        self.net = root / "net"
        self.rx = root / "proc"
        self.rx.mkdir()
        (self.rx / "rcvlist_all").write_text("device\n")
        s.enter_context(patch.object(can_link, "NET", self.net))
        s.enter_context(patch.object(can_link, "RX", self.rx))
        s.enter_context(patch.object(recovery, "LATCH", root / "pending"))
        self.selected = {"left": {"can_serial":"test01"}, "right":{"can_serial":"test02"}}
        self.channels = {"left":"can5", "right":"can4"}
        for i, side in enumerate(self.selected):
            ch = self.net / self.channels[side]
            (ch / 'device').mkdir(parents=True)
            (ch / 'type').write_text("280")
            (ch / 'ifindex').write_text(str(23+i))
            (ch / 'flags').write_text("0" if i else "0x1")
            (ch / 'device/idVendor').write_text("1234")
            (ch / 'device/serial').write_text(self.selected[side]["can_serial"])
        self.iden = s.enter_context(patch.object(recovery, 'identity', side_effect=lambda cfg:
            ("ttyUSB0","can5") if cfg is self.selected["left"] else ("ttyUSB1","can4")))
        self.health = s.enter_context(patch.object(recovery, "ready_can"))
        self.trust = s.enter_context(patch.object(recovery, "trusted_helper"))
        self.process = s.enter_context(patch.object(can_link.subprocess,"run"))
        self.info = s.enter_context(patch.object(can_link.subprocess,"check_output",return_value=
            json.dumps([dict(ifname="can4", ifindex=24, flags=[], linkinfo=dict(info_kind="can"))])))
        self.run_links = lambda: recovery.restore_links(self.selected, self.channels)

    def test_narrow_authorization(self):
        self.run_links()
        args = self.process.call_args.args[0]
        self.assertEqual(args[:2], ["/usr/bin/pkexec","--disable-internal-agent"])
        self.assertEqual(args[-3:], ["can4","test02","24"])
        self.assertIn(str(can_link.INSTALLED),args)
        self.process.reset_mock()
        can_link.bring_up(args[-3:])
        self.process.assert_called_once()
        self.assertEqual(self.process.call_args.args[0],
            [can_link.IP,"link","set","dev","can4","up","type","can","bitrate","1000000"])
        self.assertEqual(self.health.call_count,3)

    def test_healthy_never_reconfigured(self):
        (self.net/"can4/flags").write_text("1")
        self.run_links()
        self.process.assert_not_called()
        self.health.side_effect=RuntimeError("Faulted")
        with self.assertRaises(RuntimeError):
            self.run_links()
        self.process.assert_not_called()

    def test_refuse_rename_or_reader(self):
        (self.net/"can4/ifindex").write_text("26")
        with self.assertRaises(RuntimeError):
            can_link.bring_up(["can4","test02","24"])
        (self.rx/"rcvlist_all").write_text("any 001 002 X Y Z reader\n")
        with self.assertRaises(RuntimeError):
            self.run_links()
        self.process.assert_not_called()

    def test_busy_duplicate_serial_and_invalid_fields(self):
        (self.net/"can5/device/serial").write_text("test02")
        with self.assertRaises(RuntimeError):
            self.run_links()
        for args in ([], ["can4;","test02","24"], ["can4","x/y","24"],
                     ["can4","test02","24"]*2,["can4","test02","0"]):
            with self.assertRaises(ValueError):
                can_link.bring_up(args)
        self.process.assert_not_called()

    def test_replug_during_desktop_approval(self):
        self.process.side_effect = lambda *a, **k:(self.net/"can4/ifindex").write_text("29")
        with self.assertRaisesRegex(RuntimeError,"changed"):
            self.run_links()

    def test_unconfirmed_shutdown_persists(self):
        recovery.latch(self.selected)
        with self.assertRaisesRegex(RuntimeError,"shutdown"):
            self.run_links()
        with self.assertRaises(RuntimeError):
            recovery.latch(self.selected)
        self.process.assert_not_called()
        recovery.clear_latch()
        recovery.check_shutdown()

    def test_refused_authorization(self):
        self.process.side_effect=PermissionError()
        with self.assertRaisesRegex(RuntimeError,"authorization"):
            self.run_links()
        self.process.assert_called_once()
