"""Offline tests only. These tests never open real devices."""

import http.client
import json
import os
import pty
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

import support


def packet(i=0, angle=10, flags=0):
    data = bytes.fromhex("05 1c 16 10") + support.WIRE.pack(
        i, 12100, 50, 0, 0, flags, angle, 0
    )
    return data + bytes([sum(data) & 255])


class Monitor(unittest.TestCase):
    def test_only_monitor_queries(self):
        self.assertEqual(
            support.request(support.IDS),
            bytes.fromhex("12 4c 19 0b 16 01 08 00 01 02 03 04 05 06 07 bd"),
        )
        self.assertEqual(support.request((0,)), bytes.fromhex("12 4c 16 01 00 75"))
        for bad in ((), (7,), (0, 1), (-1,), (15,)):
            self.assertRaises(ValueError, support.request, bad)

    def test_signed_angle(self):
        data = bytes.fromhex(
            "05 1C 16 10 00 DE 2F 1E 00 6F 01 8C 06 00 D4 FF FF FF FF FF 43"
        )
        self.assertEqual(support.decode(data, (0,)), ({0: (-4.4, 12254, 0)}, 0, 0))

    def test_resync_and_duplicates(self):
        bad = packet(2)[:-1] + b"\0"
        data = b"noise" + bad + packet(3) + packet(3) + packet(4)[:20]
        frames, errors, dups = support.decode(data, support.IDS)
        self.assertEqual((list(frames), errors, dups), ([3], 2, 1))

    def test_invalid_reply(self):
        raw = packet(3, -235929599) + packet(8) + packet(4, 3610)
        self.assertEqual(support.decode(raw, support.IDS), ({}, 3, 0))

    def test_offline_missing_group(self):
        def fake(bus, ids):
            return {i: (1.0, 12200, 0) for i in ids if i not in (4, 5, 6)}, 0, 0

        r = support.scan(None, 0, fake)
        self.assertEqual(r["patterns"], [{"missing": [4, 5, 6], "times": 1}])
        self.assertEqual(r["single"], [3] * 4 + [0] * 3)
        self.assertEqual(r["received"], [1] * 4 + [0] * 3 + [1])
        self.assertEqual(r["complete"], 0)
        self.assertIsNone(r["last"][4])

    def test_individual_vs_group(self):
        def fake(bus, ids):
            return {i: (0.0, 12200, 0) for i in ids if len(ids) == 1 or i <= 3}, 0, 0

        r = support.scan(None, 0, fake)
        self.assertEqual(r["single"], [3] * 7)
        self.assertEqual(r["received"], [1] * 4 + [0] * 4)

    def test_pty_loopback(self):
        try:
            import serial
        except ImportError:
            self.skipTest("Install the kit to include virtual serial testing.")
        master, slave = pty.openpty()
        self.addCleanup(os.close, master)
        self.addCleanup(os.close, slave)
        os.set_blocking(master, False)
        with serial.Serial(
            os.ttyname(slave), 1000000, timeout=0.002, write_timeout=0.1, exclusive=True
        ) as bus:

            def handle():
                import select

                if select.select([master], [], [], 1)[0]:
                    wire = os.read(master, 100)
                    if wire == support.request(support.IDS):
                        os.write(
                            master, b"".join(packet(i, angle=-i) for i in range(8))
                        )

            peer = threading.Thread(target=handle)
            peer.start()
            received, errors, dups = support.exchange(bus, support.IDS)
            peer.join()
            self.assertEqual(len(received), 8)
            self.assertEqual(received[6][0], -0.6)
            self.assertEqual((errors, dups), (0, 0))


class SupportApi(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        for name, value in [
            ("STATE", Path(tmp.name)),
            ("inventory", list),
            ("can_links", list),
        ]:
            patch = mock.patch.object(support, name, value)
            patch.start()
            self.addCleanup(patch.stop)
        s = self.server = support.console(0)
        self.addCleanup(s.server_close)
        self.addCleanup(s.shutdown)
        threading.Thread(
            target=s.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True
        ).start()
        self.headers = {"Origin": "http://" + s.host, "X-ET-Session": s.token}

    def req(self, path, body=None, headers=None):
        h = http.client.HTTPConnection(self.server.host, timeout=2)
        try:
            h.request(
                "GET" if body is None else "POST",
                path,
                None if body is None else json.dumps(body),
                headers or {},
            )
            r = h.getresponse()
            return r.status, r.read()
        finally:
            h.close()

    def test_static(self):
        self.assertEqual(self.server.server_address[0], "127.0.0.1")
        for url in ("/", "/guide.html", "/app.js", "/guides.js", "/model/arm.js", "/mark.svg"):
            self.assertEqual(self.req(url)[0], 200)
        for url in (
            "/../support.py",
            "/model/../support.py",
            "/runtime/evt.py",
            "/api/start",
        ):
            self.assertEqual(self.req(url)[0], 404)
        self.assertEqual(self.req("/api/status", headers={"Host": "other"})[0], 403)

    def test_adapt_read_only(self):
        data = dict(schema=1, ready=False, sides={}, issues=[], selected=[])
        with mock.patch.object(support, "adaptation_plan", return_value=data) as get_plan:
            status, body = self.req("/api/adapt")
            self.assertEqual(status, 200)
            self.assertEqual(json.loads(body), data)
            self.assertEqual(self.req("/api/adapt", headers={"Host": "other"})[0], 403)
            self.assertEqual(self.req("/api/adapt", {"run": True}, self.headers)[0], 404)
            get_plan.assert_called_once_with()
        with mock.patch.object(support, "adaptation_plan", side_effect=ValueError("sensitive")):
            status, body = self.req("/api/adapt")
            self.assertEqual(status, 503)
            self.assertNotIn(b"sensitive", body)

    def test_origin_and_confirmation(self):
        data = {"port": "fake", "seconds": 2, "confirmed": True}
        for headers in (
            {},
            {"Origin": self.headers["Origin"]},
            dict(self.headers, Origin="http://other"),
        ):
            self.assertEqual(self.req("/api/scan", data, headers)[0], 403)
        self.assertEqual(
            self.req("/api/scan", dict(data, confirmed=False), self.headers)[0], 400
        )
        self.assertEqual(
            self.req("/api/scan", dict(data, seconds=999), self.headers)[0], 409
        )
        self.assertEqual(self.req("/api/scan", data, self.headers)[0], 409)
        self.assertEqual(self.req("/api/start", data, self.headers)[0], 404)

    def test_snapshot_minimization(self):
        p = support.STATE / "hd-status.json"
        p.write_text("malformed")
        self.assertIsNone(support.snapshot())
        p.write_text(
            json.dumps(
                {
                    "schema": 1,
                    "state": "running",
                    "mode": "start",
                    "timestamp": 12,
                    "sides": {
                        "left": {
                            "samples": 10,
                            "private_path": "excluded",
                            "last_missing_group": [5, 6],
                        }
                    },
                }
            )
        )
        js = json.loads(self.req("/api/status")[1])
        self.assertEqual(
            js["runtime"]["sides"]["left"],
            {"samples": 10, "last_missing_group": [5, 6]},
        )

    def test_owner_conflict(self):
        with support.exclusive_access():
            self.assertRaisesRegex(
                support.CheckProblem, "in use", support.run_scan, "fake", 2
            )

    def test_mock_api(self):
        with mock.patch.object(
            support, "run_scan", return_value={"kind": "scan"}
        ) as scan:
            self.assertEqual(
                self.req(
                    "/api/scan",
                    {"confirmed": True, "seconds": 2, "port": "sim"},
                    self.headers,
                )[0],
                200,
            )
            scan.assert_called_once_with("sim", 2)


if __name__ == "__main__":
    unittest.main()
