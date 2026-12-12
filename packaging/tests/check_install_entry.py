"""Check both file:// home pages and the bytes downloaded without starting any apps."""
import argparse
import hashlib
import os
from pathlib import Path
from playwright.sync_api import sync_playwright

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("screens", type=Path)
    args = parser.parse_args()
    root = args.directory.resolve()
    args.screens.mkdir(parents=True, exist_ok=True)
    deb = root / "Ubuntu/downloads/et102m-ubuntu-amd64.deb"
    expected = hashlib.sha256(deb.read_bytes()).hexdigest()
    assert (deb.parent / 'SHA256SUMS').read_text().split() == [expected, deb.name]
    with sync_playwright() as client:
        browser = client.chromium.launch(executable_path=os.environ.get("ET_CHROME") or None,
                                          args=["--enable-unsafe-swiftshader"])
        for name, target in [('web', 'Ubuntu/index.html'), ('offline', 'ET-102M_3D_Offline.html')]:
            p = browser.new_page(viewport={'width':1440,'height':900}, locale='zh-CN', accept_downloads=True)
            p.set_default_timeout(18000)
            p.goto((root / target).as_uri())
            a = p.locator('.go .primary')
            a.wait_for(state='visible')
            assert "一键下载 Ubuntu 版" in a.inner_text(), a.inner_text()
            assert p.locator('.go a[href="et102m://open"]:visible').count() == 1
            p.wait_for_timeout(1300)
            p.screenshot(path=args.screens / f'{name}-home-zh.png')
            with p.expect_download() as event:
                a.click()
            file = event.value
            assert not file.failure(), file.failure()
            assert file.suggested_filename == deb.name
            assert hashlib.sha256(file.path().read_bytes()).hexdigest() == expected
            print(name, a.inner_text(), "download OK", a.bounding_box(), expected)
            p.goto((root / target).as_uri() + ('#download' if name == 'web' else '#install'))
            p.wait_for_timeout(650)
            p.screenshot(path=args.screens / f'{name}-install-zh.png',full_page=True)
            assert p.locator('a[download][href$=".deb"]:visible').count() >= 1
            p.close()
        browser.close()

if __name__ == '__main__':
    main()
