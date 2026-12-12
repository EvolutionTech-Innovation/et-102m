# Build the ET-102M application

From a clean repository checkout on an Ubuntu x86-64 workstation, use a regular user account with Python 3.10+, dpkg-deb and an internet connection for the initial cache. No equipment is required. Run these commands from the repository root.

```bash
out=$(mktemp -d)
python3 -B packaging/build.py --cache "$HOME/.cache/et102m-build" --fetch --out "$out"
(cd "$out" && sha256sum -c SHA256SUMS)
(cd "$out/Ubuntu/downloads" && sha256sum -c SHA256SUMS)
```

Omit `--fetch` for a populated cache. Omit both cache options to build just the web views and console ZIP. The site in `docs/` uses GitHub Releases and its own WebGL viewer in `docs/model/`. Offline deliverables and the Ubuntu console use the rendered images in `console/web/model/`. The generated `Ubuntu/` directory expects a local `downloads/` subdirectory. Keep the website screenshot in `docs/media/` when updating the site.

## Checks

The local checks use an isolated environment and a simulated bus. Run with the appropriate Python path and system dependencies for the target desktop. Install Playwright and set `ET_CHROME` to your Chromium executable for browser checks. The Python SDK tests require pySerial.

```bash
PYTHONPATH=sdk python3 -B -m unittest discover -s sdk/tests
bash packaging/debian/verify_deb.sh "$out/Ubuntu/downloads/et102m-ubuntu-amd64.deb" /usr/bin/python3
python3 -B packaging/site/check_site.py "$out/Ubuntu" --check-downloads
python3 -B packaging/tests/check_install_entry.py "$out" "$out/screens"
```

The browser checks intercept desktop launch actions. No simulated test authorizes hardware use. See [commissioning](../console/runtime/README.md) for the supervised field checks.

### NumPy on Ubuntu

The two SHA-256 pinned NumPy 2.2.6 wheels are build inputs. The builder
creates local wheels tagged `1et` and `linux_x86_64`. It omits the private
GCC runtimes, restores the system `libgfortran.so.5` dynamic dependency
in the pinned OpenBLAS file and regenerates the wheel metadata and RECORD.
The Debian package depends on Ubuntu's `libgfortran5`. Use a test host
with this dependency already present for unpacked tests.

The other 29 wheels are unchanged. `/usr/share/doc/et102m/wheels.json`
records SHA-256 digests for the shipped files. For the two local wheels
it also records each upstream filename, URL and digest. Each Ubuntu
profile verifies its own 23 shipped wheel hashes before installation.
`verify_deb.sh` checks both local wheel inventories, validates their RECORD
hashes and runs a linear algebra check with the system library.
