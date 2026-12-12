"""Run with Python Playwright and Chrome. Activations intercepted, no real app starts."""
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread
from playwright.sync_api import sync_playwright
import os
import argparse


class QuietServer(SimpleHTTPRequestHandler):
    def log_message(self, *args):
        pass


def test_view(browser, url, width, height, images, real_downloads):
    errors, blocked, launches = [], [], []
    language = "en" if width in [1366, 320] else "zh-CN"
    page = browser.new_page(viewport={'width':width, 'height':height}, locale=language)
    page.set_default_timeout(15000)
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.on("console", lambda msg: errors.append(msg.text) if msg.type=="error" else None)

    def intercept(route):
        request = route.request
        if request.url.startswith(url) and request.method=='GET' and '/api/' not in request.url:
            return route.continue_()
        blocked.append(request.url)
        route.abort()

    page.route('**/*', intercept)
    page.on("dialog", lambda d:d.dismiss())
    page.expose_function("openApp", lambda href: launches.append(href))
    page.add_init_script("""document.addEventListener('click', e=>{
        const a=e.target.closest('a[href^="et102m:"]');
        if (a){ e.preventDefault(); window.openApp(a.getAttribute('href')) }
    },true)""")
    check_download = real_downloads and width==1366
    if not check_download:
        page.add_init_script("""document.addEventListener('click', e=>{
            const a=e.target.closest('a[download]');
            if (a){ e.preventDefault(); window.etDownload=a.getAttribute('href') }
        },true)""")
    page.goto(url)
    def exercise_download(link,filename):
        href=link.get_attribute("href")
        assert href.endswith('/'+filename) and link.get_attribute("download") is not None, href
        if check_download:
            assert link.evaluate("a => a.origin === location.origin"), "Use --check-downloads on a local package directory only"
            with page.expect_download() as action:
                link.click()
            artifact=action.value
            assert artifact.suggested_filename==filename and artifact.path().stat().st_size>0
        else:
            page.evaluate("window.etDownload=null")
            link.click()
            assert page.evaluate("window.etDownload")==href
        return href
    def check_view(name):
        page.wait_for_timeout(140)
        if images:
            page.screenshot(path=str(images/f'{name}-{width}.png'),full_page=True)
        assert page.evaluate("document.body.scrollWidth <= innerWidth"), (width,name,errors)
        assert not blocked and not errors, (blocked,errors)
    check_view('home')
    assert page.locator("#viewer canvas").count()>=1, errors
    assert page.locator("#viewer button").count()==8, errors
    assert page.locator("html").get_attribute("lang")==language
    for action in ["#orbit","#logoView","#servoView","#reset"]:
        page.click(action)
    page.click(".go .tertiary")
    note=page.locator("#firstRun")
    assert note.is_visible() and ".deb" in note.inner_text()
    for element in [note,page.locator(".go .primary"),page.locator(".go .tertiary")]:
        b=element.bounding_box()
        assert b and b["x"]>=0 and b["x"]+b["width"]<=width and b["y"]>=0, (width,b)
        assert element.evaluate("e=>e.getBoundingClientRect().bottom<=document.querySelector('#overview').getBoundingClientRect().bottom"),(width,b)
    filename='et102m-ubuntu-amd64.deb'
    direct=exercise_download(page.locator(".go .primary"),filename)
    assert page.url==url
    page.click('nav a[href="#download"]')
    page.wait_for_selector('#download:not([hidden])')
    check_view('install')
    assert page.url.endswith("#download")
    assert page.locator('#download a[download]').count()==2
    assert "22.04 / 24.04 LTS" in page.locator("#download").inner_text()
    guide_package=page.locator("#download a[download]").first
    if check_download:
        assert guide_package.get_attribute('href')==direct
    else:
        assert exercise_download(guide_package,filename)==direct
    checksum=exercise_download(page.locator("#download a[download]").last,'SHA256SUMS')
    assert checksum==direct.removesuffix(filename)+'SHA256SUMS'
    page.click("#download .primary")
    page.click("#zh" if language=="en" else "#en")
    assert page.locator('#download h2').inner_text() == ("安装 Ubuntu 版" if language=="en" else "Install on Ubuntu")
    page.click('a[href="#test"]')
    page.wait_for_selector("#test[open]")
    check_view("guide")
    page.click('nav a[href="#diagnostics"]')
    page.wait_for_selector("#diagnostics:not([hidden])")
    assert page.locator("#code").inner_text()=="LINK-04"
    page.select_option('#case','elbow')
    assert page.locator("#code").inner_text()=="LINK-02"
    page.select_option('#wire','5')
    check_view("demo")
    if page.locator('nav a[href="#yam"]').count():
        page.click('nav a[href="#yam"]')
        page.wait_for_selector('#yf-pins button')
        check_view("yam")
    page.click('nav a[href="#overview"]')
    assert launches==['et102m://open']*2, launches
    assert not blocked and not errors, (blocked,errors)
    print(f'{width}x{height} OK, {language}, custom links intercepted, no hardware calls')
    page.close()


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('directory',type=Path)
    parser.add_argument('--images',type=Path)
    parser.add_argument('--check-downloads',action='store_true')
    args=parser.parse_args()
    if args.images: args.images.mkdir(parents=True,exist_ok=True)
    with ThreadingHTTPServer(("127.0.0.1",0), partial(QuietServer, directory=str(args.directory))) as server, sync_playwright() as pw:
        Thread(target=server.serve_forever,daemon=True).start()
        browser=pw.chromium.launch(executable_path=os.environ.get("ET_CHROME") or None, args=["--enable-unsafe-swiftshader"])
        for width,height in [(1366,768),(390,844),(320,600),(820,1024),(568,320)]:
            test_view(browser, f'http://127.0.0.1:{server.server_port}/',width,height,args.images,args.check_downloads)
        browser.close()
        server.shutdown()

if __name__=='__main__':
    main()
