#!/usr/bin/env python3
"""Build the shared ET-102M RC12 Ubuntu package as an ordinary user. Never execute payload code."""
from __future__ import annotations

import argparse
import concurrent.futures
import hashlib
import io
import json
import os
from pathlib import Path
import re
import sys
import subprocess
import tarfile
import tempfile
import urllib.request
import zipfile

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
from desktop_copy import desktop_files
from ubuntu_numpy import ubuntu_wheel
sys.path.insert(0, str(HERE.parent.parent))
from build_delivery import LEAK, VERSION as ZIP_VERSION, UBUNTU_REVISION, output_dir, unpack_kit, validate

VERSION = ZIP_VERSION.replace("-", "~") + f"-{UBUNTU_REVISION}"
TARGET = {"22.04": "3.10", "24.04": "3.12"}
FIXED_DATE = "1797120000"
APP = Path("opt/evolution-tech/et-102m")
DOC = Path("usr/share/doc/et102m")
PINS = {
    "22.04": "677b63286022d90330b87e6698cd65e13ec5235f98c39333bf9fe19b56e6d926",
    "24.04": "6446ac900c883d061549bf7d4747d06f993e7292eb463e5c55736aae84b9ed3f",
    "notices": "a4ae5d053df3b3426cee3112f54caed30f7ce1d03962b99f9c7fd7510e22899e",
    "source": "4f1f745092dc9e1c005ea8546d47a97ae9d43c075f05fbf4a9074999918ad021",
}

def check(condition, msg):
    if not condition:
        raise ValueError(msg)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def pinned(path, digest):
    check(path.is_file() and not path.is_symlink(), f"Expected regular file: {path}")
    data = path.read_bytes()
    check(sha(data) == digest, f"SHA-256 mismatch: {path.name}")
    return data


def lock(name):
    return json.loads(pinned(HERE / "locks" / (name + ".json"), PINS[name]))


def fetch(cache, item):
    """Download only fixed objects. Never accept a mismatched cached object."""
    name, url = item["filename"], item["url"]
    check(re.fullmatch(r"[-a-zA-Z0-9_.]+", name), name)
    check(url.startswith("https://files.pythonhosted.org/packages/") and url.endswith("/" + name), url)
    path = cache / name
    if path.exists():
        pinned(path, item["sha256"])
        return
    with urllib.request.urlopen(url, timeout=90) as r:
        check(r.url == url, "Unexpected redirect")
        data = r.read(64 * 1024 * 1024 + 1)
    check(sha(data) == item["sha256"], f"Downloaded file failed verification: {name}")
    with tempfile.NamedTemporaryFile(dir=cache, delete=False) as f:
        f.write(data)
    os.replace(f.name, path)


def launcher_files(folder):
    result = {}
    for name in ("et102m", "et102m.desktop"):
        path = folder / name
        check(path.is_file() and not path.is_symlink(), "Missing launcher input " + name)
        data = path.read_bytes()
        check(not LEAK.search(data), f"Check for private data in {name}")
        if name == "et102m":
            check(data.startswith(b"#!/usr/bin/python3 -I\n"), "Use the isolated ET launcher")
            check(b"profiles" in data and b"UBUNTU_VERSION" not in data,
                  "Use the shared launcher with an Ubuntu profile selector")
            compile(data, name, "exec")
        else:
            lines = data.decode().splitlines()
            for required in ("Exec=/usr/bin/et102m %u", "MimeType=x-scheme-handler/et102m;",
                             "Icon=/opt/evolution-tech/et-102m/kit/web/mark.svg", "Type=Application"):
                check(required in lines, f"Missing Desktop Entry field {required}")
        result[name] = data
    return result


def verify_deb(pkg, payload):
    """Verify bytes, mode, ownership, absence of additional files or package scripts."""
    for opt in ("--ctrl-tarfile", "--fsys-tarfile"):
        control = opt == "--ctrl-tarfile"
        expected = {n: v for n, v in payload.items() if n.startswith("DEBIAN/") == control}
        with subprocess.Popen(["dpkg-deb", opt, str(pkg)], stdout=subprocess.PIPE) as child:
            with tarfile.open(fileobj=child.stdout, mode="r|") as tf:
                for m in tf:
                    check((m.uid, m.gid) == (0, 0), "Unexpected package owner")
                    if m.isdir():
                        check(m.mode == 0o755, "Bad directory permissions")
                        continue
                    name = ("DEBIAN/" if control else "") + m.name.removeprefix("./")
                    check(m.isfile() and name in expected, f"Unexpected data or link: {name}")
                    digest, mode = expected.pop(name)
                    check(m.mode == mode and sha(tf.extractfile(m).read()) == digest, name)
            child.stdout.read()  # Drain any trailing tar padding before wait.
            check(child.wait() == 0 and not expected, f"Invalid package contents: {list(expected)}")


def dependencies():
    """Read both immutable profiles. Share only byte-identical wheels with the same name."""
    profiles, unique = {}, {}
    for osver, py in TARGET.items():
        wheels = lock(osver)
        labels = set()
        for w in wheels:
            name = w["filename"]
            check(name.endswith(".whl") and Path(name).name == name, name)
            label, _, tags = name.split("-", 2)
            check(label not in labels, f"Duplicate {label} in {osver}")
            labels.add(label)
            abi = "cp" + py.replace(".", "")
            check(not tags.startswith("cp") or tags.startswith(f"{abi}-{abi}-"), f"Wrong ABI: {name}")
            check(unique.setdefault(name, w) == w, f"Conflicting wheel pin: {name}")
        check(len(wheels) == 23, f"Incorrect {osver} wheel count")
        profiles[osver] = wheels
    check(len(unique) == 31, "Unexpected wheel union")
    return profiles, [unique[name] for name in sorted(unique)]


def build(args, kit_files, launcher, profiles, wheels):
    env = dict(os.environ, LC_ALL="C", TZ="UTC", SOURCE_DATE_EPOCH=FIXED_DATE)
    # Stage on a POSIX volume even if the destination is a Windows-mounted directory.
    with tempfile.TemporaryDirectory() as tmp, tempfile.TemporaryDirectory(dir=args.output) as release:
        root = Path(tmp) / "root"
        payload = {}

        def put(path, data, mode=0o644):
            path = Path(path)
            check(not path.is_absolute() and ".." not in path.parts and str(path) not in payload, str(path))
            raw = data.encode() if isinstance(data, str) else data
            out = root / path
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_bytes(raw)
            out.chmod(mode)
            payload[str(path)] = (sha(raw), mode)

        for name, data in kit_files.items():
            put(APP / "kit" / name, data, 0o755 if name.endswith(".sh") else 0o644)
        put("usr/bin/et102m", launcher["et102m"], 0o755)
        put("usr/share/applications/et102m.desktop", launcher["et102m.desktop"])
        put(APP / "VERSION", VERSION + "\n")
        # Keep the upstream locks immutable. Both install profiles and the
        # inventory below refer to the exact wheel bytes we actually ship.
        local = {}
        for item in wheels:
            name = item["filename"]
            if name.startswith("numpy-"):
                original = pinned(args.cache / name, item["sha256"])
                shipped, data = ubuntu_wheel(name, original)
                local[name] = ({"filename": shipped, "sha256": sha(data), "upstream": item}, data)
        check(len(local) == 2, "Expected one local NumPy build per Python ABI")
        for osver, entries in profiles.items():
            profile = APP / "profiles" / osver
            put(profile / "PYTHON_VERSION", TARGET[osver] + "\n")
            locked, checksums = [], []
            for w in entries:
                if w["filename"] in local:
                    w = local[w["filename"]][0]
                name, digest = w["filename"], w["sha256"]
                label, version, _ = name.split("-", 2)
                locked.append(f"{label}=={version} --hash=sha256:{digest}\n")
                checksums.append(f"{digest}  wheels/{name}\n")
            put(profile / "requirements.lock", "".join(locked))
            put(profile / "wheelhouse.sha256", "".join(checksums))

        notices, shipped_wheels = {}, []
        for w in wheels:
            if w["filename"] in local:
                w, data = local[w["filename"]]
            else:
                data = pinned(args.cache / w["filename"], w["sha256"])
            shipped_wheels.append(w)
            name = w["filename"]
            label = name.split("-", 1)[0]
            put(APP / "wheels" / name, data)
            with zipfile.ZipFile(io.BytesIO(data)) as z:
                for p in z.namelist():
                    if p.endswith("/"):
                        continue
                    if (".dist-info/" in p and re.search(r"/(?:licenses/|LICENSE|COPYING|NOTICE|ET-CHANGES)", p)) or (
                            p.startswith("OpenGL/DLLS/") and "COPYING" in p):
                        dest = DOC / "licenses" / label / Path(p).name
                        raw = z.read(p)
                        check(notices.setdefault(dest, raw) == raw, f"Review ABI-specific notice: {dest}")
        for dest, raw in sorted(notices.items()):
            put(dest, raw)
        put(DOC / "wheels.json", json.dumps(shipped_wheels, indent=2, sort_keys=True) + "\n")
        for w in lock("notices"):
            name = w["filename"]
            put(DOC / "licenses" / name, pinned(HERE / "thirdparty" / name, w["sha256"]))
        src = lock("source")
        put(DOC / src["filename"], pinned(args.cache / src["filename"], src["sha256"]))
        notice = (HERE / "copyright").read_bytes()
        check(not LEAK.search(notice), "Check copyright file for private data")
        put(DOC / "copyright", notice)
        size = sum((p.stat().st_size + 1023) // 1024 if p.is_file() else 1 for p in root.rglob("*"))
        put("DEBIAN/control", f"""Package: et102m
Version: {VERSION}
Architecture: amd64
Section: utils
Priority: optional
Maintainer: Evolution Tech <EvolutionTech-Innovation@users.noreply.github.com>
Installed-Size: {size}
Depends: python3 (>= 3.10~), python3 (<< 3.11~) | python3 (>= 3.12~), python3 (<< 3.13~), python3-venv, libgl1, libstdc++6, libgfortran5, iproute2, psmisc, xdg-utils, desktop-file-utils, zenity, pkexec | policykit-1
Description: Evolution Tech ET-102M local console for Ubuntu 22.04 and 24.04
 Offline Python wheels, 3D cable locator and attended YAM commissioning.
 Start ET-102M as a regular desktop user after installation.
 Installation runs no service, enables no motors and changes no groups.
""")
        files = sorted(p for p in root.rglob("*") if p.is_file() and "DEBIAN" not in p.relative_to(root).parts)
        put("DEBIAN/md5sums", "".join(
            f"{hashlib.md5(p.read_bytes(), usedforsecurity=False).hexdigest()}  {p.relative_to(root)}\n"
            for p in files))
        for path in [root, *root.rglob("*")]:
            if path.is_dir():
                path.chmod(0o755)
            os.utime(path, (int(FIXED_DATE), int(FIXED_DATE)))
        pkg = Path(release) / "et102m-ubuntu-amd64.deb"
        subprocess.run(["dpkg-deb", "--root-owner-group", "-Zgzip", "-z1",
                        "--build", str(root), str(pkg)], check=True, env=env)
        verify_deb(pkg, payload)
        dest = args.output / pkg.name
        pkg.chmod(0o644)
        os.replace(pkg, dest)
        print(f"{sha(dest.read_bytes())}  {dest.name}", flush=True)


def main():
    check(os.geteuid() != 0, "Build as a regular user, not root")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--kit", required=True, type=Path)
    parser.add_argument("--kit-sha256", required=True, help="Digest of this build's approved RC12 archive")
    parser.add_argument("--launcher-dir", required=True, type=Path)
    parser.add_argument("--cache", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--fetch", action="store_true", help="Fetch missing pinned PyPI objects over HTTPS")
    args = parser.parse_args()
    args.cache.mkdir(parents=True, exist_ok=True)
    check(re.fullmatch(r"[a-f0-9]{64}", args.kit_sha256), "Expected a lowercase SHA-256 digest")
    # RC12 ships the complete YAM viewer. Adapt only the desktop help and virtual test fixture.
    raw = unpack_kit(pinned(args.kit, args.kit_sha256))
    kit_files = desktop_files(raw)
    validate(kit_files)
    allowed_changes = {"SHA256SUMS", "web/guides.js", "web/index.html", "runtime/test_runtime.py"}
    check(set(raw) == set(kit_files) and all(kit_files[name] == raw[name]
          for name in raw.keys() - allowed_changes), "Unexpected changes in the desktop copy")
    launcher = launcher_files(args.launcher_dir)
    profiles, wheels = dependencies()
    if args.fetch:
        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as workers:
            futures = [workers.submit(fetch, args.cache, w) for w in wheels + [lock("source")]]
            for f in futures:
                f.result()
    with output_dir(args.output) as staging:
        args.output = staging
        build(args, kit_files, launcher, profiles, wheels)


if __name__ == "__main__":
    main()
