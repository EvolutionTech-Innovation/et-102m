#!/usr/bin/env bash
# Verify a trusted local build in a disposable workspace without installing it.
set -euo pipefail
if (( EUID == 0 || $# != 2 )); then
    echo "Run as a regular user: bash verify_deb.sh PACKAGE.deb /absolute/path/to/python3" >&2
    exit 2
fi
deb=$(realpath "$1")
py=$(realpath "$2")
abi=$("$py" -I -c 'import sys; print(".".join(map(str,sys.version_info[:2])))')
case "$abi" in
    3.10) osver=22.04 ;;
    3.12) osver=24.04 ;;
    *) echo "Unsupported test interpreter $abi. Use CPython 3.10 or 3.12." >&2; exit 2 ;;
esac
stage=$(mktemp -d)
trap 'rm -rf -- "$stage"' EXIT
export HOME="$stage/home" PIP_NO_INDEX=1 PIP_CONFIG_FILE=/dev/null PIP_DISABLE_PIP_VERSION_CHECK=1 LC_ALL=C
unset PYTHONPATH PYTHONHOME VIRTUAL_ENV
mkdir -m 700 "$HOME"
dpkg-deb -R "$deb" "$stage/root"
cd "$stage/root"
test "$(dpkg-deb -f "$deb" Package)" = et102m
test "$(dpkg-deb -f "$deb" Version)" = '1.0.0~rc24-2'
test "$(dpkg-deb -f "$deb" Architecture)" = amd64
dpkg-deb -f "$deb" Depends | grep -Fq 'pkexec | policykit-1'
dpkg-deb -f "$deb" Depends | grep -Fq 'libgfortran5'
test "$(ls -A DEBIAN | sort | paste -sd ' ')" = 'control md5sums'
md5sum -c --quiet DEBIAN/md5sums
if command -v desktop-file-validate >/dev/null; then
    desktop-file-validate usr/share/applications/et102m.desktop
fi
app="$PWD/opt/evolution-tech/et-102m"
profile="$app/profiles/$osver"
cd "$app"
test "$(cat VERSION)" = '1.0.0~rc24-2'
test "$(cat profiles/22.04/PYTHON_VERSION)" = 3.10
test "$(cat profiles/24.04/PYTHON_VERSION)" = 3.12
test "$(cat "$profile/PYTHON_VERSION")" = "$abi"
diff -u <(cut -c67- kit/SHA256SUMS | sort) \
    <(cd kit && find . -type f ! -path ./SHA256SUMS -printf '%P\n' | sort)
for required in runtime/can_link.py runtime/recovery.py runtime/test_recovery.py tests/test_operator.py; do
    test -s "kit/$required"
done
test -s kit/web/model/yam.js
test -s kit/web/model/follower.js
for target in profiles/22.04 profiles/24.04; do
    test "$(wc -l < "$target/wheelhouse.sha256")" = 23
    test "$(wc -l < "$target/requirements.lock")" = 23
    sha256sum -c --quiet "$target/wheelhouse.sha256"
done
# The union must exactly match the shared archive and contain no extra files.
cat profiles/*/wheelhouse.sha256 | sort -u > "$stage/union"
test "$(wc -l < "$stage/union")" = 31
diff -u <(awk '{print $2}' "$stage/union" | sort) <(find wheels -type f | sort)
"$py" -I - "$stage/root/usr/share/doc/et102m/wheels.json" <<'PY'
from pathlib import Path
import base64, csv, hashlib, io, json, sys, zipfile

inventory = json.loads(Path(sys.argv[1]).read_text())
assert len(inventory) == 31
bundled = {path.name for path in Path("wheels").iterdir()}
assert bundled == {item["filename"] for item in inventory}
local = set()
for item in inventory:
    name = item["filename"]
    source = item.get("upstream", item)
    assert source["url"].endswith("/" + source["filename"])
    wheel = Path("wheels", name)
    assert hashlib.sha256(wheel.read_bytes()).hexdigest() == item["sha256"], name
    if not name.startswith("numpy-"):
        assert source is item
        continue
    abi = source["filename"].split("-")[2]
    assert name == f"numpy-2.2.6-1et-{abi}-{abi}-linux_x86_64.whl"
    assert item["sha256"] != source["sha256"]
    local.add(abi)
    with zipfile.ZipFile(wheel) as z:
        members = z.namelist()
        assert not any("libgfortran" in p or "libquadmath" in p for p in members)
        assert "numpy-2.2.6.dist-info/ET-CHANGES.txt" in members
        index = "numpy-2.2.6.dist-info/RECORD"
        rows = list(csv.reader(io.StringIO(z.read(index).decode())))
        assert sorted(row[0] for row in rows) == sorted(members)
        for path, digest, size in rows:
            if path == index:
                assert not digest and not size
                continue
            data = z.read(path)
            encoded = base64.urlsafe_b64encode(hashlib.sha256(data).digest()).decode().rstrip("=")
            assert digest == "sha256=" + encoded and len(data) == int(size), path
assert local == {"cp310", "cp312"}
PY
cd kit
sha256sum -c --quiet SHA256SUMS
echo "Verifying Ubuntu $osver profile with Python $abi"
"$py" -I -m venv runtime/.venv
python="$PWD/runtime/.venv/bin/python"
"$python" -I -m pip install --quiet --no-cache-dir --no-index --no-deps --require-hashes \
    --find-links "$app/wheels" -r "$profile/requirements.lock"
"$python" -I -m pip check
"$python" -I - <<'PY'
import numpy as np
matrix = np.array([[3.0, 1.0], [1.0, 2.0]])
np.testing.assert_allclose(np.linalg.solve(matrix, [5, 5]), [1, 2])
with open("/proc/self/maps") as f:
    mapped = f.read()
assert "/libgfortran.so.5" in mapped and "numpy.libs/libgfortran" not in mapped
print("NumPy linear algebra with system libgfortran passed")
PY
(cd runtime && "$python" -E -s -B -m unittest && "$python" -E -s -B evt.py demo --sim)
"$python" -E -s -B -m unittest discover -s tests
sha256sum "$deb"
