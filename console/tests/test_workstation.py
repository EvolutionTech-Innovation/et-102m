"""Loopback-only HTTP tests against a synthetic PTY child. No USB or CAN."""

import fcntl
import http.client
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

import support
import wizard

FIXTURE_PORT = "/dev/serial/by-path/fixture-0"
FIXTURE_CAN = "fixture0001"
DEVICES = {
    "ports": [{"path": FIXTURE_PORT, "tty": "/dev/ttyUSB92"}],
    "cans": [{"channel": "can9", "serial": FIXTURE_CAN, "up": True}],
}

FIXTURE_CODE = """
import sys,time
from pathlib import Path
assert sys.stdin.isatty()
if sys.argv[1]=='check':
    print('fixture read complete')
elif sys.argv[1]=='adapt':
    if input('Type ENABLE to confirm. ') != 'ENABLE':
        sys.exit(7)
    try:
        print('FOLLOWING. Park and support before Ctrl+C. Torque will switch off.',flush=True)
        time.sleep(5)
    except KeyboardInterrupt:
        Path('fixture-stopped').write_text('stopped')
        sys.exit(0)
"""


class Workstation(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.kit = Path(temp.name)
        runtime = self.kit / "runtime"
        python = runtime / ".venv/bin/python"
        python.parent.mkdir(parents=True)
        python.symlink_to(sys.executable)
        shutil.copy2(wizard.ROOT / "wizard.py", self.kit / "wizard.py")
        (runtime / "evt.py").write_text(FIXTURE_CODE)
        for item in (
            patch.object(wizard, "ROOT", self.kit),
            patch.object(wizard, "RUNTIME", runtime),
            patch.object(wizard, "LOCK", self.kit / "hardware.lock"),
            patch.object(wizard, "_devices", return_value=DEVICES),
            patch.object(support, "inventory", return_value=[]),
            patch.object(support, "can_links", return_value=[]),
            patch.object(support, "snapshot", return_value=None),
            patch.object(support, "run_scan", side_effect=AssertionError("No scans")),
        ):
            item.start()
            self.addCleanup(item.stop)
        self.launch()

    def launch(self, **kwargs):
        server = self.server = support.console(0, **kwargs)
        thread = threading.Thread(target=server.serve_forever, args=(0.01,), daemon=True)
        thread.start()
        self.addCleanup(thread.join, 2)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        self.key = {"X-ET-Session": server.token}
        self.post = {
            **self.key,
            "Origin": "http://" + server.host,
            "Content-Type": "application/json",
        }

    def call(self, url="/api/wizard", data=None, headers=None):
        client = http.client.HTTPConnection(self.server.host, timeout=3)
        try:
            body = (
                None
                if data is None
                else (data if isinstance(data, bytes) else json.dumps(data).encode())
            )
            client.request(
                "GET" if data is None else "POST",
                url,
                body=body,
                headers=(self.key if data is None else self.post) if headers is None else headers,
            )
            response = client.getresponse()
            return response.status, json.loads(response.read())
        finally:
            client.close()

    def wait(self, state):
        end = time.monotonic() + 4.0
        while time.monotonic() < end:
            code, data = self.call()
            self.assertEqual(code, 200)
            if data["state"] == state:
                return data
            time.sleep(0.015)
        self.fail(f"expected {state}, got {data}")

    def test_inventory_requires_local_session(self):
        for path in ("/api/devices", "/api/wizard"):
            for headers in (
                {},
                {"X-ET-Session": "bad"},
                dict(self.key, Host="localhost"),
                dict(self.key, Origin="https://other.invalid"),
                {**self.key, "Sec-Fetch-Site": "cross-site"},
            ):
                self.assertEqual(self.call(path, headers=headers)[0], 403)
            self.assertEqual(self.call(path)[0], 200)
        self.assertEqual(self.call("/api/devices")[1]["cans"], DEVICES["cans"])

    def test_strict_json_and_origin(self):
        data = {"action": "check", "side": "both"}
        for missing in ("X-ET-Session", "Origin"):
            headers = dict(self.post)
            headers.pop(missing)
            self.assertEqual(self.call(data=data, headers=headers)[0], 403)
        self.assertEqual(
            self.call(data=data, headers=dict(self.post, Origin="https://other.invalid"))[0], 403
        )
        self.assertEqual(
            self.call(data=data, headers={**self.post, "Content-Type": "text/plain"})[0], 415
        )
        for body in ([], b"{", b" " * 4097):
            self.assertEqual(self.call(data=body)[0], 400)
        self.assertEqual(self.call(data=dict(data, argv=["not-allowed"]))[0], 409)
        self.assertEqual(self.call(data=data)[0], 200)
        self.assertIn("fixture read complete", self.wait("done")["lines"])

    def test_reference_forces_inspection(self):
        reference = {
            "left": dict(port=FIXTURE_PORT, serial=FIXTURE_CAN),
            "right": dict(port="/dev/missing", serial="ADAPTER-MISSING"),
        }
        self.launch(reference=reference)
        code, dev = self.call("/api/devices")
        self.assertTrue(dev["inspection"])
        self.assertEqual(code, 200)
        self.assertEqual(dev["reference"]["left"], dict(leader=True, channel="can9"))
        self.assertEqual(dev["reference"]["right"], dict(leader=False, channel=None))
        for action in ("check", "trial", "pair", "run", "answer", "stop", "cancel"):
            self.assertEqual(self.call(data=dict(action=action, side="left"))[0], 403)
        self.assertEqual(
            self.call("/api/scan", data=dict(confirmed=True, port="x", seconds=2))[0], 403
        )
        self.assertEqual(self.call()[1]["state"], "idle")

    def test_explicit_inspection_refuses_session(self):
        self.launch(inspection=True)
        self.assertEqual(self.call(data=dict(action="check", side="both"))[0], 403)
        self.assertEqual(self.call("/api/scan", data={})[0], 403)

    def test_external_lock_never_touched(self):
        wizard.LOCK.write_text("External session")
        with wizard.LOCK.open("r") as owner:
            fcntl.flock(owner, fcntl.LOCK_EX | fcntl.LOCK_NB)
            self.assertTrue(self.call("/api/devices")[1]["busy"])
            self.assertEqual(self.call(data=dict(action="check", side="right"))[0], 409)
            self.assertEqual(self.call()[1]["state"], "idle")
            with wizard.LOCK.open("r") as other, self.assertRaises(BlockingIOError):
                fcntl.flock(other, fcntl.LOCK_EX | fcntl.LOCK_NB)
        self.assertFalse(self.call("/api/devices")[1]["busy"])
        self.assertEqual(wizard.LOCK.read_text(), "External session")

    def test_http_reconnect_does_not_resume_or_enable_without_confirmation(self):
        _, start = self.call(data=dict(action="run", side="auto"))
        a = self.wait("prompt")
        _, b = self.call()
        self.assertEqual(start["id"], b["id"])
        self.assertEqual(a["prompt"]["nonce"], b["prompt"]["nonce"])
        answer = dict(action="answer", id=start["id"], nonce=a["prompt"]["nonce"], value="ENABLE")
        self.assertEqual(self.call(data=dict(answer, value=""))[0], 409)
        self.assertEqual(self.call(data=answer)[0], 200)
        self.assertEqual(self.call(data=answer)[0], 409)
        self.wait("running")
        self.assertEqual(self.call(data=dict(action="stop", id="another-session"))[0], 409)
        self.assertEqual(self.call(data=dict(action="stop", id=start["id"]))[0], 200)
        self.wait("done")
        self.assertTrue((self.kit / "runtime" / "fixture-stopped").exists())

    @unittest.skipUnless(sys.platform.startswith("linux"), "Linux parent-death contract")
    def test_owner_exit_signals_only_fixture(self):
        # The child here is the no-device fixture above, never the installed CLI.
        helper = """
import wizard,os,time,signal
signal.signal(signal.SIGINT, signal.SIG_IGN)
signal.pthread_sigmask(signal.SIG_BLOCK, {signal.SIGINT})
wizard.LOCK=wizard.ROOT/'hardware.lock'
w=wizard.Wizard()
w.submit(dict(action='run',side='auto'))
deadline=time.monotonic()+4
while time.monotonic()<deadline:
    s=w.status()
    if s['prompt']:
        w.submit(dict(action='answer',id=s['id'],nonce=s['prompt']['nonce'],value='ENABLE'))
    if s['state']=='running':
        os._exit(0)
    time.sleep(.01)
raise AssertionError(s)
"""
        subprocess.run(
            [sys.executable, "-E", "-s", "-B", "-c", helper], cwd=self.kit, timeout=7, check=True
        )
        end = time.monotonic() + 2.0
        marker = self.kit / "runtime" / "fixture-stopped"
        while not marker.exists() and time.monotonic() < end:
            time.sleep(0.025)
        self.assertTrue(marker.exists())
