#!/usr/bin/env python3
"""Assemble an RC24 release candidate. Never install, publish or enable equipment."""
from __future__ import annotations

import argparse
import base64
import html
from pathlib import Path
import re
import subprocess
import sys
import tempfile

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
sys.path.insert(0, str(HERE / "site"))
from build_delivery import (ARCHIVE, LEAK, OFFLINE, VERSION, UBUNTU_REVISION, check, checksums, digest,
                            output_dir, pack, snapshot)
from offline_install import patch_portable

PACKAGE = "et102m-ubuntu-amd64.deb"
RELEASE = ("https://github.com/EvolutionTech-Innovation/et-102m/releases/"
           f"download/et102m-v{VERSION}-ubuntu{UBUNTU_REVISION}")
PUBLIC_FILES = {
    ".nojekyll", "app.js", "guides.js", "index.html", "mark.svg", "style.css",
    "model/arm.js", "model/follower.js", "model/yam.js", "model/MODEL.md", "model/THIRD_PARTY.txt",
}


def portable(files):
    """Inline the complete current web application once, retaining the offline download link."""
    files = patch_portable(files)

    def read(name):
        return files["web/" + name].decode()

    out = read("index.html").replace('<html lang="en">', '<html lang="en" data-portable>')
    out = out.replace('<link rel="stylesheet" href="style.css">', '<style>' + read("style.css") + '</style>')
    out = out.replace("mark.svg", "data:image/svg+xml;base64," + base64.b64encode(files["web/mark.svg"]).decode())
    credits = html.escape(files["NOTICE"].decode() + "\n" + files["ET-102M-Terms.txt"].decode() + "\n" + files["runtime/vendor/I2RT-LICENSE"].decode() + "\n" + read("model/MODEL.md") + "\n" + read("model/THIRD_PARTY.txt") +
                          "\n" + files["runtime/LICENSE"].decode())
    out = out.replace('<div id="credits"></div>', '<div id="credits"><details><summary '
                      'data-t="Model credits and terms|模型来源和许可"></summary><pre>' +
                      credits + '</pre></details></div>')

    def inline(match):
        src = read(match[1])
        check("</script" not in src.lower(), f"Unexpected closing script tag in {match[1]}")
        return "<script>" + src + "</script>"

    out = re.sub(r'<script src="([a-zA-Z0-9_./-]+)"></script>', inline, out)
    check('<script src=' not in out and out.count("window.ET_YAM=") == 1 and
          out.count('id="follower"') == 1 and 'data-portable' in out and
          f'href="./Ubuntu/downloads/{PACKAGE}"' in out and 'et102m://open' in out and
          not LEAK.search(out.encode()), "Review the standalone viewer and download buttons")
    return out


def site(files, out, base, model_directory=None):
    # The product website can have its own models. The local console and
    # offline package still use the files from the ZIP snapshot.
    model_names = sorted(name for name in PUBLIC_FILES if name.startswith("model/"))
    if model_directory is not None:
        files = dict(files)
        for name in model_names:
            files["web/" + name] = (model_directory / Path(name).name).read_bytes()
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        for name, data in files.items():
            if name.startswith("web/") or name in ("NOTICE", "ET-102M-Terms.txt", "runtime/LICENSE", "runtime/vendor/I2RT-LICENSE"):
                target = root / name
                target.parent.mkdir(exist_ok=True, parents=True)
                target.write_bytes(data)
        subprocess.run([sys.executable, "-B", str(HERE / "site/build_site.py"),
                        "--web", str(root / "web"), "--out", str(out),
                        "--download-base", base], check=True)

    script_suffix = ""
    if model_directory is not None:
        # Cache the selected assets as a group. In particular the YAM viewer
        # must load the same generation of both the renderer and its model.
        script_suffix = "?v=" + digest(b"".join(files["web/" + name] for name in model_names))[:12]
        index = out / "index.html"
        html_text = index.read_text(encoding="utf-8")
        for name in model_names:
            if name.endswith(".js"):
                html_text = html_text.replace(f'src="{name}"', f'src="{name}{script_suffix}"')
        index.write_text(html_text, encoding="utf-8")

    seen = set()
    for path in out.rglob("*"):
        check(not path.is_symlink(), "Unexpected public symlink")
        if path.is_dir():
            continue
        name = path.relative_to(out).as_posix()
        check(path.is_file() and name in PUBLIC_FILES, f"Unexpected public file: {name}")
        data = path.read_bytes()
        check(not LEAK.search(data) and not re.search(
            rb'/api/|https?://127\.0\.0\.1|localhost:8791|<script src="station.js"', data, re.I),
            f"Review local controls and private data in {name}")
        seen.add(name)
    check(seen == PUBLIC_FILES, f"Missing public assets: {sorted(PUBLIC_FILES - seen)}")
    page = (out / "index.html").read_text()
    check(page.count('id="follower"') == 1 and page.count(f'src="model/yam.js{script_suffix}"') == 1 and
          page.count(f'src="model/follower.js{script_suffix}"') == 1, "Check public YAM viewer")
    check(f'href="{base}/{PACKAGE}"' in page and "et102m://open" in page,
          "Check public installation and local-console links")


def build(out, cache=None, fetch=False):
    check(cache is not None or not fetch, "--fetch requires --cache")
    with output_dir(out) as stage:
        files = snapshot()
        kit_hash = pack(stage, files)
        (stage / OFFLINE).write_text(portable(files), encoding="utf-8")
        site(files, stage / "Ubuntu", "./downloads")
        site(files, stage / "docs", RELEASE, model_directory=HERE.parent / "docs" / "model")
        if cache is not None:
            downloads = stage / "Ubuntu/downloads"
            subprocess.run([sys.executable, "-B", str(HERE / "debian/build_deb.py"),
                            "--kit", str(stage / ARCHIVE), "--kit-sha256", kit_hash,
                            "--launcher-dir", str(HERE / "launcher"), "--cache", str(cache),
                            "--output", str(downloads)] + (["--fetch"] if fetch else []), check=True)
            check([f.name for f in downloads.iterdir()] == [PACKAGE], "Unexpected Ubuntu release files")
            checksums(downloads)
        check(digest((stage / ARCHIVE).read_bytes()) == kit_hash, "Release archive changed during build")
        checksums(stage)
    print(f"RC24 staging complete: {out}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True, help="New or empty candidate directory")
    parser.add_argument("--cache", type=Path, help="Include the Ubuntu installer using this pinned wheel cache")
    parser.add_argument("--fetch", action="store_true", help="Fetch missing pinned dependencies to the cache")
    args = parser.parse_args()
    build(args.out, args.cache, args.fetch)
