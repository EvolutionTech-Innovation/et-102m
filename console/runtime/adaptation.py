"""ET-102M adaptive hardware selection. No serial/CAN opens or motion commands."""

import json
import math
import re

from equipment import CONFIG, SIDES, digest, inventory, mapping
from leader import MODES

OPTIONS = ("auto", "both", *SIDES)
PREFLIGHT = [
    "Verify physical sides and support the folded arms.",
    "Check exclusive access, CAN health, 1 Mbit/s, leader reference and closed handle.",
    "Confirm locally with ENABLE before power-up, YAM checks and gripper travel.",
]


def _blank():
    return dict(
        paired=False,
        leader_present=False,
        can_present=False,
        channel=None,
        verified=False,
        button="latching",  # New-side preference only. Still unpaired and unverified.
        grip_deg=[],
        grip_target=[],
        issues=[],
    )


def _grip_profile(cfg):
    # Derive the four control points from the actual commissioning mapping.
    model = mapping(cfg, True)
    deadband, comfort, fraction = model.grip_curve
    span = model.grip_open - model.grip_closed
    grip = [math.degrees(model.grip_closed + p * span) for p in (0.0, deadband, comfort, 1.0)]
    if any(not math.isfinite(x) or abs(x) > 360 for x in grip):
        raise ValueError("Invalid grip range")
    return [round(x, 4) for x in grip], [0.0, 0.0, fraction, 1.0]


def plan(config, ports, cans, side="auto"):
    """Pure, redacted discovery result.

    config is the decoded hd.json object. ports maps by-path aliases to TTYs.
    cans maps Linux interface names to USB adapter serials. Both maps can
    be supplied by equipment.inventory(). No probed value enters an error.
    """
    if side not in OPTIONS:
        raise ValueError("Choose auto, both, left or right.")
    issues = []
    if not isinstance(config, dict) or any(k not in SIDES for k in config):
        issues.append("Invalid pairing file. Restore the correct station profile.")
        config = {}
    if not isinstance(ports, dict) or not isinstance(cans, dict):
        issues.append("Hardware inventory is unavailable.")
        ports, cans = {}, {}
    if side == "auto":
        selected = [s for s in SIDES if s in config]
        if not selected:
            issues.append("No paired arms. Run pair and trial before use.")
        elif len(selected) == 1 and len(cans) > 1:
            issues.append(
                "Multiple CAN adapters with one pairing. Verify the station, then select a side explicitly."
            )
    else:
        selected = list(SIDES) if side == "both" else [side]
    records = {s: _blank() for s in SIDES}
    assigned = {}
    for key, rec in records.items():
        problems = rec["issues"]
        if key not in config:
            problems.append("No pairing stored for this side.")
            continue
        cfg = config[key]
        rec["paired"] = True
        rec["button"] = None
        if not isinstance(cfg, dict):
            problems.append("Invalid pairing. Repeat pair and trial.")
            continue
        bound = cfg.get("side") == key
        if not bound:
            problems.append("Missing or conflicting side binding. Repeat pair and trial.")
        port, serial = cfg.get("port"), cfg.get("can_serial")
        tty = ports.get(port) if isinstance(port, str) and port else None
        rec["leader_present"] = isinstance(tty, str) and bool(tty)
        if not rec["leader_present"]:
            problems.append("Paired leader USB path is absent. Verify its original port.")
        mode = cfg.get("button")
        if mode in MODES:
            rec["button"] = mode
        else:
            problems.append("Invalid lock board profile. Repeat pairing.")
        matches = []
        if isinstance(serial, str) and re.fullmatch("[A-Za-z0-9_.-]{2,80}", serial):
            matches = [c for c, sn in cans.items() if sn == serial]
        rec["can_present"] = bool(matches)
        if not matches:
            problems.append("Paired USB-CAN adapter is missing or its ID is invalid.")
        elif len(matches) > 1:
            problems.append("USB-CAN serial is ambiguous. Isolate the adapters before pairing.")
        elif not isinstance(matches[0], str) or not re.fullmatch("can[0-9]{1,6}", matches[0]):
            problems.append("Expected a standard Linux canN interface.")
        else:
            rec["channel"] = matches[0]
        for kind, value in (("USB path", port), ("leader", tty), ("CAN adapter", serial)):
            if not isinstance(value, str) or not value:
                continue
            previous = assigned.setdefault((kind, value), key)
            if previous != key:
                msg = f"Both sides use the same {kind}. Correct the pairings."
                problems.append(msg)
                records[previous]["issues"].append(msg)
        try:
            rec["grip_deg"], rec["grip_target"] = _grip_profile(cfg)
            if bound and cfg.get("verified") == digest(cfg):
                mapping(cfg, False)
                rec["verified"] = True
            else:
                problems.append("Current pairing has no accepted trial.")
        except (
            KeyError,
            TypeError,
            ValueError,
            OverflowError,
            ArithmeticError,
            IndexError,
            RecursionError,
        ):
            problems.append("Calibration incomplete or invalid. Repeat pair and trial.")
    for key in selected:
        issues.extend(f"{key.capitalize()} — {msg}" for msg in records[key]["issues"])
    return dict(
        schema=1,
        requested=side,
        selected=selected,
        ready=bool(selected) and not issues,
        issues=issues,
        sides=records,
        preflight=list(PREFLIGHT),
    )


def current_plan(side="auto"):
    """Read local profile and Linux enumeration only. Safe for a read-only UI."""
    try:
        data = json.loads(CONFIG.read_text()) if CONFIG.exists() else {}
    except (OSError, ValueError, RecursionError):
        data = None
    try:
        ports, cans = inventory()
    except (OSError, RuntimeError):
        ports, cans = None, None
    return plan(data, ports, cans, side)
