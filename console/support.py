"""ET-102M local support console. Supervised workstation sessions and monitor queries."""

import argparse
import collections
import contextlib
import fcntl
import json
import mimetypes
import os
import re
import secrets
import shutil
import struct
import subprocess
import sys
import termios
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from wizard import Wizard, WizardError

ROOT = Path(__file__).resolve().parent
WEB = ROOT / "web"
STATE = Path.home() / ".local/state/evolution-tech"
WIRE = struct.Struct("<BHHHHBih")
IDS = tuple(range(8))


class CheckProblem(Exception):
    pass


def request(ids):
    if ids == IDS:
        op, data = 0x19, bytes([0x16, 1, 8, *IDS])
    elif len(ids) == 1 and ids[0] in range(7):
        op, data = 0x16, bytes(ids)
    else:
        raise ValueError("Invalid monitor request")
    packet = bytes([0x12, 0x4C, op, len(data)]) + data
    return packet + bytes([sum(packet) & 255])


def decode(raw, ids):
    frames, bad, duplicates, pos = {}, 0, 0, 0
    while True:
        start = raw.find(b"\x05\x1c\x16\x10", pos)
        if start < 0:
            break
        packet = raw[start : start + 21]
        pos = start + 1
        if len(packet) < 21 or (sum(packet[:-1]) & 255) != packet[-1]:
            bad += 1
            continue
        pos = start + 21
        i, mv, _ma, _, _, flags, angle, _turns = WIRE.unpack(packet[4:-1])
        if i not in ids or abs(angle) > 3600:
            bad += 1
            continue
        if i in frames:
            duplicates += 1
        frames[i] = (angle / 10, mv, flags)
    return frames, bad, duplicates


def exchange(bus, ids):
    bus.reset_input_buffer()
    data = request(ids)
    if bus.write(data) != len(data):
        raise CheckProblem("Partial USB write. Check the adapter and cable.")
    deadline = time.monotonic() + 0.022
    buf = bytearray()
    while time.monotonic() < deadline:
        buf.extend(bus.read(min(bus.in_waiting or 1, 512)))
        if len(buf) > 2048:
            raise CheckProblem("Excess traffic. Close other software using this bus.")
    return decode(buf, ids)


def scan(bus, seconds, query=exchange):
    rounds, checksums, duplicates, complete = 0, 0, 0, 0
    counts, samples, flags = [0] * 8, [[] for _ in IDS], [set() for _ in IDS]
    patterns = collections.Counter()
    started = time.monotonic()
    end = started + seconds
    while rounds == 0 or time.monotonic() < end:
        replies, bad, dup = query(bus, IDS)
        rounds += 1
        checksums += bad
        duplicates += dup
        patterns[tuple(i for i in IDS if i not in replies)] += 1
        complete += all(i in replies for i in range(7))
        for i, (deg, mv, state) in replies.items():
            counts[i] += 1
            samples[i].append((deg, mv))
            if state and i != 7:
                flags[i].add(state)
    # Individual requests are a separate test. ID 7 is a panel, not a seventh joint.
    single = [0] * 7
    for _ in range(3):
        for i in range(7):
            r, bad, dup = query(bus, (i,))
            checksums += bad
            duplicates += dup
            single[i] += i in r
            if i in r and r[i][2]:
                flags[i].add(r[i][2])
    return {
        "rounds": rounds,
        "received": counts,
        "single": single,
        "individualRounds": 3,
        "complete": complete,
        "bad": checksums,
        "duplicates": duplicates,
        "patterns": [
            {"missing": list(m), "times": t} for m, t in patterns.most_common() if m
        ],
        "span": [round(max(a)[0] - min(a)[0], 1) if a else None for a in samples],
        "last": [a[-1][0] if a else None for a in samples],
        "min_mv": [
            min(x[1] for x in a) if a and i < 7 else None for i, a in enumerate(samples)
        ],
        "flags": [sorted(a) for a in flags],
        "elapsed": round(time.monotonic() - started, 2),
        "time": time.time(),
        "kind": "scan",
    }


def inventory():
    # Only list USB serial adapters. No port opens and no CAN traffic.
    out, seen = [], set()
    for p in sorted(
        Path("/dev/serial/by-path").glob("*"), key=lambda p: (len(str(p)), str(p))
    ):
        real = p.resolve()
        if (
            real in seen
            or not re.fullmatch("/dev/tty(USB|ACM)[0-9]+", str(real))
            or not real.is_char_device()
        ):
            continue
        try:
            dev = (Path("/sys/class/tty") / real.name / "device").resolve()
            usb = next(a for a in [dev, *dev.parents] if (a / "idVendor").is_file())
            vidpid = ":".join(
                (usb / k).read_text().strip() for k in ["idVendor", "idProduct"]
            )
            if vidpid not in ("1a86:7523", "1a86:5523", "1a86:55d4"):
                continue
            devnum = (usb / "devnum").read_text().strip()
            ident = f"{p}:{os.stat(real).st_ino}:{devnum}"
            seen.add(real)
            out.append(
                {"id": ident, "path": str(p), "tty": real.name, "vidpid": vidpid}
            )
        except (StopIteration, OSError):
            continue
    return out


def can_links():
    links = []
    for p in sorted(Path("/sys/class/net").glob("*")):
        try:
            if (p / "type").read_text().strip() == "280" and (p / "device").exists():
                flags = int((p / "flags").read_text().strip(), 16)
                links.append({"name": p.name, "up": bool(flags & 1)})
        except OSError:
            continue
    return links


@contextlib.contextmanager
def exclusive_access():
    STATE.mkdir(mode=0o700, exist_ok=True, parents=True)
    fd = os.open(STATE / "hardware.lock", os.O_NOFOLLOW | os.O_CREAT | os.O_RDWR, 0o600)
    with os.fdopen(fd, "r+") as f:
        try:
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise CheckProblem(
                "Hardware in use. Read the controller snapshot or stop the active session first."
            )
        yield


def run_scan(port, seconds):
    if type(seconds) is not int or seconds not in (2, 12):
        raise CheckProblem("Choose a 2 or 12 second scan.")
    with exclusive_access():
        device = next((p for p in inventory() if p["id"] == port), None)
        if not device:
            raise CheckProblem(
                "USB connection changed. Refresh the port list and select the leader again."
            )
        if not shutil.which("fuser"):
            raise CheckProblem("Install psmisc to check exclusive port ownership.")
        path = device["path"]
        busy = subprocess.run(
            ["fuser", path], check=False, capture_output=True, timeout=3
        )
        if busy.returncode != 1 or busy.stdout.strip() or busy.stderr.strip():
            raise CheckProblem(
                "Serial ownership unclear or port busy. Close all other serial readers first."
            )
        if not os.access(path, os.R_OK | os.W_OK):
            raise CheckProblem(
                "Serial permission denied. Check dialout membership and sign in again."
            )
        try:
            import serial
        except ImportError:
            raise CheckProblem(
                "Install pyserial 3.5 in your environment and restart the local console."
            )
        try:
            with serial.Serial(
                path, 1000000, timeout=0.002, write_timeout=0.1, exclusive=True
            ) as bus:
                fcntl.ioctl(bus.fileno(), termios.TIOCEXCL)
                try:
                    time.sleep(0.25)
                    if not os.path.samestat(
                        os.stat(path), os.fstat(bus.fileno())
                    ) or not any(
                        p["id"] == port and p["tty"] == device["tty"]
                        for p in inventory()
                    ):
                        raise CheckProblem(
                            "Adapter changed during setup. Refresh the USB list."
                        )
                    return scan(bus, seconds)
                finally:
                    fcntl.ioctl(bus.fileno(), termios.TIOCNXCL)
        except (OSError, serial.SerialException):
            raise CheckProblem(
                "Serial link lost or busy. Check the USB data cable and rescan after reconnecting."
            )


def snapshot():
    try:
        path = STATE / "hd-status.json"
        if path.stat().st_size > 131072:
            return None
        data = json.loads(path.read_text())
        json.dumps(data, allow_nan=False)
        if data.get("schema") != 1 or data.get("mode") not in (
            "check",
            "start",
            "trial",
            "demo",
        ):
            return None
        return {
            "mode": data["mode"],
            "timestamp": data["timestamp"],
            "state": str(data["state"])[:64],
            "sides": {
                side: {
                    k: v
                    for k, v in rec.items()
                    if k
                    in [
                        "state",
                        "received",
                        "missing",
                        "missing_counts",
                        "last_missing_group", "leader_bad_reads", "last_duplicate_id", "last_bad_read",
                        "samples",
                        "angles_deg",
                        "button",
                        "button_history", "button_edges",
                        "trial_reason", "trial_action",
                        "limited_axes",
                        "return_reason", "return_ready", "button_level_deg",
                        "recovered", "startup_recoveries", "startup_settled", "lag_deg", "jaw_request", "jaw_peak", "rate_rad_s",
                        "error",
                        "yam",
                        "tested",
                        "lock_cycles",
                        "hand_phase",
                        "parked",
                        "command",
                    ]
                }
                for side, rec in data["sides"].items()
                if side in ("left", "right")
            },
        }
    except (ValueError, KeyError, TypeError, AttributeError, OSError):
        return None


def adaptation_plan():
    runtime = str(ROOT / "runtime")
    if runtime not in sys.path:
        sys.path.insert(0, runtime)
    from adaptation import current_plan
    return current_plan()


def reference_state(reference, devices):
    """Display previously labelled USB sockets. Never use them to select a control port."""
    if not reference:
        return {}
    sides = {}
    for side in ("left", "right"):
        ref = reference[side]
        names = [c for c in devices["cans"] if c["serial"] == ref["serial"]]
        sides[side] = {
            "leader": any(p["path"] == ref["port"] for p in devices["ports"]),
            "channel": names[0]["channel"] if len(names) == 1 else None,
        }
    return sides


class Workstation(ThreadingHTTPServer):
    def server_close(self):
        try:
            super().server_close()
        finally:
            if hasattr(self, "wizard"):
                self.wizard.close()


class LocalHandler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def reply(self, data, code=200, media="application/json"):
        if not isinstance(data, bytes):
            data = json.dumps(data, allow_nan=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", media)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'self' data: blob:; style-src 'self' 'unsafe-inline'; frame-ancestors 'none'; object-src 'none'; base-uri 'none'",
        )
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(data)

    def valid_host(self):
        return self.headers.get("Host") == self.server.host

    def do_GET(self):
        if not self.valid_host():
            return self.reply({}, 403)
        if self.path.startswith("/api/"):
            origin = self.headers.get("Origin")
            if (origin and origin != "http://" + self.server.host) or self.headers.get(
                "Sec-Fetch-Site", "same-origin"
            ) not in ("same-origin", "none"):
                return self.reply({}, 403)
        if self.path in ("/api/wizard", "/api/devices"):
            if self.headers.get("X-ET-Session") != self.server.token:
                return self.reply({}, 403)
            try:
                if self.path == "/api/wizard":
                    return self.reply(self.server.wizard.status())
                dev = self.server.wizard.devices()
                return self.reply(dict(dev, inspection=self.server.inspection,
                                       reference=reference_state(self.server.reference, dev)))
            except (OSError, ValueError, RuntimeError, ImportError, subprocess.SubprocessError):
                return self.reply({"error": "Workstation unavailable"}, 503)
        if self.path == "/api/adapt":
            try:
                return self.reply(adaptation_plan())
            except (OSError, ImportError, ValueError, RuntimeError):
                return self.reply({"error": "Profile unavailable"}, 503)
        if self.path == "/api/status":
            return self.reply(
                {
                    "ports": inventory(),
                    "can": can_links(),
                    "runtime": snapshot(),
                    "token": self.server.token,
                    "inspection": self.server.inspection,
                }
            )
        rel = "index.html" if self.path == "/" else self.path[1:]
        if rel not in [
            "index.html",
            "style.css",
            "app.js",
            "station.js",
            "guides.js",
            "mark.svg",
            "guide.html",
        ] and not re.fullmatch(
            r"model/[a-zA-Z0-9_.-]+\.(js|bin|glb|wasm|json|svg|png)", rel
        ):
            return self.reply({}, 404)
        p = (WEB / rel).resolve()
        if not p.is_relative_to(WEB) or not p.is_file():
            return self.reply({}, 404)
        return self.reply(
            p.read_bytes(),
            media=mimetypes.guess_type(rel)[0] or "application/octet-stream",
        )

    def do_POST(self):
        if (
            not self.valid_host()
            or self.headers.get("Origin") != "http://" + self.server.host
            or self.headers.get("X-ET-Session") != self.server.token
        ):
            return self.reply({}, 403)
        if self.server.inspection:
            return self.reply({"error": "Inspection only"}, 403)
        if self.path == "/api/wizard":
            if self.headers.get_content_type() != "application/json":
                return self.reply({}, 415)
            try:
                n = int(self.headers["Content-Length"])
                if not 1 <= n <= 4096:
                    return self.reply({}, 400)
                data = json.loads(self.rfile.read(n))
                if not isinstance(data, dict):
                    return self.reply({}, 400)
                return self.reply(self.server.wizard.submit(data))
            except WizardError as exc:
                return self.reply({"error": str(exc)[:350]}, 409)
            except (ValueError, TypeError, KeyError, RecursionError):
                return self.reply({}, 400)
            except (OSError, RuntimeError, ImportError, subprocess.SubprocessError):
                return self.reply({"error": "Session unavailable"}, 503)
        if self.path != "/api/scan":
            return self.reply({}, 404)
        try:
            length = int(self.headers["Content-Length"])
            if not 1 <= length <= 1024:
                return self.reply({}, 400)
            data = json.loads(self.rfile.read(length))
            if data["confirmed"] is not True:
                return self.reply({}, 400)
            result = run_scan(data["port"], data["seconds"])
        except (KeyError, ValueError, TypeError):
            return self.reply({}, 400)
        except CheckProblem as e:
            return self.reply({"error": str(e)}, 409)
        except (OSError, subprocess.SubprocessError):
            return self.reply(
                {
                    "error": "Device check unavailable. Check permissions and USB connections."
                },
                409,
            )
        self.reply(result)


def console(port=8791, *, inspection=False, reference=None):
    server = Workstation(("127.0.0.1", port), LocalHandler)
    server.inspection = bool(inspection or reference is not None)
    server.reference = reference
    server.wizard = Wizard()
    server.host = "127.0.0.1:" + str(server.server_port)
    server.token = secrets.token_hex(24)
    return server


if __name__ == "__main__":
    arg = argparse.ArgumentParser(description=__doc__)
    arg.add_argument("--no-browser", action="store_true")
    arg.add_argument("--port", type=int, default=8791)
    arg.add_argument("--inspect-only", action="store_true",
                     help="Inventory only. Refuse hardware scans and all session commands.")
    arg.add_argument("--reference", type=Path, help="Compare known USB sockets in inspection mode")
    args = arg.parse_args()
    ref = None
    if args.reference:
        ref = json.loads(args.reference.read_text())
        for side in ("left", "right"):
            if not all(isinstance(ref[side][k], str) and ref[side][k] for k in ("port","serial")):
                arg.error("Invalid USB reference")
    with console(args.port, inspection=args.inspect_only, reference=ref) as s:
        url = "http://" + s.host + "/"
        print(
            "Evolution Tech ET-102M support   " + url + "   Ctrl+C to stop", flush=True
        )
        if not args.no_browser:
            webbrowser.open(url)
        try:
            s.serve_forever()
        except KeyboardInterrupt:
            pass
