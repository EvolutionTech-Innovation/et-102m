#!/usr/bin/env python3
"""Evolution Tech ET-102M · 6+1 DoF Leader Arm · HD"""

import argparse
import json
import math
import os
import sys
import time

from adaptation import OPTIONS, current_plan, plan
from equipment import (
    unique_ports,
    CONFIG,
    SIDES,
    STATE,
    STOP,
    check,
    inventory,
    lock,
    mapping,
    pair,
    report,
    STATUS,
)
from leader import MODES, Button, Gap, status
from mapping import FollowerTarget
from session import start
from recovery import check_shutdown, restore_links


def demo(sim=False):
    """Exercise movement, hold/unlock and a lost frame without opening any device."""
    cfg = dict(
        reference_deg=[0] * 6,
        grip_deg=[0.0, 30.0, 60.0],
        order=list(range(6)),
        signs=[-1, 1, -1, -1, 1, -1],
    )
    target = FollowerTarget(mapping(cfg, True), [0] * 7)
    button = Button("momentary")
    robot = None
    if sim:
        import numpy as np
        from i2rt.robots.get_robot import get_yam_robot

        robot = get_yam_robot(sim=True, zero_gravity_mode=False)
    base = target.t
    history = []
    try:
        for i in range(151):
            now = base + i * 0.01
            locked = button.update(180 if i in (45, 46, 85, 86) else 0, now)
            if i == 102:
                target.missing(Gap([4, 5, 6, 7]), now)
                continue
            x = math.sin(i * math.pi / 150)
            sample = dict(
                timestamp_ns=time.time_ns(),
                source_id=i,
                position=[-0.06 * x, 0.08 * x, -0.05 * x, 0, 0, 0, 0.7 * x],
            )
            q = target.step(sample, locked, now)
            if q is None:
                continue
            history.append((i, q, locked))
            if sim:
                robot.command_joint_pos(np.asarray(q, dtype=float))
                time.sleep(0.01)
            if i in (0, 45, 85, 105, 150):
                print(f"{i:03d} {'HOLD' if locked else 'LIVE'}", [round(v, 3) for v in q])
        if sim:
            measured = robot.get_joint_pos()
            if len(measured) != 7 or not np.all(np.isfinite(measured)):
                raise RuntimeError("Invalid simulation output")
            print("MuJoCo final angles and grip", measured.round(3).tolist())
    finally:
        if robot:
            robot.close()
    if (
        history[45][1][:6] != history[84][1][:6]
        or not history[45][2]
        or history[85][2]
        or len(history) != 148
    ):
        raise RuntimeError("Demo failed")
    print("Offline demo passed. No devices opened.")
    return history


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="mode", required=True)
    sub.add_parser("demo", help="Offline self-test").add_argument(
        "--sim", action="store_true", help="Run the MuJoCo follower"
    )
    sub.add_parser("inventory", help="List Linux USB paths and CAN serials without opening devices")
    p = sub.add_parser(
        "adapt",
        help="Resolve paired leaders and YAM adapters, read-only by default",
        description="Use each verified local calibration and resolve YAM by USB-CAN serial. Default mode only shows a plan. No motors start without --run and local ENABLE.",
        allow_abbrev=False,
    )
    p.add_argument(
        "--side",
        choices=OPTIONS,
        default="auto",
        help="auto requires every paired side. Specify left or right for intentional single-side use.",
    )
    p.add_argument(
        "--run",
        action="store_true",
        help="Request the standard physical preflight and ENABLE prompt. Grippers will cycle.",
    )
    p.add_argument("--recover", action="store_true", help="Restore offline paired CAN links before an attended start.")
    p = sub.add_parser("pair", help="Capture leader references and handle endpoints")
    p.add_argument("side", choices=SIDES)
    p.add_argument("--port", required=True)
    p.add_argument("--can-serial", required=True)
    p.add_argument("--button", choices=MODES,
                   help="First pairing defaults to latching. A paired side keeps its saved mode.")
    p.add_argument("--change-button", action="store_true",
                   help="Explicitly replace the saved switch mode with --button on this side.")
    for mode, label in [
        ("check", "Read leaders only and inspect Linux CAN configuration"),
        ("trial", "Enable a physical arm for commissioning"),
        ("start", "Enable verified pairs"),
    ]:
        p = sub.add_parser(mode, help=label)
        p.add_argument("--side", choices=SIDES if mode == "trial" else (*SIDES, "both"), required=True)
        if mode == "trial":
            p.add_argument("--hold-mode", choices=("latching", "momentary"),
                           help="Test a fitted switch type. Commit only after PASS.")
            p.add_argument("--recalibrate-yam", action="store_true",
                           help="Re-measure only this follower reference. Requires witnessed PASS.")
        if mode == "check":
            p.add_argument("--seconds", type=int, default=8)
    sub.add_parser("stop", help="Request normal torque-off. Park and support all equipment first.")
    args = parser.parse_args()
    if args.mode == "demo":
        demo(args.sim)
        return
    if args.mode == "inventory":
        ports, cans = inventory()
        print(
            json.dumps(dict(leader_candidates=unique_ports(ports), can_adapter_serials=cans), indent=2)
        )
        return
    if args.mode == "adapt" and args.recover and not args.run:
        parser.error("--recover requires --run")
    if args.mode == "adapt" and not args.run:
        print(json.dumps(current_plan(args.side), indent=2, ensure_ascii=False))
        return
    if args.mode == "stop":
        STATE.mkdir(mode=0o700, parents=True, exist_ok=True)
        STOP.touch()
        print("Stop requested. Wait for supervisor shutdown messages and physically verify torque off.")
        return
    if os.geteuid() == 0 or not __debug__:
        raise RuntimeError("Use the normal desktop account with Python assertions enabled.")
    with lock(STATE / "hardware.lock"):
        config = json.loads(CONFIG.read_text()) if CONFIG.exists() else {}
        if args.mode == "pair":
            pair(args, config)
            return
        if args.mode in ("start", "trial", "adapt"):
            check_shutdown()
        channels = None
        if args.mode == "adapt":
            preview = plan(config, *inventory(), side=args.side)
            print(json.dumps(preview, indent=2, ensure_ascii=False))
            if not preview["ready"]:
                raise RuntimeError("Resolve the adaptive plan issues before starting.")
            sides = preview["selected"]
            channels = {s: preview["sides"][s]["channel"] for s in sides}
            args.mode = "start"
        else:
            sides = SIDES if args.side == "both" else (args.side,)
        if any(side not in config for side in sides):
            raise ValueError("Run pair for every selected side first.")
        selected = {s: config[s] for s in sides}
        if args.mode == "trial" and args.hold_mode is not None:
            original = selected[args.side]
            if original["button"] not in ("latching", "momentary"):
                raise ValueError("Pair the installed button board before changing its mode")
            # Temporary profile: invalidate approval on the original when enabling.
            selected[args.side] = dict(original, button=args.hold_mode)
        if getattr(args, "recover", False):
            restore_links(selected, channels)
            if json.loads(CONFIG.read_text()) != config:
                raise RuntimeError("Pairing changed. Review your connections before restarting.")
        preflight = {side: status(cfg["button"]) for side, cfg in selected.items()}
        report(args.mode, "preflight", preflight)
        try:
            if args.mode == "check":
                if not 1 <= args.seconds <= 600:
                    raise ValueError("Choose 1–600 seconds")
                check(selected, args.seconds)
            else:
                start(args.mode, selected, config, expected_channels=channels,
                      recalibrate=getattr(args, "recalibrate_yam", False))
        except BaseException as exc:
            # Keep real sample counts and missing IDs when checks or workers
            # already published a detailed failure.
            snapshot = json.loads(STATUS.read_text())
            if snapshot["state"] not in ("error", "stopped", "gap"):
                for row in snapshot["sides"].values():
                    row.update(state="error", error=str(exc) or type(exc).__name__)
                report(args.mode, "error", snapshot["sides"])
            raise


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        sys.exit(130)
    except Exception as exc:
        sys.exit(f"ET-102M · {type(exc).__name__} · {exc}")
