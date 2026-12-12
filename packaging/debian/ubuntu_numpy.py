"""Produce local Linux wheels from the two pinned NumPy 2.2.6 inputs.

Keep OpenBLAS and use Ubuntu's libgfortran5. The downloaded wheels are
verified by build_deb.py before this module sees them. No input is executed.
"""

import base64
import csv
import hashlib
import io
import zipfile

DIST = "numpy-2.2.6.dist-info/"
BLAS = "numpy.libs/libscipy_openblas64_-56d6093b.so"
BLAS_SHA256 = "0bd815d04b6b54990e3cccc7528fbb696456d09569f533d0390c13f0cdc4dd4a"
FORTRAN = "libgfortran-040039e1-0352e75f.so.5.0.0"
OMIT = {"numpy.libs/" + FORTRAN, "numpy.libs/libquadmath-96973f99-934c22de.so.0.0.0"}
CHANGE = b"""Evolution Tech, 2026. Local Linux build 1et for Ubuntu amd64.
Based on NumPy 2.2.6. The original licenses remain in LICENSE.txt.
The original wheel's private libgfortran and libquadmath are omitted.
OpenBLAS now loads the distribution's libgfortran.so.5 (libgfortran5).
See wheels.json in the Debian package documentation for both hashes.
"""


def _openblas(raw):
    # The two reviewed Linux wheels contain the same OpenBLAS binary.
    # Its DT_NEEDED and version requirements use the same dynamic string.
    # Shorten only this exact final string, leaving all ELF offsets intact.
    old = FORTRAN.encode() + b"\0"
    if (hashlib.sha256(raw).hexdigest() != BLAS_SHA256 or raw.count(old) != 1
            or not raw.endswith(b"$ORIGIN\0" + old + b"\0" * 4)):
        raise ValueError("Review NumPy OpenBLAS before changing its library dependency")
    return raw.replace(old, b"libgfortran.so.5".ljust(len(old), b"\0"))


def ubuntu_wheel(name, raw):
    """Return the local filename and complete wheel, preserving upstream notices."""
    abi = name.split("-")[2]
    tags = "manylinux_2_17_x86_64.manylinux2014_x86_64"
    if abi not in ("cp310", "cp312") or name != f"numpy-2.2.6-{abi}-{abi}-{tags}.whl":
        raise ValueError("Unexpected NumPy input")
    output = io.BytesIO()
    rows = io.StringIO(newline="")
    record = csv.writer(rows)
    with zipfile.ZipFile(io.BytesIO(raw)) as src, zipfile.ZipFile(output, "w") as dest:
        libs = {p for p in src.namelist() if p.startswith("numpy.libs/") and not p.endswith("/")}
        if libs != OMIT | {BLAS}:
            raise ValueError("Review NumPy native libraries")

        def add(path, data, mode=0o100644):
            entry = zipfile.ZipInfo(path, (2026, 1, 1, 0, 0, 0))
            entry.create_system = 3
            entry.external_attr = mode << 16
            dest.writestr(entry, data, compress_type=zipfile.ZIP_DEFLATED, compresslevel=6)
            digest = base64.urlsafe_b64encode(hashlib.sha256(data).digest()).decode().rstrip("=")
            record.writerow([path, "sha256=" + digest, len(data)])

        for member in src.infolist():
            path = member.filename
            if member.is_dir() or path in OMIT or path == DIST + "RECORD":
                continue
            data = src.read(member)
            if path == BLAS:
                data = _openblas(data)
            elif path == DIST + "WHEEL":
                data = ("Wheel-Version: 1.0\nGenerator: Evolution Tech\nRoot-Is-Purelib: false\n"
                        f"Build: 1et\nTag: {abi}-{abi}-linux_x86_64\n\n").encode()
            add(path, data, member.external_attr >> 16)
        add(DIST + "ET-CHANGES.txt", CHANGE)
        record.writerow([DIST + "RECORD", "", ""])
        entry = zipfile.ZipInfo(DIST + "RECORD", (2026, 1, 1, 0, 0, 0))
        entry.create_system = 3
        entry.external_attr = 0o100644 << 16
        dest.writestr(entry, rows.getvalue().encode(), compress_type=zipfile.ZIP_DEFLATED)
    return f"numpy-2.2.6-1et-{abi}-{abi}-linux_x86_64.whl", output.getvalue()
