"""Distribution-owned, single-purpose CAN bring-up helper. No user imports."""
import json
import os
from pathlib import Path
import re
import subprocess
import sys

IP = "/usr/sbin/ip"
NET = Path("/sys/class/net")
RX = Path("/proc/net/can")
INSTALLED = Path("/opt/evolution-tech/et-102m/kit/runtime/can_link.py")


def check_idle(channel):
    # Linux's per-network CAN receiver table, including cross-channel readers.
    tables = list(RX.glob("rcvlist_*"))
    if not tables:
        raise RuntimeError("Cannot verify SocketCAN ownership.")
    for table in tables:
        for line in table.read_text().splitlines():
            cells = line.split()
            if len(cells) >= 7 and cells[0] in (channel, "any"):
                raise RuntimeError(f"CAN reader on {channel} or all channels. Close other CAN tools.")


def validate(args):
    if len(args) not in (3, 6):
        raise ValueError("Expected one or two paired CAN links.")
    links = list(zip(args[::3], args[1::3], args[2::3]))
    if any(len(set(column)) != len(links) for column in zip(*links)):
        raise ValueError("Duplicate CAN assignment.")
    for channel, serial, ifindex in links:
        if not (re.fullmatch(r"can[0-9]{1,6}", channel)
                and re.fullmatch(r"[A-Za-z0-9_.-]{2,80}", serial)
                and re.fullmatch(r"[1-9][0-9]{0,9}", ifindex)):
            raise ValueError("Invalid CAN identity.")
    return links


def serial_of(path):
    if not (path / "device").exists() or (path / "type").read_text().strip() != "280":
        return None
    dev = (path / "device").resolve(strict=True)
    for parent in (dev, *dev.parents):
        if (parent / 'idVendor').is_file():
            sn = parent / "serial"
            return sn.read_text().strip() if sn.is_file() else None
    return None


def verify(channel, serial, ifindex):
    node = NET / channel
    matches = [n.name for n in NET.iterdir() if serial_of(n) == serial]
    if matches != [channel] or (node / 'ifindex').read_text().strip() != ifindex:
        raise RuntimeError("CAN identity changed. Check the physical pair.")
    check_idle(channel)
    link = json.loads(subprocess.check_output(
        [IP, "-details", "-json", "link", "show", "dev", channel], timeout=3))[0]
    if (link["ifname"] != channel or str(link["ifindex"]) != ifindex
            or link["linkinfo"]["info_kind"] != "can" or "UP" in link["flags"]):
        raise RuntimeError("Only an offline, verified USB-CAN adapter may be brought up.")


def bring_up(args):
    links = validate(args)
    for binding in links:
        verify(*binding)
    for binding in links:
        verify(*binding)
        subprocess.run([IP, "link", "set", "dev", binding[0], "up", "type", "can", "bitrate", "1000000"],
                       check=True, timeout=5, stdin=subprocess.DEVNULL)


if __name__ == "__main__":
    if (not sys.flags.isolated or not sys.flags.no_site or os.geteuid() != 0
            or Path(__file__).resolve() != INSTALLED):
        raise SystemExit("Run through the installed ET-102M app.")
    try:
        bring_up(sys.argv[1:])
    except Exception as exc:
        raise SystemExit(str(exc))
