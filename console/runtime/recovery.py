"""Attended restart. Never touch unpaired devices or clear an unverified shutdown."""
import os
from pathlib import Path
import stat
import subprocess
import time

import can_link
from equipment import STATE, identity, ready_can, save

LATCH = STATE / "enable_pending.json"


def check_shutdown():
    if os.path.lexists(LATCH):
        raise RuntimeError(
            "Unconfirmed shutdown. Do not restart. Support the arms, isolate power and contact service. "
            "上次关闭未确认，请支撑机械臂、断电并联系售后。"
        )


def latch(selected):
    check_shutdown()
    save(LATCH, dict(started=time.time(), sides=list(selected)))


def clear_latch():
    LATCH.unlink()


def trusted_helper():
    path = can_link.INSTALLED
    for item in (*path.parents, path):
        info = item.lstat()
        if (info.st_uid != 0 or info.st_mode & 0o022 or
                not (stat.S_ISREG(info.st_mode) if item == path else stat.S_ISDIR(info.st_mode))):
            raise RuntimeError("Reinstall the official ET-102M Ubuntu application.")
    if path.read_bytes() != Path(can_link.__file__).read_bytes():
        raise RuntimeError("CAN helper version changed. Close all sessions and reopen ET-102M.")


def authorize(arguments):
    try:
        trusted_helper()
        subprocess.run(["/usr/bin/pkexec", "--disable-internal-agent", "/usr/bin/python3",
                        "-I", "-S", "-B", str(can_link.INSTALLED), *arguments],
                       stdin=subprocess.DEVNULL, check=True, timeout=90)
    except (OSError, subprocess.SubprocessError) as exc:
        raise RuntimeError("CAN setup not confirmed. Check the desktop authorization and adapter, "
                           "or ask the administrator to configure CAN. No arms enabled. "
                           "未确认 CAN 配置，请检查桌面授权及转接器。未使能机械臂。") from exc


def restore_links(selected, channels):
    """Called with the hardware lock and a verified adaptive plan before ENABLE."""
    check_shutdown()
    args = []
    prior = {}
    for side, cfg in selected.items():
        tty, ch = identity(cfg)
        if ch != channels[side]:
            raise RuntimeError("CAN identity changed before restart.")
        node = can_link.NET / ch
        index = (node / "ifindex").read_text().strip()
        prior[side] = tty, ch, index
        if int((node / "flags").read_text().strip(), 0) & 1:
            # Never cycle a functioning bus or silently reset an active fault.
            ready_can(ch)
        else:
            args.extend((ch, cfg["can_serial"], index))
    if args:
        for binding in can_link.validate(args):
            can_link.verify(*binding)
        print("Ubuntu authorization required for paired CAN. 请在 Ubuntu 桌面确认 CAN 授权。", flush=True)
        authorize(args)
    check_shutdown()
    for side, cfg in selected.items():
        tty, ch = identity(cfg)
        if (tty, ch, (can_link.NET / ch / "ifindex").read_text().strip()) != prior[side]:
            raise RuntimeError("Adapter or leader changed during recovery. Check both sides.")
        ready_can(ch)
    print("Paired CAN links ready. 配对的 CAN 接口正常。", flush=True)
