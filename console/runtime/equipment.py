"""Pairing, ownership and live status for Evolution Tech ET-102M."""

import contextlib
import fcntl
import hashlib
import json
import math
import os
import re
import select
import socket
from statistics import median
import struct
import subprocess
import tempfile
import time
import xml.etree.ElementTree as ET
from pathlib import Path

from leader import MODES, Gap, Leader
from mapping import aligned, build_mapping, pose_rows, vector

ROOT = Path(__file__).resolve().parent
STATE = Path.home() / ".local/state/evolution-tech"
CONFIG = Path.home() / ".config/evolution-tech/hd.json"
STATUS = STATE / "hd-status.json"
STOP = STATE / "STOP"
SIDES = ("left", "right")
XML = ROOT / "vendor/i2rt/robot_models/arm/yam/v1/yam.xml"
model = ET.parse(XML)
LIMITS = [
    list(map(float, model.find(f".//joint[@name='joint{i}']").get("range").split()))
    for i in range(1, 7)
]


def save(path, data):
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode="w", dir=path.parent, delete=False) as temp:
        json.dump(data, temp, allow_nan=False, indent=2)
    os.replace(temp.name, path)


def report(mode, state, sides):
    save(STATUS, dict(schema=1, timestamp=time.time(), stamp=time.monotonic(),
                      session=os.environ.get("ET_SESSION_ID", ""), mode=mode, state=state, sides=sides))


@contextlib.contextmanager
def lock(path):
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with os.fdopen(os.open(path, os.O_NOFOLLOW | os.O_CREAT | os.O_RDWR, 0o600), "r+") as f:
        try:
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise RuntimeError("Hardware busy. Stop the other session before starting.")
        yield


def inventory():
    ports = {}
    for p in Path("/dev/serial/by-path").glob("*"):
        if p.is_char_device() and re.fullmatch(r"tty(USB|ACM)\d+", p.resolve().name):
            ports[str(p)] = str(p.resolve())
    cans = {}
    for c in Path("/sys/class/net").glob("*"):
        if (c / "device").exists() and (c / "type").read_text().strip() == "280":
            dev = (c / "device").resolve()
            for parent in (dev, *dev.parents):
                if (parent / "idVendor").exists():
                    serial = parent / "serial"
                    if serial.exists():
                        cans[c.name] = serial.read_text().strip()
                    break
    return ports, cans


def unique_ports(ports):
    """Present one conventional by-path alias per tty, keeping others usable."""
    choices = {}
    for path, tty in sorted(ports.items(), key=lambda item: (len(item[0]), item[0])):
        choices.setdefault(tty, path)
    return {path: tty for tty, path in choices.items()}


def identity(cfg):
    ports, cans = inventory()
    if cfg["port"] not in ports:
        raise ValueError("Paired USB path not present. Check the leader USB or pair again.")
    serial = cfg["can_serial"]
    if not re.fullmatch("[A-Za-z0-9_.-]{2,80}", serial) or list(cans.values()).count(serial) != 1:
        raise ValueError("A unique USB-CAN serial is required. Check cabling and adapter labels.")
    if cfg["button"] not in MODES:
        raise ValueError("Verify the ID 7 board type")
    return ports[cfg["port"]], next(c for c in cans if cans[c] == serial)


def ready_can(channel):
    result = subprocess.check_output(["ip", "-details", "-json", "link", "show", "dev", channel])
    link = json.loads(result)[0]
    data = link["linkinfo"]["info_data"]
    bitrate = data.get("bitrate", data.get("bittiming", {}).get("bitrate"))
    if "UP" not in link["flags"] or bitrate != 1000000 or data.get("state") != "ERROR-ACTIVE":
        raise ValueError(f"{channel} must be UP, ERROR-ACTIVE and 1000000 bit/s")
    for path in Path("/proc/net/can").glob("rcvlist_*"):
        for line in path.read_text().splitlines():
            cells = line.split()
            if cells and cells[0] in (channel, "any") and len(cells) >= 7:
                raise RuntimeError(f"CAN reader on {channel} or all channels. Close other CAN tools.")


def digest(c):
    content = {
        "contract": "ET-102M.v3" if "follower_reference_deg" in c else "ET-102M.v2",
        "profile": {key: value for key, value in c.items() if key != "verified"},
    }
    return hashlib.sha256(json.dumps(content, sort_keys=True).encode()).hexdigest()


def mapping(cfg, trial):
    return build_mapping(dict(cfg, accepted=(cfg.get("verified") == digest(cfg))), LIMITS, trial)


class UnsteadyCapture(ValueError):
    """A fresh sample could not be captured while the leader was held still."""


HANDLE_POSE_DEG = 12.0
HANDLE_SPREAD_DEG = 3.0


def stable(leader, *, pairing=False):
    if pairing:
        # These are pose estimates only. Never synthesize a live control sample.
        for attempt in range(3):
            arr = [leader.read() for _ in range(18)]
            columns = list(zip(*(vector(v["angles_deg"]) for v in arr)))
            if any(a["button_raw"] is not None and abs(a["button_raw"] - 180) <= 5 for a in arr):
                raise UnsteadyCapture("Release hold before retrying.|请先解除悬停，再重采本步。")
            for i, values in enumerate(columns):
                limit = HANDLE_SPREAD_DEG if i < 6 else 1.0
                if max(values) - min(values) > limit + 1e-9:
                    break
            else:
                angles = [median(col) for col in columns[:6]] + [columns[6][-1]]
                return dict(angles_deg=angles, button_raw=arr[-1]["button_raw"])
        raise UnsteadyCapture(f"Hold ID {i} steady and repeat this step.|请稳住 ID {i}，重采本步。")
    return check_stable_window([leader.read() for _ in range(18)])


class ArmSettling(UnsteadyCapture):
    """Only a moving arm, never a handle or lock fault, can use a sliding retry."""

    def __init__(self, axis, spread, rows):
        self.rows = rows
        super().__init__(f"Leader J{axis+1} still moving ({spread:.2f}°). "
                         f"主臂 J{axis+1} 仍在移动，请稳住后重试。")


def check_stable_window(arr):
    if len(arr) != 18:
        raise ValueError("Incomplete startup observation window")
    if any(a["button_raw"] is not None and abs(a["button_raw"] - 180) <= 5 for a in arr):
        raise UnsteadyCapture("Unlock ID 7 before capturing.")
    columns = list(zip(*(vector(row["angles_deg"]) for row in arr)))
    spans = [max(values)-min(values) for values in columns]
    if spans[6] > 1:
        raise UnsteadyCapture("ID 6 moved during capture. Keep the handle closed. 请合拢手柄。")
    worst = max(range(6),key=spans.__getitem__)
    if spans[worst] > 1:
        raise ArmSettling(worst,spans[worst],arr)
    return arr[-1]


class YAMFeedbackUnavailable(RuntimeError):
    """No complete disabled-motor snapshot was available for preflight."""


def disabled_yam_snapshot(channel):
    """Read seven DaMiao status frames without enabling or commanding a motor."""
    frame = struct.Struct("=IB3x8s")
    position, temperature = [], []
    with socket.socket(socket.AF_CAN, socket.SOCK_RAW, socket.CAN_RAW) as bus:
        bus.bind((channel,))
        bus.settimeout(0.15)
        if select.select([bus], [], [], 0.04)[0]:
            raise YAMFeedbackUnavailable("CAN traffic already present. Finish the other controller session.")
        for sid in range(1, 8):
            # DaMiao refresh-status request. YAM v1 uses feedback IDs motor ID + 16.
            request = bytes((sid, 0, 0xCC, 0, 0, 0, 0, 0))
            bus.send(frame.pack(0x7FF, len(request), request))
            deadline = time.monotonic() + 0.15
            while time.monotonic() < deadline:
                wait = max(0.0, deadline - time.monotonic())
                if not select.select([bus], [], [], wait)[0]:
                    break
                can_id, length, data = frame.unpack(bus.recv(frame.size))
                if can_id != sid + 16 or length != 8 or data[0] & 0x0F != sid:
                    continue
                state = data[0] >> 4
                if state != 0:
                    raise RuntimeError(f"YAM motor {sid} reports state {state:#x}; expected disabled.")
                # DM4340 and DM4310 share the ±12.5 rad feedback range. Mirror
                # the YAM v1 driver's one-turn offset when reading the folded pose.
                angle = int.from_bytes(data[1:3], "big") * 25 / 65535 - 12.5
                if abs(angle) > math.pi:
                    angle -= math.copysign(2 * math.pi, angle)
                position.append(math.degrees(angle))
                temperature.append(max(data[6], data[7]))
                break
            if len(position) != sid:
                raise YAMFeedbackUnavailable(f"No current YAM feedback from motor {sid}.")
    return position, temperature


def pairing_button(config, side, requested=None, change=False):
    """Resolve the mode under the hardware lock before opening the leader."""
    if side not in SIDES or (requested is not None and requested not in MODES):
        raise ValueError("Invalid side or hold button")
    if change and requested is None:
        raise ValueError("Specify --button when changing the hold switch")
    if side not in config:
        return requested if requested is not None else "latching"
    saved = config[side].get("button")
    if change:
        return requested
    if saved not in MODES:
        raise ValueError("Invalid saved hold mode. Explicitly select the installed switch.")
    return saved


def pair(args, config):
    button = pairing_button(config, args.side, args.button, getattr(args, "change_button", False))
    if args.button is not None and args.button != button:
        print(f"Keeping saved mode {button}. To change it, use --change-button with --button.")
    cfg = dict(
        side=args.side,
        port=args.port,
        can_serial=args.can_serial,
        button=button,
        signs=[-1, 1, -1, -1, 1, -1],
        order=list(range(6)),
    )
    tty, channel = identity(cfg)
    for side, other in config.items():
        if side != args.side and (
            os.path.realpath(other["port"]) == tty or other["can_serial"] == args.can_serial
        ):
            raise ValueError("Duplicate channel or leader. Verify physical left/right.")
    print(f"Pairing {args.side} on {tty} and {channel}. No YAM commands. ID 7 mode {button}.")
    with contextlib.closing(Leader(cfg["port"], button)) as leader:
        for step in (
            "CLOSED, arm folded to match YAM zero",
            "comfortably open",
            "fully open",
            "closed again",
        ):
            while True:
                input(f"Keep the arm folded and the handle {step}. Hold steady and press Enter. ")
                try:
                    sample = stable(leader, pairing=True)
                    a = sample["angles_deg"]
                    if "reference_deg" in cfg:
                        rows = pose_rows(cfg["reference_deg"], a, HANDLE_POSE_DEG)
                        for i, row in enumerate(rows):
                            if row["outside"]:
                                detail = (f"J{i+1} (ID {i}) {row['actual']:.1f}° → "
                                          f"{row['target']:.1f}° (Δ {row['delta']:+.1f}°)")
                                raise UnsteadyCapture(
                                    f"{detail}. Move closer to the first pose and retry this step."
                                    f"|{detail}。请靠近第一步姿态，只重采本步。")
                    if len(cfg.get("grip_deg", [])) == 3:
                        if abs(a[6] - cfg["grip_deg"][0]) > 2:
                            raise UnsteadyCapture("Fully close the handle and retry.|请合拢手柄，重采本步。")
                        aligned(cfg, sample, tolerance=HANDLE_POSE_DEG)
                except UnsteadyCapture as exc:
                    print("ET_PAIR_RETRY", str(exc), flush=True)
                    continue
                break
            if "reference_deg" not in cfg:
                cfg.update(reference_deg=a[:6], grip_deg=[])
            if len(cfg["grip_deg"]) < 3:
                cfg["grip_deg"].append(a[6])
            print("Leader IDs 0–6 in degrees", a)
    mapping(cfg, True)
    if (
        input(f"Type {args.side} to replace the pairing and invalidate its previous trial. ")
        != args.side
    ):
        raise ValueError("Pairing cancelled")
    if identity(cfg) != (tty, channel):
        raise RuntimeError("Hardware changed during calibration. Repeat pairing.")
    config[args.side] = cfg
    save(CONFIG, config)
    print("Saved", CONFIG, "Run check, then trial.")


def switch_hint(trace):
    """Read-only check. Assumes two brief taps with a two-second pause.
    A long physical press can mimic a retained level. Never switch live modes.
    """
    if len(trace) < 3 or trace[0][1] or trace[-1][1]:
        return "unclear"
    edges = [trace[0]]
    for (before, _), (now, high) in zip(trace, trace[1:]):
        if not 0 < now - before <= 0.10:
            return "unclear"
        if high != edges[-1][1]:
            edges.append((now, high))
    if len(edges) < 3 or edges[1][0] - edges[0][0] < 0.15 or trace[-1][0] - edges[-1][0] < 0.3:
        return "unclear"
    widths = [end[0] - start[0] for start, end in zip(edges[1::2], edges[2::2])]
    if len(widths) == 1 and widths[0] >= 1.2:
        return "latching"
    if (len(widths) == 2 and all(0.035 <= width <= 0.65 for width in widths)
            and edges[3][0] - edges[2][0] >= 1.0):
        return "momentary"
    return "unclear"


def check(config, seconds):
    traces = {side: [] for side in config}
    stats = {}
    seen_ports = set()
    seen_buses = set()
    with contextlib.ExitStack() as stack:
        leaders = {}
        for side, cfg in config.items():
            tty, channel = identity(cfg)
            if tty in seen_ports or channel in seen_buses:
                raise ValueError("Duplicate left/right USB or CAN assignment")
            seen_ports.add(tty)
            seen_buses.add(channel)
            ready_can(channel)
            mapping(cfg, True)
            leaders[side] = stack.enter_context(contextlib.closing(Leader(cfg["port"], cfg["button"])))
            stats[side] = leaders[side].stats
        deadline, due = time.monotonic() + seconds, 0.0
        while time.monotonic() < deadline:
            for side, leader in leaders.items():
                try:
                    sample = leader.read()
                    if leader.mode != "off":
                        now = time.monotonic()
                        locked = leader.decoder.update(sample["button_raw"], now)
                        traces[side].append((now, leader.decoder.last == 180))
                        stats[side]["button"] = "locked" if locked else "unlocked"
                    stats[side]["state"] = "reading"
                except Gap:
                    stats[side]["state"] = "gap"
                except Exception as exc:
                    stats[side].update(state="error", error=str(exc))
                    report("check", "error", stats)
                    raise
            if time.monotonic() > due:
                report("check", "reading", stats)
                for side, s in stats.items():
                    print(
                        side,
                        s["angles_deg"],
                        "button",
                        s["button"],
                        "missing counts",
                        s["missing_counts"],
                        flush=True,
                    )
                due = time.monotonic() + 0.25
        for s in stats.values():
            s["state"] = "complete" if s["samples"] == s["complete"] else "gap"
        passed = all(s["state"] == "complete" for s in stats.values())
        report("check", "complete" if passed else "gap", stats)
        print(json.dumps(stats, indent=2))
        if not passed:
            raise RuntimeError("Incomplete leader samples. Inspect the indicated link before enabling.")
        for side, trace in traces.items():
            if trace:
                print("ET_SWITCH", side, config[side]["button"], switch_hint(trace), flush=True)
