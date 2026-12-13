#!/usr/bin/env python3
"""Assemble the ET-102M RC16 customer kit from a single checked source snapshot."""
from __future__ import annotations

import argparse
from contextlib import contextmanager
import hashlib
import io
from pathlib import Path
import re
import stat
import sys
import tempfile
import zipfile

HERE = Path(__file__).resolve().parent
SOURCE = HERE / "console"
BUSINESS = HERE
CARD = SOURCE / "ET-102M_Cable_Guide.pdf"
VERSION = "1.0.0-rc16"
UBUNTU_REVISION = 1
ARCHIVE = f"EvolutionTech_ET-102M_YAM_v{VERSION}.zip"
OFFLINE = "ET-102M_3D_Offline.html"
STAMP = (2026, 12, 13, 0, 0, 0)

# Never discover customer files by recursively globbing a working tree. The
# offline tests below run on first launch and are part of the shipped kit.
CORE = {
    "NOTICE", "ET-102M-Terms.txt", "README.md", "support.py", "support.sh", "wizard.py",
    "tests/test_operator.py", "tests/test_support.py", "tests/test_wizard.py",
    "tests/test_workstation.py", "web/app.js", "web/station.js", "web/guides.js",
    "web/guide.html", "web/index.html", "web/mark.svg", "web/style.css",
    "web/model/arm.js", "web/model/yam.js", "web/model/follower.js",
    "web/model/MODEL.md", "web/model/THIRD_PARTY.txt",
}
RUNTIME = {
    "LICENSE", "README.md", "adaptation.py", "commissioning.py", "can_link.py", "equipment.py",
    "evt.py", "install.sh", "leader.py", "mapping.py", "recovery.py",
    "requirements.txt", "session.py", "test_adaptation.py", "test_recovery.py",
    "test_runtime.py", "vendor/I2RT-LICENSE",
}
VENDOR = {
    "__init__.py", "motor_config_tool/dm_motor_registers.py", "motor_config_tool/utils.py",
    "motor_drivers/can_interface.py", "motor_drivers/dm_driver.py", "motor_drivers/motor_check.py",
    "motor_drivers/utils.py", "robot_models/__init__.py", "robot_models/arm/yam/v1/yam.xml",
    "robot_models/gripper/linear_4310/linear_4310.xml", "robots/config/linear_4310.yml",
    "robots/config/yam_v1.yml", "robots/get_robot.py", "robots/motor_chain_robot.py",
    "robots/robot.py", "robots/sim_robot.py", "robots/utils.py",
    "utils/mujoco_utils.py", "utils/recording.py", "utils/utils.py",
}
VENDOR.update(f"robot_models/arm/yam/v1/assets/{name}.stl"
              for name in ("base", "link1", "link2", "link3", "link4", "link5"))
VENDOR.update(f"robot_models/{folder}/{name}.stl"
              for folder in ("arm/yam/v1/assets", "arm/yam/v1/assets/crank_4310",
                             "gripper/linear_4310/assets")
              for name in ("gripper", "tip_left", "tip_right"))
REQUIRED = CORE | {"runtime/" + p for p in RUNTIME} | {
    "runtime/vendor/i2rt/" + p for p in VENDOR
} | {CARD.name}
# Motion may be folded into session.py and its tests into test_runtime.py.
OPTIONAL = {"runtime/motion.py", "runtime/test_motion.py"}
ALLOWED = REQUIRED | OPTIONAL | {"SHA256SUMS"}
LEAK = re.compile(
    rb"github_pat_[a-zA-Z0-9_]{15,}|gh[pousr]_[a-zA-Z0-9]{25,}|"
    rb"-----BEGIN [A-Z ]*PRIVATE KEY-----|/home/[^ /\n]+/|/mnt/[A-Za-z]/|"
    rb"@gmail\.com|\b(?:staging-workstation|internal-customer)\b|"
    rb"(?:bduss|api[_-]?key|password|token|secret[_-]?key)\s*[:=]\s*['\"][^'\"\s]{8,}",
    flags=re.IGNORECASE,
)


def check(ok, error):
    if not ok:
        raise ValueError(error)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def manifest(files):
    return "".join(f"{digest(data)}  {name}\n" for name, data in sorted(files.items())
                   if name != "SHA256SUMS").encode()


def validate(files):
    missing, extra = (REQUIRED | {"SHA256SUMS"}) - files.keys(), files.keys() - ALLOWED
    check(not missing and not extra, f"Check RC16 payload. Missing {sorted(missing)}, unexpected {sorted(extra)}")
    if OPTIONAL.intersection(files) or re.search(
            rb"^\s*(?:from motion import|import motion)\b", files["runtime/session.py"], re.M):
        check(OPTIONAL.issubset(files), "Keep the motion module and its offline tests together")
    label = VERSION.replace("-rc", " RC").encode()
    check(b"Effective for packages marked " + label + b"." in files["ET-102M-Terms.txt"]
          and "适用于 ".encode() + label + " 软件包。".encode() in files["ET-102M-Terms.txt"],
          "Official edition notice does not match the software version")
    check(files["SHA256SUMS"] == manifest(files), "Invalid RC16 content manifest")
    for name, data in files.items():
        check(not LEAK.search(data), f"Check private material in {name}")
        if name.endswith(".py"):
            compile(data, name, "exec")
    page = files["web/index.html"]
    for src in (b"model/arm.js", b"model/yam.js", b"model/follower.js", b"app.js", b"station.js"):
        check(page.count(b'<script src="' + src + b'"></script>') == 1, f"Check script count: {src}")
    check(files["web/model/yam.js"].count(b"window.ET_YAM=") == 1, "Missing or repeated follower asset")
    check(page.count(b'id="follower"') == 1, "Missing or repeated follower UI")


def snapshot():
    files = {}
    selected = REQUIRED | {name for name in OPTIONAL if (SOURCE / name).exists()}
    for name in sorted(selected):
        file = CARD if name == CARD.name else SOURCE / name
        check(file.is_file() and not file.is_symlink() and file.resolve() == file,
              f"Missing or linked source file: {name}")
        files[name] = file.read_bytes()
    files["SHA256SUMS"] = manifest(files)
    validate(files)
    return files


def unpack_kit(raw):
    """Validate names before reading a file. Reject links, duplicates and path traversal."""
    files = {}
    with zipfile.ZipFile(io.BytesIO(raw)) as z:
        for info in z.infolist():
            name = info.filename.removeprefix("ET-102M/")
            check(info.filename == "ET-102M/" + name and name in ALLOWED and name not in files,
                  "Invalid or duplicate RC16 ZIP entry")
            check(stat.S_ISREG(info.external_attr >> 16), f"Not a regular file: {name}")
            files[name] = z.read(info)
    validate(files)
    return files


@contextmanager
def output_dir(target):
    """A failed build never replaces an earlier delivery or leaves a partial candidate."""
    target = target.resolve()
    protected = (HERE / "docs", SOURCE)
    # Windows-mounted drives may spell the same directory with a different case.
    for area in protected:
        check(not target.is_relative_to(area) and
              not (area.exists() and any(item.exists() and item.samefile(area)
                                         for item in (target, *target.parents))),
              "Choose a separate release staging directory")
    target.mkdir(parents=True, exist_ok=True)
    check(not any(target.iterdir()), "Choose a new or empty output directory")
    with tempfile.TemporaryDirectory(dir=target) as temp:
        stage = Path(temp)
        yield stage
        check(list(target.iterdir()) == [stage], "Output directory changed during build")
        for item in sorted(stage.iterdir()):
            item.replace(target / item.name)


def pack(stage, files):
    """The child packager receives the digest of exactly these ZIP bytes."""
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, "w") as archive:
        for name, data in sorted(files.items()):
            info = zipfile.ZipInfo("ET-102M/" + name, STAMP)
            info.create_system = 3
            info.external_attr = (0o100755 if name.endswith(".sh") else 0o100644) << 16
            archive.writestr(info, data, compress_type=zipfile.ZIP_DEFLATED, compresslevel=9)
    raw = stream.getvalue()
    check(unpack_kit(raw) == files, "Failed round-trip verification")
    (stage / ARCHIVE).write_bytes(raw)
    print(f"RC16 kit: {len(files)-1} files plus manifest, {len(raw)} ZIP bytes", flush=True)
    return digest(raw)


def checksums(stage):
    lines = []
    for file in sorted(stage.rglob("*"), key=lambda p: p.relative_to(stage).as_posix()):
        if not file.is_file() or file == stage / "SHA256SUMS":
            continue
        h = hashlib.sha256()
        with file.open("rb") as stream:
            while chunk := stream.read(1024 * 1024):
                h.update(chunk)
        lines.append(f"{h.hexdigest()}  {file.relative_to(stage).as_posix()}\n")
    (stage / "SHA256SUMS").write_bytes("".join(lines).encode())


if __name__ == "__main__":
    sys.dont_write_bytecode = True
    sys.path.insert(0, str(HERE / "packaging"))
    from build import portable

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", required=True, type=Path, help="New or empty staging directory")
    parser.add_argument("--preview", action="store_true", help="Build only the standalone HTML preview")
    args = parser.parse_args()
    with output_dir(args.out) as stage:
        files = snapshot()
        (stage / OFFLINE).write_text(portable(files), encoding="utf-8")
        if not args.preview:
            pack(stage, files)
        checksums(stage)
