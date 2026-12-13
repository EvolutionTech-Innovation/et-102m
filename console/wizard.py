"""Local, attended PTY front end for the ET-102M runtime.

The HTTP service authenticates same-origin loopback requests before calling
this module. Only a fixed CLI and the answer to its exact next prompt can
reach the child. There is no terminal input or generic command endpoint.
"""

from __future__ import annotations

import codecs
import contextlib
import ctypes
import errno
import json
import fcntl
import math
import os
from pathlib import Path
import re
import secrets
import select
import signal
import subprocess
import sys
import termios
import threading
import time
from collections import deque

ROOT = Path(__file__).resolve().parent
RUNTIME = ROOT / "runtime"
LOCK = Path.home() / ".local/state/evolution-tech/hardware.lock"
SIDES = ("left", "right")
BUTTONS = ("latching", "momentary", "off")
EXPIRY = {"enable": 60, "pass": 180}
FOLLOWING = "FOLLOWING. Park and support before Ctrl+C. Torque will switch off."
PAUSE = "Input gap. BOTH targets frozen. Support arms, stop and inspect cables."


class WizardError(ValueError):
    """An invalid operation, stale prompt or competing owner."""


def _runtime():
    return RUNTIME / ".venv/bin/python"


def _installed():
    return _runtime().is_file() and os.access(_runtime(), os.X_OK) and (RUNTIME / "evt.py").is_file()


def _busy():
    # Never create, truncate or remove the control application's lock file.
    try:
        with os.fdopen(os.open(LOCK, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as f:
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except FileNotFoundError:
        return False
    except OSError:
        return True
    return False


def _devices():
    # Reuse the actual resolver so aliases and names agree with inventory.
    if str(RUNTIME) not in sys.path:
        sys.path.insert(0, str(RUNTIME))
    from equipment import inventory, unique_ports

    ports, cans = inventory()
    seen = []
    for channel, serial in sorted(cans.items()):
        if not re.fullmatch(r"can[0-9]{1,6}", channel):
            continue
        if not re.fullmatch(r"[A-Za-z0-9_.-]{2,80}", serial):
            continue
        try:
            up = bool(int((Path("/sys/class/net") / channel / "flags").read_text().strip(), 0) & 1)
        except (OSError, ValueError):
            up = False
        seen.append(dict(channel=channel, serial=serial, up=up))
    return dict(
        ports=[
            dict(path=path, tty=tty)
            for path, tty in unique_ports(ports).items()
            if path.startswith("/dev/serial/by-path/") and path.isprintable()
        ],
        cans=seen,
    )


def _clock():
    return time.clock_gettime(time.CLOCK_BOOTTIME)


def _prompts(action, side):
    if action == "pair":
        rows = [
            (key, f"Keep the arm folded and the handle {step}. Hold steady and press Enter. ", "")
            for key, step in [
                ("closed", "CLOSED, arm folded to match YAM zero"),
                ("comfort", "comfortably open"),
                ("open", "fully open"),
                ("reclose", "closed again"),
            ]
        ]
        return rows + [
            ("save", f"Type {side} to replace the pairing and invalidate its previous trial. ", side)
        ]
    rows = []
    if action in ("run", "restart", "trial"):
        rows.append(("enable", "Type ENABLE to confirm. ", "ENABLE"))
    if action == "trial":
        rows.append(
            (
                "pass",
                "All joints, signs, grip, hold, left/right and shutdown verified? Type PASS. ",
                "PASS",
            )
        )
    return rows


def _shape(body, *keys):
    if set(body) != {"action", *keys} or not all(
        isinstance(v, str) and len(v) <= 1024 for v in body.values()
    ):
        raise WizardError("Unexpected request fields.")


def _arguments(body):
    action, side = body.get("action"), body.get("side")
    if action == "pair" and side in SIDES:
        change = body.get("change_button") == "yes"
        _shape(body, "side", "port", "serial", "button", *(["change_button"] if change else []))
        if body["button"] not in BUTTONS:
            raise WizardError("Choose the fitted lock board type.")
        found = _devices()
        if not any(p["path"] == body["port"] for p in found["ports"]):
            raise WizardError("Leader not in the current inventory. Refresh the devices.")
        if sum(c["serial"] == body["serial"] for c in found["cans"]) != 1:
            raise WizardError("Select a unique USB-CAN adapter from the current inventory.")
        return [
            "pair",
            side,
            "--port",
            body["port"],
            "--can-serial",
            body["serial"],
            "--button",
            body["button"],
        ] + (["--change-button"] if change else [])
    if action == "trial" and side in SIDES:
        keys = ["side"]
        args = ["trial", "--side", side]
        if body.get("reference") == "renew":
            keys.append("reference")
            args.append("--recalibrate-yam")
        if body.get("hold") in ("latching", "momentary"):
            keys.append("hold")
            args.extend(["--hold-mode", body["hold"]])
        _shape(body, *keys)
        return args
    _shape(body, "side")
    if action == "check" and side in (*SIDES, "both"):
        return ["check", "--side", side, "--seconds", "15"]
    if action in ("run", "restart") and side in (*SIDES, "both", "auto"):
        return ["adapt", "--side", side, "--run"] + (["--recover"] if action == "restart" else [])
    raise WizardError("Unsupported operation or side.")


def _child():
    # Linux sends the runtime SIGINT if the owning service disappears. Its
    # supervisor takes the same normal shutdown path as a local Ctrl+C.
    if (
        not sys.platform.startswith("linux")
        or len(sys.argv) < 4
        or sys.argv[1] != "--owned-session"
        or sys.argv[3] not in ("pair", "check", "trial", "adapt")
    ):
        raise SystemExit("Start the local support service.")
    parent = int(sys.argv[2])
    # A desktop launcher or background shell can leave SIGINT ignored or
    # blocked. Restore it before arming the owner-death signal and exec.
    signal.signal(signal.SIGINT, signal.default_int_handler)
    signal.pthread_sigmask(signal.SIG_UNBLOCK, {signal.SIGINT})
    if ctypes.CDLL(None).prctl(1, int(signal.SIGINT), 0, 0, 0) != 0 or os.getppid() != parent:
        raise SystemExit("Controller owner lost. No session started.")
    python = str(_runtime())
    os.execv(
        python, [python, "-E", "-s", "-B", "-u", "-X", "utf8", str(RUNTIME / "evt.py"), *sys.argv[3:]]
    )


def _spawn(args, slave, session_id):
    # No shell, PATH lookup, arbitrary executable, inherited Python path or
    # terminal echo. The slave PTY is never exposed to the HTTP handler.
    env = {
        k: os.environ[k]
        for k in ("HOME", "USER", "LOGNAME", "LANG", "LC_ALL", "TZ")
        if k in os.environ
    }
    env.update(ET_SESSION_ID=session_id, PATH="/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin", TERM="dumb")
    return subprocess.Popen(
        [
            str(_runtime()),
            "-I",
            "-B",
            "-u",
            str(ROOT / "wizard.py"),
            "--owned-session",
            str(os.getpid()),
            *args,
        ],
        cwd=RUNTIME,
        stdin=slave,
        stdout=slave,
        stderr=slave,
        env=env,
        start_new_session=True,
        close_fds=True,
    )


class Wizard:
    def __init__(self):
        self.mutex = threading.RLock()
        self.closing = False
        self.thread = None
        self._reset()

    def _reset(self):
        self.id = self.action = self.side = self.error = ""
        self.state = "idle"
        self.control = self.control_nonce = self.pending = ""
        self.parked = self.unverified_return = False
        self.return_wait = False
        self.active = self.cancelled = self.stopping = self.enabled = False
        self.updated = self.started = self.deadline = self.stop_at = 0.0
        self.prompt = self.child = self.master = None
        self.alignment = None
        self.waiting = []
        self.pair_retry = None
        self.leader_shift = {}
        self.shift_until = None
        self.lines = deque(maxlen=55)
        self.tail = ""

    def devices(self):
        try:
            data = _devices()
        except (ImportError, OSError, RuntimeError) as exc:
            raise WizardError(
                "Inventory unavailable. Check the extracted kit and USB links."
            ) from exc
        with self.mutex:
            return dict(data, installed=_installed(), busy=self.active or _busy())

    def status(self):
        with self.mutex:
            return dict(
                id=self.id,
                control=self.control,
                control_nonce=self.control_nonce,
                parked=self.parked,
                unverified_return=self.unverified_return,
                action=self.action,
                side=self.side,
                state=self.state,
                active=self.active,
                prompt=dict(self.prompt) if self.prompt else None,
                alignment=self.alignment,
                leader_shift=(dict(self.leader_shift) if (
                    (self.shift_until is None and self.state in ("working", "error")) or
                    (self.state == "running" and self.shift_until and _clock() < self.shift_until)
                ) else {}),
                lines=list(self.lines),
                error=self.error,
                started=self.started,
                updated=self.updated,
            )

    def submit(self, body):
        if not isinstance(body, dict) or not isinstance(body.get("action"), str):
            raise WizardError("A single operation is required.")
        with self.mutex:
            if self.closing:
                raise WizardError("Local service is shutting down.")
            action = body["action"]
            if action in ("park", "resume", "unlock"):
                self._motion(body)
                return self.status()
            if action in ("answer", "stop", "cancel"):
                if not self.active or not self.id or body.get("id") != self.id:
                    raise WizardError("This session ended or changed. Refresh the controller.")
                if action == "answer":
                    _shape(body, "id", "nonce", "value")
                    self._answer(body)
                else:
                    _shape(body, "id")
                    self._stop(cancel=action == "cancel")
                return self.status()
            if self.active or _busy():
                raise WizardError("Hardware in use. Finish the existing session first.")
            if not _installed():
                raise WizardError("Run bash runtime/install.sh from the kit directory first.")
            try:
                args = _arguments(body)
            except (ImportError, OSError, RuntimeError) as exc:
                raise WizardError("Unable to verify hardware inventory.") from exc
            self._reset()
            self.id = secrets.token_hex(16)
            self.action = action
            self.side = body["side"]
            self.waiting = _prompts(action, self.side)
            self.active = True
            self.state = "working"
            self.updated = self.started = time.time()
            # The thread creating the child stays alive until it exits. This
            # matters for Linux PR_SET_PDEATHSIG and short-lived HTTP threads.
            self.thread = threading.Thread(
                target=self._watch, args=(args,), daemon=True, name="ET-102M"
            )
            try:
                self.thread.start()
            except RuntimeError as exc:
                self._finish(-1, "Unable to start local controller.")
                raise WizardError(self.error) from exc
            return self.status()

    def _answer(self, body):
        if not self.prompt or body["nonce"] != self.prompt["nonce"]:
            raise WizardError("Prompt changed. Use the current prompt only.")
        if _clock() >= self.deadline:
            self._expire()
            raise WizardError("Prompt expired. Start a new attended session.")
        key, _, expected = self.waiting[0]
        if body["value"] != expected:
            raise WizardError("Enter the exact requested confirmation.")
        if self.cancelled or self.child is None or self.child.poll() is not None:
            raise WizardError("The controller session is no longer accepting input.")
        # Consume this exact prompt once. Write only a server-side literal.
        self.waiting.pop(0)
        self.prompt = None
        self.state = "working"
        self.updated = time.time()
        data = (expected + "\n").encode("ascii")
        try:
            if os.write(self.master, data) != len(data):
                raise OSError("Partial local input")
        except OSError as exc:
            self.error = "Local input failed. Check the physical power state."
            self._stop(cancel=True)
            raise WizardError(self.error) from exc
        if key == "enable":
            self.enabled = True

    def _fresh(self, state, operation=None):
        path = LOCK.parent / "hd-status.json"
        try:
            if path.stat().st_size > 131072:
                return False
            data = json.loads(path.read_text())
            if self.action == "trial":
                sides = data.get("sides", {})
                if not isinstance(sides, dict) or set(sides) != {self.side}:
                    return False
                row = sides[self.side]
                if state == "paused" and (operation not in ("park","unlock") or row.get("trial_action") != operation
                                          or row.get("trial_reason") != "ready"):
                    return False
                valid_buttons = ("locked",) if operation=="unlock" else ("off","unlocked")
                if row.get("state") != state or row.get("button") not in valid_buttons:
                    return False
            if state == "return_wait":
                sides = data.get("sides", {})
                if (not sides or any(row.get("state") != state or row.get("return_ready") is not True
                                     or row.get("button") not in ("off", "unlocked")
                                     for row in sides.values())):
                    return False
            return (data.get("session") == self.id and data["mode"] == ("trial" if self.action == "trial" else "start")
                    and data["state"] == state and data["timestamp"] >= self.started
                    and 0 <= time.time()-data["timestamp"] < 1.0
                    and 0 <= time.monotonic()-data["stamp"] < 1.0)
        except (OSError, ValueError, TypeError, AttributeError, KeyError, RecursionError):
            return False

    def _expected(self, action):
        if self.action == "trial" and self.state == "paused":
            return "paused"
        return ("return_wait" if self.return_wait else "running") if action == "park" else "paused"

    def _motion(self, body):
        _shape(body, "id", "nonce", "value")
        action = body["action"]
        expected = self._expected(action)
        if (not self.active or self.state != expected or self.stopping or self.cancelled
                or (action=="unlock" and (self.action!="trial" or self.state!="paused"))
                or (self.action not in ("run", "restart") and not (self.action == "trial" and action in ("park","unlock") and self.side in SIDES))
                or not self.enabled or self.prompt
                or body["id"] != self.id or self.child is None or self.child.poll() is not None
                or not self.control_nonce or self.control != action or self.pending
                or body["nonce"] != self.control_nonce or body["value"] != action.upper()
                or not self._fresh(expected, action)):
            raise WizardError("Expired or unavailable operation. Check live feedback and confirm again.")
        # Only server-issued, single-use tokens go to the supervised local PTY.
        data = f"{action.upper()} {self.control_nonce}\n".encode("ascii")
        self.control = self.control_nonce = ""
        self.pending = action
        self.updated = time.time()
        if not (self.action=="trial" and self.state=="paused"):
            self.state = "parking" if action == "park" else "resuming"
        try:
            if os.write(self.master, data) != len(data):
                raise OSError("Partial console request")
        except OSError as exc:
            self.error = "Command status unknown. Support the arms and check the physical stop."
            self._stop(cancel=True)
            raise WizardError(self.error) from exc

    def _protocol(self, part):
        if part.startswith("ET_LEADER_SHIFT "):
            if (not self.enabled or self.action not in ("trial", "run", "restart") or
                    self.state != "working" or self.stopping or self.cancelled or self.closing):
                return True
            try:
                rec = json.loads(part.split(" ", 1)[1])
                side, joint, delta, phase = (rec[k] for k in ("side", "joint", "degrees", "phase"))
                if (side not in SIDES or (self.side in SIDES and self.side != side) or
                        type(joint) is not int or not 1 <= joint <= 6 or
                        type(delta) not in (int, float) or not 1 <= delta <= 720 or
                        phase not in ("moving", "steady")):
                    return True
            except (ValueError, KeyError, TypeError):
                return True
            prev = self.leader_shift.get(side)
            if prev and prev["degrees"] > delta:
                joint, delta = prev["joint"], prev["degrees"]
            self.leader_shift[side] = dict(joint=joint, degrees=delta, phase=phase)
            return True
        if part.startswith("ET_PAIR_RETRY ") and self.action == "pair":
            # Only the immediately preceding, empty-answer pose can repeat.
            # Never replay a response or rewind a save or enable confirmation.
            if self.waiting and not (self.prompt or self.stopping or self.cancelled or self.closing):
                steps = _prompts("pair", self.side)
                index = len(steps) - len(self.waiting) - 1
                en, sep, zh = part.removeprefix("ET_PAIR_RETRY ").partition("|")
                if (0 <= index < 4 and self.waiting == steps[index+1:]
                        and sep and en and zh and len(part) < 600):
                    self.waiting.insert(0, steps[index])
                    self.pair_retry = dict(en=en, zh=zh)
                    self.lines.append(en + " " + zh)
            return True
        if part.startswith(("ET_ALIGN ", "ET_ALIGN_WAIT ")):
            if self.action not in ("trial", "run", "restart") or self.enabled or self.prompt or self.stopping or self.cancelled:
                return True
            if part in ("ET_ALIGN_WAIT steady", "ET_ALIGN_WAIT feedback", "ET_ALIGN_WAIT follower_feedback",
                        "ET_ALIGN_WAIT follower_steady"):
                self.alignment = dict(reason=part.split()[1], rows=[], close=False)
            else:
                try:
                    data = json.loads(part.removeprefix("ET_ALIGN "))
                    rows = data["rows"]
                    if (type(data["close"]) is not bool or len(rows) != 6
                            or any(type(r["outside"]) is not bool or any(
                                type(r[k]) not in (int, float) or not math.isfinite(r[k])
                                for k in ("actual", "target", "delta")) for r in rows)):
                        return True
                    peak = data.get("peak_temp") if data.get("follower") is True else None
                    if data.get("follower") is True and (type(peak) is not int or not 0 <= peak <= 255):
                        return True
                    self.alignment = dict(reason="follower" if peak is not None else "pose",
                                          rows=rows, close=data["close"], peak_temp=peak,
                                          side=data.get("side") if data.get("side") in SIDES else None,
                                          learning=data.get("learning") is True)
                except (TypeError, ValueError, KeyError, OverflowError):
                    return True
            self.state = "aligning"
            return True
        if part == "ET_TRIAL_UNVERIFIED":
            if self.action == "trial" and self.parked and self.state == "parking":
                self.unverified_return = True
                self.waiting.clear()
                self.lines.append("Returned without accepting trial. 已回位，试动未验收。")
            return True
        if not part.startswith(("ET_TRIAL_RECHECK", "ET_CONTROL ", "ET_PARK", "ET_RESUM", "ET_REJECT")):
            return False
        if (self.stopping or self.cancelled or self.closing or not self.enabled
                or self.action not in ("run", "restart", "trial")):
            return True
        match = re.fullmatch(r"ET_CONTROL (park|resume|unlock) ([a-f0-9]{32})", part)
        if match:
            action, token = match.groups()
            if action == "unlock" and (self.action != "trial" or self.state != "paused"):
                return True
            if self.action == "trial" and action not in ("park","unlock"):
                return True
            if self.pending and self.pending == action:
                # A changed offer supersedes a queued request that did not match.
                self.pending = ""
                self.state = self._expected(action)
            expected = self._expected(action)
            if not self.pending and self.state == expected:
                self.control, self.control_nonce = action, token
        elif (self.action == "trial" and self.state == "paused" and
              (part == "ET_TRIAL_RECHECK" or self.pending and part == "ET_REJECTED " + self.pending)):
            self.pending = self.control = self.control_nonce = ""
        elif self.pending and part == "ET_REJECTED " + self.pending:
            self.state = "paused" if self.pending == "resume" else ("return_wait" if self.return_wait else "running")
            self.pending = ""
            self.lines.append("Request expired. Check the current state. 请求已过期，请核实当前状态。")
        elif part == "ET_CONTROL clear":
            self.control = self.control_nonce = ""
        elif part == "ET_PARK_WAIT" and self.state in ("parking", "return_wait"):
            self.return_wait = True
            self.control = self.control_nonce = self.pending = ""
            self.state = "return_wait"
            self.lines.append("Return paused. Motors still enabled. 回位暂停，电机仍使能。")
        elif part == "ET_PARKING" and self.pending == "park":
            if self.action == "trial" and self.state == "paused":
                self.error = ""
            self.return_wait = False
            self.pending = ""
            self.state = "parking"
            self.lines.append("Returning to the engagement pose. 正在回到本轮接合姿态。")
        elif part == "ET_PARKED" and self.state == "parking":
            self.parked = True
            self.lines.append("Returned. Verify torque off. 已回位，请现场确认电机已卸力。")
        elif part == "ET_RESUMED" and self.pending == "resume":
            self.pending = self.error = ""
            self.state = "running"
            self.lines.append("Following resumed. 已恢复跟随。")
        elif part == "ET_RESUME_FAILED" and self.pending == "resume":
            self.pending = ""
            self.state = "paused"
            self.error = "Targets frozen. Realign before resuming. 请重新对齐。"
        return True

    def _signal(self):
        if self.child and self.child.poll() is None:
            with contextlib.suppress(ProcessLookupError):
                self.child.send_signal(signal.SIGINT)

    def _decline_pass(self):
        # Only the exact, post-shutdown PASS prompt reaches this branch. A
        # second SIGINT can race the terminal's transition into input().
        # An empty line is an explicit rejection and cannot accept a trial.
        try:
            if self.master is not None and os.write(self.master, b"\n") == 1:
                return
        except OSError:
            pass
        self._signal()

    def _stop(self, cancel):
        # Only signal our own CLI. Never create a global STOP file that
        # could affect an unrelated independently operated controller.
        pass_prompt = self.prompt and self.prompt["key"] == "pass"
        self.cancelled = self.cancelled or cancel or not self.enabled or bool(pass_prompt)
        self.prompt = None
        self.alignment = None
        self.updated = time.time()
        self.control = self.control_nonce = self.pending = ""
        self.state = "stopping"
        if not self.stopping or pass_prompt:
            self.stopping = True
            self.stop_at = _clock()
            if pass_prompt:
                self._decline_pass()
            else:
                self._signal()

    def _expire(self):
        self.error = "Prompt expired. Start a new attended session."
        self._stop(cancel=True)

    def _capture(self, text):
        self.tail += text.replace("\r", "")
        parts = self.tail.split("\n")
        self.tail = parts.pop()[-2048:]
        for part in parts:
            if self._protocol(part):
                continue
            clean = "".join(c for c in part if c.isprintable())[:640]
            if clean.strip():
                self.lines.append(clean)
            if part == FOLLOWING and not self.stopping and not self.error:
                if self.shift_until is None:
                    self.shift_until = _clock() + 6
                self.state = "running"
            if part == PAUSE:
                if not self.stopping:
                    self.state = "paused"
                    self.pending = self.control = self.control_nonce = ""
                self.error = "Targets frozen. Support arms. Check the input and realign or stop."
        self.updated = time.time()
        if not self.waiting or self.prompt:
            return
        key, prompt, _ = self.waiting[0]
        if self.tail != prompt:
            return
        self.tail = ""
        if self.cancelled or self.closing:
            if key == "pass":
                self._decline_pass()
            else:
                self._signal()
            return
        if key == "pass":
            # The native supervisor has completed its worker shutdown before
            # asking for witnessed acceptance. This is a new human wait.
            self.stopping = False
            self.stop_at = 0.0
        ttl = EXPIRY.get(key, 180)
        self.deadline = _clock() + ttl
        self.prompt = dict(
            key=key, text=prompt.strip(), nonce=secrets.token_hex(16), expires=self.updated + ttl
        )
        if self.action == "pair" and self.pair_retry:
            self.prompt["retry"] = self.pair_retry
            self.pair_retry = None
        self.alignment = None
        self.state = "prompt"

    def _finish(self, code, error=None):
        if self.tail.strip():
            self.lines.append(self.tail.strip()[:640])
        self.prompt = None
        self.active = False
        self.control = self.control_nonce = self.pending = ""
        if self.state in ("parking", "return_wait") and not self.parked:
            self.error = "Return unconfirmed. Verify arm position and power on site."
        self.updated = time.time()
        if error:
            self.state = "error"
            self.error = error
        elif self.error or (code and not (self.cancelled and code in (130, -signal.SIGINT))):
            self.state = "error"
            self.error = self.error or (
                self.lines[-1] if self.lines else "Controller failed. Check physical power."
            )
        elif self.cancelled:
            self.state = "cancelled"
        elif self.waiting:
            self.state = "error"
            self.error = "Unexpected controller exit. Review the local log."
        else:
            self.state = "done"
        if self.state == "error" and self.error.startswith("Targets frozen."):
            self.error = ("Controller exited. Torque may be off. Verify support and power. "
                          "控制已退出，可能已卸力，请核实支撑和供电。")
        if self.state != "error":
            self.alignment = None

    def _watch(self, args):
        master = slave = None
        code = -1
        error = None
        child = None
        try:
            master, slave = os.openpty()
            attrs = termios.tcgetattr(slave)
            attrs[3] &= ~(termios.ECHO | termios.ECHONL)
            termios.tcsetattr(slave, termios.TCSANOW, attrs)
            os.set_blocking(master, False)
            with self.mutex:
                if self.cancelled or self.closing:
                    code = 130
                    return
                self.master = master
                self.child = child = _spawn(args, slave, self.id)
            os.close(slave)
            slave = None
            decoder = codecs.getincrementaldecoder("utf-8")("replace")
            while True:
                if select.select([master], [], [], 0.1)[0]:
                    try:
                        block = os.read(master, 8192)
                    except OSError as exc:
                        if exc.errno != errno.EIO:
                            raise
                        block = b""
                    if not block:
                        break
                    with self.mutex:
                        self._capture(decoder.decode(block))
                elif child.poll() is not None:
                    break
                with self.mutex:
                    if self.prompt and _clock() >= self.deadline:
                        self._expire()
                    if self.stopping and not self.prompt and _clock() - self.stop_at > 8:
                        self.error = (
                            "Stop is unconfirmed. Verify physical power and use the hardware stop."
                        )
            code = child.wait()
        except Exception:
            error = "Controller link failed. Support the arms and check power before retrying."
            if child and child.poll() is None:
                with self.mutex:
                    self.error = error
                    self._stop(cancel=True)
                child.wait()
        finally:
            for fd in (master, slave):
                if fd is not None:
                    with contextlib.suppress(OSError):
                        os.close(fd)
            with self.mutex:
                self.master = self.child = None
                self._finish(code, error)

    def close(self):
        with self.mutex:
            self.closing = True
            if self.active:
                self._stop(cancel=True)
            thread = self.thread
        if thread and thread.is_alive():
            thread.join(timeout=8.0)
            if thread.is_alive():
                print("Shutdown unconfirmed. Use the physical stop now.", file=sys.stderr)


if __name__ == "__main__":
    _child()
