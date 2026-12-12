"""Browser tests. No robot endpoints are contacted. Every API response is a fixture."""
from http.server import SimpleHTTPRequestHandler,ThreadingHTTPServer
from pathlib import Path
from functools import partial
from threading import Thread
import tempfile, argparse, os, time, subprocess
from playwright.sync_api import sync_playwright

class Quiet(SimpleHTTPRequestHandler):
    def log_message(self,*a):
        pass

def test(root, images, sw):
    with sync_playwright() as pw, tempfile.TemporaryDirectory() as tmp:
        browser=pw.chromium.launch(executable_path=os.environ.get("ET_CHROME") or None,
                args=['--disable-webgl'] if sw else ['--enable-unsafe-swiftshader'])
        for name,w,h in [('offline',1366,840),('public',1440,900),('phone',390,844),('small',320,640)]:
            errors=[]
            p=browser.new_page(viewport={'width':w,'height':h},locale='zh-CN')
            p.set_default_timeout(5500)
            p.on('pageerror',lambda e: errors.append(str(e)))
            p.on('console',lambda m: errors.append(m.text[:150]) if m.type=='error' else None)
            target=(root/'ET-102M_3D_Offline.html' if name=='offline' else root/'Ubuntu/index.html')
            p.goto(target.as_uri()+'#yam')
            p.wait_for_timeout(550)
            assert p.locator('#yf-pins button:visible').count()==7,errors
            assert p.locator('#follower').get_attribute('data-state')=='demo'
            assert p.evaluate('document.body.scrollWidth <= innerWidth')
            assert p.evaluate("!!document.querySelector('#yf-canvas').getContext('2d')")
            if not sw:
                p.screenshot(path=str(images/f'yam-{name}.png'),full_page=True)
            p.click('#yf-pins button:nth-child(3)')
            assert p.get_attribute('#yf-rows button:nth-child(3)','aria-pressed')=='true'
            p.click('#en')
            assert p.inner_text('#yf-mode')=='Example pose'
            p.locator('#yf-demo').fill('60')
            assert p.inner_text('#yf-rows button:last-child b')=='39.2%'
            p.click('#yf-reset')
            assert not errors,errors
            p.close()
        if sw:
            browser.close()
            print("Rendered image previews tested with WebGL disabled")
            return
        subprocess.run(['dpkg-deb','-x',str(root/'Ubuntu/downloads/et102m-ubuntu-amd64.deb'),tmp],check=True)
        kit=Path(tmp)/'opt/evolution-tech/et-102m/kit'
        with ThreadingHTTPServer(('127.0.0.1',0),partial(Quiet,directory=str(kit/'web'))) as server:
            Thread(target=server.serve_forever,daemon=True).start()
            p=browser.new_page(viewport={'width':1440,'height':960},locale='zh-CN')
            p.set_default_timeout(6500)
            start=time.time()-1
            why='run'
            errors=[]; posts=[]; seq=0
            def fake(route):
                nonlocal seq
                req=route.request
                if req.method!='GET':
                    posts.append(req.url);return route.abort()
                if why!='frozen':
                    seq+=1
                info=dict(id='fixture',action='run',active=True,state='running',started=start,side='both',lines=[])
                body={'state':'running','mode':'start','timestamp':time.time(),'sides':{}}
                for s,v in [('left',.8),('right',.2)]:
                    body['sides'][s]=dict(state='running',samples=19,command=[1]*7,yam=dict(sequence=seq,monotonic_ns=seq*650000000,position=[0,1,1.4,-.9,.3,.7,v]))
                if why=='old': body['timestamp']=start-1
                if why=='paused': info['state']='paused'
                if why=='demo': body['mode']='demo'
                if why=='malformed': body['sides']['left']['yam']['position']=[1]
                if why=='ended': info.update(active=False,state='done')
                values={'wizard':info,'status':dict(runtime=body,token='test-only',inspection=False,ports=[],can=[]),
                    'adapt':dict(schema=1,selected=[],sides={},issues=[],ready=False),
                    'devices':dict(installed=True,inspection=False,cans=[],ports=[],busy=False)}
                route.fulfill(json=values[req.url.split('/')[-1]])
            p.route('**/api/**',fake)
            p.on('pageerror',lambda e:errors.append(str(e)))
            p.on('console',lambda m:errors.append(m.text[:200]) if m.type=='error' else None)
            p.goto(f'http://127.0.0.1:{server.server_port}/#yam')
            def wait(mode):
                p.wait_for_selector('#follower[data-state="'+mode+'"]')
            wait('live')
            grip='#yf-rows button:last-child b'
            assert p.inner_text(grip)=='20.0%'
            p.click('#yf-sides button[value="left"]')
            assert p.inner_text(grip)=='80.0%'
            assert not p.is_visible('#yf-demo') and p.is_visible('#wquick')
            p.screenshot(path=str(images/'yam-fixture.png'),full_page=True)
            for case in ['frozen','old','malformed','demo','paused','ended']:
                why=case
                wait('stale')
                assert p.inner_text(grip)=='—'
                if case!='ended': assert p.is_visible('#wquick')
                why='run'
                wait('live')
            p.click('#yam a[href="#install"]:visible')
            p.wait_for_selector('details#install[open]')
            assert 'dialout' in p.inner_text('#install') and 'support.sh' not in p.inner_text('#install')
            assert not posts,posts
            assert not errors,errors
            p.close();server.shutdown()
        browser.close()
        print('Verified image previews, EN/ZH, offline page, public site, desktop and mobile. Mock telemetry, both arms, 6 stale states and recovery, no POST.')

if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('root',type=Path)
    parser.add_argument('images',type=Path)
    args=parser.parse_args()
    args.images.mkdir(parents=True,exist_ok=True)
    for sw in (False,True):
        test(args.root.resolve(),args.images,sw)
